import json
from datetime import date
import unittest
from unittest.mock import Mock, patch

import requests

from oppbot.collect import extract
from oppbot.engine import discovery_candidates, scan, validate
from oppbot.model import keys, match
from oppbot.publishers import CITADEL, QUANT_LIST
from oppbot.web import Web, FetchError
from tests.test_bot import SAMPLE, DAY, role


@patch("oppbot.model.configured", lambda: SAMPLE)
class PublisherTests(unittest.TestCase):
    def test_singapore_crosspost_and_edition_identity(self):
        rows = """| [Discover Citadel & Citadel Securities 2027](x) | Reg: `2027-01-29` | [Rules](https://www.citadel.com/careers/programs-and-events/discover-citadel/) |
| [Discover Citadel & Citadel Securities 2027](x) | Applications open |"""

        def parse(raw):
            return extract(QUANT_LIST, raw, "text/plain", "Calendar", "calendar").items

        (item,) = parse(rows)
        self.assertEqual(item.url, CITADEL)
        self.assertFalse(parse(rows.replace("Applications open", "Closed")))
        self.assertFalse(parse(rows.replace("01-29", "03-05")))
        self.assertIsNone(match(item, "calendar", date(2027, 2, 1)))
        campus = role(
            kind="event",
            title="Citadel: Discover Singapore 2027",
            date="2027-02-15",
            url="https://campus.example/register",
        )
        self.assertTrue(set(keys(item)) & set(keys(campus)))
        campus.title = "Citadel: Discover Singapore 2028"
        campus.date = "2028-02-15"
        self.assertFalse(set(keys(item)) & set(keys(campus)))

    def test_launchpad_expired_apply_buttons_and_reopening(self):
        url = "https://www.imc.com/ap/careers/students-graduates/programs/launchpad"
        body = 'Launchpad <a href="/ap/careers/jobs/123">Apply now</a>'
        old = extract(
            url,
            body + " Applications close: July 2026 No Jobs Found",
            "text/html",
            "IMC",
            "finance",
        )
        self.assertTrue(old.quiet)
        self.assertFalse(old.links)
        new = extract(
            url, body + " Applications close: July 2031", "text/html", "IMC", "finance"
        )
        self.assertEqual(new.links, ["https://www.imc.com/ap/careers/jobs/123"])

    def test_cfg_preserves_registration_and_rejects_earlier_edition(self):
        url = "https://nus.edu.sg/cfg/events/details/123"
        body = '<h1>Goldman Sachs Asia Possibilities Series</h1>Register by 17 April 2031 Date: Wednesday, 22 April 2031 Event Venue: Virtual/Online Industry: Banks <a href="/signup">Register</a>'
        (item,) = extract(url, body, "text/html", "NUS CFG", "campus").items
        self.assertEqual(
            (item.company, item.date, item.deadline, item.url),
            ("Goldman Sachs", "2031-04-22", "2031-04-17", "https://nus.edu.sg/signup"),
        )
        self.assertIsNotNone(match(item, "campus", date(2031, 4, 1)))
        self.assertIsNone(match(item, "campus", date(2031, 4, 18)))

    def test_gic_sitemap_ignores_images_and_closed_registration(self):
        url = "https://gic.careers/event-sitemap.xml"
        detail = "https://gic.careers/events/discover-gic-2031/"
        raw = f'<urlset xmlns="sitemap" xmlns:image="image"><url><loc>{detail}</loc><image:image><image:loc>https://gic.careers/events/img.jpg</image:loc></image:image></url></urlset>'
        self.assertEqual(
            extract(url, raw, "application/xml", "GIC", "finance").links, [detail]
        )
        raw = '<h1>Discover GIC 2031</h1>13 August, 2031 Singapore <a href="/register">Apply now</a>'
        self.assertTrue(
            extract(
                detail,
                raw + " Registrations are closed!",
                "text/html",
                "GIC",
                "finance",
            ).quiet
        )
        (item,) = extract(detail, raw, "text/html", "GIC", "finance").items
        self.assertEqual(item.date, "2031-08-13")

    def test_apple_public_detail_and_required_graduation(self):
        url = "https://jobs.apple.com/en-sg/details/12345/engineering"
        job = {
            "postingTitle": "Technology Internship",
            "reqId": "REQ-12345",
            "description": "Machine Learning",
            "locations": [{"name": "Singapore"}],
            "minimumQualifications": "Must be graduating between June 2031 and June 2032",
        }
        state = json.dumps({"loaderData": {"jobDetails": {"jobsData": job}}})
        raw = (
            "<script>window.__staticRouterHydrationData = JSON.parse("
            + json.dumps(state)
            + ");</script>"
        )
        (item,) = extract(url, raw, "text/html", "Apple", "employer").items
        self.assertEqual(item.req, "REQ-12345")
        self.assertIsNone(match(item, "employer", DAY))

    def test_standard_chartered_posting_deadline_and_required_start(self):
        url = "https://jobs.standardchartered.com/job/Singapore-AI-Intern/12-en_SG"
        raw = '<h1>AI Research Intern</h1>Requisition Number: 12 Job Location: Singapore, SGP Posting End Date: 31/12/2030 Must start full time in July 2032. <a href="/talentcommunity/apply/12/">Apply now</a>'
        (item,) = extract(url, raw, "text/html", "Standard Chartered", "finance").items
        self.assertEqual((item.deadline, item.req), ("2030-12-31", "12"))
        self.assertIsNone(match(item, "finance", DAY))
        self.assertIsNone(
            match(
                role(description="Must commit for 6 months full-time in data science"),
                "finance",
                DAY,
            )
        )

    def test_resume_orders_local_current_pages_and_keeps_others(self):
        root = "https://example.org/"
        recent = root + "event/singapore-2032"
        old = root + "event/singapore-2020"
        source = dict(
            url=root,
            publisher="Bank",
            purpose="finance",
            visited=[root],
            frontier=[old, recent],
        )
        web = Mock()
        web.read.return_value = (recent, "<main>Expired</main>", "text/html")
        result = scan(source, web, date(2031, 1, 1), pages=1)
        web.read.assert_called_once_with(recent)
        self.assertEqual(result.remaining, [old])
        self.assertIn(recent, result.visited)

    def test_diverse_weekly_shortlist_and_distinct_routes(self):
        known = ["https://careers.adyen.com/"]
        urls = [
            "https://careers.adyen.com/jobs/",
            "https://www.adyen.com/events",
            "https://boards.greenhouse.io/one",
            "https://job-boards.greenhouse.io/one/?utm_medium=job",
            "https://job-boards.greenhouse.io/two",
            "https://luma.com/organiser",
        ]
        rows = [{"url": url} for url in urls]
        self.assertEqual(discovery_candidates(rows, known, 10), [])
        # Test route diversity independently of the reviewed source list.
        with patch("oppbot.engine.reviewed", return_value=True):
            batch = discovery_candidates(rows, known, 10)
        self.assertEqual(
            [r["url"] for r in batch], [urls[2], urls[4], urls[5], urls[1]]
        )
        web = Mock()
        web.read.return_value = (
            known[0],
            '<a href="/careers">Careers</a>',
            "text/html",
        )
        self.assertIsNone(validate({"url": known[0], "label": "Adyen"}, web))

    @patch("oppbot.web.time.sleep")
    def test_retry_only_transient_transport_errors(self, sleep):
        web = Web()
        with patch.object(
            web, "_read", side_effect=[requests.Timeout, ("url", "body", "type")]
        ) as read:
            self.assertEqual(web.read("https://example.org")[1], "body")
            self.assertEqual(read.call_count, 2)
        with patch.object(web, "_read", side_effect=FetchError("HTTP 403")) as denied:
            with self.assertRaises(FetchError):
                web.read("https://example.org")
            denied.assert_called_once()
        sleep.assert_called_once()

    def test_explore_hrt_infers_only_the_singapore_session_from_publication(self):
        url = "https://boards-api.greenhouse.io/v1/boards/wehrtyou/jobs"
        job = {
            "title": "Explore HRT",
            "id": 123,
            "absolute_url": "https://example.org/job/123",
            "location": {"name": "Singapore"},
            "first_published": "2030-12-11T10:22:32+08:00",
            "content": "Students in their first 1-2 years. Singapore: March 17 - March 19",
        }

        def parse(row):
            return extract(
                url,
                json.dumps({"jobs": [row]}),
                "application/json",
                "Hudson River Trading",
                "finance",
            ).items

        (item,) = parse(job)
        self.assertEqual(
            (item.kind, item.date, item.location), ("event", "2031-03-17", "Singapore")
        )
        self.assertIn("inferred", item.note)
        self.assertIsNotNone(match(item, "finance", date(2030, 12, 12)))
        self.assertIsNone(match(item, "finance", date(2031, 12, 12)))
        self.assertFalse(parse({**job, "content": "Dates to be confirmed"}))
        self.assertIsNone(
            match(role(title="Quant Research PhD Internship"), "finance", DAY)
        )

    def test_office_lists_and_attendance_payments_are_not_matches(self):
        for city in (
            "",
            '<div class="form-group"><label class="eform_field_label">City</label><div class="form_value">Unspecified</div></div>',
        ):
            raw = f'<h1 class="section">Quant Internship - Unspecified</h1>{city}<div class="form-group"><label class="eform_field_label">Job description</label><div class="form_value">An office in Singapore.</div></div><input type="submit" value="Apply">'
            (item,) = extract(
                "https://morganstanley.tal.net/opp/12",
                raw,
                "text/html",
                "Bank",
                "finance",
            ).items
            self.assertIsNone(match(item, "finance", DAY))
        sport = role(
            kind="event",
            title="Volleyball",
            company="Local Club",
            description="Please make your payment in advance.",
            date="2031-02-01",
        )
        self.assertIsNone(match(sport, "calendar", DAY))

    def test_university_resources_are_not_an_application_destination(self):
        item = role(
            url="https://campus.example/career-preparation/internship/fass-internship/resources"
        )
        self.assertIsNone(match(item, "campus", DAY))
