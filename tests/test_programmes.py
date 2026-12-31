import json
from datetime import timedelta
from unittest.mock import Mock, patch
import unittest

from oppbot.collect import extract
from oppbot.engine import scan
from oppbot.model import keys, match
from oppbot.routes import CFG, PWC_BOARD
from oppbot.syndicated import QUANT, NOTIFY, directory
from tests.test_bot import DAY, SAMPLE


@patch("oppbot.model.configured", lambda: SAMPLE)
class ProgrammeTests(unittest.TestCase):
    def test_new_visa_edition_preserves_registration(self):
        url = CFG + "/details/123"
        raw = """<main><h1>Visa Fintech Foundations (VFF)</h1>
        Program Dates: May 16th - 19th, 2031
        Event Venue: Singapore Industry: Banking
        <a href="https://visa.wd5.myworkdayjobs.com/Visa_Early_Careers/page/123">Register</a></main>"""
        page = extract(url, raw, "text/html", "NUS CFG", "campus", day=DAY)
        (item,) = page.items
        self.assertEqual(
            (item.date, item.company, item.kind), ("2031-05-16", "Visa", "event")
        )
        self.assertIn("/page/123", item.url)
        self.assertIsNotNone(match(item, "campus", DAY))
        self.assertTrue(
            extract(
                url, raw.replace("2031", "2030"), "text/html", "Host", "campus", day=DAY
            ).quiet
        )

    def test_workday_programme_is_an_event(self):
        url = "https://blackstone.wd1.myworkdayjobs.com/Campus/job/123"
        data = {
            "@type": "JobPosting",
            "title": "Blackstone APAC Future Leaders Program 2031 (Online)",
            "description": "Application deadline: January 18, 2031",
        }
        page = extract(
            url,
            '<script type="application/ld+json">' + json.dumps(data) + "</script>",
            "text/html",
            "Blackstone",
            "finance",
            day=DAY,
        )
        self.assertEqual(match(page.items[0], "finance", DAY).kind, "event")

    def test_calendar_refresh_does_not_starve_resume_queue(self):
        old = CFG + "/details/1"
        new = CFG + "/details/3"
        other = CFG + "/details/2"
        source = dict(
            url=CFG, publisher="Host", purpose="campus", frontier=[old], visited=[CFG]
        )
        web = Mock()
        web.read.side_effect = [
            (
                CFG,
                f'<a href="{other}">Workshop</a><a href="{new}">Goldman Sachs Engineering Academy</a>',
                "text/html",
            ),
            (
                new,
                '<main><h1>Goldman Sachs Engineering Academy</h1>Date: 22 April 2031 Event Venue: NUS Industry: Banking <a href="/signup">Register</a></main>',
                "text/html",
            ),
            (old, "", "text/html"),
        ]
        result = scan(source, web, DAY, pages=3)
        self.assertEqual([c.args[0] for c in web.read.call_args_list], [CFG, new, old])
        self.assertEqual(result.remaining, [other])
        self.assertEqual(result.found[0].company, "Goldman Sachs")

    def test_direct_links_survive_while_shared_table_and_reposts_do_not_merge_employers(
        self,
    ):
        raw = """updated 2030-12-08
## Internships
| **Citadel** | [Quant Intern](https://www.citadel.com/careers/details/quant/) | Singapore | Research | — | Oct |
| ↳ | [Quant Intern](https://www.citadelsecurities.com/careers/details/quant/) | Singapore | Research | — | Oct |
| ↳ | [Quant Intern](https://www.citadel.com/careers/details/quant/) | Singapore | Research | — | Oct |
| ↳ | [Data Intern](https://example.com/careers/details/data/) | Singapore | General | — | Oct |
| ↳ | [Data Intern](https://www.citadel.com/careers/details/data/) | Unspecified | General | — | Oct |
## Graduate roles
| ↳ | [Former Intern](https://www.citadel.com/careers/details/graduate/) | Singapore | General | — | Oct |"""
        a, b = directory(QUANT, raw, DAY).items
        self.assertEqual((a.company, b.company), ("Citadel", "Citadel Securities"))
        self.assertFalse(set(keys(a)) & set(keys(b)))
        self.assertFalse(directory(QUANT, raw, DAY + timedelta(days=5)).items)
        self.assertFalse(
            directory(QUANT, raw.replace("updated", "published"), DAY).items
        )

    def test_directory_respects_local_windows_and_escaped_pipes(self):
        raw = r"""Last updated: 2030-12-07
| **Goldman Sachs** | 2031 \| APEJ \| Singapore \| Quantitative Strats \| Summer Analyst | Singapore | [Apply](https://higher.gs.com/roles/111) | Dec 1 |
| **PwC** | Data Analyst Internship (Jul - Dec 31) | Singapore | [Apply](https://pwc.wd3.myworkdayjobs.com/Global_Campus_Careers/job/Singapore/abc) | Dec 1 |"""
        good, bad = directory(NOTIFY + "summer", raw, DAY).items
        self.assertIn("|", good.title)
        self.assertIsNotNone(match(good, "portal", DAY))
        self.assertIsNone(match(bad, "portal", DAY))

    def test_pwc_global_board_excludes_unassigned_and_unrelated_pages(self):
        root = PWC_BOARD.rsplit("/", 1)[0]
        url = root + "/job/Singapore/Data-Science-Internship"
        xml = (
            "<urlset>"
            + "".join(
                f"<url><loc>{u}</loc></url>"
                for u in [
                    url,
                    url.replace("Singapore", "Unassigned"),
                    root + "/job/Singapore/Accountant",
                    url.replace("wd3.", "other."),
                ]
            )
            + "</urlset>"
        )
        self.assertEqual(
            extract(PWC_BOARD, xml, "application/xml", "PwC", "employer").links, [url]
        )

    def test_competition_needs_registration_cutoff_and_geography(self):
        from oppbot.routes import ML_CONTESTS

        base = dict(
            platform="Kaggle",
            tags=["classification"],
            name="Predict demand",
            url="https://www.kaggle.com/competitions/predict?ref=listing",
            deadline="8 March 2031",
        )

        def parse(**changes):
            rows = json.dumps([{**base, **changes}])
            return extract(
                ML_CONTESTS,
                f"<div data-competitions='{rows}'></div>",
                "text/html",
                "Kaggle",
                "calendar",
                day=DAY,
            )

        self.assertFalse(parse().items)
        self.assertFalse(parse(**{"registration-deadline": "8 March 2030"}).items)
        cutoff = {"registration-deadline": "1 March 2031"}
        (item,) = parse(**cutoff).items
        self.assertEqual(item.deadline, "2031-03-01")
        self.assertIsNone(match(item, "calendar", DAY))
        (eligible,) = parse(note="Worldwide participation", **cutoff).items
        self.assertTrue(match(eligible, "calendar", DAY))
        self.assertEqual(eligible.url, "https://www.kaggle.com/competitions/predict")
