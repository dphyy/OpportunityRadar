"""Regression cases for partial collection, process cutoffs and durable delivery."""

import argparse
from contextlib import redirect_stdout
from datetime import date, timedelta
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import Mock, patch
import uuid

import psycopg
from psycopg import sql

from oppbot.__main__ import run
from oppbot.engine import Scan, collect, scan
from oppbot.model import Listing
from oppbot.store import Store


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "TEST_DATABASE_URL is unset")
class CutoffTests(unittest.TestCase):
    def setUp(self):
        self.dsn = os.environ["TEST_DATABASE_URL"]
        self.schema = "test_" + uuid.uuid4().hex
        self.store = Store(self.dsn, self.schema)
        self.day = date.today()

    def tearDown(self):
        self.store.db.close()
        with psycopg.connect(self.dsn) as conn:
            conn.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema))
            )

    def test_slow_first_source_does_not_hold_fast_checkpoint(self):
        sources = self.store.all(
            "SELECT * FROM sources WHERE cadence='daily' ORDER BY url LIMIT 2"
        )
        slow, fast = [s["url"] for s in sources]
        release = Event()
        entered = Event()

        def simulate(source, web, day, pages, stop=None):
            if source["url"] == slow:
                entered.set()
                release.wait(10)
            else:
                self.assertTrue(entered.wait(1))
            return Scan(
                source, remaining=["https://example.org/page2"], readable=1, pages=1
            )

        try:
            with patch("oppbot.engine.scan", simulate):
                done = list(
                    collect(
                        self.store,
                        None,
                        self.day,
                        [slow, fast],
                        deadline=time.monotonic() + 0.5,
                        persist=True,
                    )
                )
            self.assertEqual(len(done), 1)
            self.assertFalse(release.is_set())
            with psycopg.connect(self.dsn) as reader:
                rows = reader.execute(
                    sql.SQL(
                        "SELECT url, checked_at IS NULL, frontier FROM {}.sources WHERE url=ANY(%s) ORDER BY checked_at NULLS FIRST"
                    ).format(sql.Identifier(self.schema)),
                    ([slow, fast],),
                ).fetchall()
            self.assertEqual(
                rows, [(slow, True, []), (fast, False, ["https://example.org/page2"])]
            )
        finally:
            release.set()

    def test_restores_frontier_without_restart_or_cycle(self):
        root = "https://example.org/"
        child = root + "events/session"
        source = dict(
            url=root,
            publisher="Calendar",
            purpose="calendar",
            frontier=[child],
            visited=[root],
        )
        web = Mock()
        web.read.return_value = (child, '<a rel="next" href="/">Next</a>', "text/html")
        result = scan(source, web, self.day, pages=1)
        web.read.assert_called_once_with(child)
        self.assertEqual((result.remaining, result.visited), ([], []))

    def test_source_write_failure_rolls_back_matches_and_frontier(self):
        source = self.store.one("SELECT * FROM sources WHERE cadence='daily' LIMIT 1")
        item = Listing(
            "AI Intern",
            "Example",
            "https://example.org/1",
            "https://example.org/1",
            kind="internship",
        )
        broken = Scan(
            source,
            found=[item],
            remaining=["https://example.org/2"],
            candidates=[("https://sg.indeed.com/", "bad\x00label")],
        )
        with (
            patch("oppbot.engine.parallel_scan", return_value=[broken]),
            self.assertRaises((ValueError, psycopg.Error)),
        ):
            list(collect(self.store, None, self.day, [source["url"]], persist=True))
        self.store.db.rollback()
        self.assertEqual(self.store.all("SELECT * FROM opportunities"), [])
        state = self.store.one(
            "SELECT checked_at,frontier FROM sources WHERE url=%s", (source["url"],)
        )
        self.assertEqual(state, {"checked_at": None, "frontier": []})

    def test_timeout_delivers_six_and_two_then_defers_new_matches(self):
        # Use a real child and a real database connection. The stand-in collector
        # commits eight results and then stalls with an unfinished transaction.
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "committed"
            script = """
import os,time,sys
from pathlib import Path
from oppbot.store import Store
from oppbot.model import Listing
s=Store(os.environ['TEST_DATABASE_URL'],sys.argv[1])
from oppbot.profile import local_day
day=local_day()
for n in range(8):
    url=f'https://example.org/{n}'
    s.save(Listing(f'Opportunity {n}','Company',url,url,kind='internship' if n<6 else 'event'),day)
s.db.commit()
s.db.execute("UPDATE sources SET status='unfinished'")
Path(sys.argv[2]).touch()
time.sleep(60)
"""
            self.store.db.close()
            real_run = subprocess.run

            def start_worker(command, **opts):
                self.assertIn("collect", command)
                return real_run(
                    [sys.executable, "-c", script, self.schema, str(marker)], **opts
                )

            response = Mock(status_code=200)
            response.json.return_value = {"ok": True, "result": {"message_id": 123}}
            args = argparse.Namespace(
                command="daily", source=[], pages=1, output=folder
            )
            with (
                patch("oppbot.__main__.subprocess.run", side_effect=start_worker),
                patch("oppbot.__main__.COLLECTION_SECONDS", 2),
                patch(
                    "oppbot.__main__.Store",
                    lambda dsn, **kw: Store(dsn, self.schema, **kw),
                ),
                patch.dict(
                    os.environ,
                    DATABASE_URL=self.dsn,
                    MATCH_PROFILE="{}",
                    TELEGRAM_CHAT_ID="5",
                    DELIVERY_ENABLED="true",
                    TELEGRAM_BOT_TOKEN="test",
                ),
                patch("oppbot.delivery.requests.post", return_value=response) as send,
                redirect_stdout(StringIO()),
            ):
                self.assertEqual(run(args), 0)
            self.assertTrue(marker.exists())
            self.assertEqual(send.call_count, 2)
            self.store = Store(self.dsn, self.schema)
            self.assertEqual(
                self.store.one("SELECT count(*) AS n FROM deliveries")["n"], 8
            )
            self.assertFalse(
                self.store.one("SELECT 1 FROM sources WHERE status='unfinished'")
            )
            saved_day = self.store.one("SELECT day FROM digests LIMIT 1")["day"]
            existing = Listing(
                "Opportunity 0",
                "Company",
                "https://example.org/0",
                "https://example.org/0",
                kind="internship",
            )
            self.store.save(existing, saved_day)
            fresh = Listing(
                "Later internship",
                "Company",
                "https://example.org/new",
                "https://example.org/new",
                kind="internship",
            )
            self.store.save(fresh, saved_day)
            self.assertEqual(
                self.store.bundle(saved_day, "internship", False), (None, [])
            )
            _, tomorrow = self.store.bundle(
                saved_day + timedelta(days=1), "internship", False
            )
            self.assertEqual([item.title for item in tomorrow], ["Later internship"])
