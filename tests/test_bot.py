"""Deterministic checks for collection, relevance and Telegram formatting."""

import json
from unittest.mock import patch
from oppbot.profile import Profile

SAMPLE = Profile.parse(
    {
        "countries": ["Singapore", "SG"],
        "degree_level": "bachelor",
        "graduation_year": 2033,
        "job_titles": ["AI"],
        "keywords": [
            "data & analytics",
            "payment",
            "banking",
            "explore",
            "data engineering",
            "data engineer",
            "data science",
            "data scientist",
            "data analyst",
            "data analytics",
            "data mining",
            "data and ai",
            "data & ai",
            "machine learning",
            "artificial intelligence",
            "fintech",
            "quant",
            "quantitative",
            "payments",
            "fraud",
            "forecasting",
            "experimentation",
            "trading",
            "investment research",
            "credit risk",
            "hackathon",
            "datathon",
            "insight",
            "insights",
            "discovery",
            "bank",
            "academy",
            "possibilities",
            "launchpad",
            "networking",
            "future leaders",
            "accelerator",
            "competition",
            "open house",
            "career fair",
            "office visit",
            "ML",
        ],
        "require_known": ["location"],
        "university": "ExampleU",
        "windows": [
            {"end": "2031-08", "start": "2031-05", "type": "summer"},
            {"end": "2031-12", "start": "2031-08", "type": "off-cycle"},
        ],
    }
)
import unittest
from datetime import date
from io import BytesIO
from unittest.mock import Mock

from pypdf import PdfReader
from oppbot.collect import board_endpoint, extract
from oppbot.delivery import length, render
from oppbot.engine import scan, validate
from oppbot.model import Listing, keys, match

DAY = date(2030, 12, 8)


def role(**changes):
    base = dict(
        title="Data Engineering Intern",
        company="Finch",
        url="https://finch.example/jobs/1",
        source="https://finch.example/jobs/1",
        location="Singapore",
        description="Summer 2031. Building fraud models.",
    )
    return Listing(**{**base, **changes})


@patch("oppbot.model.configured", lambda: SAMPLE)
class ProfileTests(unittest.TestCase):
    def test_three_windows(self):
        for terms, expected in [
            ("Summer 2031", True),
            ("Aug-Dec 2031", True),
            ("Part-time Jan-Jun 2031", True),
            ("Full-time Jan-Jun 2031", False),
            ("Summer 2032", False),
            ("Jan-Jun 2030 part-time", False),
        ]:
            with self.subTest(terms=terms):
                self.assertEqual(
                    bool(match(role(description=terms), "employer", DAY)), expected
                )

    def test_remote_and_graduation(self):
        for loc, body, expected in [
            ("Virtual", "Singapore residents eligible, graduating 2033", True),
            ("Singapore", "graduation between December 2032 and June 2034", True),
            ("Singapore", "class of 2032", False),
            ("Remote", "Restricted to a specific territory", False),
            ("Unspecified", "Full-time", False),
        ]:
            with self.subTest(body=body):
                self.assertEqual(
                    bool(match(role(location=loc, description=body), "employer", DAY)),
                    expected,
                )

    def test_adjacencies_and_conflicts(self):
        self.assertIsNotNone(
            match(
                role(
                    title="Product Intern",
                    description="Experimentation and forecasting",
                ),
                "employer",
                DAY,
            )
        )
        self.assertIsNone(
            match(
                role(title="Sales Associate", description="Singapore payments"),
                "fintech",
                DAY,
            )
        )
        self.assertIsNone(
            match(role(description="Applications are now closed"), "employer", DAY)
        )
        self.assertIsNone(match(role(deadline="2030-12-07"), "employer", DAY))
        self.assertIn(
            "unspecified", match(role(description="part-time"), "employer", DAY).note
        )

    def test_undated_registration_needs_current_edition_evidence(self):
        item = role(
            title="Annual Quant Conference",
            description="See past speakers. Register now.",
        )
        self.assertIsNone(match(item, "campus", DAY))
        item.title = "Quant Discovery Day 2031"
        self.assertIsNotNone(match(item, "finance", DAY))
        item.title = "Quant Discovery Day"
        item.description = "Event date: end of February 2031. Start application."
        self.assertIsNotNone(match(item, "finance", DAY))

    def test_insight_day_and_edition(self):
        item = role(
            title="Early Insights Day", date="2031-02-14", description="Meet our teams"
        )
        self.assertEqual(match(item, "finance", DAY).kind, "event")
        other = role(title=item.title, date="2032-02-14", kind="event")
        self.assertTrue(set(keys(item)).isdisjoint(keys(other)))


@patch("oppbot.model.configured", lambda: SAMPLE)
class CollectorTests(unittest.TestCase):
    def test_campus_registration(self):
        url = "https://campus.example/events/21"
        html = '<main><h1>Quant trading workshop</h1><p>Location: Singapore. Date: 15 January 2031. Register by 12 January 2031.</p><a href="https://campus.example/rsvp/21">Register here</a></main>'
        result = extract(url, html, "text/html", "NUS", "campus")
        item = match(result.items[0], "campus", DAY)
        self.assertEqual(item.url, "https://campus.example/rsvp/21")
        self.assertEqual((item.date, item.deadline), ("2031-01-15", "2031-01-12"))

    def test_news_page_is_not_an_event(self):
        raw = '<main><h1>Welcome to Antler Insights</h1>Singapore fintech <a href="/pitch">Apply now</a></main>'
        self.assertFalse(
            extract(
                "https://antler.example/insights", raw, "text/html", "Antler", "portal"
            ).items
        )

    def test_pagination_and_organiser_discovery(self):
        pages = {
            "https://events.example/": '<a rel="next" href="/page2">Next</a>',
            "https://events.example/page2": '<script type="application/ld+json">'
            + json.dumps(
                {
                    "@type": "Event",
                    "name": "Machine Learning Demo Night",
                    "startDate": "2031-01-11",
                    "url": "https://events.example/session-1",
                    "location": {"name": "Singapore"},
                    "organizer": {
                        "@type": "Organization",
                        "name": "ML Club",
                        "url": "https://events.example/ml-calendar",
                    },
                }
            )
            + "</script>",
        }
        web = Mock()
        web.read.side_effect = lambda url: (url, pages[url], "text/html")
        result = scan(
            dict(url="https://events.example/", publisher="Events", purpose="calendar"),
            web,
            DAY,
            pages=2,
        )
        self.assertEqual(len(result.found), 1)
        self.assertIn(
            ("https://events.example/ml-calendar", "ML Club calendar"),
            result.candidates,
        )

    def test_two_employers_on_same_platform(self):
        one = board_endpoint("https://jobs.lever.co/startup-one")
        two = board_endpoint("https://jobs.lever.co/startup-two")
        self.assertNotEqual(one, two)
        self.assertIn("startup-one", one)

    def test_luma_calendar_validation(self):
        web = Mock()
        url = "https://luma.com/singapore"
        data = {
            "@type": "Event",
            "name": "AI Meetup",
            "url": "https://luma.com/one",
            "location": "Singapore",
        }
        raw = (
            '<title>Singapore</title><script type="application/ld+json">'
            + json.dumps(data)
            + "</script>"
        )
        web.read.return_value = (url, raw, "text/html")
        self.assertEqual(
            validate({"url": url, "label": "Singapore calendar"}, web)[2], "calendar"
        )

    def test_historical_conference_range_and_venue(self):
        url = "https://campus.example/conferences/quant"
        raw = '<main><h1>Quant Conference</h1>Date: 16 – 17 May 2025 Venue: Suntec, Singapore Program Agenda. Hosted by University of Singapore. <a href="/form">Register now</a></main>'
        item = extract(url, raw, "text/html", "University", "campus").items[0]
        self.assertEqual(item.date, "2025-05-16")
        self.assertEqual(item.location, "Suntec, Singapore")
        self.assertIsNone(match(item, "campus", DAY))

    def test_calendar_emoji_date(self):
        raw = '<main><h1>AI Workshop</h1>Co-hosted in Singapore. 📅 2 November 2026 (Monday) <a href="/form">Register here</a></main>'
        item = extract(
            "https://events.example/ml", raw, "text/html", "Host", "calendar"
        ).items[0]
        self.assertEqual(item.date, "2026-11-02")

    def test_campus_fair_with_admissions_link(self):
        raw = '<main><h1>Science Career and Internships Fair</h1>Singapore data science. <a href="/admissions/apply">Apply now</a></main>'
        self.assertFalse(
            extract(
                "https://campus.example/fair", raw, "text/html", "Registrar", "campus"
            ).items
        )

    def test_marketing_use_of_ai_vs_analytics_work(self):
        self.assertIsNone(
            match(
                role(
                    title="Regional Marketing Intern",
                    description="Use AI tools for short films.",
                ),
                "portal",
                DAY,
            )
        )
        self.assertIsNotNone(
            match(
                role(
                    title="Marketing Intern",
                    description="Run A/B tests and experimentation.",
                ),
                "portal",
                DAY,
            )
        )

    def test_failed_source_is_observable(self):
        web = Mock()
        web.read.side_effect = TimeoutError()
        report = scan(
            dict(url="https://jobs.example", publisher="Example", purpose="portal"),
            web,
            DAY,
        )
        self.assertEqual((report.readable, report.errors), (0, ["TimeoutError"]))


class DigestTests(unittest.TestCase):
    def test_compact_and_escaped(self):
        item = role(title="Data & AI Intern", company="<Finch>", kind="internship")
        payload = render("internship", [item], DAY)
        self.assertIsNone(payload.pdf)
        self.assertIn("Data &amp; AI", payload.text)
        self.assertIn("&lt;Finch&gt;", payload.text)

    def test_mixed_digest_retains_the_original_rating_numbers_in_text_and_pdf(self):
        items = [
            role(
                title="Analyst",
                kind="internship",
                category="job",
                employment="Full-time",
                url="https://finch.example/job?a=1&b=2",
            ),
            role(
                title="Design Intern",
                kind="internship",
                category="internship",
                note="Confirm schedule",
            ),
            role(
                title="Graduate Engineer",
                kind="internship",
                category="job",
                employment="FULL_TIME",
            ),
        ]
        payload = render("internship", items, DAY, numbered=True)
        self.assertIn("<b>🚨 Internship Alert</b>\n\n💼 #2 Design Intern", payload.text)
        self.assertIn("Confirm internship dates", payload.text)
        self.assertIn("<b>💼 Full-time Job Alert</b>\n\n💼 #1 Analyst", payload.text)
        self.assertIn("💼 #3 Graduate Engineer", payload.text)
        self.assertIn(
            '<a href="https://finch.example/job?a=1&amp;b=2">Apply</a>', payload.text
        )
        compact = render("internship", items, DAY, numbered=True, summary=True)
        pdf = PdfReader(BytesIO(compact.pdf))
        text = " ".join(p.extract_text() for p in pdf.pages)
        for number, i in enumerate(items, 1):
            self.assertIn(f"#{number} {i.title}", text)
            self.assertIn(f"#{number} {i.title}", compact.text)
        self.assertLessEqual(length(compact.text), 1024)

    def test_unsafe_destinations_and_untrusted_notes_do_not_become_links(self):
        for url in (
            "javascript:alert(1)",
            "https://user@jobs.example/1",
            "https://127.0.0.1/1",
            'https://jobs.example/1" onclick="evil',
        ):
            entry = role(
                title="Workshop @someone",
                kind="event",
                category="event",
                date="2031-01-02",
                deadline="2031-01-01",
                note="Random sample · unrelated info",
                url=url,
            )
            payload = render("event", [entry], DAY)
            self.assertIn(
                "<b>🎟️ Event Alert</b>\n\n💼 #1 Workshop · 2031-01-02", payload.text
            )
            self.assertIn("Register by 2031-01-01\n\nRandom sample", payload.text)
            self.assertNotIn("unrelated", payload.text)
            self.assertNotIn("@someone", payload.text)
            self.assertNotIn("href", payload.text)

    def test_pdf_keeps_every_link(self):
        items = [
            role(
                kind="internship",
                title="Machine Learning Intern in Fraud Modelling " + str(n),
                url=f"https://careers.example/{n}",
            )
            for n in range(65)
        ]
        msg = render("internship", items, DAY)
        self.assertLessEqual(length(msg.text), 1024)
        pdf = PdfReader(BytesIO(msg.pdf))
        links = {
            ann.get_object()["/A"]["/URI"] for p in pdf.pages for ann in p["/Annots"]
        }
        self.assertEqual(links, {i.url for i in items})
