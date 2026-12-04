"""Measure retrieval only using a synthetic in-memory SQLite corpus."""

from statistics import median, quantiles
from time import perf_counter

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.knowledge import KnowledgeChunk, KnowledgeRevision, KnowledgeTerm
from app.models.operations import KnowledgeEntry
from app.services.knowledge import (_search_knowledge, asks_for_reference, index_entry,
                                    mark_knowledge_changed, retrieve_knowledge, tokens)


def main():
    engine = create_engine("sqlite://")
    for model in (KnowledgeEntry, KnowledgeRevision, KnowledgeChunk, KnowledgeTerm):
        model.__table__.create(engine)
    with Session(engine, autoflush=False) as db:
        for i in range(240):
            entry = KnowledgeEntry(
                id=f"synthetic-{i}", campaign_id=f"campaign-{i % 3}", title=f"Policy {i}",
                content=" ".join(f"Article {j}: cancellation fee and annual membership rules. "
                                 f"Cancellation fees depend on policy tier {i} and section {j}." for j in range(20)),
                status="published",
            )
            db.add(entry)
            index_entry(db, entry)
        mark_knowledge_changed(db)
        db.commit()
        print(f"Indexed {db.query(KnowledgeChunk).count()} chunks across 3 campaigns.")
        for label, query in (("hit", "What is the cancellation fee for annual membership?"),
                             ("miss", "What is the satellite battery warranty?")):
            for cache in (False, True):
                samples = []
                for _ in range(190):
                    start = perf_counter()
                    if cache:
                        results = retrieve_knowledge(db, "campaign-0", None, query)
                    else:
                        terms = tokens(query[:1500], 24)
                        minimum = 2 if asks_for_reference(query) and len(terms) >= 3 else 1
                        results = _search_knowledge(db, "campaign-0", None, terms, minimum)
                    samples.append((perf_counter() - start) * 1000)
                    assert bool(results) == (label == "hit")
                warm = samples[10:]
                mode = "cached" if cache else "uncached"
                print(f"{label} ({mode}): p50 {median(warm):.2f} ms, p95 {quantiles(warm, n=20)[18]:.2f} ms")


if __name__ == "__main__":
    main()
