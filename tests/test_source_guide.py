"""Execute the owner's documented SQL against a disposable private schema."""

from pathlib import Path
import re
import unittest
from unittest.mock import patch

import psycopg

from oppbot.profile import Profile, load_profile
from oppbot.source_policy import active_seeds
from scripts.pilot_setup import prepare
from scripts.telegram_store import _insert
from tests.test_pilot_setup import DSN
from tests.test_telegram_store import PAUSED, OWNER


@unittest.skipUnless(
    re.fullmatch(r"postgresql://tester@127\.0\.0\.1:\d+/testdb", DSN),
    "Use a disposable loopback database",
)
class Guide(unittest.TestCase):
    def test_advanced_options_change_only_selected_fields_once(self):
        doc = Path(__file__).resolve().parents[1] / "docs/configuration.md"
        (update,) = re.findall(r"```sql\n(.*?)\n```", doc.read_text(), re.S)
        with psycopg.connect(DSN) as db, db.transaction(force_rollback=True):
            prepare(db, "5")
            db.execute(
                "CREATE ROLE anon; CREATE ROLE authenticated; CREATE ROLE service_role"
            )
            initial = Profile.parse(
                PAUSED | {"custom_sources": ["https://jobs.example.org/jobs"]}
            )
            _insert(db, OWNER, initial)
            db.execute("SET LOCAL search_path TO opportunity_bot")
            self.assertEqual(
                db.execute(update).fetchone(),
                (2, ["singapore", "technology"], "exclude", "only"),
            )
            self.assertIsNone(db.execute(update).fetchone())
            self.assertEqual(
                load_profile(db).record(),
                initial.record()
                | {
                    "source_packs": ("singapore", "technology"),
                    "remote": "exclude",
                    "part_time": "only",
                },
            )

    def test_add_duplicate_and_remove_public_index(self):
        doc = Path(__file__).resolve().parents[1] / "docs/source-management.md"
        inspect, add, remove = re.findall(r"```sql\n(.*?)\n```", doc.read_text(), re.S)
        url = "https://jobs.example.org/jobs"
        with psycopg.connect(DSN) as db, db.transaction(force_rollback=True):
            prepare(db, "5")
            db.execute(
                "CREATE ROLE anon; CREATE ROLE authenticated; CREATE ROLE service_role"
            )
            initial = Profile.parse(PAUSED)
            _insert(db, OWNER, initial)
            db.execute("SET LOCAL search_path TO opportunity_bot")
            self.assertEqual(db.execute(inspect).fetchone()[:3], (1, ["singapore"], []))
            self.assertEqual(db.execute(add).fetchone(), (2, [url]))
            self.assertIsNone(db.execute(add).fetchone())
            self.assertIsNone(db.execute(add.replace(url, url + "/")).fetchone())
            current = load_profile(db)
            self.assertEqual(
                current.record(), initial.record() | {"custom_sources": (url,)}
            )
            with patch("oppbot.source_policy.configured", return_value=current):
                self.assertIn(url, active_seeds())
                self.assertEqual(len(active_seeds()), 5)
            self.assertEqual(db.execute(remove).fetchone(), (3, []))
            self.assertIsNone(db.execute(remove).fetchone())
            self.assertEqual(load_profile(db), initial)
