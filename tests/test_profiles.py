"""Offline user journeys. Each case goes through the actual environment reader."""

import json
import os
import unittest
from datetime import date, datetime
from unittest.mock import patch
from oppbot.model import Listing, evaluate
from oppbot.profile import Profile, configured, scheduled
from oppbot.semantic import mode, learning
from oppbot.collect import extract

DAY = date(2030, 12, 8)
CASES = [
    ("Tampines", "data science", "internship"),
    ("Jurong", "mechanical engineering", "internship"),
    ("Punggol", "graphic design", "internship"),
    ("Queenstown", "marketing", "internship"),
    ("Woodlands", "computer science", "internship"),
    ("Raffles Place", "finance", "internship"),
    ("Bishan", "business", "internship"),
    ("Toa Payoh", "entry-level editor", "job"),
]


def listing(
    title="Design Intern", location="Singapore", description="", kind="internship"
):
    return Listing(
        title, "Example", "https://example.org/job/1", "", description, location, kind
    )


def verdict(profile, *args, **kwargs):
    with patch.dict(os.environ, MATCH_PROFILE=json.dumps(profile)):
        return evaluate(listing(*args, **kwargs), "portal", DAY)


class Profiles(unittest.TestCase):
    def test_bad_calendar_values_never_reach_the_matching_pool(self):
        with patch.dict(os.environ, PROFILE_SOURCE="environment", MATCH_PROFILE="{}"):
            for field in ("date", "deadline"):
                for value in ("2031-02-29", "2031-99-01", "unknown"):
                    with self.subTest(field=field, value=value):
                        item = listing()
                        setattr(item, field, value)
                        self.assertIsNone(evaluate(item, "portal", DAY))

    def test_unrelated_profiles(self):
        for district, topic, kind in CASES:
            city = district + ", Singapore"
            with self.subTest(topic=topic):
                part = topic == "business"
                p = dict(
                    version=2,
                    institution="Sample",
                    degree_level="bachelor",
                    graduation_year=2030 if kind == "job" else 2033,
                    countries=["Singapore"],
                    cities=[district],
                    interests=[topic],
                    categories=[kind],
                    part_time="only" if part else "allow",
                    windows=[dict(start="2031-01-01", end="2031-04-30")],
                )
                title = topic + (" Intern" if kind == "internship" else "")
                self.assertTrue(
                    verdict(
                        p,
                        title,
                        city,
                        ("Part-time " if part else "") + "January to April 2031",
                        kind,
                    )
                )
                self.assertFalse(
                    verdict(
                        p,
                        "Baking Intern" if kind == "internship" else "Baker",
                        city,
                        kind=kind,
                    )
                )
                self.assertIsNone(verdict(p, title, "Bedok, Singapore", kind=kind))
                self.assertIsNone(
                    verdict(p, title, city, "Full-time June to August 2031", kind)
                )
                with patch.dict(os.environ, MATCH_PROFILE=json.dumps(p)):
                    item = listing(title, "Singapore", kind=kind)
                    self.assertTrue(evaluate(item, "portal", DAY))
                    self.assertIn("Confirm location", item.note)
                    self.assertIn("Confirm schedule", item.note)
                if topic not in ("finance", "data science", "computer science"):
                    for wrong in (
                        "Finance",
                        "Data Science",
                        "Fintech",
                        "Software Engineering",
                    ):
                        self.assertFalse(verdict(p, wrong + " Intern", city, kind=kind))

    def test_education(self):
        p = dict(university="ABC", graduation_year=2032, degree_level="master")
        for phrase, ok in [
            ("Class of 2032", True),
            ("Class of 2033", False),
            ("Graduation between 2031 and 2033", True),
            ("Graduation 2033-2035", False),
            ("Expected to graduate in December 2031 or later", True),
            ("Graduating 2033 or later", False),
            ("Graduate before 2032", False),
            ("Graduating after 2031", True),
            ("Graduating after 2032", False),
            ("Graduating by 2031", False),
            ("Penultimate year students only", True),
            ("Final year students only", False),
            ("Master's students only", True),
            ("Only open to ABC students", True),
            ("Only open to XYZ students", False),
            ("PhD students only", False),
            ("Undergraduates only", False),
        ]:
            with self.subTest(phrase=phrase):
                self.assertEqual(bool(verdict(p, description=phrase)), ok)
        self.assertTrue(
            verdict(dict(graduation_year=2031), description="Final-year students only")
        )
        self.assertTrue(verdict({}, description="PhD students only"))

    def test_preferences(self):
        self.assertFalse(verdict(dict(interests=["art"]), "Cartography Intern"))
        self.assertTrue(
            verdict(dict(interests=["art"], preferred_employers=["Example"]))
        )
        self.assertIsNone(verdict(dict(excluded_employers=["Example"])))
        self.assertIsNone(verdict(dict(excluded_keywords=["design"])))
        self.assertTrue(
            verdict(
                dict(descriptions=["Develop colourful editorial layouts"]),
                description="Develop magazine layouts",
            )
        )
        self.assertTrue(
            verdict(
                dict(categories=["scholarship"]),
                "Design Scholarship",
                kind="scholarship",
            )
        )
        self.assertIsNone(
            verdict(dict(categories=["event"]), "Design Hackathon", kind="event")
        )
        self.assertIsNone(verdict(dict(require_known=["location"]), location=""))
        self.assertTrue(verdict(dict(relocation=True, cities=["Singapore"])))
        self.assertIsNone(verdict(dict(remote="exclude"), location="Remote"))
        self.assertIsNone(verdict(dict(hybrid=False), location="Hybrid Singapore"))
        self.assertIsNone(
            verdict(dict(remote="only"), location="Singapore", description="On-site")
        )
        self.assertIsNone(
            verdict(
                dict(countries=["Singapore"]),
                location="Remote",
                description="Restricted to on-site employees",
            )
        )
        self.assertTrue(
            verdict(dict(countries=["Singapore"]), location="Remote worldwide")
        )
        self.assertIsNone(
            verdict(
                dict(work_authorisation=["No permit"]),
                description="Must be authorized to work in Singapore",
            )
        )
        self.assertTrue(
            verdict(
                dict(work_authorisation=["Singapore"]),
                description="Right to work in Singapore",
            )
        )

    def test_windows(self):
        p = dict(
            windows=[
                dict(start="2031-01", end="2031-04"),
                dict(start="2031-12-15", end="2032-02-29", type="summer"),
            ]
        )
        self.assertTrue(verdict(p, description="Spring 2031"))
        self.assertTrue(verdict(p, description="2031-12-15 to 2032-02-29"))
        self.assertIsNone(verdict(p, description="2031-12-14 to 2032-02-29"))
        self.assertIsNone(
            verdict(
                dict(part_time_windows=p["windows"]),
                description="Part-time June to July 2031",
            )
        )
        self.assertIsNone(verdict(dict(part_time="exclude"), description="Part-time"))

    def test_migration_and_changes(self):
        p = Profile.parse(
            dict(
                university="Example",
                graduation_year="2033",
                windows=[dict(type="summer", start="2031-06", end="2031-08")],
            )
        )
        self.assertEqual(p.version, 2)
        self.assertEqual(p, Profile.parse(json.dumps(p.record())))
        self.assertEqual(Profile.parse({}).topics, ())
        with patch.dict(os.environ, SEMANTIC_MODE="rules"):
            for value in ("basic", "smart", "personalised"):
                os.environ["MATCH_PROFILE"] = json.dumps(dict(ai_mode=value))
                self.assertEqual(configured().ai_mode, value)
                self.assertEqual(mode(), "rules" if value == "basic" else "hybrid")
                self.assertEqual(learning(), value == "personalised")
        for data in [
            "{",
            "[]",
            {"version": 3},
            {"typo": 1},
            {"ai_mode": "smrt"},
            {"timezone": "No/Zone"},
            {"graduation_year": True},
            {"skills": "math"},
            {"countries": [""]},
            {"university": "Example\x00Institute"},
            {"skills": ["art\x00design"]},
            {"delivery_time": "24:00"},
            {"delivery_time": "0٢:3٣"},
            {"windows": [dict(start="2031-02-29", end="2031-03")]},
            {"windows": [dict(start="2032-01", end="2031-01")]},
        ]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                Profile.parse(data)

    def test_structured_requirements(self):
        job = {
            "@type": "JobPosting",
            "title": "Placement Intern",
            "hiringOrganization": {"name": "Example"},
            "responsibilities": "Test turbines",
            "qualifications": "CAD",
            "jobLocation": {"address": {"addressLocality": "Singapore"}},
        }
        raw = '<script type="application/ld+json">' + json.dumps(job) + "</script>"
        for skill in ("CAD", "turbines"):
            with patch.dict(os.environ, MATCH_PROFILE=json.dumps(dict(skills=[skill]))):
                item = extract(
                    "https://example.org/job/1",
                    raw,
                    "text/html",
                    "Board",
                    "portal",
                    day=DAY,
                ).items[0]
                self.assertTrue(evaluate(item, "portal", DAY))

    def test_implicit_general_sources_do_not_enable_v2_alerts(self):
        profile = Profile.parse({"version": 2})
        self.assertEqual(profile.frequency, "off")
        self.assertEqual(profile.source_packs, ("singapore",))
        self.assertEqual(profile.timezone, "Asia/Singapore")
        self.assertEqual(profile.experience, "early")

    def test_timezone(self):
        p = Profile.parse(dict(timezone="Asia/Singapore", delivery_time="02:30"))
        self.assertFalse(p.due(datetime.fromisoformat("2031-03-08T18:29+00:00")))
        self.assertTrue(p.due(datetime.fromisoformat("2031-03-08T18:30+00:00")))
        self.assertFalse(
            Profile.parse(dict(frequency="off")).due(datetime.now().astimezone())
        )

    def test_scheduled_slot(self):
        p = Profile.parse(
            dict(
                timezone="Asia/Singapore",
                delivery_time="01:30",
                frequency="weekly",
                weekday=6,
            )
        )
        for stamp, expected in [
            ("2031-11-01T17:00", False),
            ("2031-11-01T17:30", True),
            ("2031-11-01T18:30", False),
            ("2031-11-02T17:30", False),
        ]:
            self.assertEqual(
                scheduled(p, datetime.fromisoformat(stamp + "+00:00")), expected
            )
        morning = Profile.parse(dict(timezone="Asia/Singapore", delivery_time="02:30"))
        self.assertTrue(
            scheduled(morning, datetime.fromisoformat("2031-03-08T18:30+00:00"))
        )

    def test_remote_residency_and_missing_event(self):
        self.assertIsNone(
            verdict(
                dict(countries=["Singapore"]),
                location="Remote",
                description="Must reside in a designated region.",
            )
        )
        self.assertTrue(
            verdict({}, title="Singapore creative workshop", location="", kind="event")
        )

    def test_source_group_selection(self):
        from oppbot.engine import collect
        from unittest.mock import MagicMock as Mock
        from oppbot.source_policy import SEEDS

        store = Mock()
        store.all.return_value = [dict(row, cadence="daily") for row in SEEDS]
        with (
            patch.dict(os.environ, MATCH_PROFILE='{"source_groups":["portal"]}'),
            patch("oppbot.engine.parallel_scan", return_value=[]) as scan,
        ):
            list(collect(store, None, DAY))
        rows = scan.call_args.args[0]
        self.assertTrue(rows)
        self.assertEqual({r["purpose"] for r in rows}, {"portal"})

    def test_graduate_as_verb_and_unknown_work_rights(self):
        self.assertTrue(
            verdict(
                dict(degree_level="bachelor", graduation_year=2033),
                description="Must graduate in 2032 or later.",
            )
        )
        item = listing(description="Must be authorised to work in Singapore")
        with patch.dict(os.environ, MATCH_PROFILE="{}"):
            self.assertTrue(evaluate(item, "portal", DAY))
            self.assertIn("Confirm authorisation", item.note)

    def test_database_configuration(self):
        from unittest.mock import MagicMock as Mock

        db = Mock()
        cursor = db.cursor.return_value.__enter__.return_value
        cursor.execute.return_value.fetchone.return_value = {
            "settings": {"interests": ["fashion"]}
        }
        with (
            patch.dict(os.environ, PROFILE_SOURCE="database", DATABASE_URL="synthetic"),
            patch("psycopg.connect") as connect,
        ):
            connect.return_value.__enter__.return_value = db
            self.assertEqual(configured().interests, ("fashion",))
