"""Synthetic receipts only. All schema, role and receipt writes roll back."""

import re
import unittest
from contextlib import nullcontext
from dataclasses import replace
from unittest.mock import patch

import psycopg

from oppbot.profile import Profile
from scripts import pilot_receipt as receipt
from scripts import pilot_setup, telegram_store
from scripts.pilot_telegram import PilotError
from tests.test_pilot_message import DAY, EVENT, INTERN, JOB, MEETUP, listing
from tests.test_pilot_setup import DSN
from tests.test_telegram_store import OWNER, PAUSED

PROFILE = Profile.parse(PAUSED)
CARDS = [
    listing(INTERN),
    listing(JOB, "job"),
    listing(EVENT, "event"),
    listing(MEETUP, "hackathon"),
]


class ReceiptValidation(unittest.TestCase):
    def test_no_connection_without_paused_profile_confirmed_message_and_safe_cards(
        self,
    ):
        with patch.object(receipt, "connection_settings") as settings:
            for profile, mid, cards in (
                (PROFILE, 0, CARDS),
                (PROFILE, True, CARDS),
                (PROFILE, -1, CARDS),
                (PROFILE, 1, []),
                (PROFILE, 1, [listing(INTERN), listing(INTERN.rstrip("/"))]),
                (PROFILE, 1, [listing("https://example.org/private")]),
                (replace(PROFILE, frequency="daily"), 1, CARDS),
            ):
                with self.assertRaises(PilotError):
                    receipt.save_receipt(profile, OWNER, DAY, mid, cards)
            settings.assert_not_called()

    def test_provider_diagnostics_are_redacted(self):
        with (
            patch.object(receipt, "connection_settings", return_value={}),
            patch.object(
                receipt.psycopg,
                "connect",
                side_effect=psycopg.OperationalError("sensitive detail"),
            ),
            self.assertRaises(PilotError) as error,
        ):
            receipt.save_receipt(PROFILE, OWNER, DAY, 12, CARDS)
        self.assertNotIn("sensitive detail", str(error.exception))


@unittest.skipUnless(
    re.fullmatch(r"postgresql://tester@127\.0\.0\.1:\d+/testdb", DSN),
    "Use a disposable loopback database",
)
class ReceiptDatabase(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(DSN)
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        pilot_setup.prepare(self.db, "5")
        self.db.execute(
            "CREATE ROLE anon; CREATE ROLE authenticated; CREATE ROLE service_role"
        )
        telegram_store._insert(self.db, OWNER, PROFILE)
        self.enterContext(patch.object(receipt, "connection_settings", return_value={}))
        self.check = self.enterContext(patch.object(receipt, "check_connection"))
        self.enterContext(
            patch.object(receipt, "psycopg")
        ).connect.return_value = nullcontext(self.db)

    def test_original_cards_per_tab_and_never_duplicate(self):
        receipt.save_receipt(PROFILE, OWNER, DAY, 12, CARDS, scoring="MiniLM")
        self.check.assert_called_once_with(self.db)
        for mid in (12, 99):
            with self.assertRaises(PilotError):
                receipt.save_receipt(PROFILE, OWNER, DAY, mid, CARDS)
        rows = self.db.execute(
            """
            SELECT d.kind,v.display_pos,v.snapshot,a.key
            FROM opportunity_bot.digests d
            JOIN opportunity_bot.deliveries v ON v.digest=d.id
            JOIN opportunity_bot.opportunities o ON o.id=v.opportunity
            JOIN opportunity_bot.aliases a ON a.opportunity=o.id
            WHERE d.state='sent' AND d.day=%s AND d.owner_hash=%s AND d.message_id=12
            AND d.detail='private-pilot' AND d.semantic_mode='hybrid' AND NOT d.rating_buttons
            AND v.snapshot=o.data AND v.item_key IS NOT NULL AND d.batch_key IS NOT NULL
            ORDER BY d.kind DESC,v.display_pos
        """,
            (DAY, OWNER),
        ).fetchall()
        self.assertEqual(
            [(k, n, s["url"]) for k, n, s, _ in rows],
            [
                ("internship", 1, INTERN),
                ("internship", 2, JOB),
                ("event", 1, EVENT),
                ("event", 2, MEETUP),
            ],
        )
        for kind, _, snapshot, alias in rows:
            self.assertEqual(kind, snapshot["kind"])
            self.assertNotIn("private", str(snapshot))
            self.assertIn("|url|", alias)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM opportunity_bot.ratings").fetchone(),
            (0,),
        )

    def test_fallback_and_single_kind(self):
        receipt.save_receipt(
            PROFILE, OWNER, DAY, 4, CARDS[2:], scoring="rules fallback"
        )
        self.assertEqual(
            self.db.execute(
                "SELECT kind,semantic_mode FROM opportunity_bot.digests"
            ).fetchall(),
            [("event", "rules")],
        )

    def test_reject_changes_under_lock(self):
        for profile, owner in (
            (PROFILE, "a" * 64),
            (replace(PROFILE, interests=("Other",)), OWNER),
        ):
            with self.assertRaises(PilotError):
                receipt.save_receipt(profile, owner, DAY, 12, CARDS)

        def changed(db, owner):
            telegram_store._lock_setup(db, owner)
            db.execute(
                "INSERT INTO opportunity_bot.discovery_runs(week) VALUES(current_date)"
            )

        with (
            patch.object(receipt, "_lock_setup", changed),
            self.assertRaises(PilotError),
        ):
            receipt.save_receipt(PROFILE, OWNER, DAY, 12, CARDS)
        self.assertEqual(receipt.saved_profile(self.db), PROFILE)

    def test_failed_readback_for_second_tab_rolls_back_first(self):
        self.db.execute("""
            CREATE FUNCTION pg_temp.miss_card() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN IF NEW.snapshot->>'category'='hackathon' THEN RETURN NULL; END IF;
            RETURN NEW; END $$;
            CREATE TRIGGER miss_card BEFORE INSERT ON opportunity_bot.deliveries
            FOR EACH ROW EXECUTE FUNCTION pg_temp.miss_card()
        """)
        with self.assertRaises(PilotError):
            receipt.save_receipt(PROFILE, OWNER, DAY, 12, CARDS)
        self.assertEqual(receipt.saved_profile(self.db), PROFILE)
