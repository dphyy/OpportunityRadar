from datetime import date, datetime, timezone, timedelta
import os
from email.utils import format_datetime
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from oppbot.collect import extract
from oppbot.engine import scan
from oppbot.model import keys, match
from oppbot.routes import CFG, GIC_EVENTS, PUBLISHING_PAGES
from oppbot.syndicated import directory, NOTIFY
from oppbot.web import Deferred, Web, retry_time
from tests.test_bot import DAY, SAMPLE


GS = "https://www.goldmansachs.com/careers/students/asia-possibilities-series"
VISA = PUBLISHING_PAGES["https://www.visa.com.sg/careers.html"]


def announcement(status, title="Goldman Sachs Asia Possibilities Series"):
    return f"""<main><h1>{title}</h1>{status} Date: 22 April 2031
    Event Venue: Virtual APAC Industry: Finance
    <a href="/signup">Register</a>
    <footer>Register by 10 April 2031</footer></main>"""


@patch("oppbot.model.configured", lambda: SAMPLE)
class RecruitingTests(TestCase):
    def test_registration_evidence_and_distinct_edition(self):
        def parse(body):
            return extract(GS, body, "text/html", "Goldman Sachs", "seasonal", day=DAY)

        self.assertFalse(parse(announcement("")).items)
        self.assertTrue(parse(announcement("Applications are closed")).quiet)
        body = announcement("Applications have reopened")
        (one,) = parse(body).items
        self.assertTrue(match(one, "seasonal", DAY))
        campus = extract(
            CFG + "/details/1",
            announcement("Register by 10 April 2031", "Asia Possibilities Series"),
            "text/html",
            "NUS CFG",
            "campus",
            day=DAY,
        )
        self.assertTrue(set(keys(one)) & set(keys(campus.items[0])))
        (two,) = parse(body.replace("2031", "2032")).items
        self.assertFalse(set(keys(one)) & set(keys(two)))
        self.assertFalse(parse(body.replace("2031", "2026")).items)
        wrong = parse(
            body.replace("Applications", "Only open to NTU students. Applications")
        )
        self.assertFalse(match(wrong.items[0], "seasonal", DAY))

    def test_calendar_rechecks_seen_cards_and_discovers_fresh_detail(self):
        seen = CFG + "/details/1"
        fresh = CFG + "/details/2"
        old = CFG + "/details/3"
        source = dict(
            url=CFG,
            publisher="Campus",
            purpose="campus",
            visited=[seen],
            frontier=[old],
        )
        pages = {
            CFG: f'<a href="{seen}">Goldman Sachs</a><a href="{fresh}">Visa Fintech Foundations</a>',
            seen: announcement("Register by 10 April 2031"),
            fresh: announcement(
                "Register by 10 April 2031", "Visa Fintech Foundations"
            ),
            old: "",
        }
        web = Mock()
        web.read.side_effect = lambda u: (u, pages[u], "text/html")
        result = scan(source, web, DAY, pages=4)
        self.assertEqual(
            {item.company for item in result.found}, {"Goldman Sachs", "Visa"}
        )
        self.assertEqual(web.read.call_count, 4)

    def test_gic_closed_editions_before_the_event_and_index_alone(self):
        w = Mock()
        source = dict(url=GIC_EVENTS, publisher="GIC", purpose="finance")
        pages = {
            "https://gic.careers/events/discover-gic-2026": "<h1>Discover GIC 2026</h1>13 August, 2026 GIC Singapore Students. Registrations are closed!",
            "https://gic.careers/events/codetoimpact-hackathon-2026": "<h1>#CODETOIMPACT Hackathon 2026</h1>18 September, 2026 GIC Singapore Undergraduates. Online technical assessment. Registrations are now closed.",
        }
        pages[GIC_EVENTS] = (
            "<urlset>"
            + "".join(f"<url><loc>{u}</loc></url>" for u in pages)
            + "</urlset>"
        )
        w.read.side_effect = lambda u: (
            u,
            pages[u],
            "application/xml" if u == GIC_EVENTS else "text/html",
        )
        result = scan(source, w, date(2026, 5, 1))
        self.assertEqual([r[2] for r in result.checks], ["closed", "closed"])
        self.assertEqual(result.found, [])
        self.assertIn("undergraduates Singapore", str(result.evidence))
        self.assertEqual(scan(source, w, date(2026, 5, 1), pages=1).readable, 0)
        pages[next(iter(pages))] = (
            "<h1>Investment conference</h1>Singapore, 13 August 2026 <a href='/register'>Register</a>"
        )
        result = scan(source, w, date(2026, 5, 1))
        self.assertIn("No GIC student", str(result.errors))
        self.assertEqual(result.found, [])

    def test_retry_after_and_shared_tenant(self):
        future = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(hours=3)
        self.assertEqual(retry_time(format_datetime(future)), future)
        web = Web()
        response = MagicMock()
        response.__enter__.return_value = response
        response.is_redirect = False
        response.status_code = 429
        response.headers = {"Retry-After": "600"}
        with patch("oppbot.web.requests.get", return_value=response) as get:
            for url in [VISA, VISA.replace("wd5", "wd2")]:
                with self.assertRaises(Deferred):
                    web._fetch(url)
            self.assertEqual(get.call_count, 1)
        with patch.object(
            web, "_request", return_value=("url", "body", "html")
        ) as request:
            for _ in range(2):
                web._fetch(VISA.replace("visa.", "blackstone."))
            request.assert_called_once()

    def test_directory_snapshot_does_not_reopen_old_listing(self):
        raw = """Updated 2030-12-08
| Visa | Data Science Intern | Singapore | [Apply](https://visa.wd5.myworkdayjobs.com/Visa_Early_Careers/job/Singapore/Example) | Nov 1 |"""
        self.assertFalse(directory(NOTIFY + "summer", raw, DAY).items)
        self.assertTrue(
            directory(NOTIFY + "summer", raw.replace("Nov 1", "Dec 8"), DAY).items
        )

    def test_publisher_redirect_preserves_trailing_slash(self):
        web = Web()
        start = "https://gic.careers/events/discover-gic"
        with (
            patch(
                "oppbot.web.socket.getaddrinfo",
                return_value=[(None, None, None, None, ("8.8.8.8", 443))],
            ),
            patch.object(
                web,
                "_fetch",
                side_effect=[start + "/", (start + "/", "event", "text/html")],
            ) as fetch,
        ):
            self.assertEqual(web.read(start, robots=False)[0], start + "/")
            self.assertEqual(fetch.call_args.args[0], start + "/")

    @patch.dict(os.environ, MATCH_PROFILE='{"version":2,"source_packs":["nus"]}')
    def test_resume_other_campus_routes_without_registration_or_navigation(self):
        old = CFG + "/details/123"
        signup = "https://recruiting360.avature.net/Events"
        web = Mock()
        web.read.side_effect = [
            (CFG, "<h1>Calendar of Events</h1>", "text/html"),
            (old, '<a href="/internships">Internships</a>', "text/html"),
        ]
        result = scan(
            dict(
                url=CFG,
                publisher="Campus",
                purpose="campus",
                frontier=[old, signup, "https://events.example/student-workshop"],
                visited=[CFG],
            ),
            web,
            DAY,
        )
        self.assertEqual([c.args[0] for c in web.read.call_args_list], [CFG, old])
        self.assertFalse(result.remaining)
        self.assertEqual(result.readable, 0)
