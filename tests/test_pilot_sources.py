import os
import unittest
from unittest.mock import patch
from scripts.pilot_sources import pilot, diagnostic


class PublisherPilot(unittest.TestCase):
    def test_only_allow_disposable_database(self):
        with patch("psycopg.connect") as connect:
            for env in [
                {
                    "TEST_DATABASE_URL": "postgresql://tester@127.0.0.1:5432/testdb",
                    "PGHOSTADDR": "8.8.8.8",
                },
                {
                    "TEST_DATABASE_URL": "postgresql://tester@127.0.0.1:5432/testdb",
                    "PILOT_DB_PASSWORD": "unused",
                },
                {
                    "TEST_DATABASE_URL": "postgresql://tester@external.example.org:5432/testdb"
                },
                {
                    "DATABASE_URL": "unrelated",
                    "TEST_DATABASE_URL": "postgresql://tester@127.0.0.1:5432/testdb",
                },
                {
                    "TEST_DATABASE_URL": "postgresql://tester@127.0.0.1:5432/testdb?hostaddr=8.8.8.8"
                },
            ]:
                with (
                    patch.dict(os.environ, env, clear=True),
                    self.assertRaises(ValueError),
                ):
                    pilot()
            connect.assert_not_called()

    def test_aggregate_only(self):
        self.assertEqual(
            diagnostic(
                "1 pages, 3 matches, 2 queued, 9 records; private display name; HTTP 403"
            ),
            ([1, 3, 2, 9], ["HTTP 403"]),
        )

    @unittest.skipUnless(
        os.getenv("TEST_DATABASE_URL", "").startswith("postgresql://tester@127.0.0.1:"),
        "Local pilot database only",
    )
    def test_synthetic_publisher_preview(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from oppbot.engine import Scan
        from oppbot.model import Listing

        def read(source, *args, **kwargs):
            item = Listing(
                "Example Intern",
                "Example Publisher",
                "https://example.org/jobs/1",
                source["url"],
                kind="internship",
            )
            return Scan(source, pages=1, records=1, found=[item], readable=1)

        with (
            patch.dict(
                os.environ,
                {"TEST_DATABASE_URL": os.environ["TEST_DATABASE_URL"]},
                clear=True,
            ),
            patch("oppbot.engine.scan", side_effect=read),
            redirect_stdout(StringIO()) as output,
        ):
            pilot()
        self.assertIn("Unsent internship 1 PDF False", output.getvalue())
        self.assertNotIn("Example Publisher", output.getvalue())

    @unittest.skipUnless(
        os.getenv("TEST_DATABASE_URL", "").startswith("postgresql://tester@127.0.0.1:"),
        "Local pilot database only",
    )
    def test_independent_profiles_reuse_one_read_per_source(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from oppbot.engine import Scan
        from oppbot.model import Listing
        from scripts.pilot_sources import SAMPLE

        def read(source, *args, **kwargs):
            item = Listing(
                "Graphic Design Intern",
                "Example Studio",
                "https://example.org/jobs/1",
                source["url"],
                kind="internship",
            )
            return Scan(
                source,
                pages=1,
                records=1,
                found=[item],
                eligible=[(item, True)],
                readable=1,
            )

        with (
            patch.dict(
                os.environ,
                {
                    "TEST_DATABASE_URL": os.environ["TEST_DATABASE_URL"],
                    "PILOT_SAMPLE": "profiles",
                },
                clear=True,
            ),
            patch("oppbot.engine.scan", side_effect=read) as fetch,
            patch("oppbot.semantic.worker", return_value=([0.7], [])),
            redirect_stdout(StringIO()) as output,
        ):
            pilot()
        self.assertEqual(fetch.call_count, len(SAMPLE))
        for request in fetch.call_args_list:
            name = request.args[0]["publisher"]
            self.assertEqual(request.args[3], 2 if name in {"Figma", "Point72"} else 12)
        self.assertIn(
            "design | Basic internships=1 events=0 | Smart internships=1",
            output.getvalue(),
        )
        self.assertIn(
            "marketing | Basic internships=0 events=0 | Smart internships=1",
            output.getvalue(),
        )
        self.assertNotIn("Example Studio", output.getvalue())

    def test_no_implicit_legacy_or_active_private_profiles(self):
        import json
        from scripts.pilot_sources import private_settings

        valid = {"version": 2, "frequency": "off", "source_packs": ["singapore"]}
        for changes in [
            {"version": 1},
            {"frequency": "daily"},
            {"source_packs": None},
            {"source_packs": []},
            {"source_groups": []},
            {"categories": []},
            {"sensitive-key": "private"},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError) as error:
                private_settings(json.dumps(valid | changes))
            self.assertNotIn("sensitive-key", str(error.exception))
        for sample, raw in [
            ("profiles", "secret"),
            ("coverage", "secret"),
            ("bad", ""),
            ("private-profile", ""),
            ("private-profile", json.dumps(valid)),
        ]:
            with (
                patch.dict(
                    os.environ,
                    {
                        "PILOT_SAMPLE": sample,
                        "PILOT_PROFILE": raw,
                        "TEST_DATABASE_URL": "postgresql://tester@127.0.0.1:5432/testdb",
                    },
                    clear=True,
                ),
                patch("psycopg.connect") as connect,
            ):
                with self.assertRaises(ValueError):
                    pilot()
                connect.assert_not_called()

    @unittest.skipUnless(
        os.getenv("TEST_DATABASE_URL", "").startswith("postgresql://tester@127.0.0.1:"),
        "Disposable PostgreSQL only",
    )
    def test_paused_profile_selects_only_its_sources_and_hides_details(self):
        import json
        from contextlib import redirect_stdout
        from io import StringIO
        from oppbot.engine import Scan
        from oppbot.model import Listing
        from oppbot.profile import configured

        def read(source, *args, **kwargs):
            self.assertEqual(source["url"], "https://jobs.example.org/jobs")
            self.assertEqual(configured().frequency, "off")
            item = Listing(
                "Example Design Intern",
                "Hidden Studio",
                "https://jobs.example.org/1",
                source["url"],
                kind="internship",
            )
            return Scan(
                source, pages=1, records=1, eligible=[(item, False)], readable=1
            )

        raw = json.dumps(
            {
                "version": 2,
                "frequency": "off",
                "source_packs": [],
                "custom_sources": ["https://jobs.example.org/jobs/"],
                "ai_mode": "personalised",
                "interests": ["private topic"],
            }
        )
        for scoring in [([0.8], []), TimeoutError("private topic")]:
            with (
                patch.dict(
                    os.environ,
                    {
                        "TEST_DATABASE_URL": os.environ["TEST_DATABASE_URL"],
                        "PILOT_SAMPLE": "private-profile",
                    },
                    clear=True,
                ),
                patch("oppbot.engine.scan", side_effect=read) as fetch,
                patch("oppbot.semantic.worker", side_effect=[scoring]),
                redirect_stdout(StringIO()) as output,
            ):
                pilot(saved=raw)
                fetch.assert_called_once()
                self.assertEqual(os.environ["DELIVERY_ENABLED"], "false")
            logs = output.getvalue()
            self.assertIn("rollback verified", logs)
            self.assertIn(
                "rules fallback"
                if isinstance(scoring, Exception)
                else "Unsent internship 1",
                logs,
            )
            for phrase in (
                "private topic",
                "example.org",
                "Hidden Studio",
                "Design Intern",
                "custom_sources",
            ):
                self.assertNotIn(phrase, logs)
