"""Exercise the weekly entry point, persisted ratings and automatic fallback together."""

from contextlib import redirect_stdout
from datetime import date, timedelta
from io import StringIO
import os
import unittest
from unittest.mock import patch

from psycopg.types.json import Jsonb

from oppbot.model import Listing
from oppbot.policy import active
from oppbot.store import Store
from oppbot.train import run


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Postgres disabled")
class WeeklyJourney(unittest.TestCase):
    def test_two_fresh_weeks_then_an_inversion_of_preferences(self):
        from tests.test_store import StorageTests

        dsn = os.environ["TEST_DATABASE_URL"]
        self.enterContext(
            patch.dict(
                os.environ,
                DATABASE_URL=dsn,
                PROFILE_SOURCE="environment",
                MATCH_PROFILE='{"version":2,"ai_mode":"personalised","interests":["Inventory Control Intern"]}',
                FEEDBACK_ENABLED="true",
                DELIVERY_ENABLED="false",
                RANK_LABELS="60",
            )
        )
        base = StorageTests()
        base.setUp()
        self.addCleanup(base.tearDown)
        base.store.db.close()
        self.enterContext(
            patch("oppbot.train.Store", lambda db, **kw: Store(db, base.schema, **kw))
        )
        sunday = date(2032, 1, 4)
        self.assertEqual(sunday.weekday(), 6)

        def add(start, days, *, invert=False):
            # Deliberately start with ratings that disagree with semantic similarity.
            store = Store(dsn, base.schema)
            with store.db:
                for delta in range(days):
                    day = sunday + timedelta(days=start + delta)
                    bid = store.one(
                        """INSERT INTO digests(day,kind,state,message_id)
                        VALUES(%s,'internship','sent',%s) RETURNING id""",
                        (day, day.toordinal()),
                    )["id"]
                    for n in range(10):
                        design = n % 2 == 1
                        title = (
                            "Editorial Design Intern"
                            if design
                            else "Inventory Control Intern"
                        )
                        link = f"https://example.org/jobs/{day}/{n}"
                        listing = Listing(
                            title, f"Example {day} {n}", link, link, kind="internship"
                        )
                        oid = store.save(listing, day)
                        store.db.execute(
                            "INSERT INTO deliveries(opportunity,digest,snapshot) VALUES(%s,%s,%s)",
                            (oid, bid, Jsonb(listing.record())),
                        )
                        audit = n == 1
                        policy = dict(
                            rule=not audit,
                            reason="random" if audit else "baseline",
                            probability=0.5 if audit else 1.0,
                        )
                        store.db.execute(
                            """INSERT INTO ratings(opportunity,position,interested,changed_at,policy)
                              VALUES(%s,%s,%s,%s,%s)""",
                            (oid, n + 1, design != invert, day, Jsonb(policy)),
                        )

        def evaluate(week, expected, enabled):
            day = sunday + timedelta(weeks=week)
            with (
                patch("oppbot.train.local_day", return_value=day),
                redirect_stdout(StringIO()) as report,
            ):
                self.assertEqual(run("train"), 0, report.getvalue())
            store = Store(dsn, base.schema)
            with store.db:
                result = store.one(
                    "SELECT decision, report FROM learning_runs WHERE kind='internship' AND week=%s",
                    (day,),
                )
                self.assertEqual(result["decision"], expected)
                self.assertEqual(result["report"]["rank_min"], 60)
                self.assertEqual(active(store, "internship") is not None, enabled)
                self.assertIsNone(active(store, "event"))
            return report.getvalue()

        # In the model verification workflow the real CPU worker supplies every vector.
        if not os.getenv("TEST_EMBEDDINGS"):

            def vectors(items, timeout):
                return [
                    [float(i.title.startswith("Editorial"))]
                    + [0.0] * 383
                    + [float(i.title.startswith("Inventory"))]
                    for i in items
                ]

            self.enterContext(patch("oppbot.train.features", side_effect=vectors))
        add(-7, 7)
        evaluate(0, "await independent confirmation", False)
        self.assertIn(
            "already evaluated", evaluate(0, "await independent confirmation", False)
        )
        add(0, 3)
        evaluate(1, "promote rank", True)
        add(7, 3, invert=True)
        evaluate(2, "demote to baseline", False)
