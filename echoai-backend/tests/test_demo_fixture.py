from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase

from seed_demo import DEMO_APPLICATION_ID, DOMAIN, existing_fixture, fixture_id


class DemoFixtureTests(TestCase):
    def test_marked_demo_is_reused_even_if_accounts_are_edited(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "echoai-demo.db"
            self.assertFalse(existing_fixture(path))
            with closing(sqlite3.connect(path)) as db:
                db.execute(f"PRAGMA application_id = {DEMO_APPLICATION_ID}")
                db.execute("CREATE TABLE users (id TEXT, email TEXT)")
                db.execute("INSERT INTO users VALUES (?, ?)", (fixture_id("user/admin"), "edited@example.com"))
                db.commit()
            original = path.read_bytes()
            self.assertTrue(existing_fixture(path))
            self.assertEqual(path.read_bytes(), original)

    def test_owned_filename_does_not_allow_overwriting_another_database(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "echoai-demo.db"
            with closing(sqlite3.connect(path)) as db:
                db.execute("CREATE TABLE users (id TEXT, email TEXT)")
                db.execute("INSERT INTO users VALUES (?, ?)", ("existing-admin", "admin@echoai.com"))
                db.commit()
            original = path.read_bytes()
            with self.assertRaisesRegex(ValueError, "not an EchoAI demo fixture"):
                existing_fixture(path)
            self.assertEqual(path.read_bytes(), original)

    def test_legacy_demo_is_not_overwritten(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "echoai-demo.db"
            with closing(sqlite3.connect(path)) as db:
                db.execute("CREATE TABLE users (id TEXT, email TEXT)")
                db.execute("INSERT INTO users VALUES (?, ?)", (fixture_id("user/admin"), f"admin@{DOMAIN}"))
                db.commit()
            original = path.read_bytes()
            with self.assertRaisesRegex(ValueError, "older demo fixture"):
                existing_fixture(path)
            self.assertEqual(path.read_bytes(), original)
