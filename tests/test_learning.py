import os
import random
import unittest
from datetime import timedelta
from unittest.mock import patch

from oppbot.policy import select, features
from oppbot.train import assess, measure, split, tune
from tests.test_bot import DAY, role


def sample(n, day=DAY):
    out = []
    for i in range(n):
        positive = bool(i % 2)
        out.append(
            dict(
                id=i,
                day=day + timedelta(days=i // 10),
                rated=day + timedelta(days=i // 10),
                label=positive,
                reason="random" if i % 3 == 0 else "baseline",
                rule=i % 3 != 0,
                x=[float(positive) * 2 - 1] + [0.0] * 383 + [0.1 if positive else 0.5],
                p=0.5 if i % 3 == 0 else 1,
                protected=False,
            )
        )
    return out


@patch.dict(os.environ, MATCH_PROFILE="{}")
class LearningTests(unittest.TestCase):
    def test_fit_with_every_audit_weight_capped(self):
        from oppbot.train import fit

        # All inverse probabilities exceed the cap. Normalisation still needs
        # fractional weights even though the cap itself is an integer.
        rows = [dict(row, p=0.05) for row in sample(20)]
        params = fit(rows)
        self.assertGreater(params["weights"][0], 0)

    def test_cold_start_and_missing_class(self):
        for rows in [[], sample(49), [r for r in sample(150) if r["label"]]]:
            self.assertEqual(assess(rows, None, None)[0], "hold")

    def test_temporal_split_is_grouped_and_does_not_reuse_test_days(self):
        rows = sample(100)
        rows[0]["rated"] = rows[-1]["day"]
        train, val, test = split(rows + [rows[1]])
        self.assertNotIn(rows[0], train)
        self.assertEqual(len(train) + len(val) + len(test), 99)
        self.assertLess(max(r["rated"] for r in train), min(r["day"] for r in val))
        self.assertLess(max(r["rated"] for r in val), min(r["day"] for r in test))
        self.assertFalse(split(rows, rows[-1]["day"])[2])

    def test_threshold_and_effective_recall_bound(self):
        rows = sample(40)
        self.assertLess(measure(rows, lambda r: True)["lower"], 0.95)
        self.assertEqual(
            tune(rows, dict(weights=[1.0] + [0.0] * 384, bias=0.0), True), 0.3
        )
        self.assertEqual(assess(sample(80), None, None)[0], "rank")
        self.assertEqual(assess(sample(800), None, None)[0], "optimise")

    def test_exploration_protects_urgent_and_employer_events(self):
        rows = [dict(item=role(), default=i < 10, score=i / 20) for i in range(20)]
        select(rows, None, DAY, random.Random(8))
        self.assertEqual(sum(r["reason"] == "random" for r in rows), 1)
        self.assertEqual(sum(r["reason"] == "uncertain" for r in rows), 1)
        self.assertTrue(all(r["reason"] == "baseline" for r in rows[:10]))
        self.assertEqual(
            next(r for r in rows if r["reason"] == "random")["probability"], 0.1
        )
        protected = [
            dict(item=item, default=True, score=0.01)
            for item in [
                role(kind="event", title="Bank Insight Day"),
                role(deadline=DAY.isoformat()),
            ]
        ]
        select(
            protected,
            dict(stage="filter", parameters=dict(threshold=0.2)),
            DAY,
            random.Random(1),
        )
        self.assertEqual([r["reason"] for r in protected], ["protected"] * 2)

    @unittest.skipUnless(os.getenv("TEST_EMBEDDINGS"), "optional CPU model unavailable")
    def test_features_from_real_pinned_cpu_model(self):
        from oppbot.train import fit
        from oppbot.policy import predict

        positive = role(
            title="Editorial Design Intern",
            description="Design layouts and illustrations for books.",
        )
        negative = role(
            title="Inventory Intern",
            description="Count warehouse stock and prepare shipment labels.",
        )
        with patch.dict(
            os.environ,
            MATCH_PROFILE='{"ai_mode":"personalised","interests":["book design and editorial illustration"]}',
        ):
            x, y = features([positive, negative], 30)
            params = fit(
                [
                    {"x": vector, "label": label, "p": 1.0}
                    for vector, label in ((x, True), (y, False))
                ]
            )
            self.assertGreater(predict(params, x), predict(params, y))
        self.assertEqual(len(x), 385)
        self.assertAlmostEqual(sum(v * v for v in x[:-1]), 1.0, places=4)


@patch.dict(
    os.environ, PROFILE_SOURCE="environment", MATCH_PROFILE='{"ai_mode":"personalised"}'
)
class RecoveryTests(unittest.TestCase):
    def test_rank_and_filter_degradation_demote(self):
        rows = sample(100)
        for row in rows:
            row["x"][-1] = float(row["label"])
        bad = {"weights": [-5.0] + [0.0] * 384, "bias": 0.0, "threshold": 0.2}
        for stage in ("rank", "filter", "optimise"):
            with self.subTest(stage=stage):
                self.assertEqual(
                    assess(rows, {"stage": stage, "parameters": bad}, None)[0], "demote"
                )

    def test_protected_semantic_match_is_counted_as_kept(self):
        from oppbot.train import accept

        self.assertTrue(
            accept({"protected": True, "rule": False, "x": [0.7]}, 0.05, 0.5)
        )

    def test_minimums_and_empty_repository_variables(self):
        with patch.dict(
            os.environ, RANK_LABELS="", FILTER_LABELS="", OPTIMISE_LABELS=""
        ):
            self.assertEqual(assess(sample(80), None, None)[0], "rank")
        with patch.dict(os.environ, RANK_LABELS="100"):
            self.assertEqual(assess(sample(80), None, None)[0], "hold")

    @unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Postgres disabled")
    def test_promotion_needs_consistent_profile_and_rollback_checks_previous(self):
        from tests.test_store import StorageTests
        from oppbot.policy import active, version
        from oppbot.train import choose, rollback

        base = StorageTests()
        base.setUp()
        self.addCleanup(base.tearDown)
        store = base.store

        def qualify(index):
            week = DAY + timedelta(weeks=index)
            previous = store.one(
                "SELECT * FROM learning_runs WHERE kind='event' ORDER BY week DESC LIMIT 1"
            )
            model = {
                "version": version(),
                "weights": [0.0] * 385,
                "bias": 0.0,
                "threshold": 0.2,
            }
            return choose(
                store,
                "event",
                week,
                "rank",
                model,
                {"metrics": {"sample": 10}},
                previous,
                week - timedelta(days=1),
            )

        self.assertEqual(qualify(0), "await independent confirmation")
        with patch.dict(
            os.environ, MATCH_PROFILE='{"ai_mode":"personalised","cities":["Singapore"]}'
        ):
            self.assertEqual(qualify(1), "await independent confirmation")
            self.assertIsNone(active(store, "event"))
            self.assertEqual(qualify(2), "promote rank")
            first = active(store, "event")["id"]
            self.assertEqual(qualify(3), "promote rank")
            self.assertNotEqual(first, active(store, "event")["id"])
            self.assertEqual(rollback(store, "event")["id"], first)
        self.assertIsNone(active(store, "event"))
        self.assertTrue(
            store.one("SELECT paused FROM learning_state WHERE kind='event'")["paused"]
        )
