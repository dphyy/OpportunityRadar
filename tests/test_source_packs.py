"""Offline checks for catalogue selection, approval and source lifecycle."""

from datetime import date
from unittest.mock import Mock, patch
import json
import os
import unittest
import uuid

import psycopg
from psycopg import sql

from oppbot.engine import Scan, collect, discover, scan
from oppbot.profile import Profile
from oppbot.source_catalog import PACKS, pack_rows
from oppbot.source_policy import active_seeds, reviewed, SEEDS
from oppbot.store import Store
from oppbot.web import Web, FetchError, PublicHTTPS, public_address
import requests

DAY = date(2030, 1, 1)
CUSTOM = "https://board.example/jobs"


def profile(packs, custom=()):
    return patch.dict(
        os.environ,
        PROFILE_SOURCE="environment",
        MATCH_PROFILE=json.dumps(dict(source_packs=packs, custom_sources=custom)),
    )


class CatalogTests(unittest.TestCase):
    def test_singapore_manifest_and_unique_roots(self):
        self.assertCountEqual(
            [(row["publisher"], row["purpose"]) for row in SEEDS],
            [
                ("INTERNSG", "portal"),
                ("Wellfound", "portal"),
                ("Luma Singapore", "calendar"),
                ("Meetup Singapore", "calendar"),
            ],
        )
        all_rows = pack_rows(tuple(PACKS))
        self.assertEqual(len(all_rows), len({r["url"] for r in all_rows}))

    def test_optional_pack_job_extraction(self):
        for pack in sorted(set(PACKS) - {"singapore", "nus"}):
            with self.subTest(pack=pack), profile([pack]):
                for entry in active_seeds().values():
                    root = entry["url"]
                    web = Mock()
                    job = dict(
                        title="Design Intern",
                        jobLocation={"address": {"addressLocality": "Singapore"}},
                        hiringOrganization={"name": "Example"},
                        url=root.rstrip("/") + "/job/123",
                    )
                    if "jobs.lever.co" in root:
                        endpoint = "https://api.lever.co/v0/postings/csit?mode=json&limit=100&skip=0"
                        rows = [
                            dict(
                                text=t,
                                categories={"location": "Singapore"},
                                hostedUrl=job["url"] + str(i),
                            )
                            for i, t in enumerate(["Design Intern", "Designer"])
                        ]
                        web.read.return_value = (
                            endpoint,
                            json.dumps(rows),
                            "application/json",
                        )
                    elif "greenhouse.io" in root:
                        endpoint = (
                            "https://boards-api.greenhouse.io/v1/boards/"
                            + root.split("/")[-1]
                            + "/jobs?content=true"
                        )
                        rows = [
                            dict(
                                title=t,
                                location={"name": "Singapore"},
                                absolute_url=job["url"] + str(i),
                            )
                            for i, t in enumerate(["Design Intern", "Designer"])
                        ]
                        web.read.return_value = (
                            endpoint,
                            json.dumps({"jobs": rows}),
                            "application/json",
                        )
                    else:
                        job["@type"] = "JobPosting"
                        web.read.return_value = (
                            root,
                            '<script type="application/ld+json">'
                            + json.dumps(job)
                            + "</script>",
                            "text/html",
                        )
                    self.assertEqual(
                        [i.title for i in scan(entry, web, DAY, pages=1).found],
                        ["Design Intern"],
                    )

    def test_omitted_packs_use_only_general_singapore_sources(self):
        self.assertEqual(
            set(PACKS), {"singapore", "nus", "technology", "finance", "healthcare"}
        )
        for data in (
            {},
            {"version": 2},
            {"version": 2, "source_packs": None},
            {"university": "NUS"},
        ):
            with (
                self.subTest(data=data),
                patch.dict(os.environ, MATCH_PROFILE=json.dumps(data)),
            ):
                self.assertEqual(
                    {r["publisher"] for r in active_seeds().values()},
                    {"INTERNSG", "Wellfound", "Meetup Singapore", "Luma Singapore"},
                )
                self.assertIsNone(reviewed("https://www.nus.edu.sg/cfg/events"))
        with patch.dict(
            os.environ,
            MATCH_PROFILE=json.dumps(dict(version=2, custom_sources=[CUSTOM])),
        ):
            self.assertEqual(len(active_seeds()), len(SEEDS) + 1)
            self.assertIn(CUSTOM, active_seeds())

    def test_general_internship_portal_needs_no_campus_or_industry_pack(self):
        config = dict(
            version=2,
            source_packs=["singapore"],
            source_groups=["portal"],
            interests=["graphic design"],
        )
        with patch.dict(os.environ, MATCH_PROFILE=json.dumps(config)):
            entry = active_seeds()["https://www.internsg.com/jobs"]
            job = {
                "@type": "JobPosting",
                "title": "Graphic Design Intern",
                "jobLocation": {"address": {"addressLocality": "Singapore"}},
                "hiringOrganization": {"name": "Studio"},
                "url": "https://www.internsg.com/job/123",
            }
            web = Mock()
            web.read.return_value = (
                entry["url"],
                '<script type="application/ld+json">' + json.dumps(job) + "</script>",
                "text/html",
            )
            self.assertEqual(
                [i.title for i in scan(entry, web, DAY, pages=1).found],
                ["Graphic Design Intern"],
            )
            self.assertIsNone(reviewed("https://www.nus.edu.sg/cfg/events"))
            self.assertIsNone(reviewed("https://job-boards.greenhouse.io/point72"))

    def test_campus_pack_can_follow_only_dated_nus_hackers_events(self):
        root = "https://www.nushackers.org/"
        post = root + "2030/01/friday-hacks-500"
        with profile(["nus"]):
            entry = active_seeds()[root]
            web = Mock()
            web.read.side_effect = [
                (
                    root,
                    '<a href="/2030/01/friday-hacks-500/">Talk</a>'
                    '<a href="/2030/01/friday-hacks-500/signup">Join</a>',
                    "text/html",
                ),
                (
                    post,
                    "<article><h1>Friday Hacks</h1>Date: January 12, 2030</article>",
                    "text/html",
                ),
            ]
            result = scan(entry, web, DAY, pages=3)
            self.assertFalse(result.errors)
            self.assertEqual([i.title for i in result.found], ["Friday Hacks"])
            self.assertEqual(web.read.call_count, 2)

    def test_no_inherited_packs(self):
        with profile([]):
            self.assertFalse(active_seeds())
            self.assertIsNone(reviewed("https://sg.indeed.com/"))
        with profile(["singapore"]):
            self.assertIsNone(reviewed("https://www.nus.edu.sg/cfg/events"))
            self.assertIsNotNone(reviewed("https://sg.indeed.com/"))
        with profile(["finance", "technology"]):
            self.assertEqual(len(active_seeds()), 4)
            self.assertFalse(reviewed(CUSTOM))

    def test_reject_unsafe_or_ambiguous_profile_sources(self):
        for url in (
            "http://jobs.example",
            "https://localhost",
            "https://127.0.0.1",
            "https://foo.internal",
            "https://jobs.example/?key=123",
            "https://user@jobs.example",
            "https://jobs.example:9090",
            "https://jobs.example/../internal",
            "https://jobs.example/%2e%2e",
            "https://jobs.example/#token",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                Profile.parse(dict(custom_sources=[url]))
        with self.assertRaises(ValueError):
            Profile.parse(dict(source_packs=["not-a-pack"]))
        with self.assertRaises(ValueError):
            Profile.parse(dict(custom_sources=[CUSTOM, CUSTOM + "/"]))

    def test_direct_https_preserves_publisher_identity(self):
        adapter = PublicHTTPS("8.8.8.8")
        req = requests.Request("GET", CUSTOM).prepare()
        pool = adapter.get_connection_with_tls_context(req, verify=True)
        self.assertEqual(pool.host, "8.8.8.8")
        self.assertEqual(pool.assert_hostname, "board.example")
        self.assertEqual(req.headers["Host"], "board.example")
        adapter.close()
        for ip in ("224.0.0.1", "::1", "::ffff:127.0.0.1", "169.254.1.1", "ff02::1"):
            self.assertFalse(public_address((0, 0, 0, "", (ip, 443))))

    def test_private_destinations_and_mixed_dns(self):
        ips = [(0, 0, 0, "", (ip, 443)) for ip in ("8.8.8.8", "127.0.0.1")]
        with (
            profile([], [CUSTOM]),
            patch("oppbot.web.socket.getaddrinfo", return_value=ips),
            patch("oppbot.web.requests.get") as get,
            self.assertRaises(FetchError),
        ):
            Web().read(CUSTOM)
        get.assert_not_called()

    def test_board_continues_only_its_own_published_api_cursor(self):
        root = "https://jobs.lever.co/csit"
        api = "https://api.lever.co/v0/postings/csit"
        first = api + "?mode=json&limit=100&skip=0"
        second = api + "?limit=100&mode=json&skip=100"
        invalid = [
            second.replace("csit", "other"),
            second.replace("100&", "500&"),
            second.replace("https:", "http:"),
            second + "&skip=200",
            second + "&redirect=other",
            second.replace("skip=100", "skip=99"),
        ]

        def row(n):
            return {
                "text": "Research Intern",
                "categories": {"location": "Singapore"},
                "hostedUrl": root + "/" + str(n),
            }

        web = Mock()
        web.read.side_effect = [
            (first, json.dumps([row(i) for i in range(100)]), "application/json"),
            (second, json.dumps([row(100)]), "application/json"),
        ]
        with profile(["technology"]):
            entry = active_seeds()[root]
            batch = scan(entry, web, DAY, pages=1)
            self.assertEqual(batch.remaining, [second])
            resumed = scan(entry | {"frontier": invalid + batch.remaining}, web, DAY)
        self.assertFalse(resumed.errors)
        self.assertFalse(resumed.remaining)
        self.assertEqual([i.url for i in resumed.found], [root + "/100"])
        self.assertEqual([c.args[0] for c in web.read.call_args_list], [first, second])

    def test_navigation_alone_does_not_mark_a_source_as_working(self):
        web = Mock()
        web.read.return_value = (
            CUSTOM,
            '<a href="https://outside.example/jobs/role">Design Intern</a>',
            "text/html",
        )
        with profile([], [CUSTOM]):
            result = scan(active_seeds()[CUSTOM], web, DAY)
        self.assertFalse(result.readable)
        self.assertFalse(result.quiet)
        self.assertFalse(result.remaining)
        web.read.assert_called_once()

    def test_custom_index_follows_only_its_own_details(self):
        web = Mock()
        detail = CUSTOM + "/intern"
        html = (
            '<a href="'
            + detail
            + '">Design Intern</a><a href="https://outside.example/jobs/xyz">Other Intern</a>'
        )
        job = dict(
            title="Design Intern",
            jobLocation={"address": {"addressLocality": "Singapore"}},
            hiringOrganization={"name": "Example"},
            url=detail,
        )
        job["@type"] = "JobPosting"
        web.read.side_effect = [
            (CUSTOM, html, "text/html"),
            (
                detail,
                '<script type="application/ld+json">' + json.dumps(job) + "</script>",
                "text/html",
            ),
        ]
        with profile([], [CUSTOM]):
            result = scan(active_seeds()[CUSTOM], web, DAY)
        self.assertEqual([c.args[0] for c in web.read.call_args_list], [CUSTOM, detail])
        self.assertEqual(len(result.found), 1)


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Postgres disabled")
class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.dsn = os.environ["TEST_DATABASE_URL"]
        self.schema = "test_" + uuid.uuid4().hex

    def reopen(self):
        if hasattr(self, "store"):
            self.store.db.close()
        self.store = Store(self.dsn, schema=self.schema)

    def tearDown(self):
        if hasattr(self, "store"):
            self.store.db.close()
        with psycopg.connect(self.dsn) as conn:
            conn.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    sql.Identifier(self.schema)
                )
            )

    def test_suggestions_are_inert_until_approved(self):
        with profile(["singapore"]):
            self.reopen()
            root = self.store.one("SELECT * FROM sources LIMIT 1")
            result = Scan(
                root, candidates=[(CUSTOM, "Careers")] * 3, readable=1, pages=1
            )
            with patch("oppbot.engine.parallel_scan", return_value=[result]):
                list(collect(self.store, None, DAY, persist=True))
            web = Mock()
            self.assertEqual(list(discover(self.store, web, DAY)), [])
            web.read.assert_not_called()
            self.assertEqual(
                self.store.all("SELECT url,parent FROM source_suggestions"),
                [dict(url=CUSTOM, parent=root["url"])],
            )
        with profile([], [CUSTOM]):
            self.reopen()
            row = self.store.one("SELECT * FROM sources WHERE cadence<>'retired'")
            self.assertEqual(
                (row["url"], row["discovered_from"]), (CUSTOM, root["url"])
            )
            self.assertEqual(
                self.store.one("SELECT result FROM source_suggestions")["result"],
                "approved",
            )
            self.store.db.execute(
                "UPDATE sources SET disabled=true WHERE url=%s", (CUSTOM,)
            )
            self.store.db.commit()
            self.assertEqual(list(collect(self.store, web, DAY)), [])
            web.read.assert_not_called()
        with profile([]):
            self.reopen()
            self.assertIsNone(
                self.store.one("SELECT * FROM sources WHERE cadence<>'retired'")
            )
        with profile([], [CUSTOM]):
            self.reopen()
            self.assertTrue(
                self.store.one("SELECT disabled FROM sources WHERE cadence='daily'")[
                    "disabled"
                ]
            )

    def test_failed_validation_retries_after_one_week(self):
        with profile(["singapore"]):
            self.reopen()
            parent = self.store.one("SELECT url FROM sources LIMIT 1")["url"]
            self.store.db.execute(
                """INSERT INTO candidates (url,parent,label,result,checked_at)
                VALUES ('https://sg.indeed.com/',%s,'Jobs','Failed TimeoutError',now()-interval '8 days')""",
                (parent,),
            )
            with patch("oppbot.engine.validate", side_effect=TimeoutError) as probe:
                self.assertEqual(len(list(discover(self.store, None, DAY))), 1)
                self.assertEqual(list(discover(self.store, None, DAY)), [])
                probe.assert_called_once()
