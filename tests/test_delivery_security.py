"""Owner isolation and fail-closed Telegram safeguards, using synthetic data only."""

import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import Mock, patch
import uuid

import psycopg
from psycopg import sql

from oppbot.delivery import Payload, deliver
from oppbot.feedback import bind_owner
from tests.test_bot import DAY


class GuardTests(unittest.TestCase):
    @patch("oppbot.delivery.requests.post")
    def test_no_delivery_without_explicit_switch(self, post):
        store = Mock()
        for env in [
            {},
            {"DELIVERY_ENABLED": "True"},
            {"DELIVERY_ENABLED": "true", "MATCH_PROFILE": '{"frequency":"off"}'},
        ]:
            with patch.dict(os.environ, env, clear=True):
                self.assertEqual(
                    deliver(store, 1, "event", DAY, Payload("fixture"), "test", "5"),
                    "disabled",
                )
        self.assertEqual(store.mock_calls, [])
        post.assert_not_called()

    def test_positive_private_chat_required(self):
        db = Mock()
        for value in ("-5", "abc", "0", "00", str(2**53)):
            with self.assertRaises(ValueError):
                bind_owner(db, value)
        self.assertIsNone(bind_owner(db, None))
        self.assertEqual(db.mock_calls, [])

    @patch.dict(os.environ, DELIVERY_ENABLED="true", MATCH_PROFILE="{}", clear=True)
    @patch("oppbot.delivery.requests.post")
    def test_ambiguous_responses_are_flagged_for_review(self, post):
        store = Mock()
        store.tokens.return_value = []
        for status, response in (
            (200, []),
            (200, {"ok": True, "result": None}),
            (200, {"ok": "true", "result": {"message_id": 7}}),
            (200, {"ok": True, "result": {"message_id": True}}),
            (200, {"ok": True, "result": {"message_id": -1}}),
            (200, {"ok": True, "result": {"message_id": 2**63}}),
            (502, {"ok": True, "result": {"message_id": 7}}),
        ):
            with self.subTest(status=status, response=response):
                post.return_value.status_code = status
                post.return_value.json.return_value = response
                self.assertEqual(
                    deliver(store, 1, "event", DAY, Payload("fixture"), "test", "5"),
                    "review",
                )
                self.assertEqual(
                    store.db.execute.call_args.args[1][:2], ("review", None)
                )


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Postgres disabled")
class OwnerTests(unittest.TestCase):
    def setUp(self):
        self.schema = "test_" + uuid.uuid4().hex
        db = self.db = psycopg.connect(os.environ["TEST_DATABASE_URL"])
        self.addCleanup(db.close)
        self.addCleanup(self.drop_schema)
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        db.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(self.schema)))
        for name in ("schema.sql", "settings.sql"):
            db.execute((Path("oppbot") / name).read_text())
        self.bid = db.execute(
            "INSERT INTO digests(day,kind) VALUES(%s,'event') RETURNING id", (DAY,)
        ).fetchone()[0]

    def drop_schema(self):
        self.db.rollback()
        self.db.execute(
            sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                sql.Identifier(self.schema)
            )
        )
        self.db.commit()

    def test_ambiguous_legacy_installation_is_not_claimed(self):
        self.db.execute("UPDATE digests SET state='sent', message_id=5")
        with self.assertRaises(PermissionError):
            bind_owner(self.db, "5")
        self.assertFalse(self.db.execute("SELECT * FROM owner_binding").fetchone())

    @patch.dict(os.environ, DELIVERY_ENABLED="true", MATCH_PROFILE="{}")
    @patch("oppbot.delivery.requests.post")
    def test_cross_owner_and_repeat_sends_are_rejected(self, post):
        owner = bind_owner(self.db, "5")
        self.assertEqual(bind_owner(self.db, "5"), owner)
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"ok": True, "result": {"message_id": 11}}
        store = Mock(db=self.db)
        store.tokens.return_value = []
        args = store, self.bid, "event", DAY, Payload("fixture"), "test"
        with self.assertRaises(PermissionError):
            deliver(*args, "6")
        post.assert_not_called()
        self.assertEqual(deliver(*args, "5"), "sent")
        with self.assertRaises(RuntimeError):
            deliver(*args, "5")
        post.assert_called_once()

    @unittest.skipUnless(os.getenv("DENO_BIN"), "Optional Deno integration")
    def test_callback_requires_matching_binding_and_message(self):
        owner = bind_owner(self.db, "5")
        self.db.execute(
            "UPDATE digests SET owner_hash=%s, state='sent', rating_buttons=true, message_id=10",
            (owner,),
        )
        self.db.execute(
            "INSERT INTO opportunities(data,first_seen,last_seen) VALUES('{}',now(),now())"
        )
        self.db.execute(
            "INSERT INTO deliveries(opportunity,digest,snapshot) VALUES(1,%s,'{}')",
            (self.bid,),
        )
        self.db.execute(
            "INSERT INTO ratings(opportunity,position,policy) VALUES(1,1,'{}')"
        )
        self.db.commit()
        subprocess.run(
            [
                os.environ["DENO_BIN"],
                "run",
                "--no-lock",
                "--allow-read",
                "--allow-write",
                "--allow-env",
                "--allow-net",
                "tests/feedback_database.mjs",
                self.schema,
            ],
            env={
                k: os.environ[k]
                for k in ("TEST_DATABASE_URL", "DENO_DIR", "HOME", "PATH", "USER")
                if k in os.environ
            },
            check=True,
        )
