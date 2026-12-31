import json
import os
import unittest
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import urlparse, parse_qs
from oppbot.delivery import deliver, render, length
from oppbot.feedback import app_base
from tests.test_bot import DAY


class AppTest(unittest.TestCase):
    def test_requires_https(self):
        for url in (
            "",
            "https://user:pass@example.org",
            "http://example.org",
            "https://example.org?query=1",
        ):
            with patch.dict(os.environ, MINI_APP_URL=url):
                self.assertFalse(app_base())

    @unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Postgres disabled")
    def test_delivery_forms_and_snapshot_positions(self):
        from tests.test_bot import SAMPLE
        from tests.test_store import StorageTests as Base

        case = Base()
        case.setUp()
        self.addCleanup(case.tearDown)
        store = case.store
        with (
            patch("oppbot.model.configured", lambda: SAMPLE),
            patch.dict(
                os.environ,
                MINI_APP_URL="https://app.example.org",
                PROFILE_SOURCE="environment",
                MATCH_PROFILE='{"version":2,"frequency":"daily"}',
                DELIVERY_ENABLED="true",
                FEEDBACK_ENABLED="true",
            ),
        ):
            for count in (1, 75):
                day = DAY + timedelta(days=int(count > 1))
                for n in range(count):
                    uid = f"{count}-{n}"
                    url = f"https://jobs.example/{uid}"
                    case.insert(
                        req=uid,
                        source=url,
                        url=url,
                        title="Data Science Intern " + uid,
                        deadline=(DAY + timedelta(days=2)).isoformat(),
                    )
                bid, items = store.bundle(day, "internship", False)
                self.assertEqual(count, len(items))
                payload = render("internship", items, day)
                self.assertEqual(bool(payload.pdf), count > 1)
                compact = render("internship", items, day, summary=True, reminders=1)
                self.assertTrue(compact.pdf)
                self.assertLessEqual(length(compact.text), 1024)
                self.assertIn(f"{count} new", compact.text)
                with patch("oppbot.delivery.requests.post") as post:
                    post.return_value.status_code = 200
                    post.return_value.json.return_value = {
                        "ok": True,
                        "result": {"message_id": count},
                    }
                    self.assertEqual(
                        deliver(store, bid, "internship", day, payload, "sample", "5"),
                        "sent",
                    )
                args = post.call_args.kwargs
                markup = (
                    json.loads(args["data"]["reply_markup"])
                    if payload.pdf
                    else args["json"]["reply_markup"]
                )
                key = parse_qs(
                    urlparse(markup["inline_keyboard"][0][0]["web_app"]["url"]).query
                )["batch"][0]
                rows = store.all(
                    "SELECT display_pos,snapshot FROM deliveries v JOIN digests d ON d.id=v.digest WHERE d.batch_key=%s AND state='sent' ORDER BY display_pos",
                    (key,),
                )
                self.assertEqual(
                    [r["snapshot"] for r in rows], [i.record() for i in items]
                )
                self.assertEqual(store.bundle(day, "internship", False), (None, []))
                self.assertEqual(len(markup["inline_keyboard"]), 3)
                self.assertEqual(post.call_count, 1)
            store.db.execute("UPDATE deliveries SET saved=true")
            self.assertEqual(store.reminders(DAY, "internship"), 76)
            store.db.execute("UPDATE deliveries SET tracking='applied'")
            self.assertEqual(store.reminders(DAY, "internship"), 0)

    @unittest.skipUnless(
        os.getenv("TEST_DATABASE_URL") and os.getenv("DENO_BIN"),
        "Optional Deno integration",
    )
    def test_api_roundtrip(self):
        import subprocess
        from tests.test_store import StorageTests as Base
        from tests.test_bot import SAMPLE

        case = Base()
        case.setUp()
        self.addCleanup(case.tearDown)
        with (
            patch("oppbot.model.configured", lambda: SAMPLE),
            patch.dict(os.environ, FEEDBACK_ENABLED="true"),
        ):
            for i in range(121):
                url = f"https://example.org/{i}"
                case.insert(
                    title=f"Data Science Intern {i}", req=str(i), source=url, url=url
                )
            store = case.store
            store.bundle(DAY, "internship", False)
            store.db.execute(
                "UPDATE digests SET state='sent',message_id=10,rating_buttons=true,owner_hash='owner'"
            )
            # Simulate the collector exiting before owner settings may change.
            store.db.execute("SELECT pg_advisory_unlock(hashtext('sg-opportunity-bot'))")
            store.db.commit()
            subprocess.run(
                [
                    os.environ["DENO_BIN"],
                    "run",
                    "--no-lock",
                    "--allow-read",
                    "--allow-write",
                    "--allow-env",
                    "--allow-net",
                    "tests/miniapp_database.mjs",
                    case.schema,
                ],
                env={
                    k: os.environ[k]
                    for k in ["TEST_DATABASE_URL", "PATH", "USER", "DENO_DIR", "HOME"]
                    if k in os.environ
                },
                check=True,
            )
