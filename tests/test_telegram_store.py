"""Owner-only first profile and later edits. All DDL, roles and data roll back."""

import os
import re
import unittest
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
from unittest.mock import patch

import psycopg

from oppbot.profile import Profile, load_profile
from scripts import pilot_reset, pilot_setup
from scripts import telegram_store as store
from scripts.pilot_telegram import PilotError
from tests.test_pilot_setup import DSN, ENV

OWNER = sha256(b"5").hexdigest()
CONFIRMED = ENV | {
    "PILOT_ONBOARDING": "reset-profile",
    "PILOT_RESET_CONFIRMATION": "RESET PROFILE",
    "GITHUB_RUN_ATTEMPT": "1",
}
PAUSED = {
    "version": 2,
    "source_packs": ["singapore"],
    "frequency": "off",
    "timezone": "Asia/Singapore",
    "ai_mode": "smart",
    "interests": ["Illustration"],
}


class StoreGuards(unittest.TestCase):
    def test_reset_requires_fresh_explicit_confirmation_and_dedicated_bot(self):
        for change in (
            {"PILOT_RESET_CONFIRMATION": ""},
            {"PILOT_RESET_CONFIRMATION": "yes"},
            {"PILOT_ONBOARDING": "start"},
            {"GITHUB_RUN_ATTEMPT": "2"},
            {"DATABASE_URL": "unrelated"},
            {"DELIVERY_ENABLED": "true"},
        ):
            with (
                self.subTest(change=change),
                patch.dict(os.environ, CONFIRMED | change, clear=True),
                patch("scripts.pilot_saved.verify_bot") as bot,
                patch("psycopg.connect") as connect,
                self.assertRaises(PilotError),
            ):
                pilot_reset.reset_profile()
            connect.assert_not_called()
            bot.assert_not_called()
        with (
            patch.dict(os.environ, CONFIRMED, clear=True),
            patch("scripts.pilot_saved.verify_bot", side_effect=PilotError) as bot,
            patch("psycopg.connect") as connect,
            self.assertRaises(PilotError),
        ):
            pilot_reset.reset_profile()
        bot.assert_called_once_with(callbacks=True)
        connect.assert_not_called()

    def test_reset_never_logs_provider_diagnostics(self):
        with (
            patch.dict(os.environ, CONFIRMED, clear=True),
            patch("scripts.pilot_saved.verify_bot"),
            patch("psycopg.connect", side_effect=psycopg.Error("private-value")),
            redirect_stderr(StringIO()) as err,
        ):
            self.assertEqual(pilot_reset.main(), 1)
        self.assertNotIn("private-value", err.getvalue())

    def test_invalid_input_stops_before_connecting(self):
        with patch.object(store, "connection_settings") as settings:
            for raw in (
                None,
                {},
                '{"version": 2}',
                PAUSED | {"version": 1},
                PAUSED | {"frequency": "weekly"},
                PAUSED | {"frequency": "daily"},
                PAUSED | {"source_packs": []},
                PAUSED | {"source_packs": ["unknown"]},
                PAUSED
                | {"source_packs": None, "custom_sources": ["https://example.org"]},
                PAUSED | {"custom_sources": ["https://localhost/private"]},
                PAUSED | {"private-field": "private-value"},
            ):
                with self.assertRaises(PilotError) as error:
                    store.save_first_profile(OWNER, raw)
                self.assertNotIn("private-field", str(error.exception))
            for owner in (None, 5, "5", OWNER.upper(), "x" * 64):
                with self.assertRaises(PilotError):
                    store.save_first_profile(owner, PAUSED)
            settings.assert_not_called()

    def test_connection_failure_and_bad_tls_never_leak(self):
        with (
            patch.object(store, "connection_settings", return_value={}),
            patch.object(store.psycopg, "connect") as connect,
            redirect_stdout(StringIO()) as out,
            redirect_stderr(StringIO()) as err,
            patch.object(store, "pending_binding") as pending,
        ):
            db = connect.return_value.__enter__.return_value
            db.pgconn.ssl_in_use = False
            for problem in (None, psycopg.OperationalError("private-value")):
                connect.side_effect = problem
                with self.assertRaises(PilotError) as read_error:
                    store.read_binding()
                with self.assertRaises(PilotError) as write_error:
                    store.save_first_profile(OWNER, PAUSED)
                with self.assertRaises(PilotError) as edit_error:
                    store.read_preferences()
                for error in (read_error, write_error, edit_error):
                    self.assertNotIn("private-value", str(error.exception))
                    self.assertNotIn(OWNER, str(error.exception))
            pending.assert_not_called()
            self.assertEqual(out.getvalue() + err.getvalue(), "")

    def test_edit_whitelist_and_validation_before_opening_database(self):
        saved = store.SavedPreferences(OWNER, 1, PAUSED)
        with patch.object(store, "connection_settings") as settings:
            for change in (
                {},
                {"frequency": "off"},
                {"frequency": "every hour"},
                {"delivery_time": "05:01"},
                {"categories": []},
                {"categories": ["job"]},
                {"full_time_jobs_only": True},
                {"custom_sources": []},
                {"interests": [""]},
                {"interests": ["Art"], "ai_mode": "basic"},
            ):
                with self.subTest(change=change), self.assertRaises(PilotError):
                    store.save_preferences(saved, change)
            settings.assert_not_called()


@unittest.skipUnless(
    re.fullmatch(r"postgresql://tester@127\.0\.0\.1:\d+/testdb", DSN),
    "Use a disposable loopback database",
)
class PrivateStoreTests(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(DSN)
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        pilot_setup.prepare(self.db, "5")
        self.db.execute(
            "CREATE ROLE anon; CREATE ROLE authenticated; CREATE ROLE service_role"
        )
        # Keep both transactions as savepoints inside this disposable fixture.
        self.enterContext(patch.object(store, "connection_settings", return_value={}))
        self.enterContext(patch.object(store, "check_connection"))
        self.connection = self.enterContext(patch.object(store, "psycopg"))
        self.connection.connect.return_value = nullcontext(self.db)
        self.assertEqual(store.read_binding(), OWNER)

    def test_insert_once_with_runtime_projection(self):
        for raw in (
            PAUSED,
            {
                "version": 2,
                "custom_sources": ["https://example.org/jobs"],
                "frequency": "off",
            },
        ):
            with self.db.transaction(force_rollback=True):
                self.assertIsNone(store.save_first_profile(OWNER, raw))
                with self.assertRaises(PilotError):
                    store.read_binding()
                with self.assertRaises(PilotError):
                    store.save_first_profile(OWNER, PAUSED | {"interests": ["Maths"]})
                self.db.execute("SET LOCAL search_path TO opportunity_bot")
                profile = Profile.parse(raw)
                self.assertEqual(load_profile(self.db), profile)
                self.assertEqual(
                    self.db.execute(
                        """SELECT revision,zone,mode,editable
                           FROM owner_profile JOIN runtime_settings USING(singleton)"""
                    ).fetchall(),
                    [(1, profile.timezone, profile.ai_mode or "basic", True)],
                )
            self.assertEqual(store.read_binding(), OWNER)

    def reset(self):
        with (
            patch.dict(os.environ, CONFIRMED, clear=True),
            patch("scripts.pilot_saved.verify_bot"),
            patch.object(pilot_reset, "check_connection"),
            patch.object(
                pilot_reset.psycopg, "connect", return_value=nullcontext(self.db)
            ),
        ):
            pilot_reset.reset_profile()

    def test_reset_then_repeat_setup_as_same_owner(self):
        store.save_first_profile(OWNER, PAUSED)
        store.save_preferences(store.read_preferences(), {"interests": ["Marketing"]})
        self.reset()
        self.assertEqual(store.read_binding(), OWNER)
        with self.assertRaises(PilotError):
            self.reset()
        with self.assertRaises(PilotError):
            store.save_first_profile(sha256(b"6").hexdigest(), PAUSED)
        store.save_first_profile(OWNER, PAUSED | {"interests": ["Engineering"]})
        fresh = store.read_preferences()
        self.assertEqual((fresh.owner, fresh.revision), (OWNER, 1))
        self.assertEqual(fresh.raw["interests"], ["Engineering"])

    def test_reset_refuses_active_custom_or_used_pilots_and_stale_reads(self):
        store.save_first_profile(OWNER, PAUSED)
        saved = store.read_preferences()
        for change in (
            "UPDATE opportunity_bot.owner_profile SET settings=settings",
            """UPDATE opportunity_bot.owner_profile SET settings=settings ||
               '{"frequency":"weekly"}'""",
            """UPDATE opportunity_bot.owner_profile SET settings=settings ||
               '{"custom_sources":["https://example.org/jobs"]}'""",
            "UPDATE opportunity_bot.owner_binding SET owner_hash=repeat('a',64)",
            "UPDATE opportunity_bot.runtime_settings SET editable=false",
            "INSERT INTO opportunity_bot.discovery_runs(week) VALUES(current_date)",
            "GRANT SELECT ON opportunity_bot.owner_profile TO anon",
        ):
            with self.subTest(change=change), self.db.transaction(force_rollback=True):
                self.db.execute(change)
                with self.assertRaises(PilotError), self.db.transaction():
                    pilot_reset._clear(self.db, saved)
                self.assertEqual(
                    self.db.execute(
                        "SELECT count(*) FROM opportunity_bot.owner_profile"
                    ).fetchone(),
                    (1,),
                )

    def test_failed_reset_readback_rolls_back_both_writes(self):
        store.save_first_profile(OWNER, PAUSED)
        saved = store.read_preferences()
        self.db.execute("""
            CREATE FUNCTION pg_temp.change_zone() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN NEW.zone := 'Asia/Singapore'; RETURN NEW; END $$;
            CREATE TRIGGER change_zone BEFORE UPDATE ON opportunity_bot.runtime_settings
            FOR EACH ROW EXECUTE FUNCTION pg_temp.change_zone()
        """)
        with self.assertRaises(PilotError):
            self.reset()
        self.assertEqual(store.read_preferences(), saved)

    def test_fail_closed_on_changed_state(self):
        with self.assertRaises(PilotError):
            store.save_first_profile(sha256(b"6").hexdigest(), PAUSED)
        for statement in (
            "GRANT SELECT ON opportunity_bot.owner_profile TO anon",
            "UPDATE opportunity_bot.runtime_settings SET editable=false",
            "UPDATE opportunity_bot.owner_binding SET owner_hash=repeat('G',64)",
            "DELETE FROM opportunity_bot.owner_binding",
            "INSERT INTO opportunity_bot.discovery_runs(week) VALUES(current_date)",
        ):
            with (
                self.subTest(statement=statement),
                self.db.transaction(force_rollback=True),
            ):
                self.db.execute(statement)
                with self.assertRaises(PilotError):
                    store.read_binding()
                with self.assertRaises(PilotError):
                    store.save_first_profile(OWNER, PAUSED)
        self.assertEqual(store.read_binding(), OWNER)

    def test_recheck_after_preflight_and_collector_lock(self):
        with psycopg.connect(DSN) as other:
            other.execute(
                "SELECT pg_advisory_xact_lock(hashtext('sg-opportunity-bot'))"
            )
            with self.assertRaises(PilotError):
                store.save_first_profile(OWNER, PAUSED)
        with self.db.transaction(force_rollback=True):

            def changed(db, owner):
                store.pending_binding(db, owner)
                db.execute(
                    "INSERT INTO opportunity_bot.discovery_runs(week) VALUES(current_date)"
                )

            with (
                patch.object(store, "_inspect", changed),
                self.assertRaises(PilotError),
            ):
                store.save_first_profile(OWNER, PAUSED)
            self.assertEqual(
                self.db.execute(
                    "SELECT count(*) FROM opportunity_bot.owner_profile"
                ).fetchone(),
                (0,),
            )
        self.assertEqual(store.read_binding(), OWNER)

    def test_bad_readback_rolls_back_both_writes(self):
        self.db.execute("""
            CREATE FUNCTION pg_temp.change_mode() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN NEW.mode := 'basic'; RETURN NEW; END $$;
            CREATE TRIGGER change_mode BEFORE UPDATE ON opportunity_bot.runtime_settings
            FOR EACH ROW EXECUTE FUNCTION pg_temp.change_mode()
        """)
        with self.assertRaises(PilotError):
            store.save_first_profile(OWNER, PAUSED)
        self.assertEqual(store.read_binding(), OWNER)

    def test_edit_after_collection_preserves_advanced_settings_and_records(self):
        with self.assertRaises(PilotError):
            store.read_preferences()
        advanced = PAUSED | {
            "delivery_time": "18:15",
            "weekday": 3,
            "ai_mode": "personalised",
            "experience": "any",
            "source_packs": ["technology"],
            "custom_sources": ["https://example.org/openings"],
            "excluded_keywords": ["night shift"],
            "part_time": "only",
            "windows": [{"start": "2031-05", "end": "2031-07"}],
        }
        store.save_first_profile(OWNER, advanced)
        self.db.execute(
            "INSERT INTO opportunity_bot.discovery_runs(week) VALUES(current_date)"
        )
        original = store.read_preferences()
        changes = {
            "categories": ["job", "event"],
            "full_time_jobs_only": True,
            "interests": ["Art"],
            "frequency": "weekly",
        }
        store.save_preferences(original, changes)
        weekly = store.read_preferences()
        self.assertEqual(weekly.raw, original.raw | changes)
        self.assertEqual(weekly.revision, 2)
        store.save_preferences(weekly, {"frequency": "off"})
        paused = store.read_preferences()
        self.assertEqual(paused.raw, weekly.raw | {"frequency": "off"})
        self.assertEqual(paused.revision, 3)
        with self.assertRaises(PilotError):
            store.save_preferences(weekly, {"frequency": "daily"})
        store.save_preferences(paused, {"frequency": "daily"})
        self.assertEqual(store.read_preferences().revision, 4)
        self.assertEqual(
            self.db.execute(
                "SELECT count(*) FROM opportunity_bot.discovery_runs"
            ).fetchone(),
            (1,),
        )
        with self.assertRaises(PilotError):
            store.read_binding()

    def test_edit_requires_current_owner_runtime_and_lock(self):
        # Avoid taking the collector lock for the whole outer test transaction.
        self.db.execute(
            "INSERT INTO opportunity_bot.owner_profile(singleton,settings) VALUES(true,%s)",
            (psycopg.types.json.Jsonb(PAUSED),),
        )
        self.db.execute(
            "UPDATE opportunity_bot.runtime_settings SET mode='smart',zone='Asia/Singapore'"
        )
        saved = store.read_preferences()
        for statement in (
            "GRANT SELECT ON opportunity_bot.owner_profile TO anon",
            "UPDATE opportunity_bot.runtime_settings SET editable=false",
            "UPDATE opportunity_bot.runtime_settings SET mode='basic'",
            "UPDATE opportunity_bot.owner_binding SET owner_hash=repeat('a',64)",
            "DELETE FROM opportunity_bot.owner_binding",
            "DELETE FROM opportunity_bot.owner_profile",
            "UPDATE opportunity_bot.owner_profile SET settings=settings",
        ):
            with (
                self.subTest(statement=statement),
                self.db.transaction(force_rollback=True),
            ):
                self.db.execute(statement)
                with self.assertRaises(PilotError):
                    store.save_preferences(saved, {"frequency": "weekly"})
        # Use another connection to hold the shared collector lock.
        with psycopg.connect(DSN) as other:
            other.execute(
                "SELECT pg_advisory_xact_lock(hashtext('sg-opportunity-bot'))"
            )
            with self.assertRaises(PilotError):
                store.save_preferences(saved, {"frequency": "daily"})
        self.assertEqual(store.read_preferences(), saved)

    def test_concurrent_edit_between_verification_and_update_is_rejected(self):
        store.save_first_profile(OWNER, PAUSED)
        saved = store.read_preferences()

        def changed(db):
            db.execute("UPDATE opportunity_bot.owner_profile SET settings=settings")
            return saved

        with patch.object(store, "_read", changed), self.assertRaises(PilotError):
            store.save_preferences(saved, {"frequency": "daily"})
        after = store.read_preferences()
        self.assertEqual(after.revision, 2)
        self.assertEqual(after.raw, saved.raw)

    def test_missing_revision_trigger_rolls_back_edit(self):
        store.save_first_profile(OWNER, PAUSED)
        saved = store.read_preferences()
        self.db.execute(
            "ALTER TABLE opportunity_bot.owner_profile DISABLE TRIGGER revise_profile"
        )
        with self.assertRaises(PilotError):
            store.save_preferences(saved, {"frequency": "weekly"})
        self.assertEqual(store.read_preferences(), saved)
