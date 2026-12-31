"""Bootstrap, fail-closed defaults and local data controls, with no live services."""

from argparse import Namespace
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

import psycopg
from psycopg import sql

from oppbot.__main__ import run
from oppbot.admin import validate
from oppbot.profile import load_profile, save_profile
from oppbot.store import Store


class Preflight(unittest.TestCase):
    def test_validator_never_connects_or_prints_values(self):
        env = dict(
            DATABASE_URL="postgresql://tester@127.0.0.1:5432/testdb",
            MATCH_PROFILE='{"institution":"Example"}',
        )
        with (
            patch.dict(os.environ, env, clear=True),
            patch("psycopg.connect") as connect,
            redirect_stdout(StringIO()) as output,
        ):
            self.assertEqual(run(Namespace(command="validate")), 0)
            self.assertNotIn("Example", output.getvalue())
            with patch.dict(os.environ, DATABASE_URL="dbname=testdb host=/tmp/pg"):
                self.assertEqual(validate(), "environment")
            for name, value in [
                ("MATCH_PROFILE", "[]"),
                ("PROFILE_SOURCE", "unknown"),
                ("DELIVERY_ENABLED", "yes"),
                ("DELIVERY_ENABLED", "true"),
                ("TELEGRAM_CHAT_ID", "-1"),
                ("MINI_APP_URL", "http://example.org"),
                ("PGHOSTADDR", "192.0.2.1"),
                ("DATABASE_URL", "dbname=testdb host=localhost hostaddr=192.0.2.1"),
                ("DATABASE_URL", "dbname=testdb host=/tmp/pg,db.example"),
                (
                    "DATABASE_URL",
                    "dbname=testdb host=localhost,localhost port=5432,6543",
                ),
                (
                    "DATABASE_URL",
                    "postgresql://db.example:6543/postgres?sslmode=require",
                ),
                ("DATABASE_URL", "postgresql://db.example/postgres"),
            ]:
                with (
                    self.subTest(key=name),
                    patch.dict(os.environ, {name: value}),
                    self.assertRaises(ValueError),
                ):
                    validate()
            connect.assert_not_called()

    def test_daily_disabled_even_with_a_valid_profile(self):
        with (
            patch.dict(os.environ, {"MATCH_PROFILE": "{}"}, clear=True),
            patch("oppbot.__main__.collect_for_daily") as scan,
        ):
            self.assertEqual(run(Namespace(command="daily")), 0)
            scan.assert_not_called()


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Postgres disabled")
class PrivateAdmin(unittest.TestCase):
    def setUp(self):
        self.schema = "test_" + uuid.uuid4().hex
        self.dsn = os.environ["TEST_DATABASE_URL"]
        self.enterContext(
            patch.dict(
                os.environ,
                dict(
                    DATABASE_URL=self.dsn,
                    PROFILE_SOURCE="database",
                    TELEGRAM_CHAT_ID="5",
                ),
                clear=True,
            )
        )
        self.enterContext(
            patch(
                "oppbot.admin.Store",
                lambda dsn, **kw: Store(dsn, schema=self.schema, **kw),
            )
        )
        self.enterContext(redirect_stdout(StringIO()))
        self.folder = self.enterContext(tempfile.TemporaryDirectory())

    def tearDown(self):
        with psycopg.connect(self.dsn) as conn:
            conn.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    sql.Identifier(self.schema)
                )
            )

    def action(self, command, confirm=None, action=None, url=None):
        args = Namespace(
            command=command, confirm=confirm, output=self.folder, action=action, url=url
        )
        self.assertEqual(run(args), 0)

    def test_bootstrap_and_data_lifecycle(self):
        self.action("setup")
        self.action("setup")
        profile = {
            "version": 2,
            "timezone": "Asia/Singapore",
            "source_packs": ["singapore"],
            "interests": ["Art"],
        }
        store = Store(self.dsn, self.schema, operation="privacy")
        with store.db as db:
            self.assertIsNone(load_profile(db))
            save_profile(db, profile)
        self.action("setup")
        with (
            patch.dict(os.environ, TELEGRAM_CHAT_ID="7"),
            self.assertRaises(PermissionError),
        ):
            self.action("export")
        self.action("export")
        path = Path(self.folder) / "private-export.json"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(path.read_text())["profile"]["interests"], ["Art"])
        self.assertNotIn("owner_hash", path.read_text())
        with self.assertRaises(FileExistsError):
            self.action("export")
        for action in ("reset-learning", "delete-data"):
            with self.assertRaises(ValueError):
                self.action(action)
            self.action(action, confirm=action)
            store = Store(self.dsn, self.schema, operation="privacy")
            with store.db as db:
                self.assertTrue(store.one("SELECT 1 FROM owner_binding"))
                self.assertEqual(load_profile(db) is None, action == "delete-data")
        with (
            patch.dict(os.environ, TELEGRAM_CHAT_ID="7"),
            self.assertRaises(PermissionError),
        ):
            self.action("setup")

    def test_source_controls(self):
        with patch.dict(
            os.environ,
            PROFILE_SOURCE="environment",
            MATCH_PROFILE='{"source_packs":["singapore"]}',
        ):
            store = Store(self.dsn, self.schema)
            with store.db:
                url = store.one("SELECT url FROM sources LIMIT 1")["url"]
            for action in ("disable", "enable", "retry"):
                self.action("sources", action=action, url=url)
                store = Store(self.dsn, self.schema)
                with store.db:
                    row = store.one("SELECT disabled FROM sources WHERE url=%s", (url,))
                    self.assertEqual(row["disabled"], action == "disable")
