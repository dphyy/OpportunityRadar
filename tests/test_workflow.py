"""Exercise both categories through the production CLI with a simulated publisher."""

import argparse
import json
import os
import tempfile
import unittest
import uuid
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch
from contextlib import redirect_stdout
from io import StringIO

import psycopg
from psycopg import sql
from oppbot.__main__ import run
from oppbot.store import Store
from tests.test_bot import SAMPLE


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "TEST_DATABASE_URL is unset")
class WorkflowTests(unittest.TestCase):
    def test_first_run_preview_daily_and_replay(self):
        dsn = os.environ["TEST_DATABASE_URL"]
        schema = "test_" + uuid.uuid4().hex
        src = "https://www.internsg.com/jobs/"
        second = "https://luma.com/singapore"
        # Far-future fixture dates keep this check independent of the actual runner's date.
        year = date.today().year + 2
        profile = SAMPLE.parse(
            json.dumps(
                {
                    "university": "ExampleU",
                    "graduation_year": year + 2,
                    "windows": [
                        {"type": "summer", "start": f"{year}-05", "end": f"{year}-08"}
                    ],
                }
            )
        )

        def read(url):
            if "internsg.com" in url:
                job = {
                    "@type": "JobPosting",
                    "title": "ML Intern",
                    "url": "https://www.internsg.com/job/xyz",
                    "description": f"Summer {year} role in experimentation",
                    "hiringOrganization": {"name": "Finch"},
                    "jobLocation": {"address": {"addressLocality": "Singapore"}},
                }
                return (
                    url,
                    '<script type="application/ld+json">'
                    + json.dumps(job)
                    + "</script>",
                    "text/html",
                )
            event = {
                "@type": "Event",
                "name": "Fintech Hackathon",
                "organizer": {"name": "ML Club"},
                "location": "Singapore",
                "startDate": f"{year}-02-15",
                "url": "https://events.example/reg",
            }
            return (
                url,
                '<script type="application/ld+json">' + json.dumps(event) + "</script>",
                "text/html",
            )

        response = Mock(status_code=200)
        response.json.return_value = {"ok": True, "result": {"message_id": 123}}
        try:
            with (
                tempfile.TemporaryDirectory() as folder,
                patch.dict(
                    os.environ,
                    DATABASE_URL=dsn,
                    MATCH_PROFILE=json.dumps(profile.record()),
                    TELEGRAM_BOT_TOKEN="unused",
                    TELEGRAM_CHAT_ID="5",
                    DELIVERY_ENABLED="true",
                ),
                patch(
                    "oppbot.__main__.Store", lambda db, **kw: Store(db, schema, **kw)
                ),
                patch("oppbot.profile.configured", return_value=profile),
                patch("oppbot.model.configured", return_value=profile),
                patch("oppbot.web.Web.read", side_effect=read) as fetch,
                patch("oppbot.delivery.requests.post", return_value=response) as send,
                redirect_stdout(StringIO()),
            ):
                args = argparse.Namespace(
                    command="preview", source=[src, second], pages=1, output=folder
                )
                # A targeted pilot must not expand a narrow selection, even when
                # more sources are available or one requested source is unknown.
                narrow = argparse.Namespace(
                    command="pilot", source=[second, second], pages=1, output=folder
                )
                self.assertEqual(run(narrow), 0)
                self.assertEqual(narrow.source, [second])
                fetch.assert_called_once_with(second)
                fetch.reset_mock()
                narrow.source = [src, "https://unselected.example.org/"]
                self.assertEqual(run(narrow), 1)
                fetch.assert_not_called()
                send.assert_not_called()
                self.assertEqual(run(args), 0)
                self.assertTrue((Path(folder) / "internship.html").exists())
                self.assertTrue((Path(folder) / "event.html").exists())
                send.assert_not_called()

                def inline_collection(args):
                    worker_args = argparse.Namespace(**vars(args))
                    worker_args.command = "collect"
                    return "Collection completed", bool(run(worker_args))

                self.enterContext(
                    patch("oppbot.__main__.collect_for_daily", inline_collection)
                )
                args.command = "daily"
                self.assertEqual(run(args), 0)
                self.assertEqual(send.call_count, 2)
                self.assertEqual(run(args), 0)
                self.assertEqual(send.call_count, 2)
        finally:
            with psycopg.connect(dsn) as conn:
                conn.execute(
                    sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                        sql.Identifier(schema)
                    )
                )
