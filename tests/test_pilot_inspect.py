"""Check privileges on a local, disposable PostgreSQL cluster only."""

import os
import re
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import patch

import psycopg

from scripts import pilot_setup as setup
from scripts.pilot_inspect import inspect_prepared
from tests.test_pilot_setup import DSN, ENV


class InspectionTests(unittest.TestCase):
    def test_read_only_inspection_and_scrubbed_failure(self):
        with (
            patch.dict(os.environ, ENV | {"PILOT_ACTION": "inspect"}, clear=True),
            patch.object(setup, "verify_owner", return_value="5"),
            patch.object(setup, "prepare") as write,
            patch.object(setup, "check_fresh") as fresh,
            patch.object(setup, "inspect_prepared") as check,
            patch("psycopg.connect") as connect,
            redirect_stdout(StringIO()),
            redirect_stderr(StringIO()) as error,
        ):
            db = connect.return_value.__enter__.return_value
            db.pgconn.ssl_in_use = True
            db.execute.return_value.fetchone.return_value = ("postgres", "postgres")
            self.assertEqual(setup.main(), 0)
            self.assertEqual(
                db.execute.call_args_list[0].args, ("SET TRANSACTION READ ONLY",)
            )
            check.assert_called_once_with(db, "5")
            check.side_effect = psycopg.OperationalError("sensitive data")
            self.assertEqual(setup.main(), 1)
            self.assertNotIn("sensitive data", error.getvalue())
            db.pgconn.ssl_in_use = False
            self.assertEqual(setup.main(), 1)
            self.assertEqual(check.call_count, 2)
            write.assert_not_called()
            fresh.assert_not_called()

    def test_stop_before_connecting_on_bad_owner_or_environment(self):
        with (
            patch.dict(os.environ, ENV, clear=True),
            patch("psycopg.connect") as connect,
            patch.object(
                setup, "verify_owner", side_effect=setup.PilotError("denied")
            ) as owner,
        ):
            with self.assertRaises(setup.PilotError):
                setup.run("inspect")
            os.environ["DELIVERY_ENABLED"] = "true"
            with self.assertRaises(setup.PilotError):
                setup.run("inspect")
            owner.assert_called_once()
            connect.assert_not_called()


@unittest.skipUnless(
    re.fullmatch(r"postgresql://tester@127\.0\.0\.1:\d+/testdb", DSN),
    "Use a disposable loopback database",
)
class AccessTests(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(DSN)
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        setup.prepare(self.db, "5")
        # Roles are created and rolled back in the same transaction as the schema.
        self.db.execute("CREATE ROLE anon")
        self.db.execute("CREATE ROLE authenticated")
        self.db.execute("CREATE ROLE service_role")
        inspect_prepared(self.db, "5")

    def test_api_role_checks(self):
        for statement in (
            "DROP ROLE anon",
            "GRANT CREATE ON SCHEMA opportunity_bot TO authenticated",
            "GRANT USAGE ON SCHEMA opportunity_bot TO PUBLIC",
            "GRANT SELECT ON opportunity_bot.owner_profile TO anon",
            "GRANT UPDATE(settings) ON opportunity_bot.owner_profile TO authenticated",
            "GRANT USAGE ON SEQUENCE opportunity_bot.digests_id_seq TO service_role",
            "GRANT EXECUTE ON FUNCTION opportunity_bot.purge_owner_data(boolean) TO anon",
            "ALTER FUNCTION opportunity_bot.bump_profile_revision() SECURITY DEFINER",
            "CREATE ROLE pilot_readers; GRANT pilot_readers TO anon; GRANT SELECT ON opportunity_bot.digests TO pilot_readers",
        ):
            with (
                self.subTest(statement=statement),
                self.db.transaction(force_rollback=True),
            ):
                self.db.execute(statement)
                with self.assertRaisesRegex(setup.PilotError, "grants"):
                    inspect_prepared(self.db, "5")

    def test_wrong_owner_or_changed_state(self):
        with self.assertRaisesRegex(setup.PilotError, "binding"):
            inspect_prepared(self.db, "6")
        for command, message in (
            ("CREATE VIEW opportunity_bot.extra AS SELECT 1 AS x", "layout"),
            ("DROP TABLE opportunity_bot.app_requests", "layout"),
            ("UPDATE opportunity_bot.runtime_settings SET editable=false", "settings"),
            (
                "INSERT INTO opportunity_bot.owner_profile(singleton,settings) VALUES(true,'{}')",
                "Onboarding",
            ),
            (
                "INSERT INTO opportunity_bot.discovery_runs(week) VALUES(current_date)",
                "operational",
            ),
        ):
            with (
                self.subTest(command=command),
                self.db.transaction(force_rollback=True),
            ):
                self.db.execute(command)
                with self.assertRaisesRegex(setup.PilotError, message):
                    inspect_prepared(self.db, "5")

    def test_profiles_are_never_committed(self):
        from scripts import pilot_rehearsal as trial

        # Inside the fixture transaction psycopg uses a real PostgreSQL savepoint.
        trial.rehearse(self.db, "5")
        inspect_prepared(self.db, "5")
        with self.assertRaisesRegex(setup.PilotError, "binding"):
            trial.rehearse(self.db, "7")
        with (
            patch.object(trial, "load_profile", return_value=None),
            self.assertRaisesRegex(setup.PilotError, "rehearsal failed"),
        ):
            trial.rehearse(self.db, "5")
        inspect_prepared(self.db, "5")
