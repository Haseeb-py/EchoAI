from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.knowledge import KnowledgeChunk, KnowledgeRevision, KnowledgeTerm
from app.models.operations import KnowledgeEntry
from app.services import knowledge


class KnowledgeCacheTests(TestCase):
    def test_cache_hits_and_misses_refresh_after_commits_from_another_engine(self):
        with TemporaryDirectory() as directory:
            url = f"sqlite:///{(Path(directory) / 'knowledge.db').as_posix()}"
            writer, reader = create_engine(url), create_engine(url)
            try:
                for model in (KnowledgeEntry, KnowledgeRevision, KnowledgeChunk, KnowledgeTerm):
                    model.__table__.create(writer)

                def lookup(campaign="pilot", script=None, words="annual cancellation fee"):
                    with Session(reader) as db:
                        return knowledge.retrieve_knowledge(db, campaign, script, words)

                def save(entry):
                    with Session(writer, autoflush=False) as db:
                        db.add(entry)
                        knowledge.index_entry(db, entry)
                        knowledge.mark_knowledge_changed(db)
                        db.commit()

                save(KnowledgeEntry(id="pilot-fees", campaign_id="pilot", title="Pilot",
                                    content="The annual cancellation fee is EUR 27.", status="published"))
                with patch.object(knowledge, "_search_knowledge", wraps=knowledge._search_knowledge) as search:
                    first = lookup()
                    self.assertIn("EUR 27", first[0]["content"])
                    first[0]["content"] = "Mutating the caller's result must not change the cache."
                    self.assertIn("EUR 27", lookup(words="cancellation fee annual")[0]["content"])
                    self.assertEqual(search.call_count, 1)

                    self.assertEqual(lookup(campaign="elsewhere"), [])
                    self.assertEqual(lookup(campaign="elsewhere"), [])
                    self.assertEqual(search.call_count, 2)

                    self.assertEqual(lookup(script="reporting", words="dashboard retention"), [])
                    save(KnowledgeEntry(id="script-retention", script_id="reporting", title="Reporting",
                                        content="Dashboard retention is 30 days.", status="published"))
                    self.assertEqual(lookup(script="unrelated", words="dashboard retention"), [])
                    self.assertIn("30 days", lookup(script="reporting", words="dashboard retention")[0]["content"])

                    with Session(writer, autoflush=False) as db:
                        entry = db.get(KnowledgeEntry, "pilot-fees")
                        entry.content = "The annual cancellation fee is EUR 31."
                        knowledge.index_entry(db, entry)
                        knowledge.mark_knowledge_changed(db)
                        db.commit()
                    self.assertIn("EUR 31", lookup()[0]["content"])
                    with Session(writer) as db:
                        db.get(KnowledgeEntry, "pilot-fees").status = "draft"
                        knowledge.mark_knowledge_changed(db)
                        db.commit()
                    self.assertEqual(lookup(), [])
            finally:
                writer.dispose()
                reader.dispose()
