"""The saved-profile preview never needs live secrets or public network in tests."""

from contextlib import chdir, redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

import pyrage
import yaml

from oppbot.engine import Scan
from oppbot.model import Listing
from oppbot.profile import Profile, configured
from scripts import pilot_preview as preview
from scripts.pilot_telegram import PilotError
from tests.test_pilot_setup import DSN, ENV
from tests.test_telegram_store import PAUSED
from tests.test_telegram_workflow import WORKFLOWS


class GuardTests(unittest.TestCase):
    def test_manual_workflow_is_scoped_to_pilot_and_private_main(self):
        source = (WORKFLOWS / "pilot-preview.yml").read_text()
        workflow = yaml.load(source, Loader=yaml.BaseLoader)
        self.assertEqual(set(workflow["on"]), {"workflow_dispatch"})
        inputs = workflow["on"]["workflow_dispatch"]["inputs"]
        self.assertEqual(inputs["action"]["default"], "check")
        self.assertEqual(
            inputs["action"]["options"], ["check", "preview", "baseline", "calendar"]
        )
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        job = workflow["jobs"]["preview"]
        self.assertEqual(
            job["if"],
            "github.event.repository.private == true && github.ref == 'refs/heads/main'",
        )
        scan, upload = job["steps"][-2:]
        self.assertEqual(source.count("secrets."), 5)
        for key in (
            "PILOT_DB_PASSWORD",
            "PILOT_TELEGRAM_BOT_TOKEN",
            "PILOT_BOT_USERNAME",
            "PILOT_POOLER_HOST",
            "PILOT_PROJECT_REF",
        ):
            self.assertEqual(scan["env"][key], "${{ secrets." + key + " }}")
        for toggle in ("BOT_ENABLED", "FEEDBACK_ENABLED", "DELIVERY_ENABLED"):
            self.assertEqual(scan["env"][toggle], "false")
        self.assertEqual(
            upload["if"],
            "success() && (inputs.action == 'preview' || inputs.action == 'baseline' || inputs.action == 'calendar') && inputs.age_recipient != ''",
        )
        self.assertEqual(upload["with"]["path"], "run-output/preview.json.age")
        self.assertEqual(upload["with"]["retention-days"], "1")
        self.assertNotIn("PILOT_PROFILE", source)

    def test_default_check_and_failures_never_launch_a_scan(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(preview, "read_saved") as read,
            patch("subprocess.run") as launch,
            redirect_stdout(StringIO()) as out,
            redirect_stderr(StringIO()) as err,
        ):
            self.assertEqual(preview.main(), 0)
            os.environ["PILOT_ACTION"] = "preview"
            read.side_effect = RuntimeError("private details")
            self.assertEqual(preview.main(), 1)
            os.environ["PILOT_ACTION"] = "deliver"
            self.assertEqual(preview.main(), 1)
            self.assertNotIn("private details", out.getvalue() + err.getvalue())
            launch.assert_not_called()

    def test_child_receives_profile_by_pipe_and_no_remote_credentials(self):
        env = ENV | dict(
            PILOT_TELEGRAM_BOT_TOKEN="bot secret",
            GITHUB_TOKEN="runner secret",
            PILOT_ACTION="preview",
            PATH=os.environ["PATH"],
            TEST_DATABASE_URL="postgresql://tester@127.0.0.1:55542/testdb",
        )
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(preview, "read_saved", return_value=Profile.parse(PAUSED)),
            patch("subprocess.run") as launch,
            redirect_stdout(StringIO()) as out,
            redirect_stderr(StringIO()) as err,
        ):
            launch.return_value.stdout = "private diagnostics"
            launch.return_value.stderr = "private failure"
            self.assertEqual(preview.main(), 1)
            args, kwargs = launch.call_args
            self.assertEqual(Profile.parse(kwargs["input"]), Profile.parse(PAUSED))
            self.assertEqual(
                kwargs["env"],
                {
                    "PATH": env["PATH"],
                    "TEST_DATABASE_URL": env["TEST_DATABASE_URL"],
                    "PILOT_SAMPLE": "private-profile",
                    "PILOT_AGE_RECIPIENT": "",
                },
            )
            self.assertTrue(kwargs["capture_output"])
            for secret in [
                "bot secret",
                "runner secret",
                ENV["PILOT_DB_PASSWORD"],
                "Illustration",
                "private diagnostics",
                "private failure",
            ]:
                self.assertNotIn(secret, str(args) + out.getvalue() + err.getvalue())

    def test_one_run_work_scope_preserves_extras_and_the_original_profile(self):
        original = Profile.parse(
            PAUSED | {"categories": ["job", "internship", "event", "hackathon"]}
        )
        for choice, work in (
            ("internships", ("internship",)),
            ("both", ("internship", "job")),
            ("full-time", ("job",)),
            ("neither", ()),
        ):
            with patch.dict(os.environ, PILOT_WORK_SCOPE=choice):
                profile = preview.work_scope(original)
                self.assertEqual(profile.categories, work + ("event", "hackathon"))
                self.assertEqual(profile.full_time_jobs_only, "job" in work)
        self.assertFalse(original.full_time_jobs_only)
        self.assertEqual(original.categories[0], "job")
        with (
            patch.dict(os.environ, PILOT_WORK_SCOPE="invalid"),
            self.assertRaises(PilotError),
        ):
            preview.work_scope(original)
        with (
            patch.dict(os.environ, PILOT_WORK_SCOPE="neither"),
            self.assertRaises(PilotError),
        ):
            preview.work_scope(Profile.parse(PAUSED | {"categories": ["job"]}))

    def test_calendar_check_keeps_exclusions_and_never_changes_saved_interests(self):
        original = Profile.parse(
            PAUSED | {"excluded_keywords": ["private"], "field_of_study": "Design"}
        )
        events = preview.calendar_check(original)
        self.assertFalse(events.topics or events.field_of_study)
        self.assertEqual(events.source_groups, ("calendar",))
        self.assertEqual(events.excluded_keywords, original.excluded_keywords)
        self.assertEqual(events.categories, ("event", "hackathon"))
        self.assertTrue(original.interests)
        self.assertEqual(events.frequency, "off")

    def test_baseline_uses_saved_preferences_without_modifying_them(self):
        original = Profile.parse(
            PAUSED
            | {"source_packs": ["finance", "technology"], "source_groups": ["portal"]}
        )
        with (
            patch.dict(
                os.environ,
                PILOT_ACTION="baseline",
                TEST_DATABASE_URL="postgresql://tester@127.0.0.1:5432/testdb",
            ),
            patch.object(preview, "read_saved", return_value=original),
            patch("subprocess.run") as launch,
            patch.object(preview, "report"),
            redirect_stdout(StringIO()),
        ):
            launch.return_value.stdout = "{}"
            preview.run()
            actual = Profile.parse(launch.call_args.kwargs["input"])
        self.assertEqual(
            actual.record(),
            original.record()
            | {
                "source_packs": ("singapore",),
                "source_groups": ("portal", "calendar"),
            },
        )
        self.assertEqual(original.source_packs, ("finance", "technology"))

    def test_empty_feed_and_partial_scan_are_not_reported_as_zero_matches(self):
        for records, expected in ((0, 1), (1, 2)):
            with redirect_stdout(StringIO()), self.assertRaises(PilotError):
                preview.report(
                    dict(
                        records=records,
                        productive=1,
                        expected=expected,
                        statuses={"quiet": 1},
                        scoring="rules",
                        baseline=0,
                        eligible=None,
                        categories={},
                        organisations=0,
                        largest=0,
                    )
                )


@unittest.skipUnless(
    re.fullmatch(r"postgresql://tester@127\.0\.0\.1:\d+/testdb", DSN),
    "Use a disposable loopback database",
)
class PreviewTests(unittest.TestCase):
    def test_city_calendar_from_public_cards_to_private_preview(self):
        from tests.test_singapore_indexes import DAY, LUMA, event, schema

        cards = schema(
            [
                event("https://luma.com/abcd1234"),
                event(
                    "https://luma.com/efgh5678",
                    name="Illustration workshop",
                    description="Illustration and watercolours.",
                ),
            ]
        )
        profile = PAUSED | {"source_groups": ["calendar"], "categories": ["event"]}

        def read(url):
            return url, cards if url == LUMA else "<html></html>", "text/html"

        for mode in ("basic", "smart"):
            with (
                self.subTest(mode=mode),
                patch.dict(
                    os.environ,
                    {"TEST_DATABASE_URL": DSN, "PILOT_SAMPLE": "private-profile"},
                    clear=True,
                ),
                patch("scripts.pilot_sources.local_day", return_value=DAY),
                patch("scripts.pilot_sources.Web.read", side_effect=read),
                patch(
                    "oppbot.semantic.worker", return_value=([0.01, 0.8], [])
                ) as infer,
                patch("oppbot.delivery.requests.post") as send,
                redirect_stdout(StringIO()) as log,
            ):
                stats = preview.scan(json.dumps(profile | {"ai_mode": mode}), "")
                preview.report(stats)
                self.assertEqual(stats["candidates"], {"event": 2})
                self.assertEqual(
                    stats["events"],
                    {
                        "records": 2,
                        "described": 2,
                        "rules": 1,
                        "scored": 2 if mode == "smart" else 0,
                        "semantic": 1 if mode == "smart" else 0,
                        "near": 0,
                    },
                )
                self.assertEqual(stats["categories"], {"event": 1})
                self.assertEqual(stats["baseline"], 1)
                self.assertEqual(infer.called, mode == "smart")
                self.assertNotIn("Illustration", log.getvalue())
                send.assert_not_called()

    def fixture(self, source, web, day, pages, **kwargs):
        self.assertEqual(pages, 12)
        self.assertEqual(configured().frequency, "off")
        first = Listing(
            "Design challenge",
            "Example",
            "https://example.org/challenge",
            source["url"],
            kind="event",
            category="hackathon",
            note="private note",
        )
        second = Listing(
            "Graduate role",
            "Example",
            "https://example.org/vacancy",
            source["url"],
            kind="internship",
            category="job",
            description="private details",
        )
        return Scan(
            source,
            pages=1,
            records=2,
            readable=1,
            found=[first],
            eligible=[(first, True), (second, False)],
        )

    def test_count_by_category_and_encrypt_only_public_fields(self):
        profile = PAUSED | {
            "ai_mode": "personalised",
            "categories": ["job", "hackathon"],
        }
        identity = pyrage.x25519.Identity.generate()
        with (
            tempfile.TemporaryDirectory() as root,
            chdir(root),
            patch.dict(
                os.environ,
                {"TEST_DATABASE_URL": DSN, "PILOT_SAMPLE": "private-profile"},
                clear=True,
            ),
            patch("oppbot.engine.scan", side_effect=self.fixture),
            patch("oppbot.semantic.worker", return_value=([0.8, 0.8], [])),
            patch("oppbot.delivery.requests.post") as send,
            redirect_stdout(StringIO()) as log,
        ):
            stats = preview.scan(json.dumps(profile), str(identity.to_public()))
            preview.report(stats)
            self.assertEqual(stats["scoring"], "MiniLM")
            self.assertEqual(stats["baseline"], 1)
            self.assertIn("job=1", log.getvalue())
            self.assertIn("hackathon=1", log.getvalue())
            self.assertIn("Unsent matches 2", log.getvalue())
            self.assertNotIn("Example", log.getvalue())
            self.assertNotIn("Illustration", log.getvalue())
            path = Path("run-output/preview.json.age")
            self.assertEqual(list(path.parent.iterdir()), [path])
            ciphertext = path.read_bytes()
            self.assertNotIn(b"Graduate role", ciphertext)
            raw = pyrage.decrypt(ciphertext, [identity])
            rows = json.loads(raw)
            self.assertEqual([r["category"] for r in rows], ["job", "hackathon"])
            self.assertIn(b"Graduate role", raw)
            for phrase in [
                b"Illustration",
                b"private",
                b"source",
                b"timezone",
                b"frequency",
            ]:
                self.assertNotIn(phrase, raw)
            send.assert_not_called()

    def test_no_files_by_default_and_rules_fallback(self):
        for mode, method in (("basic", "rules"), ("smart", "rules fallback")):
            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory() as root,
                chdir(root),
                patch.dict(
                    os.environ,
                    {"TEST_DATABASE_URL": DSN, "PILOT_SAMPLE": "private-profile"},
                    clear=True,
                ),
                patch("oppbot.engine.scan", side_effect=self.fixture),
                patch("oppbot.semantic.worker", side_effect=TimeoutError) as inference,
            ):
                stats = preview.scan(json.dumps(PAUSED | {"ai_mode": mode}), "")
                self.assertEqual(stats["scoring"], method)
                self.assertEqual(bool(inference.called), mode == "smart")
                self.assertEqual(stats["categories"], {"hackathon": 1})
                self.assertNotIn("cards", stats)
                digest = preview.scan(
                    json.dumps(PAUSED | {"ai_mode": mode}), "", cards=True
                )
                self.assertEqual(
                    set(digest["cards"][0]),
                    set(preview.PUBLIC_FIELDS) | {"note", "employment"},
                )
                self.assertNotIn("private note", json.dumps(digest))
                self.assertFalse(list(Path(root).iterdir()))
