"""Local, scoped retrieval; no embeddings service or voice-worker round trip."""

from collections import Counter, OrderedDict
from functools import lru_cache
from hashlib import blake2s
from math import sqrt
import re
from struct import Struct
from threading import Lock
from uuid import uuid4
from weakref import WeakKeyDictionary

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models.knowledge import KnowledgeChunk, KnowledgeRevision, KnowledgeTerm
from app.models.operations import KnowledgeEntry

MAX_CHARS = 100_000
CHUNK_CHARS = 900
OVERLAP = 120
MAX_CANDIDATES = 48
MAX_CACHE_ENTRIES = 256
VECTOR = Struct("<256f")
_result_caches = WeakKeyDictionary()
_cache_lock = Lock()
_revision_query = select(KnowledgeRevision.revision).where(KnowledgeRevision.id == 1)
STOP_WORDS = frozenset("""
    a am an and are as at be been but by can could did do does for from had has have how i if in into
    is it its may me my of on or our please say should so tell than that the their them then there
    these they this to up us was we were what when where which who will with would you your about
    answer know detail details exactly exact information question specific much many long quote confirm
""".split())
EQUIVALENTS = {
    "pricing": "price", "prices": "price", "cost": "price", "costs": "price", "priced": "price",
    "refunds": "refund", "reimbursement": "refund", "cancellations": "cancel", "cancellation": "cancel",
    "policies": "policy", "fees": "fee", "charged": "charge", "charges": "charge", "limits": "limit",
    "warranties": "warranty", "eligible": "eligibility", "clauses": "clause", "terms": "term",
}
DETAIL_QUESTION = re.compile(
    r"\b(?:what|when|how (?:much|many|long)|tell me|can you (?:confirm|quote)|exact(?:ly)?|"
    r"which (?:clause|section)|is there|do (?:you|we) (?:charge|offer|allow))\b", re.I,
)
DETAIL_TOPIC = re.compile(
    r"\b(?:refund\w*|reimburse\w*|cancel\w*|fee\w*|charg\w*|cost\w*|pric\w*|policy|"
    r"policies|clause\w*|warrant\w*|eligib\w*|discount\w*|deadline\w*|limit\w*|"
    r"retention|terms|percentage|figure|amount)\b", re.I,
)
MISSING_REFERENCE_REPLY = "I don't have that detail in the approved material. Would you like a supervisor to help?"


def asks_for_reference(text: str) -> bool:
    return bool(DETAIL_QUESTION.search(text) and DETAIL_TOPIC.search(text))


def tokens(text: str, limit: int = 256) -> tuple[str, ...]:
    words = (word for word in re.findall(r"[^\W_]+", text.casefold()) if 2 <= len(word) <= 64 and word not in STOP_WORDS)
    return tuple(dict.fromkeys(EQUIVALENTS.get(word, word) for word in words))[:limit]


@lru_cache(maxsize=4096)
def feature(token: str) -> tuple[int, int]:
    digest = blake2s(token.encode(), digest_size=2).digest()
    return digest[0], 1 if digest[1] & 1 else -1


def embedding(terms: tuple[str, ...]) -> tuple[float, ...]:
    vector = [0.0] * 256
    for term in terms:
        position, sign = feature(term)
        vector[position] += sign
    norm = sqrt(sum(value * value for value in vector)) or 1
    return tuple(value / norm for value in vector)


def split_text(text: str):
    text = re.sub(r"\s+", " ", text).strip()
    start = 0
    while start < len(text):
        end = min(start + CHUNK_CHARS, len(text))
        if end < len(text):
            boundary = text.rfind(" ", start + CHUNK_CHARS // 2, end)
            if boundary != -1:
                end = boundary
        yield text[start:end].strip()
        if end == len(text):
            break
        boundary = text.find(" ", end - OVERLAP, end)
        start = boundary + 1 if boundary != -1 else end


def clear_index(db: Session, entry_id: str) -> None:
    chunks = select(KnowledgeChunk.id).where(KnowledgeChunk.entry_id == entry_id)
    db.execute(delete(KnowledgeTerm).where(KnowledgeTerm.chunk_id.in_(chunks)))
    db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.entry_id == entry_id))


def index_entry(db: Session, entry: KnowledgeEntry) -> None:
    """Replace derived data in the same transaction as its authored source."""
    clear_index(db, entry.id)
    db.flush()
    chunks = []
    terms = []
    for ordinal, content in enumerate(split_text(entry.content[:MAX_CHARS])):
        chunk_id = str(uuid4())
        words = tokens(content)
        # Titles enrich ranking without making irrelevant bodies match by title alone.
        embedded = tuple(dict.fromkeys((*words, *tokens(entry.title, 16))))
        chunks.append(KnowledgeChunk(id=chunk_id, entry_id=entry.id, ordinal=ordinal, content=content,
                                     embedding=VECTOR.pack(*embedding(embedded))))
        terms.extend(KnowledgeTerm(term=word, chunk_id=chunk_id) for word in words)
    db.add_all(chunks)
    db.flush()
    db.add_all(terms)


def mark_knowledge_changed(db: Session) -> None:
    """Publish a new cache generation in the same transaction as the index/metadata."""
    revision = str(uuid4())
    dialect = db.get_bind().dialect.name
    insert = {"sqlite": sqlite_insert, "postgresql": postgres_insert}.get(dialect)
    if insert is not None:
        db.execute(insert(KnowledgeRevision).values(id=1, revision=revision)
                   .on_conflict_do_update(index_elements=["id"], set_={"revision": revision}))
    elif not db.execute(update(KnowledgeRevision).where(KnowledgeRevision.id == 1)
                        .values(revision=revision)).rowcount:
        db.add(KnowledgeRevision(id=1, revision=revision))


def backfill_knowledge(db: Session) -> None:
    exists = select(KnowledgeChunk.id).where(KnowledgeChunk.entry_id == KnowledgeEntry.id).exists()
    changed = False
    for entry in db.scalars(select(KnowledgeEntry).where(KnowledgeEntry.status == "published", ~exists)).yield_per(32):
        index_entry(db, entry)
        changed = True
    if changed or db.scalar(_revision_query) is None:
        mark_knowledge_changed(db)
    db.commit()


def retrieve_knowledge(db: Session, campaign_id: str, script_id: str | None, query: str) -> list[dict]:
    terms = tokens(query[:1500], 24)
    if not terms:
        return []
    minimum = 2 if asks_for_reference(query) and len(terms) >= 3 else 1
    revision = db.scalar(_revision_query)
    if revision is None:
        # A fresh database has not published a knowledge generation yet.
        return _search_knowledge(db, campaign_id, script_id, terms, minimum)
    # Ranking depends on the normalized set and threshold, not word order.
    digest = blake2s("\0".join(sorted(terms)).encode(), digest_size=16).digest()
    key = (campaign_id, script_id, digest, minimum)
    bind = db.get_bind()
    with _cache_lock:
        cached_revision, cache = _result_caches.get(bind, (None, None))
        if cached_revision != revision:
            cache = OrderedDict()
            _result_caches[bind] = (revision, cache)
        if key in cache:
            cache.move_to_end(key)
            return [dict(item) for item in cache[key]]

    result = _search_knowledge(db, campaign_id, script_id, terms, minimum)
    # Do not publish a result under an older revision if a writer committed
    # between the generation check and the search on a read-committed database.
    if db.scalar(_revision_query) == revision:
        with _cache_lock:
            if _result_caches.get(bind, (None, None))[1] is cache:
                cache[key] = tuple(dict(item) for item in result)
                cache.move_to_end(key)
                if len(cache) > MAX_CACHE_ENTRIES:
                    cache.popitem(last=False)
    return result


def _search_knowledge(
    db: Session, campaign_id: str, script_id: str | None, terms: tuple[str, ...], minimum: int,
) -> list[dict]:
    scope = (KnowledgeEntry.campaign_id == campaign_id) | (
        KnowledgeEntry.campaign_id.is_(None) & KnowledgeEntry.script_id.is_(None)
    )
    if script_id:
        scope |= KnowledgeEntry.campaign_id.is_(None) & (KnowledgeEntry.script_id == script_id)
    overlap = func.count(KnowledgeTerm.term)
    rank = (KnowledgeEntry.campaign_id == campaign_id).desc()
    # Prefer a meaningful body match; notably, vector collisions alone cannot qualify a chunk.
    matching = (select(KnowledgeTerm.chunk_id.label("id"), overlap.label("matches"))
                .join(KnowledgeChunk, KnowledgeChunk.id == KnowledgeTerm.chunk_id)
                .join(KnowledgeEntry, KnowledgeEntry.id == KnowledgeChunk.entry_id)
                .where(KnowledgeTerm.term.in_(terms), KnowledgeEntry.status == "published", scope)
                .group_by(KnowledgeTerm.chunk_id, KnowledgeEntry.id)
                .having(overlap >= minimum)
                .order_by(overlap.desc(), rank, KnowledgeTerm.chunk_id)
                .limit(MAX_CANDIDATES).subquery())
    rows = db.execute(select(KnowledgeChunk, KnowledgeEntry.id, KnowledgeEntry.title, KnowledgeEntry.category,
                             KnowledgeEntry.filename, KnowledgeEntry.campaign_id, KnowledgeEntry.script_id, matching.c.matches)
                      .join(matching, matching.c.id == KnowledgeChunk.id)
                      .join(KnowledgeEntry, KnowledgeEntry.id == KnowledgeChunk.entry_id)).all()
    query_vector = embedding(terms)
    ranked = []
    for chunk, entry_id, title, category, filename, campaign, script, matches in rows:
        label = "campaign" if campaign else "script" if script else "global"
        cosine = sum(left * right for left, right in zip(query_vector, VECTOR.unpack(chunk.embedding)))
        ranked.append((matches, {"campaign": 2, "script": 1, "global": 0}[label], cosine, chunk.ordinal, {
            "id": entry_id, "chunk_id": chunk.id, "title": title, "category": category, "content": chunk.content,
            "scope": label, "relevance": matches, "source_label": f"{label}:{filename or title} (excerpt {chunk.ordinal + 1})",
        }))
    result = []
    per_document: Counter[str] = Counter()
    for *_, item in sorted(ranked, key=lambda row: (-row[0], -row[1], -row[2], row[3], row[4]["chunk_id"])):
        if per_document[item["id"]] >= 2:
            continue
        result.append(item)
        per_document[item["id"]] += 1
        if len(result) == 4:
            break
    return result
