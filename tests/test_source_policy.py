"""Offline tests for recurring source selection and discovery."""

import json
import unittest
from unittest.mock import Mock, patch

from oppbot.engine import validate
from oppbot.source_policy import SEEDS, reviewed, listing_page
from oppbot.web import Web, FetchError


class GeneralSources(unittest.TestCase):
    def test_reviewed_registry(self):
        self.assertEqual(
            [s["publisher"] for s in SEEDS],
            ["INTERNSG", "Wellfound", "Luma Singapore", "Meetup Singapore"],
        )
        for seed in SEEDS:
            self.assertEqual(
                reviewed(seed["url"]), (seed["publisher"], seed["purpose"])
            )
            self.assertIn(
                seed["purpose"], {"portal", "calendar", "campus", "directory"}
            )

    def test_unapproved_sources_never_fetched(self):
        web = Mock()
        for url in (
            "https://employer.example/careers",
            "https://jobs.lever.co/example",
            "https://bank.example/events",
            "https://luma.com/sg-ml-club",
            "https://luma.com/discover/singapore/ai",
            "https://www.eventbrite.sg/d/singapore--singapore/tech/",
            "https://www.nus.edu.sg/cfg/events/details/4519",
            "https://www.nus.edu.sg/cfg/events?industry=finance",
            "https://sg.indeed.com/company/Example",
            "https://sg.indeed.com.example.org/",
            "https://sg.indeed.com/jobs?q=trading",
        ):
            with self.subTest(url=url):
                self.assertIsNone(
                    validate({"url": url, "label": "General job portal"}, web)
                )
        web.read.assert_not_called()

    def test_broad_index_needs_recurring_listings(self):
        url = "https://sg.indeed.com/"
        web = Mock()
        candidate = {"url": url, "label": "Jobs"}
        web.read.return_value = (
            url,
            '<a href="https://company.example/careers">Careers</a>',
            "text/html",
        )
        self.assertIsNone(validate(candidate, web))
        web.read.assert_called_once()
        job = {"@type": "JobPosting", "title": "Analyst Intern", "url": url + "job/123"}
        body = '<script type="application/ld+json">' + json.dumps(job) + "</script>"
        web.read.return_value = url, body, "text/html"
        self.assertEqual(validate(candidate, web), (url, "Indeed Singapore", "portal"))
        web.read.return_value = url + "company/example", body, "text/html"
        self.assertIsNone(validate(candidate, web))

    def test_redirect_stopped_before_second_fetch(self):
        web = Web()
        with (
            patch(
                "oppbot.web.socket.getaddrinfo",
                return_value=[(0, 0, 0, "", ("8.8.8.8", 443))],
            ),
            patch.object(
                web, "_fetch", return_value="https://luma.com/finance-club"
            ) as fetch,
            self.assertRaises(FetchError),
        ):
            web.read("https://luma.com/singapore", robots=False)
        fetch.assert_called_once()

    def test_listing_scope(self):
        self.assertFalse(
            listing_page("https://luma.com/singapore", "https://luma.com/sg-ml-club")
        )
        root = "https://www.internsg.com/jobs"
        self.assertTrue(listing_page(root, root + "?page=2"))
        self.assertTrue(listing_page(root, "https://www.internsg.com/job/intern-123"))
        self.assertFalse(listing_page(root, root + "?industry=finance"))
        self.assertFalse(listing_page(root, "https://company.example/jobs/123"))
