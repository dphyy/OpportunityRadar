"""Run using TEST_DATABASE_URL. Each test owns an isolated, disposable schema."""

import os
import unittest
import uuid
from datetime import timedelta
from unittest.mock import Mock, patch

import psycopg
from psycopg import sql
from requests.exceptions import ReadTimeout
from oppbot.delivery import deliver, Payload
from oppbot.model import match
from oppbot.source_policy import REVIEWED
from oppbot.store import Store
from oppbot.engine import Scan, collect, discover
from tests.test_bot import DAY, role, SAMPLE


@patch("oppbot.model.configured", lambda: SAMPLE)
@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "TEST_DATABASE_URL is unset")
class StorageTests(unittest.TestCase):
    def setUp(self):
        self.admin = psycopg.connect(os.environ["TEST_DATABASE_URL"], autocommit=True)
        self.schema = "test_" + uuid.uuid4().hex
        self.admin.execute(
            sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema))
        )
        self.store = Store(os.environ["TEST_DATABASE_URL"], schema=self.schema)

    def tearDown(self):
        self.store.db.close()
        self.admin.execute(
            sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema))
        )
        self.admin.close()

    def insert(self, **kwargs):
        item = match(role(**kwargs), "finance", DAY)
        return self.store.save(item, DAY)

    def test_equal_deadlines_rotate_employers_without_dropping_roles_or_changing_retries(
        self,
    ):
        for letter, company, deadline in (
            ("A", "Finch", ""),
            ("B", "FINCH", ""),
            ("C", "Studio", ""),
            ("D", "Finch", "2031-01-31"),
            ("E", "Finch", "2031-01-31"),
        ):
            url = f"https://example.org/jobs/{letter}"
            self.insert(
                title=f"{letter} Data Engineering Intern",
                url=url,
                source=url,
                company=company,
                deadline=deadline,
            )
        with patch.dict(os.environ, DELIVERY_ENABLED="true"):
            for preview in (True, False, False):
                _, items = self.store.bundle(DAY, "internship", preview)
                self.assertEqual("".join(i.title[0] for i in items), "DEACB")

    def test_duplicate_discovery_links_keep_first_label_and_parent(self):
        source = self.store.one("SELECT * FROM sources WHERE cadence='daily' LIMIT 1")
        scan = Scan(source, readable=1, pages=1)
        scan.candidates = [
            ("https://sg.jobsdb.com/", "Careers"),
            ("https://sg.jobsdb.com/", "Apply"),
            ("https://sg.indeed.com/", "Calendar"),
        ]
        with patch("oppbot.engine.parallel_scan", return_value=[scan]):
            for _ in range(2):
                list(collect(self.store, None, DAY, selected=[source["url"]]))
        rows = self.store.all("SELECT label,parent FROM candidates ORDER BY url")
        self.assertEqual(
            [(r["label"], r["parent"]) for r in rows],
            [("Calendar", source["url"]), ("Careers", source["url"])],
        )

    def test_selected_root_replaces_discovered_trailing_slash_variant(self):
        from oppbot.source_policy import sync_registry

        root = "https://www.internsg.com/jobs/"
        self.store.db.execute(
            """INSERT INTO sources(url,publisher,purpose,discovered_from)
               VALUES(%s,'Index','portal','https://example.org')""",
            (root.rstrip("/"),),
        )
        sync_registry(self.store)
        self.assertEqual(
            self.store.all(
                "SELECT url FROM sources WHERE url=ANY(%s) AND cadence<>'retired'",
                ([root, root.rstrip("/")],),
            ),
            [{"url": root}],
        )

    @patch.dict(
        os.environ,
        PROFILE_SOURCE="environment",
        MATCH_PROFILE='{"version":2,"frequency":"daily"}',
        DELIVERY_ENABLED="true",
    )
    def test_multiple_sources_one_delivery_distinct_intake(self):
        self.insert(req="123", official=True)
        self.insert(
            req="123", url="https://portal.example/1", source="https://portal.example/1"
        )
        self.insert(url="https://jobs.example/ad", source="https://jobs.example/ad")
        bid, items = self.store.bundle(DAY, "internship", True)
        self.assertIsNone(bid)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].url, "https://finch.example/jobs/1")
        self.assertEqual(self.store.all("SELECT * FROM deliveries"), [])
        bid, items = self.store.bundle(DAY, "internship", False)
        response = Mock(status_code=200)
        response.json.return_value = {"ok": True, "result": {"message_id": 443}}
        with patch("oppbot.delivery.requests.post", return_value=response) as post:
            self.assertEqual(
                deliver(
                    self.store, bid, "internship", DAY, Payload("hello"), "token", "1"
                ),
                "sent",
            )
            self.assertEqual(self.store.bundle(DAY, "internship", False), (None, []))
            post.assert_called_once()
        self.insert(req="123", deadline="2031-01-01")
        self.insert(req="123", description="Aug-Dec 2031")
        _, new = self.store.bundle(DAY + timedelta(days=1), "internship", False)
        self.assertEqual([i.intake for i in new], ["Aug-Dec 2031"])

    @patch.dict(
        os.environ,
        PROFILE_SOURCE="environment",
        MATCH_PROFILE='{"version":2,"frequency":"daily"}',
        DELIVERY_ENABLED="true",
    )
    def test_ambiguous_send_is_never_repeated(self):
        self.insert()
        bid, _ = self.store.bundle(DAY, "internship", False)
        with patch("oppbot.delivery.requests.post", side_effect=ReadTimeout()):
            self.assertEqual(
                deliver(
                    self.store, bid, "internship", DAY, Payload("text"), "tok", "1"
                ),
                "review",
            )
        self.store.recover(DAY + timedelta(days=1))
        self.assertEqual(
            self.store.bundle(DAY + timedelta(days=1), "internship", False), (None, [])
        )

    @patch.dict(
        os.environ,
        PROFILE_SOURCE="environment",
        MATCH_PROFILE='{"version":2,"frequency":"daily"}',
        DELIVERY_ENABLED="true",
    )
    def test_rejected_send_is_recoverable(self):
        self.insert()
        bid, _ = self.store.bundle(DAY, "internship", False)
        res = Mock(status_code=429)
        res.json.return_value = {"ok": False}
        with patch("oppbot.delivery.requests.post", return_value=res):
            self.assertEqual(
                deliver(
                    self.store, bid, "internship", DAY, Payload("text"), "tok", "1"
                ),
                "reserved",
            )
        self.assertEqual(self.store.bundle(DAY, "internship", False)[0], bid)

    def test_old_reserved_batch_and_empty_day(self):
        self.assertEqual(self.store.bundle(DAY, "event", False), (None, []))
        self.insert()
        self.store.bundle(DAY, "internship", False)
        self.store.recover(DAY + timedelta(days=1))
        self.assertEqual(
            len(self.store.pending(DAY + timedelta(days=1), "internship")), 1
        )

    def test_weaker_cross_post_links_aliases_without_replacing_a_rules_match(self):
        original = role(kind="internship", source="", intake="")
        oid = self.store.save(original, DAY)
        for option in ("semantic_only", "sample_only"):
            url = "https://example.org/" + option
            copy = role(kind="internship", source=original.url, url=url, intake="")
            self.assertEqual(self.store.save(copy, DAY, **{option: True}), oid)
            copy.source = ""
            self.assertEqual(self.store.save(copy, DAY, **{option: True}), oid)
        _, items = self.store.bundle(DAY, "internship", True)
        self.assertEqual(items, [original])

    @patch.dict(os.environ, FEEDBACK_ENABLED="true", SEMANTIC_MODE="personalised")
    def test_requalified_listing_does_not_keep_old_profile_rank_or_filter(self):
        oid = self.insert()
        self.store.db.execute(
            """UPDATE opportunities SET selection=jsonb_build_object(
            'day',%s::text,'reason','filtered'), ranked_on=%s, relevance=0.95
            WHERE id=%s""",
            (DAY, DAY, oid),
        )
        self.assertFalse(self.store.pending(DAY, "internship"))
        with patch.dict(os.environ, MATCH_PROFILE='{"interests":["engineering"]}'):
            self.assertEqual(self.insert(), oid)
            self.assertEqual(len(self.store.pending(DAY, "internship")), 1)
            self.assertTrue(
                self.store.one(
                    """SELECT selection IS NULL AND ranked_on IS NULL
                       AND relevance IS NULL AS cleared FROM opportunities WHERE id=%s""",
                    (oid,),
                )["cleared"]
            )

    def test_profile_change_rebuilds_unsent_same_day_batch_only(self):
        self.insert()
        previous, _ = self.store.bundle(DAY, "internship", False)
        with patch.dict(os.environ, MATCH_PROFILE='{"interests":["science"]}'):
            self.store.recover(DAY, preview=True)
            self.assertEqual(self.store.bundle(DAY, "internship", True), (None, []))
            self.store.db.rollback()
            self.assertEqual(
                self.store.one("SELECT id FROM digests WHERE state='reserved'")["id"],
                previous,
            )
            self.store.recover(DAY)
            self.insert(
                title="Data Science Intern",
                url="https://example.org/new",
                source="https://example.org/new",
            )
            fresh, items = self.store.bundle(DAY, "internship", False)
            self.assertNotEqual(previous, fresh)
            self.assertEqual([i.title for i in items], ["Data Science Intern"])
            self.store.db.execute(
                "UPDATE digests SET state='sent' WHERE id=%s", (fresh,)
            )
        self.store.recover(DAY)
        self.assertEqual(self.store.bundle(DAY, "internship", False), (None, []))

    def test_legacy_sources_and_candidates_cannot_bypass_review(self):
        old = "https://firm.example/careers"
        parent = "https://frontend.startupsg.gov.sg/directory"
        self.store.db.execute(
            "INSERT INTO sources(url,publisher,purpose) VALUES(%s,'Jobs','portal')",
            (old,),
        )
        self.store.db.execute(
            "INSERT INTO candidates(url,parent,label) VALUES(%s,%s,'Job board')",
            (old, parent),
        )
        self.store.db.commit()
        self.store.db.close()
        self.store = Store(os.environ["TEST_DATABASE_URL"], schema=self.schema)
        self.assertEqual(
            self.store.one("SELECT cadence FROM sources WHERE url=%s", (old,))[
                "cadence"
            ],
            "retired",
        )
        web = Mock()
        self.assertEqual(list(collect(self.store, web, DAY, selected=[old])), [])
        self.assertEqual(list(discover(self.store, web, DAY)), [])
        web.read.assert_not_called()
        self.assertEqual(
            self.store.one("SELECT attempts FROM discovery_runs")["attempts"], 0
        )

    def test_candidate_filter_and_promotion(self):
        parent = self.store.one("SELECT * FROM sources WHERE purpose='portal'")
        approved = "https://sg.indeed.com/"
        scan = Scan(
            parent,
            readable=1,
            pages=1,
            candidates=[
                ("https://firm.example/careers", "General jobs"),
                (approved, "Job board"),
            ],
        )
        with patch("oppbot.engine.parallel_scan", return_value=[scan]):
            list(collect(self.store, None, DAY, selected=[parent["url"]]))
        self.assertEqual(
            self.store.all("SELECT url FROM candidates"), [{"url": approved}]
        )
        with patch(
            "oppbot.engine.validate",
            return_value=(approved, "Indeed Singapore", "portal"),
        ):
            list(discover(self.store, None, DAY))
        self.assertEqual(
            self.store.one(
                "SELECT cadence, purpose FROM sources WHERE url=%s", (approved,)
            ),
            {"cadence": "weekly", "purpose": "portal"},
        )

    def test_weekly_discovery_budget_survives_reruns(self):
        parent = self.store.one(
            "SELECT url FROM sources WHERE purpose='portal' LIMIT 1"
        )["url"]
        self.enterContext(
            patch.dict(
                REVIEWED,
                {
                    f"https://portal{n}.example/jobs": ("Finch", "portal")
                    for n in range(15)
                },
            )
        )
        for n in range(15):
            self.store.db.execute(
                "INSERT INTO candidates(url,parent,label) VALUES(%s,%s,%s)",
                (f"https://portal{n}.example/jobs", parent, "Job portal"),
            )
        with patch(
            "oppbot.engine.validate",
            side_effect=lambda c, _: (c["url"], "Finch", "portal"),
        ):
            self.assertEqual(len(list(discover(self.store, None, DAY))), 10)
            self.assertEqual(list(discover(self.store, None, DAY)), [])
        self.assertEqual(
            self.store.one(
                "SELECT count(*) AS n FROM sources WHERE discovered_from=%s", (parent,)
            )["n"],
            10,
        )

    @patch.dict(os.environ, SEMANTIC_MODE="shadow")
    @patch("oppbot.semantic.interests", return_value=["private test topic"])
    def test_shadow_hybrid_cache_ranking_and_rollback_switch(self, _):
        import time
        from oppbot.semantic import review

        a = role(
            title="Analytics Intern",
            kind="internship",
            url="https://example.org/a",
            source="",
            intake="Summer",
            deadline="2031-02-01",
        )
        b = role(
            title="Z Markets Intern",
            kind="internship",
            url="https://example.org/b",
            source="",
            intake="Summer",
            deadline=a.deadline,
            description="Price options",
        )
        early = role(
            title="Early Intern",
            kind="internship",
            url="https://example.org/c",
            source="",
            deadline="2031-01-01",
        )
        self.store.save(a, DAY)
        self.store.save(early, DAY)
        rows = [(a, True), (b, False)]

        def check():
            return review(self.store, rows, DAY, time.monotonic() + 60)

        def titles():
            return [r["data"]["title"] for r in self.store.pending(DAY, "internship")]

        with patch("oppbot.semantic.worker", return_value=([0.1, 0.9], [0])) as infer:
            lines = check()
            self.assertIn("semantic-only | 1 records | 1 employers", lines)
            self.assertNotIn("private test topic", " ".join(lines))
            self.assertEqual(titles(), [early.title, a.title])
            infer.assert_called_once()
        with (
            patch.dict(os.environ, SEMANTIC_MODE="hybrid"),
            patch("oppbot.semantic.worker", return_value=([], [0])) as infer,
        ):
            self.assertIn("2/2 cached", check()[0])
            self.assertEqual(infer.call_args.args[1], [])
            self.assertEqual(titles(), [early.title, b.title, a.title])
            check()
            self.assertEqual(len(titles()), 3)
        self.assertEqual(titles(), [early.title, a.title])
        with patch.dict(os.environ, SEMANTIC_MODE="hybrid"):
            bid, items = self.store.bundle(DAY, "internship", False)
            self.assertEqual([i.title for i in items], [early.title, b.title, a.title])
            self.assertEqual(self.store.bundle(DAY, "internship", False), (bid, items))

    @patch.dict(os.environ, SEMANTIC_MODE="hybrid")
    def test_optional_inference_failure_keeps_saved_matches(self):
        import time
        from oppbot.semantic import review

        self.insert()
        with (
            patch("oppbot.semantic.interests", return_value=["private"]),
            patch("oppbot.semantic.worker", side_effect=TimeoutError("private")),
        ):
            lines = review(self.store, [(role(), False)], DAY, time.monotonic() + 60)
        self.assertEqual(lines, ["Relevance | rules fallback | TimeoutError"])
        self.assertEqual(len(self.store.pending(DAY, "internship")), 1)

    def add_adapter_fixtures(self, campus, official):
        # Exercise legacy adapter state transitions against mock pages only.
        self.enterContext(patch("oppbot.engine.reviewed", return_value=True))
        self.enterContext(patch("oppbot.engine.listing_page", return_value=True))
        for url, purpose in ((campus, "campus"), (official, "seasonal")):
            self.store.db.execute(
                "INSERT INTO sources(url,publisher,purpose) VALUES(%s,'Fixture',%s)",
                (url, purpose),
            )

    def test_reopen_replay_cross_post_and_new_edition(self):
        from tests.test_recruiting import announcement

        source = (
            "https://nus.edu.sg/cfg/events/details/7b0e2255385fd31708fef19decbdf53b"
        )
        official = "https://www.goldmansachs.com/careers/students/programs-and-internships/asia-pacific/asia-possibilities-series"
        self.add_adapter_fixtures(source, official)
        web = Mock()

        def check(status, year="2031", url=source):
            body = announcement(status).replace("2031", year)
            web.read.return_value = (url, body, "text/html")
            return list(collect(self.store, web, DAY, selected=[url]))[0][2]

        check("Applications are closed")
        self.assertFalse(self.store.pending(DAY, "event"))
        self.assertIn("reopened", check("Applications have reopened"))
        check("Applications have reopened", url=official)
        self.assertEqual(len(self.store.pending(DAY, "event")), 1)
        check("Registration is closed")
        self.assertFalse(self.store.pending(DAY, "event"))
        check("Applications are now open")
        self.store.bundle(DAY, "event", False)
        check("Applications are now open")
        self.assertFalse(self.store.pending(DAY, "event"))
        check("Applications are now open", "2032", url=official)
        self.assertEqual(len(self.store.pending(DAY, "event")), 1)
        self.assertEqual(self.store.one("SELECT count(*) n FROM deliveries")["n"], 1)

    def test_workday_interrupted_detail_and_recovery(self):
        from datetime import datetime, timezone
        from oppbot.web import Deferred
        from tests.test_recruiting import VISA, announcement

        url = "https://www.visa.com.sg/careers.html"
        campus = "https://www.nus.edu.sg/cfg/events/details/4368"
        self.add_adapter_fixtures(campus, url)
        detail = VISA.rsplit("/", 1)[0] + "/job/Singapore/test"
        xml = f"<urlset><url><loc>{detail}</loc></url></urlset>"
        web = Mock()
        until = datetime.now(timezone.utc) + timedelta(hours=2)

        def read(link):
            if link == detail:
                raise Deferred(until)
            if link == campus:
                return (
                    link,
                    announcement(
                        "Register by 10 April 2031", "Visa Fintech Foundations"
                    ),
                    "text/html",
                )
            return link, xml, "application/xml"

        web.read.side_effect = read
        self.store.db.execute(
            "UPDATE sources SET success_at=now()-interval '1 day' WHERE url=%s", (url,)
        )

        def row():
            return self.store.one("SELECT * FROM sources WHERE url=%s", (url,))

        previous = row()["success_at"]
        list(collect(self.store, web, DAY, selected=[url, campus]))
        self.assertEqual(row()["frontier"], [detail])
        self.assertNotIn(detail, row()["visited"])
        self.assertEqual(row()["success_at"], previous)
        self.assertIn("stale", row()["detail"])
        self.assertEqual(len(self.store.pending(DAY, "event")), 1)
        web.read.reset_mock()
        list(collect(self.store, web, DAY, selected=[url]))
        web.read.assert_not_called()
        self.store.db.execute(
            "UPDATE sources SET retry_at=now()-interval '1 minute' WHERE url=%s", (url,)
        )
        web.read.side_effect = None
        web.read.return_value = (
            detail,
            '<script type="application/ld+json">{"@type":"JobPosting","title":"Data Science Intern"}</script>',
            "text/html",
        )
        list(collect(self.store, web, DAY, selected=[url]))
        web.read.assert_called_once_with(detail)
        self.assertFalse(row()["frontier"])
        self.assertIsNone(row()["retry_at"])
        self.assertGreater(row()["success_at"], previous)

    @patch.dict(os.environ, FEEDBACK_ENABLED="true")
    def test_private_ratings_belong_to_sent_snapshots(self):
        from oppbot.delivery import render, length
        from oppbot.feedback import keyboard
        from io import BytesIO
        from pypdf import PdfReader

        for n in range(2):
            self.insert(
                req=str(n),
                url=f"https://jobs.example/{n}",
                source=f"https://jobs.example/{n}",
                title=f"Data Science Intern {n}",
            )
        bid, items = self.store.bundle(DAY, "internship", False)
        tokens = self.store.tokens(bid)
        self.assertEqual(len(tokens), 2)
        self.assertEqual(self.store.bundle(DAY, "internship", False)[1], items)
        self.assertIn("#2 ", render("internship", items, DAY, True).text)
        payload = render("internship", items * 35, DAY, True)
        self.assertLessEqual(length(payload.text), 1024)
        self.assertIn(
            "#70 ",
            " ".join(
                page.extract_text() for page in PdfReader(BytesIO(payload.pdf)).pages
            ),
        )
        self.assertEqual(
            keyboard(tokens)["inline_keyboard"][0][1]["callback_data"],
            "p." + str(tokens[1]),
        )

        def rate(n, action, mid=17):
            return self.store.all(
                "SELECT * FROM record_rating(%s,%s,%s,%s)", (mid, tokens[1], n, action)
            )

        self.assertFalse(rate(1, "y"))
        self.store.db.execute(
            "UPDATE digests SET state='sent',message_id=17 WHERE id=%s", (bid,)
        )
        self.assertFalse(rate(2, "n", 18))
        self.assertEqual([r["verdict"] for r in rate(3, "y")], [None, True])
        self.assertTrue(rate(3, "n")[1]["verdict"])
        self.assertFalse(rate(5, "n")[1]["verdict"])
        self.assertFalse(rate(4, "y")[1]["verdict"])
        self.assertIsNone(rate(6, "c")[1]["verdict"])
        self.assertEqual(self.store.bundle(DAY, "internship", False), (None, []))

    @patch.dict(
        os.environ, FEEDBACK_ENABLED="true", SEMANTIC_MODE="shadow", MATCH_PROFILE="{}"
    )
    def test_weekly_shadow_promotion_and_rollback(self):
        import time
        from oppbot.train import weekly, rollback
        from oppbot.policy import active
        from tests.test_learning import sample
        from psycopg.types.json import Jsonb

        rows = sample(100)

        def add(chunk):
            for row in chunk:
                n = row["id"]
                item = match(
                    role(
                        req=str(n),
                        title=f"Data Science Intern {n}",
                        url=f"https://example.org/{n}",
                        source=f"https://example.org/{n}",
                    ),
                    "finance",
                    DAY,
                )
                oid = self.store.save(item, row["day"])
                bid = self.store.one(
                    """INSERT INTO digests(day,kind,state) VALUES(%s,'internship','sent')
                    ON CONFLICT(day,kind) DO UPDATE SET state='sent' RETURNING id""",
                    (row["day"],),
                )["id"]
                self.store.db.execute(
                    "INSERT INTO deliveries VALUES(%s,%s,%s)",
                    (oid, bid, Jsonb(item.record())),
                )
                self.store.db.execute(
                    """INSERT INTO ratings(opportunity,position,interested,changed_at,policy)
                     VALUES(%s,%s,%s,%s,%s)""",
                    (
                        oid,
                        n + 1,
                        row["label"],
                        row["rated"],
                        Jsonb(
                            dict(
                                rule=row["rule"],
                                reason=row["reason"],
                                probability=row["p"],
                            )
                        ),
                    ),
                )

        def run(offset):
            return weekly(
                self.store,
                "internship",
                DAY + timedelta(days=offset),
                time.monotonic() + 15,
            )

        def vectors(items, timeout):
            return [rows[int(item.req)]["x"] for item in items]

        with patch("oppbot.train.features", side_effect=vectors):
            add(rows[:70])
            self.assertEqual(run(7)["decision"], "await independent confirmation")
            self.assertEqual(run(7)["decision"], "already evaluated")
            self.assertIsNone(active(self.store, "internship"))
            add(rows[70:])
            self.assertEqual(run(14)["decision"], "promote rank")
            self.assertIsNotNone(active(self.store, "internship"))
            self.assertIsNone(active(self.store, "event"))
            rollback(self.store, "internship")
            self.assertIsNone(active(self.store, "internship"))

    @patch.dict(
        os.environ, FEEDBACK_ENABLED="true", SEMANTIC_MODE="shadow", MATCH_PROFILE="{}"
    )
    def test_audit_sample_rerun_failure_and_off_switch(self):
        import time
        from oppbot.policy import plan

        data = [(match(role(), "finance", DAY), True)]
        self.store.save(data[0][0], DAY)
        for i in range(5):
            other = role(
                title=f"Operations Intern {i}",
                kind="internship",
                url=f"https://example.org/{i}",
                source=f"https://example.org/{i}",
            )
            data.append((other, False))
        with patch("oppbot.policy.features", side_effect=TimeoutError):
            self.assertIn(
                "fallback", str(plan(self.store, data, DAY, time.monotonic() + 60))
            )
        self.assertEqual(len(self.store.pending(DAY, "internship")), 1)
        with patch("oppbot.policy.features", return_value=[[0.0] * 385] * len(data)):
            self.assertIn(
                "evaluated", str(plan(self.store, data, DAY, time.monotonic() + 60))
            )
        rows = self.store.pending(DAY, "internship")
        self.assertEqual(len(rows), 2)
        self.assertIn("Random sample", str(rows))
        with patch.dict(os.environ, FEEDBACK_ENABLED="false"):
            self.assertEqual(len(self.store.pending(DAY, "internship")), 1)
        self.store.bundle(DAY, "internship", False)
        self.assertFalse(plan(self.store, data, DAY, time.monotonic() + 60))

    def test_profile_storage_and_pending_isolation(self):
        from oppbot.profile import load_profile, save_profile, Profile

        self.assertIsNone(load_profile(self.store.db))
        data = {"version": 2, "skills": ["writing"], "timezone": "Asia/Singapore"}
        save_profile(self.store.db, data)
        self.assertEqual(load_profile(self.store.db), Profile.parse(data))
        with self.assertRaises(ValueError):
            save_profile(self.store.db, {"version": 99})
        self.insert()
        self.assertTrue(self.store.pending(DAY, "internship"))
        with patch.dict(os.environ, MATCH_PROFILE='{"keywords":["photography"]}'):
            self.assertFalse(self.store.pending(DAY, "internship"))

    def test_same_singapore_day_across_utc_midnight_has_one_receipt(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        zone = ZoneInfo("Asia/Singapore")
        first, second = [
            datetime.fromisoformat(stamp + "+00:00").astimezone(zone)
            for stamp in ("2031-11-01T23:30", "2031-11-02T00:30")
        ]
        self.assertEqual(first.date(), second.date())
        self.store.save(role(kind="internship"), first.date())
        bid, items = self.store.bundle(first.date(), "internship", False)
        self.assertEqual(len(items), 1)
        self.store.db.execute("UPDATE digests SET state='sent' WHERE id=%s", (bid,))
        self.store.save(
            role(
                kind="internship",
                url="https://example.org/other",
                title="Other Intern",
                source="https://example.org/other",
            ),
            second.date(),
        )
        self.assertEqual(
            self.store.bundle(second.date(), "internship", False), (None, [])
        )
