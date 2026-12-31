import json
import unittest
from unittest.mock import patch

from oppbot.collect import board_endpoint, extract
from oppbot.model import match
from oppbot.web import Web, FetchError
from tests.test_bot import DAY, SAMPLE, role


@patch("oppbot.model.configured", lambda: SAMPLE)
class CoverageTests(unittest.TestCase):
    def test_workable_uses_full_description_and_employer_identity(self):
        for company in ("First", "Second"):
            url = board_endpoint("https://apply.workable.com/" + company.lower() + "/")
            self.assertIn("?details=true", url)
            data = {
                "jobs": [
                    {
                        "title": "Risk Intern",
                        "shortcode": "123",
                        "url": "https://apply.workable.com/j/123",
                        "locations": [{"city": "Singapore", "country": "Singapore"}],
                        "description": "<p>Build fraud models.</p>",
                    }
                ]
            }
            (item,) = extract(
                url, json.dumps(data), "application/json", company, "fintech"
            ).items
            self.assertEqual(match(item, "fintech", DAY).company, company)
        self.assertEqual(
            board_endpoint("https://apply.workable.com/j/123"),
            "https://apply.workable.com/j/123",
        )

    def test_tal_board_prioritises_asia_and_skips_account_navigation(self):
        url = "https://morganstanley.tal.net/candidate/jobboard/vacancy/2/adv"
        raw = '<a href="/candidate/register">Register</a>' + "".join(
            f'<table><tr data-oppid="{i}"><td><a class="subject" href="/opp/{i}">{title}</a></td></tr></table>'
            for i, title in enumerate(("Graduate Roles", "Singapore Discovery Day"))
        )
        page = extract(url, raw, "text/html", "Bank", "finance")
        self.assertEqual(
            page.links,
            [
                "https://morganstanley.tal.net/opp/1",
                "https://morganstanley.tal.net/opp/0",
            ],
        )
        self.assertFalse(page.items)
        self.assertTrue(
            extract(
                url,
                "Sorry, we currently have no active events.",
                "text/html",
                "Bank",
                "finance",
            ).quiet
        )
        self.assertFalse(
            extract(url, "Maintenance", "text/html", "Bank", "finance").quiet
        )

    def test_tal_registration_is_specific_to_the_event(self):
        url = "https://morganstanley.tal.net/opp/42"
        raw = (
            '<h1 class="section">Discovery Day</h1><a href="/candidate/register">Register</a>'
            + "".join(
                f'<div class="form-group"><label class="eform_field_label">{k}</label><div class="form_value">{v}</div></div>'
                for k, v in [
                    ("Event - Location", "Singapore"),
                    ("Event Location / Virtual Details", "Date: 12th January 2031"),
                ]
            )
        )
        self.assertFalse(extract(url, raw, "text/html", "Bank", "finance").items)
        (item,) = extract(
            url,
            raw + '<input type="submit" value="Register">',
            "text/html",
            "Bank",
            "finance",
        ).items
        self.assertEqual((item.url, item.date, item.kind), (url, "2031-01-12", "event"))

    def test_workday_keeps_regional_and_virtual_details(self):
        base = "https://example.wd1.myworkdayjobs.com/Campus"
        urls = [
            base + "/job/" + suffix
            for suffix in (
                "Singapore/Fraud-Intern",
                "Online/APAC-Future-Leaders",
                "Unassigned/Accountant",
            )
        ]
        raw = (
            "<urlset>"
            + "".join(f"<url><loc>{u}</loc></url>" for u in urls)
            + "</urlset>"
        )
        page = extract(base + "/siteMap.xml", raw, "text/xml", "Employer", "finance")
        self.assertEqual(page.links, urls[:2])

    def test_quant_calendar_requires_open_entries_and_singapore_deadline(self):
        url = "https://quantchallenges.com/challenges/discover-qc-123"
        fields = {
            "Organizer": "Employer",
            "Entry availability": "Accepting entries",
            "Registration deadline": "1 Feb 2031 (A) · 12 Jan 2031 (SG)",
            "Reward": "Workshop in Singapore",
        }

        def parse(fields):
            raw = (
                '<main><h1>Discover 2031</h1><a href="https://employer.example/register">Official source</a><dl>'
                + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in fields.items())
                + "</dl></main>"
            )
            return extract(url, raw, "text/html", "Calendar", "calendar")

        (item,) = parse(fields).items
        self.assertEqual(
            (item.deadline, item.company, item.url),
            ("2031-01-12", "Employer", "https://employer.example/register"),
        )
        self.assertFalse(
            parse(
                {
                    **fields,
                    "Registration deadline": "1 Feb 2031 (A) · 12 Jan 2031 (B)",
                }
            ).items
        )
        self.assertFalse(parse({**fields, "Entry availability": "Closed"}).items)

    def test_archived_season_is_quiet_until_registration_opens(self):
        url = "https://hackomania.geekshacking.com/"
        base = '<title>HackOMania 2031</title><main><h1>HackOMania</h1><a href="/tickets">Register now</a>'
        closed = extract(
            url,
            base + "Registration is not open yet.</main>",
            "text/html",
            "HackOMania",
            "calendar",
        )
        self.assertTrue(closed.quiet)
        self.assertFalse(closed.items)
        (opened,) = extract(
            url,
            base + "Main event: 2 March 2031</main>",
            "text/html",
            "HackOMania",
            "calendar",
        ).items
        self.assertEqual((opened.url, opened.date), (url + "tickets", "2031-03-02"))

    def test_retired_domain_is_rejected_before_fetch(self):
        with self.assertRaisesRegex(FetchError, "retired"):
            Web().read("https://nusinvest.com/events")
        with self.assertRaisesRegex(FetchError, "retired"):
            Web().read("https://www.nusinvest.com/")

    def test_prior_internship_experience_is_not_an_open_placement(self):
        self.assertIsNone(
            match(
                role(
                    title="Account Specialist",
                    kind="internship",
                    description="Graduate programme in payments. Two years’ experience/internship in B2B.",
                ),
                "fintech",
                DAY,
            )
        )
        self.assertIsNotNone(
            match(
                role(
                    title="Economist",
                    kind="internship",
                    description="About the economist internship. Build forecasting tools.",
                ),
                "finance",
                DAY,
            )
        )

    def test_professional_job_referring_students_elsewhere(self):
        item = role(
            title="Quantitative Researcher",
            kind="internship",
            description="Graduate applicants will be rejected. Please apply for our internship/graduate positions instead.",
        )
        self.assertIsNone(match(item, "finance", DAY))
