import json
import os
import unittest
from datetime import timedelta
from unittest.mock import Mock, patch
from oppbot.collect import extract
from oppbot.engine import scan
from oppbot.routes import PWC_NOTIFY, PWC_BOARD, TEMASEK
from oppbot.model import match, keys
from oppbot.syndicated import NOTIFY, directory
from tests.test_bot import DAY, SAMPLE

FIRST = "https://jobs.temasek.com.sg/job/AI-Automation-Intern/101"
SECOND = "https://jobs.temasek.com.sg/job/Finance-Intern/102"
NEXT = TEMASEK + "&startrow=25"
WORKDAY = (
    PWC_BOARD.rsplit("/", 1)[0]
    + "/job/Singapore/Consulting--Data--Jan---Jun-27-_12345WD"
)
MIRROR = "https://notify.careers/postings/aa-bb"


def detail(
    title="Data Analytics Intern (May - Jul 2031)", location="SG, 238891", job="101"
):
    return f"""<h1>{title}</h1><span data-careersite-propertyid="location">{location}</span>
    <span data-careersite-propertyid="description">For undergraduates. Build forecasting models. Apply by 10 May 2031</span>
    <a href="/talentcommunity/apply/{job}/?locale=en_SG">Apply now</a>"""


def role_page(
    title="Data &amp; Analytics Mid Year Internship (May to July 2031)",
    link=WORKDAY,
    **changes,
):
    record = {
        "@type": "JobPosting",
        "title": title,
        "description": "Undergraduate consulting internship.",
        "hiringOrganization": {"name": "PricewaterhouseCoopers (PwC)"},
        "jobLocation": {"address": {"addressCountry": "Singapore"}},
        "datePosted": DAY.isoformat(),
        **changes,
    }
    return (
        '<script type="application/ld+json">'
        + json.dumps(record)
        + "</script>"
        + f'<a href="{link}">Apply now</a>'
    )


def parse(url, raw):
    return extract(url, raw, "text/html", "Host", "portal", day=DAY)


@patch("oppbot.model.configured", lambda: SAMPLE)
class CampusTests(unittest.TestCase):
    def test_search_navigation_noises_and_resume(self):
        def row(link, title, place):
            return f'<tr class="data-row"><td><a class="jobTitle-link" href="{link}">{title}</a><span class="jobLocation">{place}</span></td></tr>'

        search = (
            row(FIRST, "AI & Automation Intern", "SG, 238891") * 2
            + row(SECOND, "Vice President", "SG")
            + row(SECOND, "Intern", "Location pending")
        )
        search += '<div class="pagination"><a href="?q=intern">1</a><a href="?q=intern&amp;startrow=25">2</a></div>'
        pages = {
            TEMASEK: search,
            FIRST: detail(),
            NEXT: row(SECOND, "Finance Intern", "Singapore"),
            SECOND: detail("Finance Intern (Jan - Jun 2031)", job="102"),
        }
        web = Mock()
        web.read.side_effect = lambda url: (url, pages[url], "text/html")
        source = dict(
            url="https://www.temasek.com.sg/en/about-us/careers",
            publisher="Temasek",
            purpose="finance",
        )
        one = scan(source, web, DAY, pages=2)
        self.assertEqual(one.remaining, [NEXT])
        self.assertEqual(one.found[0].url, FIRST)
        self.assertEqual(one.found[0].deadline, "2031-05-10")
        self.assertEqual(one.found[0].company, "Temasek")
        two = scan(
            dict(source, visited=one.visited, frontier=one.remaining), web, DAY, pages=2
        )
        self.assertEqual((two.records, len(two.found)), (1, 0))
        self.assertEqual(
            [c.args[0] for c in web.read.call_args_list], [TEMASEK, FIRST, NEXT, SECOND]
        )

    def test_temasek_filled_empty_unspecified_and_missing_control(self):
        self.assertTrue(parse(TEMASEK, "No jobs found").quiet)
        self.assertFalse(parse(TEMASEK, "Loading vacancies").quiet)
        self.assertFalse(parse(FIRST, detail(job="other")).items)
        self.assertFalse(parse(FIRST, detail(location="Location pending")).items)
        self.assertTrue(parse(FIRST, "Sorry, this position has been filled.").quiet)
        # The December 2026 search included this incompatible full-time cohort.
        page = extract(
            FIRST,
            detail("AI & Automation Intern, Procurement (Jan - Jun 2027)"),
            "text/html",
            "Temasek",
            "finance",
            day=DAY.replace(year=2026),
        )
        self.assertEqual(page.items[0].req, "101")

    def test_pwc_secondary_current_local_and_only_employer_destinations(self):
        board = f'<a href="{MIRROR}">Internship · PwC Singapore</a><a href="/postings/bb">Internship · Unspecified</a>'
        self.assertEqual(parse(PWC_NOTIFY, board).links, [MIRROR])
        for html in (
            role_page("Graduate Programme"),
            role_page(link="https://example.org/apply"),
            role_page(jobLocation="Unspecified"),
            role_page(datePosted="2030-10-01"),
            role_page(validThrough="2030-11-30"),
            role_page() + "Posting has expired",
            role_page(hiringOrganization="Unrelated"),
        ):
            self.assertFalse(parse(MIRROR, html).items)
        optional = role_page(
            "Workforce Transformation Internship (May - Jul 2031)",
            description="Consulting. Optional Skills AI Fluency, AI Tools Desired Languages",
        )
        self.assertFalse(match(parse(MIRROR, optional).items[0], "portal", DAY))
        self.assertFalse(
            match(
                parse(
                    MIRROR,
                    role_page("Data Analyst Off Cycle Internship (Jul - Dec 31)"),
                ).items[0],
                "portal",
                DAY,
            )
        )

    def test_old_directory_row_and_stale_slug(self):
        raw = f"Updated {DAY}\n| PwC | Data Analyst Intern (May - Jul 31) | Singapore | [Apply]({WORKDAY}) | Oct 1 |"
        self.assertFalse(directory(NOTIFY + "summer", raw, DAY).items)
        current = directory(
            NOTIFY + "summer", raw.replace("Oct 1", "Dec 1"), DAY
        ).items[0]
        direct = parse(WORKDAY, role_page()).items[0]
        self.assertTrue(match(direct, "employer", DAY))
        self.assertTrue(match(current, "portal", DAY))
        self.assertEqual(direct.req, "12345WD")
        self.assertTrue(set(keys(current)) & set(keys(direct)))

    @unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Postgres disabled")
    def test_cross_post_and_replay_deliver_once(self):
        from tests.test_store import StorageTests

        case = StorageTests()
        case.setUp()
        self.addCleanup(case.tearDown)
        store = case.store
        for url in (MIRROR, WORKDAY, MIRROR):
            item = match(parse(url, role_page()).items[0], "portal", DAY)
            store.save(item, DAY)
        rows = store.pending(DAY, "internship")
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["data"]["official"])
        store.bundle(DAY, "internship", False)
        store.save(item, DAY + timedelta(days=1))
        self.assertFalse(store.pending(DAY + timedelta(days=1), "internship"))
        other = match(
            parse(
                WORKDAY, role_page("Data & Analytics Internship (May to August 2031)")
            ).items[0],
            "employer",
            DAY,
        )
        store.save(other, DAY)
        self.assertEqual(len(store.pending(DAY + timedelta(days=1), "internship")), 1)
