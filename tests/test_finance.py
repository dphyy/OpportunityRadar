"""Synthetic Singapore listings and priority recruiting routes."""

from datetime import datetime, timedelta, timezone
import json
from unittest import TestCase
from unittest.mock import patch

from oppbot.collect import board_endpoint, extract
from oppbot.model import Listing, match
from oppbot.routes import GOV_JOBS, UBS_EVENTS, QC_FEED, listing_link
from tests.test_bot import SAMPLE, DAY
from tests.test_campus_jobs import role_page, MIRROR


def parse(url, raw, publisher="Board", purpose="portal"):
    return extract(url, raw, "text/html", publisher, purpose, True, day=DAY)


@patch("oppbot.model.configured", lambda: SAMPLE)
class FinanceTests(TestCase):
    def test_notify_employer_binding_and_freshness(self):
        job = "https://higher.gs.com/roles/111"

        def vacancy(link=job, **changes):
            return parse(
                MIRROR,
                role_page(
                    "Quantitative Strats | Summer Analyst",
                    link,
                    hiringOrganization={"name": "Goldman Sachs"},
                    **changes,
                ),
            )

        row = vacancy().items[0]
        self.assertTrue(match(row, "portal", DAY))
        self.assertEqual((row.source, row.url, row.official), (MIRROR, job, False))
        self.assertFalse(vacancy("https://higher.gs.com.invalid/roles/111").items)
        self.assertFalse(
            vacancy(
                "https://visa.wd5.myworkdayjobs.com/Visa_Early_Careers/job/Singapore/abc"
            ).items
        )
        self.assertFalse(
            vacancy(datePosted=(DAY - timedelta(days=18)).isoformat()).items
        )
        self.assertFalse(vacancy(description="Applications closed").items)
        self.assertFalse(vacancy(jobLocation={"address": {"addressCountry": ""}}).items)

    def test_notify_programme_dates(self):
        link = "https://blackstone.wd1.myworkdayjobs.com/Blackstone_Campus_Careers/job/Singapore/Online_111"

        def event(deadline):
            return parse(
                MIRROR,
                role_page(
                    "Blackstone APAC Future Leaders 2031 (Online)",
                    link,
                    hiringOrganization={"name": "Blackstone"},
                    description="Online for APAC students. Program date: 2 February 2031. "
                    + deadline,
                ),
            )

        self.assertTrue(event("Application closes on November 1, 2030").quiet)
        self.assertFalse(event("").items)
        opened = event("Apply by January 2, 2031").items[0]
        self.assertEqual(
            (opened.kind, opened.date, opened.deadline),
            ("event", "2031-02-02", "2031-01-02"),
        )

    def test_notify_index_does_not_follow_promotions(self):
        root = "https://notify.careers/companies/visa/internships"

        def card(name, place="Singapore"):
            return f'<a href="/postings/a-b"><h3>{name}</h3><p>Visa · {place} · Dec 6, 2030</p></a>'

        self.assertTrue(parse(root, card("Summer Intern", "Unspecified")).quiet)
        self.assertFalse(parse(root, '<a href="/postings/a-b">expired</a>').quiet)
        self.assertEqual(
            parse(root, card("Visa Fintech Foundations", "APAC")).links,
            ["https://notify.careers/postings/a-b"],
        )
        self.assertFalse(parse(root, card("Finance Manager")).links)

    def test_ubs_apac_table(self):
        pending = "<main><h3>APAC</h3><p>New events to be announced soon!</p></main>"
        self.assertTrue(parse(UBS_EVENTS, pending).quiet)
        html = '<main><h3>APAC</h3><table><tr><td>Insight Day</td><td>14 Feb 2031</td><td>9am</td><td>Virtual</td><td><a href="https://events.ubs.com/day">Register</a></td></tr></table></main>'
        hit = parse(UBS_EVENTS, html).items[0]
        self.assertTrue(match(hit, "finance", DAY))
        for bad in [
            html.replace("APAC", "Archive"),
            html.replace("2031", "2030"),
            html.replace("ubs.com", "ubs.com.example"),
        ]:
            self.assertFalse(parse(UBS_EVENTS, bad).items)

    def test_gov_available_only_and_no_placeholder_dates(self):
        now = int(
            datetime.combine(DAY, datetime.min.time(), timezone.utc).timestamp() * 1000
        )
        row = dict(
            name="Data Science Intern",
            agency="Agency",
            id="123/" + "0" * 36,
            jobSource="hrp",
            employmentType="Internship",
            isAvailable=True,
            closingTimestamp=now + 86400000,
            activityTimestamp=now,
        )

        def page(**changes):
            data = json.dumps({"jobs": [dict(row, **changes)] * 2})
            return parse(
                GOV_JOBS,
                "<script>self.__next_f.push(" + json.dumps([1, data]) + ")</script>",
            )

        self.assertEqual(len(page().items), 1)
        self.assertFalse(page().items[0].deadline)
        for bad in [
            dict(isAvailable=False),
            dict(closingTimestamp=now - 86400000),
            dict(id="../escape"),
            dict(activityTimestamp=0),
        ]:
            self.assertFalse(page(**bad).items)

    def test_offcycle_scope_and_feed(self):
        root = "https://offcycle.net/internships/city/singapore"
        link = (
            "https://ocbc.wd102.myworkdayjobs.com/External/job/OCBC-Singapore/Intern_11"
        )
        row = f'<li class="role"><a class="rt" href="{link}">Data Intern</a></li>'
        self.assertEqual(
            parse(root, row + row + row.replace("Singapore", "Unspecified")).links,
            [link],
        )
        self.assertTrue(listing_link(root, link))
        self.assertFalse(listing_link(root, root + "/page-2"))
        qc = "https://quantchallenges.com/challenges/discover-citadel-qc-123"
        xml = f'<?xml version="1.0"?><feed><entry><id>{qc}</id><summary>APAC</summary></entry><entry><id>https://example.org</id><summary>APAC</summary></entry></feed>'
        self.assertEqual(parse(QC_FEED, xml).links, [qc])
        self.assertIn(
            "/boards/example/jobs",
            board_endpoint("https://job-boards.anz.greenhouse.io/example"),
        )

    def test_internship_mentioned_in_experience(self):
        def score(name, desc):
            return match(
                Listing(
                    name,
                    "Firm",
                    "https://example.org/x",
                    "https://example.org/x",
                    desc,
                    "Singapore",
                    "internship",
                ),
                "finance",
                DAY,
            )

        self.assertFalse(
            score("Graduate Quant Developer", "Demonstrated through internships.")
        )
        self.assertFalse(score("Quantitative Researcher Intern, PhD or Postdoc", ""))
        self.assertFalse(
            score("AI Intern", "Full-time internship for at least 6 months")
        )
        self.assertTrue(score("AI Intern", "Prior internship experience helpful."))

    def test_mixed_board_cooldown_keeps_other_tenants_and_deferred_jobs(self):
        from unittest.mock import Mock
        from oppbot.engine import scan
        from oppbot.web import Deferred

        root = "https://offcycle.net/internships/city/singapore"
        first = (
            "https://ocbc.wd102.myworkdayjobs.com/External/job/OCBC-Singapore/Intern_11"
        )
        second = first.replace("ocbc.wd102", "citicclsa.wd3")
        source = dict(url=root, purpose="portal", publisher="OffCycle")
        links = [first, first + "2", second]
        body = "".join(
            f'<li class="role"><a class="rt" href="{u}">Data Intern</a></li>'
            for u in links
        )
        until = datetime.now(timezone.utc) + timedelta(hours=1)
        web = Mock()

        def read(url):
            if url == root:
                return root, body, "text/html"
            if url == first:
                raise Deferred(until)
            return url, role_page("Data Analyst Internship", url), "text/html"

        web.read.side_effect = read
        result = scan(source, web, DAY)
        self.assertEqual(result.remaining, [first, first + "2"])
        self.assertEqual(result.retry_at, until)
        self.assertEqual([i.url for i in result.found], [second])
        self.assertEqual(web.read.call_count, 3)

    def test_tracker_uses_only_fresh_verified_employer_postings(self):
        from oppbot.routes import TRACKER_SG

        link = "https://www.dreamworkhq.com/job/" + "a" * 36
        raw = f"Updated **{DAY.isoformat()}**\n| **[American Express](https://example.org)** | [Data Science Intern]({link}?tag=1) | Singapore |  | 1d |"
        self.assertEqual(parse(TRACKER_SG, raw).links, [link])
        self.assertFalse(parse(TRACKER_SG, raw.replace("1d", "23d")).links)
        dest = "https://egug.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/1234"
        body = role_page(
            "Data Science Intern", dest, hiringOrganization={"name": "American Express"}
        ).replace("Apply now", "View original posting")
        self.assertEqual(parse(link, body).items[0].url, dest)
        self.assertFalse(parse(link, body.replace("egug.", "other.")).items)
        self.assertFalse(listing_link(TRACKER_SG, "https://github.com/other"))

    def test_point72_dated_programme_and_unspecified_cohort(self):
        board = "https://boards-api.greenhouse.io/v1/boards/point72/jobs?content=true"

        def read(place, desc):
            job = dict(
                id=1,
                absolute_url="https://job-boards.greenhouse.io/point72/jobs/1",
                title="Point72 Academy Coffee Chats — Class of 2033",
                location={"name": place},
                content=desc,
            )
            return parse(board, json.dumps({"jobs": [job]}), "Point72", "finance").items

        self.assertFalse(read("Singapore", "Register now"))
        body = "Apply by 10 January 2031"
        event = read("Singapore", body)[0]
        self.assertEqual((event.kind, event.deadline), ("event", "2031-01-10"))
        self.assertTrue(match(event, "finance", DAY))
        self.assertFalse(match(read("Unspecified", body)[0], "finance", DAY))

    def test_form_link_keeps_old_board_alias_and_role_id(self):
        from oppbot.model import keys

        for board in ("towerresearchcapital", "squarepointcapital"):
            url = (
                f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
            )
            original = "https://employer.example/jobs?gh_jid=1234"
            job = dict(
                id=1234,
                absolute_url=original,
                title="Quantitative Developer Intern",
                location={"name": "Singapore"},
            )
            item = parse(url, json.dumps({"jobs": [job]}), "Firm", "finance").items[0]
            self.assertEqual(
                item.url,
                f"https://job-boards.greenhouse.io/embed/job_app?for={board}&token=1234",
            )
            self.assertTrue(any(original in alias for alias in keys(item)))
            self.assertEqual(item.req, "1234")

    def test_alternative_starts_keep_the_actual_end(self):
        def score(end):
            desc = "Internship period: May/June 2031 to " + end + " 2031"
            return match(
                Listing(
                    "Quant Intern",
                    "Firm",
                    "https://example.org/job",
                    "https://example.org/job",
                    desc,
                    "Singapore",
                    "internship",
                ),
                "finance",
                DAY,
            )

        self.assertEqual(score("August").intake, "May/June 2031 to August 2031")
        self.assertFalse(score("December"))

    def test_tracker_migration_drops_unrelated_global_links_then_resumes(self):
        from unittest.mock import Mock
        from oppbot.engine import scan
        from oppbot.routes import TRACKER_SG

        root = "https://github.com/dreamworkhq/Tech-Internships-2027/blob/main/international/singapore.md"
        job = "https://www.dreamworkhq.com/job/" + "a" * 36
        stale = job.replace("aaa", "bbb")
        raw = f"Updated **{DAY.isoformat()}**\n| **[American Express](https://example.org)** | [Data Science Intern]({job}) | Singapore |  | 1d |"
        source = dict(
            publisher="Community Singapore tracker",
            purpose="portal",
            url=root,
            frontier=[stale],
            visited=[root, job],
        )
        web = Mock()
        web.read.return_value = (TRACKER_SG, raw, "text/plain")
        first = scan(source, web, DAY, pages=1)
        self.assertEqual(first.remaining, [job])
        web.read.reset_mock()
        web.read.return_value = (job, "", "text/html")
        scan(
            dict(source, frontier=first.remaining, visited=first.visited),
            web,
            DAY,
            pages=1,
        )
        web.read.assert_called_once_with(job)

    def test_quant_recheck_local_cohort_while_finishing_queue(self):
        from unittest.mock import Mock
        from oppbot.engine import scan
        from oppbot.routes import QC_STUDENTS

        current = "https://quantchallenges.com/challenges/discover-citadel-qc-121"
        old = "https://quantchallenges.com/challenges/remote-qc-122"
        web = Mock()
        web.read.side_effect = lambda url: (
            url,
            f'<main><a href="{current}">Discover Citadel Singapore Accepting entries</a></main>'
            if url == QC_STUDENTS
            else "",
            "text/html",
        )
        scan(
            dict(
                url=QC_STUDENTS,
                publisher="Quant Challenges",
                purpose="calendar",
                frontier=[old],
                visited=[current, QC_STUDENTS],
            ),
            web,
            DAY,
            pages=3,
        )
        self.assertEqual(
            [c.args[0] for c in web.read.call_args_list], [QC_STUDENTS, current, old]
        )
