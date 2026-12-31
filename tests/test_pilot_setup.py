"""A pilot never needs to touch a deployment to exercise its guards."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
import hashlib
from pathlib import Path
import ssl
import re
import unittest
from unittest.mock import patch
import psycopg
from scripts import pilot_setup as setup

ENV = dict(
    PILOT_PROJECT_REF="a" * 20,
    PILOT_POOLER_HOST="aws-0-ap-southeast-1.pooler.supabase.com",
    PILOT_DB_PASSWORD="arbitrary@/#& value",
)


class SetupControls(unittest.TestCase):
    def test_no_generic_credentials_or_connection_overrides(self):
        for overrides in (
            {"PILOT_PROJECT_REF": "wrong"},
            {
                "PILOT_POOLER_HOST": "aws-1-ap-southeast-1.pooler.supabase.com.example.org"
            },
            {"PILOT_POOLER_HOST": ENV["PILOT_POOLER_HOST"] + ":6543"},
            {"PGHOSTADDR": "127.0.0.1"},
            {"PILOT_DB_PASSWORD": ""},
            {"DATABASE_URL": "unrelated"},
            {"DELIVERY_ENABLED": "true"},
        ):
            with (
                self.subTest(names=list(overrides)),
                patch.dict(os.environ, ENV | overrides, clear=True),
                patch("psycopg.connect") as connect,
                self.assertRaises(setup.PilotError),
            ):
                self.addCleanup(connect.assert_not_called)
                setup.run("prepare")

    def test_role_and_tls(self):
        with patch.dict(os.environ, ENV, clear=True):
            settings = setup.connection_settings()
            self.assertEqual(settings["user"], "postgres." + ENV["PILOT_PROJECT_REF"])
            self.assertEqual(settings["port"], 5432)
            self.assertEqual(settings["sslmode"], "verify-full")
            ca = Path(settings["sslrootcert"]).read_text()
            self.assertEqual(ca.count("BEGIN CERTIFICATE"), 1)
            self.assertEqual(
                hashlib.sha256(ssl.PEM_cert_to_DER_cert(ca)).hexdigest(),
                "807025ad50d4ed219d2c9c7d299c004f824eb00cf7f65afef607d07b72e6cafa",
            )
            self.assertEqual(settings["password"], ENV["PILOT_DB_PASSWORD"])

    def test_only_explicit_prepare_writes(self):
        for action in ("check-database", "verify", "prepare"):
            with (
                patch.dict(os.environ, ENV, clear=True),
                patch("psycopg.connect") as connect,
                patch.object(setup, "verify_owner", return_value="5") as owner,
                patch.object(setup, "prepare") as prepare,
                patch.object(setup, "inspect_prepared") as inspect,
                redirect_stdout(StringIO()),
            ):
                db = connect.return_value.__enter__.return_value
                db.pgconn.ssl_in_use = True
                db.execute.return_value.fetchone.side_effect = [
                    ("postgres", "postgres"),
                    (True,),
                    (False,),
                ]
                setup.run(action)
                self.assertTrue(
                    any(
                        call.args[0] == "SET TRANSACTION READ ONLY"
                        for call in db.execute.call_args_list
                    )
                )
                self.assertEqual(owner.call_count, int(action != "check-database"))
                self.assertEqual(prepare.call_count, int(action == "prepare"))
                self.assertEqual(inspect.call_count, prepare.call_count)

    def test_connection_categories_never_echo_provider_text(self):
        for raw, safe in (
            ("FATAL: Tenant or user not found", "could not locate"),
            (
                "FATAL: password authentication failed",
                "rejected database authentication",
            ),
            ("SSL error: certificate verify failed", "certificate chain"),
            ("connection timeout expired", "timed out"),
            ("could not translate host name", "DNS"),
            ("FATAL: no pg_hba.conf entry", "refused access"),
            ("permission denied for database", "privileges"),
            ("unknown reason", "No matching provider diagnostic"),
        ):
            msg = setup.database_failure(psycopg.OperationalError(raw + str(ENV)))
            self.assertIn(safe, msg)
            for private in ENV.values():
                self.assertNotIn(private, msg)

    def test_failure_is_redacted(self):
        with (
            patch.dict(os.environ, ENV, clear=True),
            patch("psycopg.connect", side_effect=RuntimeError(str(ENV))),
            redirect_stderr(StringIO()) as err,
        ):
            self.assertEqual(setup.main(), 1)
            for value in ENV.values():
                self.assertNotIn(value, err.getvalue())


DSN = os.getenv("TEST_DATABASE_URL", "")


@unittest.skipUnless(
    re.fullmatch(r"postgresql://tester@127\.0\.0\.1:\d+/testdb", DSN),
    "Use an empty loopback testdb",
)
class InstallationTests(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(DSN)
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)

    def test_first_setup_and_same_owner_repeat(self):
        self.db.execute("SET TRANSACTION READ ONLY")
        setup.check_fresh(self.db)
        self.db.rollback()
        setup.prepare(self.db, "5")
        self.assertEqual(
            self.db.execute("SELECT editable,mode FROM runtime_settings").fetchone(),
            (True, "basic"),
        )
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM owner_binding").fetchone(), (1,)
        )
        with self.assertRaises(setup.PilotError):
            setup.prepare(self.db, "5")

    def test_collision_with_existing_project_causes_no_mutation(self):
        for command in (
            "CREATE SCHEMA opportunity_bot",
            "CREATE SCHEMA unrelated",
            "CREATE TABLE public.ordinary (id int)",
            "CREATE FUNCTION public.ordinary() RETURNS int LANGUAGE SQL AS 'SELECT 1'",
        ):
            with self.subTest(command=command):
                self.db.execute(command)
                with (
                    patch.object(setup, "install_schema") as install,
                    self.assertRaises(setup.PilotError),
                ):
                    setup.prepare(self.db, "5")
                install.assert_not_called()
                self.db.rollback()

    def test_rollback_after_schema_creation(self):
        with self.assertRaises(setup.PilotError), self.db.transaction():
            setup.prepare(self.db, "")
        self.assertIsNone(
            self.db.execute("SELECT to_regnamespace('opportunity_bot')").fetchone()[0]
        )
