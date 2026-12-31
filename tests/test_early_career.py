"""Exercise the eligibility gate that runs before both lexical and semantic matching."""

import json
import os
import unittest
from unittest.mock import patch

from oppbot.model import evaluate, keys
from oppbot.profile import Profile
from tests.test_bot import DAY, role


def decision(title, body="", experience="early", **fields):
    settings = dict(
        version=2,
        categories=["job", "internship", "event", "scholarship"],
        experience=experience,
        ai_mode="smart",
        preferred_employers=["Finch"],
    )
    with patch.dict(os.environ, MATCH_PROFILE=json.dumps(settings)):
        item = role(title=title, description=body, **({"kind": "job"} | fields))
        return evaluate(item, "portal", DAY)


class EarlyCareer(unittest.TestCase):
    def test_hard_rejections_precede_topic_rules_and_embeddings(self):
        for title in (
            "Senior Data Scientist",
            "Senior Researcher",
            "Portfolio Manager",
            "Director of Engineering",
            "Country Representative",
            "Engineering Lead",
            "Staff Software Engineer",
            "Principal Designer",
        ):
            with self.subTest(title=title):
                self.assertIsNone(decision(title))
                self.assertTrue(decision(title, experience="any"))
        for text in (
            "3+ years of experience",
            "Must have at least four years’ professional experience",
            "Minimum 3–5 years of relevant work experience.",
            "36 months of work experience",
            "Requires 25 months of work experience",
            "5 yrs experience required",
            "3 years of experience required, Python preferred",
            "5+ years of Python experience",
            "Experience required: 5+ years",
            "Minimum of 4 to 6 years in a similar role",
        ):
            with self.subTest(text=text):
                self.assertIsNone(decision("Data Scientist", text))
                self.assertTrue(decision("Data Scientist", text, experience="any"))

    def test_student_and_junior_roles_are_preserved(self):
        for text in (
            "One year of experience",
            "2-4 years of industry experience",
            "3 years of experience preferred",
            "Our firm has over 15 years of history",
            "Our firm has 30 years of experience",
            "Learn from our team with 10 years of experience",
            "Up to 3 years of work experience",
            "24 months of work experience",
        ):
            self.assertTrue(decision("Research Assistant", text))
        self.assertTrue(
            decision("Product Manager Intern", "Meet senior leaders", kind="internship")
        )
        self.assertTrue(
            decision(
                "Meet the Senior Data Scientist",
                "10 years of experience",
                kind="event",
                date="2031-04-01",
            )
        )
        self.assertTrue(decision("Graduate Management Trainee"))
        with self.assertRaises(ValueError):
            Profile.parse({"experience": "invalid"})

    def test_singapore_scope_includes_explicitly_accessible_remote_roles(self):
        self.assertTrue(decision("Design Intern", location="SG"))
        self.assertTrue(decision("Design Intern", location="Remote worldwide"))
        self.assertTrue(decision("Design Intern", location="Singapore, remote"))
        self.assertIsNone(decision("Design Intern", location="Remote"))
        self.assertIsNone(
            decision(
                "Analyst",
                "Our clients include Singapore banks.",
                location="Undisclosed",
            )
        )
        self.assertIsNone(
            decision(
                "Analyst",
                "Worldwide. Must reside in the designated region.",
                location="Remote",
            )
        )
        self.assertIsNone(decision("Analyst", location=""))
        self.assertTrue(
            decision(
                "Analyst", location="", source="https://www.internsg.com/job/example"
            )
        )

    def test_remote_scope_cannot_come_from_marketing_copy(self):
        for description in (
            "Our clients include Singapore banks.",
            "Our company sells products worldwide",
            "Not available to Singapore residents",
            "Applicants in Singapore are not eligible",
            "Work from anywhere except Singapore",
        ):
            self.assertIsNone(decision("Analyst", description, location="Remote"))
        self.assertIsNone(
            decision(
                "Analyst",
                "Not available to Singapore residents",
                location="Remote worldwide",
            )
        )
        self.assertTrue(
            decision("Analyst", "Open to applicants from Singapore", location="Remote")
        )

    def test_board_mirrors_share_identity_but_distinct_openings_do_not(self):
        def aliases(host, job, intake="Summer 2031"):
            url = f"https://{host}.greenhouse.io/finch/jobs/{job}"
            return set(keys(role(kind="internship", url=url, source=url, intake=intake)))

        first = aliases("boards", "12")
        self.assertTrue(first & aliases("job-boards", "12?gh_jid=12"))
        self.assertFalse(first & aliases("job-boards", "13"))
        self.assertFalse(first & aliases("boards", "12", "Summer 2032"))

    def test_distinct_postings_and_repeated_adverts(self):
        first = role(req="a", kind="internship")
        duplicate = role(
            req="a",
            kind="internship",
            url="https://example.org/ad",
            source="https://example.org/ad",
        )
        other = role(
            req="b",
            kind="internship",
            url="https://example.org/other",
            source="https://example.org/other",
        )
        self.assertTrue(set(keys(first)).intersection(keys(duplicate)))
        self.assertFalse(set(keys(first)).intersection(keys(other)))
