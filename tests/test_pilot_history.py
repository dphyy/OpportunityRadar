"""Private pilot readback with synthetic app actions."""

import re
import unittest
from contextlib import redirect_stderr
from io import StringIO
from unittest.mock import patch

import psycopg

from scripts import pilot_history as history, pilot_receipt, pilot_setup, telegram_store
from scripts.pilot_telegram import PilotError
from tests.test_pilot_receipt import PROFILE, OWNER, CARDS, DAY, DSN


class GuardTests(unittest.TestCase):
    def test_diagnostic_never_prints_raw_errors(self):
        with (
            patch.object(
                history, "verified_settings", side_effect=ValueError("private")
            ),
            redirect_stderr(StringIO()) as err,
        ):
            self.assertEqual(history.main(), 1)
        self.assertNotIn("private\n", err.getvalue())

    def test_replay_respects_revision_order_and_independent_controls(self):
        actions = list(
            enumerate(["save", "yes", "pass", "interview", "unsave", "clear"])
        )
        self.assertEqual(
            history._replay("internship", actions), (False, None, "interview")
        )
        self.assertIsNone(history._replay("event", actions))
        self.assertIsNone(history._replay("internship", actions[1:]))


@unittest.skipUnless(
    re.fullmatch(r"postgresql://tester@127\.0\.0\.1:\d+/testdb", DSN),
    "Use a disposable loopback database",
)
class ReadbackTests(unittest.TestCase):
    def test_trial_readback_checks_action_history_and_omits_listing_details(self):
        with psycopg.connect(DSN) as db, db.transaction(force_rollback=True):
            pilot_setup.prepare(db, "5")
            db.execute(
                "CREATE ROLE anon; CREATE ROLE authenticated; CREATE ROLE service_role"
            )
            telegram_store._insert(db, OWNER, PROFILE)
            with self.assertRaises(PilotError):
                history.inspect_history(db)
            pilot_receipt._record(
                db, OWNER, DAY, 42, "hybrid", pilot_receipt._groups(CARDS)
            )
            db.execute("SET LOCAL search_path TO opportunity_bot")
            db.execute("""
                UPDATE deliveries SET saved=true, tracking='applied',revision=3
                WHERE display_pos=1 AND snapshot->>'category'='internship';
                INSERT INTO ratings(opportunity,position,policy,interested,origin)
                SELECT opportunity,display_pos,'{}',false,'app' FROM deliveries WHERE saved;
                INSERT INTO app_requests(request,item,expected,action)
                SELECT gen_random_uuid(),item_key,n,action FROM deliveries,
                   (VALUES (0,'pass'),(1,'save'),(2,'applied')) a(n,action) WHERE saved
            """)
            lines = history.inspect_history(db)
            self.assertEqual(len(lines), 5)
            for line, category in zip(
                lines[1:], ("internship", "job", "event", "hackathon"), strict=True
            ):
                self.assertTrue(line.startswith(f"Trial {category} #1 "))
            self.assertIn(
                "saved=1 rating=pass tracking=applied revision=3 replay=matched",
                lines[1],
            )
            for private in [OWNER, CARDS[0].title, CARDS[0].url, PROFILE.interests[0]]:
                self.assertNotIn(private, str(lines))
            db.execute("UPDATE opportunity_bot.deliveries SET saved=false WHERE saved")
            with self.assertRaises(PilotError):
                history.inspect_history(db)
            db.execute("DELETE FROM opportunity_bot.app_requests")
            self.assertIn("replay=partial", history.inspect_history(db)[1])
