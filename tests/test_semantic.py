import os
import time
import unittest
from unittest.mock import patch, Mock
from oppbot.model import evaluate, keys
from oppbot.semantic import chunks, comparisons, digest, review
from oppbot.routes import JPM_EVENTS
from tests.test_bot import role, SAMPLE, DAY


@patch("oppbot.model.configured", lambda: SAMPLE)
class SemanticTests(unittest.TestCase):
    def test_candidate_before_topic_gate_and_hard_conflicts(self):
        def verdict(description, **kwargs):
            return evaluate(
                role(title="Risk Intern", description=description, **kwargs),
                "employer",
                DAY,
            )

        self.assertIs(
            verdict("Estimate borrower defaults with statistical models."), False
        )
        self.assertIsNone(verdict("Estimate borrower defaults. Class of 2031"))
        self.assertIsNone(verdict("Train neural networks. Full-time Jan-Jun 2031"))
        for term in ("full-time", "full\u2011time", "full time"):
            self.assertIsNone(
                verdict(
                    f"Intern June to August 2031 and start {term} in\u202fJuly 2032."
                )
            )
            self.assertIs(
                verdict(
                    f"Intern June to August 2031 and start {term} in\u202fJuly 2033."
                ),
                False,
            )
        self.assertIsNone(verdict("Train neural networks.", location="Unspecified"))
        self.assertIsNone(verdict("Train neural networks.", deadline="2030-01-01"))
        self.assertTrue(
            evaluate(
                role(
                    title="Insight Day", description="", kind="event", date="2031-01-01"
                ),
                "finance",
                DAY,
            )
        )

    def test_profile_and_content_invalidate_cache_and_boilerplate_is_removed(self):
        item = role(
            title="Office Intern",
            description="File expense reports. About us: digital payments and algorithmic trading.",
        )
        doc = chunks(item)
        self.assertNotIn("trading", " ".join(doc))
        self.assertNotEqual(digest(doc, ["a"]), digest(doc, ["b"]))
        self.assertNotEqual(digest(doc, ["a"]), digest(doc + ["more"], ["a"]))
        with patch("oppbot.semantic.REVISION", "different"):
            changed = digest(doc, ["a"])
        self.assertNotEqual(changed, digest(doc, ["a"]))

    def test_compatible_pairs_are_review_only_and_calendar_is_not_a_session_key(self):
        def session(title, link, **kw):
            return role(
                title=title,
                kind="event",
                source=JPM_EVENTS,
                url="https://signup.example/" + link,
                **kw,
            )

        a = session("Insight Day", "a", date="2031-06-01")
        b = session("Insights Day", "b", date=a.date)
        c = session("Insight Day", "a", date="2032-06-01")
        self.assertFalse(set(keys(a)) & set(keys(b)))
        self.assertEqual(
            comparisons([(a, True), (b, True), (c, True), (a, True)])[:1], [(a, b)]
        )
        self.assertEqual(comparisons([(a, True), (c, True)]), [])
        self.assertEqual(comparisons([(a, True), (a, True)]), [])

    @patch.dict(os.environ, SEMANTIC_MODE="hybrid")
    def test_cutoff_skips_model_entirely(self):
        store = Mock()
        self.assertIn(
            "cutoff", review(store, [(role(), True)], DAY, time.monotonic() + 2)[0]
        )
        store.db.transaction.assert_not_called()

    @unittest.skipUnless(os.getenv("TEST_EMBEDDINGS"), "optional CPU model unavailable")
    def test_real_scoring_is_independent_of_other_cache_misses(self):
        from oppbot.semantic import worker

        topic = ["neural networks for image classification"]
        relevant = ["Research Intern", "Train neural networks to classify images."]
        unrelated = ["Reception Intern", "Greet guests in the lobby."]
        together, _ = worker(topic, [unrelated, relevant], [], 30)
        alone, _ = worker(topic, [relevant], [], 30)
        self.assertAlmostEqual(together[1], alone[0], places=5)
        self.assertGreater(together[1], together[0])


class ModeTests(unittest.TestCase):
    @patch.dict(os.environ, PROFILE_SOURCE="environment", FEEDBACK_ENABLED="true")
    def test_mode_and_feedback_gates(self):
        import json
        from oppbot.policy import plan
        from oppbot.semantic import learning, mode

        for setting, expected, personal in [
            ("basic", "rules", False),
            ("smart", "hybrid", False),
            ("personalised", "hybrid", True),
        ]:
            with (
                self.subTest(setting=setting),
                patch.dict(
                    os.environ,
                    MATCH_PROFILE=json.dumps({"ai_mode": setting}),
                    SEMANTIC_MODE="shadow",
                ),
            ):
                self.assertEqual(mode(), expected)
                self.assertEqual(learning(), personal)
                store = Mock()
                if setting == "basic":
                    self.assertIn(
                        "rules only",
                        review(store, [(role(), True)], DAY, time.monotonic() + 60)[0],
                    )
                with patch.dict(
                    os.environ, FEEDBACK_ENABLED="false" if personal else "true"
                ):
                    self.assertEqual(
                        plan(store, [(role(), True)], DAY, time.monotonic() + 60), []
                    )
                    store.db.transaction.assert_not_called()
                    store.one.assert_not_called()
        with patch.dict(os.environ, MATCH_PROFILE="{}", SEMANTIC_MODE="invalid"):
            with self.assertRaises(ValueError):
                mode()

    def test_corrupt_cache_does_not_start_inference_or_download(self):
        import tempfile
        from pathlib import Path
        from oppbot import embeddings

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(embeddings, "CACHE", Path(folder)),
            patch("requests.get") as download,
        ):
            for name in embeddings.FILES:
                (Path(folder) / Path(name).name).write_bytes(b"invalid")
            with self.assertRaisesRegex(ValueError, "verification"):
                embeddings.infer(["test"], [["example"]], [])
            download.assert_not_called()
            download.return_value.content = b"invalid"
            with self.assertRaisesRegex(ValueError, "checksum"):
                embeddings.assets(download=True)

    def test_worker_isolated_and_output_checked(self):
        from oppbot.semantic import worker

        with (
            patch.dict(
                os.environ,
                MATCH_PROFILE="private",
                TELEGRAM_BOT_TOKEN="dummy",
                DATABASE_URL="unused",
            ),
            patch("oppbot.semantic.subprocess.run") as run,
        ):
            for value in ("[[NaN],[]]", "[[1.4],[]]", "[[0.1],[0]]", "[[0.2],[-1]]"):
                run.return_value.stdout = value
                with self.assertRaises(ValueError):
                    worker(["design"], [["drawing"]], [], 30)
            env = run.call_args.kwargs["env"]
            self.assertFalse(
                set(env) & {"MATCH_PROFILE", "DATABASE_URL", "TELEGRAM_BOT_TOKEN"}
            )
