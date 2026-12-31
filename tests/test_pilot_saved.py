"""Read a Telegram save in a disposable database. Never use a live project."""

import json
import os
import re
import unittest
from unittest.mock import Mock, patch

import psycopg

from oppbot.profile import Profile
from scripts import pilot_saved, pilot_setup, telegram_store
from scripts.pilot_inspect import pending_binding
from scripts.pilot_telegram import PilotError
from tests.test_pilot_setup import DSN, ENV
from tests.test_telegram_store import OWNER, PAUSED


class ReaderTests(unittest.TestCase):
    def test_digest_uses_one_fresh_identity_check_at_startup(self):
        profile = Profile.parse(PAUSED)
        with (
            patch.dict(os.environ, ENV, clear=True),
            patch("scripts.pilot_saved.verify_bot") as standalone,
            patch(
                "scripts.telegram_io.verify_bot", return_value=("test", 123, "TestBot")
            ) as verify,
            patch("psycopg.connect") as connect,
            patch.object(
                pilot_saved, "saved_profile", return_value=(profile, OWNER)
            ) as read,
        ):
            db = connect.return_value.__enter__.return_value
            db.pgconn.ssl_in_use = True
            db.execute.return_value.fetchone.return_value = ("postgres", "postgres")
            bot, result, owner = pilot_saved.open_digest_session()
            self.assertEqual((bot.username, result, owner), ("TestBot", profile, OWNER))
            verify.assert_called_once_with(callbacks=True)
            standalone.assert_not_called()
            read.assert_called_once_with(db, with_owner=True)
            self.assertEqual(
                db.execute.call_args_list[0].args, ("SET TRANSACTION READ ONLY",)
            )
            connect.return_value.__exit__.assert_called_once()

    def test_shared_runtime_checks_keep_preview_stricter_than_the_editor(self):
        db = Mock()
        profile = Profile.parse(PAUSED)
        raw = json.loads(json.dumps(profile.record()))
        row = db.execute.return_value.fetchall
        self.enterContext(
            patch.object(telegram_store, "verified_binding", return_value=OWNER)
        )
        unused = self.enterContext(patch.object(pilot_saved, "check_unused"))
        row.return_value = [(raw, 1, profile.timezone, "smart", True)]
        self.assertEqual(
            pilot_saved.saved_profile(db, with_owner=True), (profile, OWNER)
        )
        unused.assert_called_once_with(db)
        for fields, mode in (
            ({"frequency": "daily"}, "smart"),
            ({"custom_sources": ["https://example.org"]}, "smart"),
            ({"source_packs": None}, "smart"),
            ({"source_groups": []}, "smart"),
            ({"ai_mode": None}, "basic"),
        ):
            with self.subTest(fields=fields):
                edited = raw | fields
                row.return_value = [(edited, 1, profile.timezone, mode, True)]
                self.assertEqual(telegram_store._preferences(db, OWNER).raw, edited)
                with self.assertRaises(PilotError):
                    pilot_saved.saved_profile(db)
        for invalid in (
            (raw, 1, "UTC", "smart", True),
            (raw, 1, profile.timezone, "basic", True),
            (raw, 1, profile.timezone, "smart", False),
            (raw, 0, profile.timezone, "smart", True),
            (raw | {"sensitive field": "value"}, 1, profile.timezone, "smart", True),
        ):
            row.return_value = [invalid]
            for reader in (pilot_saved.saved_profile, telegram_store._preferences):
                with self.assertRaises(PilotError) as err:
                    reader(db)
                self.assertNotIn("sensitive field", str(err.exception))

    def test_credential_and_delivery_controls(self):
        for key in (
            "PGHOSTADDR",
            "DATABASE_URL",
            "MATCH_PROFILE",
            "PILOT_PROFILE",
            "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_CHAT_ID",
            "PILOT_CHAT_CODE",
            "MINI_APP_URL",
            "SEMANTIC_MODE",
            "BOT_ENABLED",
            "DELIVERY_ENABLED",
            "FEEDBACK_ENABLED",
        ):
            with (
                self.subTest(key=key),
                patch.dict(os.environ, ENV | {key: "true"}, clear=True),
                patch.object(pilot_saved, "verify_bot") as bot,
                patch.object(pilot_saved.Bot, "from_env") as session,
                patch("psycopg.connect") as connect,
            ):
                for read in (pilot_saved.read_saved, pilot_saved.open_digest_session):
                    with self.assertRaises(PilotError):
                        read()
            bot.assert_not_called()
            session.assert_not_called()
            connect.assert_not_called()

    def test_check_bot_tls_and_read_only_before_settings(self):
        with (
            patch.dict(os.environ, ENV, clear=True),
            patch.object(pilot_saved, "verify_bot", side_effect=PilotError) as bot,
            patch("psycopg.connect") as connect,
            patch.object(pilot_saved, "saved_profile") as read,
        ):
            with self.assertRaises(PilotError):
                pilot_saved.read_saved()
            connect.assert_not_called()
            bot.side_effect = None
            db = connect.return_value.__enter__.return_value
            db.pgconn.ssl_in_use = False
            with self.assertRaises(PilotError):
                pilot_saved.read_saved()
            read.assert_not_called()
            db.pgconn.ssl_in_use = True
            db.execute.return_value.fetchone.return_value = ("postgres", "postgres")
            db.execute.reset_mock()
            pilot_saved.read_saved()
            self.assertEqual(connect.call_args.kwargs["sslmode"], "verify-full")
            self.assertEqual(
                db.execute.call_args_list[0].args, ("SET TRANSACTION READ ONLY",)
            )
            read.assert_called_once_with(db, with_owner=False)
            connect.return_value.__exit__.assert_called()


@unittest.skipUnless(
    re.fullmatch(r"postgresql://tester@127\.0\.0\.1:\d+/testdb", DSN),
    "Use a disposable loopback database",
)
class SavedTests(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(DSN)
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        pilot_setup.prepare(self.db, "5")
        self.db.execute(
            "CREATE ROLE anon; CREATE ROLE authenticated; CREATE ROLE service_role"
        )

    def test_reads_only_the_complete_paused_first_save(self):
        with self.assertRaises(PilotError):
            pilot_saved.saved_profile(self.db)
        for mode in ("basic", "smart", "personalised"):
            with self.subTest(mode=mode), self.db.transaction(force_rollback=True):
                profile = Profile.parse(PAUSED | {"ai_mode": mode})
                telegram_store._insert(self.db, OWNER, profile)
                self.assertEqual(pilot_saved.saved_profile(self.db), profile)
                self.assertEqual(
                    pilot_saved.saved_profile(self.db, with_owner=True),
                    (profile, OWNER),
                )
                with self.assertRaises(PilotError):
                    pending_binding(self.db)
                self.assertEqual(pilot_saved.saved_profile(self.db), profile)

    def test_prior_first_save_defaults_experience_without_rewriting(self):
        self.db.execute(
            "INSERT INTO opportunity_bot.owner_profile(singleton,settings) VALUES(true, %s)",
            (
                psycopg.types.json.Jsonb(
                    {
                        k: v
                        for k, v in Profile.parse(PAUSED).record().items()
                        if k not in {"experience", "full_time_jobs_only"}
                    }
                ),
            ),
        )
        self.db.execute(
            "UPDATE opportunity_bot.runtime_settings SET zone='Asia/Singapore',mode='smart'"
        )
        self.assertEqual(pilot_saved.saved_profile(self.db).experience, "early")
        self.assertEqual(
            self.db.execute(
                "SELECT revision, settings ? 'experience' FROM opportunity_bot.owner_profile"
            ).fetchone(),
            (1, False),
        )

    def test_refuses_mismatches_and_operational_data(self):
        telegram_store._insert(self.db, OWNER, Profile.parse(PAUSED))
        for change in (
            "DELETE FROM opportunity_bot.owner_binding",
            "GRANT SELECT ON opportunity_bot.owner_profile TO anon",
            "UPDATE opportunity_bot.runtime_settings SET mode='basic'",
            "UPDATE opportunity_bot.runtime_settings SET zone='UTC'",
            "UPDATE opportunity_bot.runtime_settings SET editable=false",
            "ALTER TABLE opportunity_bot.owner_profile DISABLE TRIGGER revise_profile;"
            "UPDATE opportunity_bot.owner_profile SET revision=0",
            "UPDATE opportunity_bot.owner_profile SET settings='{}'",
            "INSERT INTO opportunity_bot.discovery_runs(week) VALUES(current_date)",
        ):
            with self.subTest(change=change), self.db.transaction(force_rollback=True):
                self.db.execute(change)
                with self.assertRaises(PilotError):
                    pilot_saved.saved_profile(self.db)

    def test_later_revisions_must_still_have_guided_defaults(self):
        telegram_store._insert(self.db, OWNER, Profile.parse(PAUSED))
        self.db.execute("""
            UPDATE opportunity_bot.owner_profile SET settings=settings ||
            '{"categories":["job","event"],"full_time_jobs_only":true}'::jsonb
        """)
        edited = pilot_saved.saved_profile(self.db)
        self.assertEqual(edited.categories, ("job", "event"))
        self.assertEqual(
            pilot_saved.saved_profile(self.db, with_owner=True), (edited, OWNER)
        )
        for change in (
            {"custom_sources": ["https://example.org/"]},
            {"source_packs": ["technology"]},
            {"source_groups": ["calendar"]},
            {"frequency": "daily"},
            {"full_time_jobs_only": False},
            {"university": "A" * 201},
            {"interests": ["a" * 200, "b"]},
            {"delivery_time": "11:22"},
            {"skills": ["writing"]},
            {"windows": [{"start": "2031-05", "end": "2031-08", "type": "summer"}]},
        ):
            with self.subTest(change=change), self.db.transaction(force_rollback=True):
                self.db.execute(
                    "UPDATE opportunity_bot.owner_profile SET settings=settings || %s",
                    (psycopg.types.json.Jsonb(change),),
                )
                with self.assertRaises(PilotError):
                    pilot_saved.saved_profile(self.db)
        self.db.execute(
            "INSERT INTO opportunity_bot.discovery_runs(week) VALUES(current_date)"
        )
        with self.assertRaises(PilotError):
            pilot_saved.saved_profile(self.db)

    def test_no_custom_endpoints_or_active_schedules(self):
        for fields in (
            {"custom_sources": ["https://example.org"]},
            {"frequency": "daily"},
        ):
            with self.db.transaction(force_rollback=True):
                telegram_store._insert(self.db, OWNER, Profile.parse(PAUSED | fields))
                with self.assertRaises(PilotError):
                    pilot_saved.saved_profile(self.db)
