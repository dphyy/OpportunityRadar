import json
import unittest
from unittest.mock import Mock, patch

from oppbot.collect import extract
from oppbot.engine import scan
from oppbot.model import match
from oppbot.routes import JPM_EVENTS, STRIPE_BOARD, HACKROLL
from oppbot.web import FetchError
from tests.test_bot import SAMPLE, DAY


@patch("oppbot.model.configured", lambda: SAMPLE)
class BoardTests(unittest.TestCase):
    def test_calendar_requires_visible_signup_and_local_session(self):
        row = dict(
            event_name="Insight Day",
            date_start="04/05/2031",
            signup_deadline="02/03/2031",
            country="Singapore",
            signup_link="https://events.example/apply",
            showEvent="Yes",
        )
        rows = [
            row,
            dict(row, country="Unspecified"),
            dict(row, signup_deadline="02/03/2030"),
            dict(row, showEvent="No"),
            dict(row, signup_link=""),
        ]
        page = extract(
            JPM_EVENTS,
            json.dumps({"events": rows}),
            "application/json",
            "Bank",
            "finance",
        )
        self.assertEqual(len(page.items), 3)
        (item,) = [i for i in page.items if match(i, "finance", DAY)]
        self.assertEqual(
            (item.date, item.deadline, item.url),
            ("2031-05-04", "2031-03-02", row["signup_link"]),
        )

    def test_stripe_fetches_relevant_detail_and_resumes(self):
        row = dict(title="Research Intern", id=45, location={"name": "Singapore"})
        src = dict(
            url="https://stripe.com/careers/search",
            publisher="Stripe",
            purpose="fintech",
            frontier=["https://stripe.com/about"],
        )
        web = Mock()
        first_url = "https://stripe.com/careers/listing/research-intern/45"

        def posting(url):
            job = dict(
                **{"@type": "JobPosting"},
                title="Research Intern",
                description="Forecasting",
                identifier="See Opening ID",
                jobLocation={"address": {"addressCountry": "Singapore"}},
            )
            return (
                url,
                f'<a href="{url.replace("/listing/", "/apply/")}">Apply</a><script type="application/ld+json">{json.dumps(job)}</script>',
                "text/html",
            )

        rows = [
            row,
            dict(row, id=46, location={"name": "Unspecified"}),
            dict(row, id=47, title="Analytics Intern"),
        ]
        other_url = "https://stripe.com/careers/listing/analytics-intern/47"
        web.read.side_effect = [
            (STRIPE_BOARD, json.dumps({"jobs": rows}), "application/json"),
            posting(first_url),
            posting(other_url),
        ]
        first = scan(src, web, DAY, pages=1)
        self.assertEqual(first.remaining, [first_url, other_url])
        second = scan(
            dict(src, frontier=first.remaining, visited=first.visited), web, DAY
        )
        self.assertEqual([i.req for i in second.found], ["45", "47"])
        self.assertEqual(second.found[0].url, first_url)
        self.assertEqual(web.read.call_count, 3)
        closed = extract(
            first_url,
            "<title>Role no longer open</title>" + posting(first_url)[1],
            "text/html",
            "Stripe",
            "fintech",
        )
        self.assertEqual(closed.items, [])
        self.assertTrue(closed.quiet)

    def test_failed_listing_stays_visible_but_menu_is_skipped(self):
        root = "https://careers.sgx.com/go/Students-and-Graduates/4305201"
        web = Mock()
        web.read.side_effect = [
            (
                root,
                '<a href="/job/1">Intern</a><a href="/content/about">Careers</a>',
                "text/html",
            ),
            FetchError("HTTP 403"),
        ]
        result = scan(
            dict(
                url=root,
                publisher="SGX",
                purpose="finance",
                frontier=[root, "https://careers.sgx.com/content/about"],
            ),
            web,
            DAY,
        )
        self.assertEqual(result.errors, ["HTTP 403"])
        self.assertEqual(result.readable, 1)
        self.assertEqual(web.read.call_count, 2)

    def test_campus_registration_and_waitlist(self):
        page = extract(
            "https://www.nushackers.org/2031/05/friday-hacks-500",
            '<article><h1>Friday Hacks – ML</h1>Date/Time: Friday, May 2 from 7pm <a href="https://campus.example/1">Nusync</a></article>',
            "text/html",
            "Host",
            "campus",
        )
        self.assertEqual(
            (page.items[0].date, page.items[0].url),
            ("2031-05-02", "https://campus.example/1"),
        )
        self.assertTrue(
            extract(
                HACKROLL,
                "Join the waitlist. Get emailed when we open.",
                "text/html",
                "Host",
                "seasonal",
            ).quiet
        )
