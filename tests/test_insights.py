"""Student programme discovery, date gates and cross-source identity."""

import json
import unittest
from unittest.mock import patch, Mock

from oppbot.model import keys, match, evaluate
from oppbot.collect import extract
from oppbot.engine import scan
from oppbot.routes import CFG, HSBC, EARLY, HRT_JOB, SFA, listing_link
from tests.test_bot import SAMPLE, DAY


def page(url, raw):
    return extract(url, raw, "text/html", "Campus", "campus", day=DAY)


@patch("oppbot.model.configured", lambda: SAMPLE)
class InsightTests(unittest.TestCase):
    def test_hrt_lead_never_alerts_without_matching_board_record(self):
        row = '| **[OPEN]** | Hudson River Trading | Explore HRT | Singapore | <a href="https://www.hudsonrivertrading.com/careers/job/?gh_jid=123">'
        detail = HRT_JOB + "123"
        leads = page(
            EARLY,
            "\n".join(
                [
                    row,
                    row,
                    row.replace("123", "456").replace("OPEN", "CLOSED"),
                    row.replace("123", "789").replace("Singapore", "Unspecified"),
                ]
            ),
        )
        self.assertEqual(leads.links, [detail])
        self.assertFalse(leads.items)
        self.assertFalse(listing_link(EARLY, detail + "?fake"))
        job = dict(
            id=123,
            title="Explore HRT",
            absolute_url="https://www.hudsonrivertrading.com/careers/job/?gh_jid=123",
            content="Singapore: March 17–19, 2031",
        )
        (item,) = page(detail, json.dumps(job)).items
        (original,) = extract(
            HRT_JOB.rstrip("/"),
            json.dumps({"jobs": [job]}),
            "application/json",
            "Hudson River Trading",
            "finance",
            day=DAY,
        ).items
        self.assertEqual(keys(item), keys(original))
        self.assertTrue(match(item, "seasonal", DAY))
        for changes in (
            dict(id=345),
            dict(title="Full-time Trader"),
            dict(content="Unspecified only"),
        ):
            self.assertFalse(page(detail, json.dumps(job | changes)).items)

    def test_hsbc_singapore_scope_and_exact_placement(self):
        url = (
            "https://apply.careers.hsbc.com/emergingtalent/job/Singapore-Internship/12"
        )
        card = f'<a href="{url}">View vacancy</a>'
        html = (
            '<li class="program-item"><article>'
            + card * 2
            + card.replace("Singapore", "Unspecified")
            + "</article></li>"
        )
        self.assertEqual(page(HSBC, html).links, [url])
        self.assertFalse(listing_link(HSBC, url.replace(".com/", ".com.invalid/")))
        raw = """<div class="job"><h1>Student Work Placement Internship</h1>
        Location: Singapore Start Date and Duration: Mon May 10, 2031; 12 Weeks
        Opening Date: Mon Nov 30, 2030 Closing Date: Sun Feb 28, 2031
        Global Payment Solutions. Be expected to graduate in December 2031 or later.
        <a href="/talentcommunity/apply/12/">Apply now</a></div>"""
        (item,) = page(url, raw).items
        self.assertTrue(match(item, "finance", DAY))
        self.assertEqual(
            (item.intake, item.deadline), ("2031-05-10 · 12 weeks", "2031-02-28")
        )
        for bad in [
            raw.replace("May 10", "Jan 10"),
            raw.replace("2031 or later", "2035 or later"),
        ]:
            self.assertIsNone(evaluate(page(url, bad).items[0], "finance", DAY))
        for bad in [
            raw.replace("apply/12", "apply/13"),
            raw.replace("Feb 28, 2031", "Feb 28, 2030"),
            raw.replace("Nov 30, 2030", "Dec 30, 2030"),
        ]:
            self.assertFalse(page(url, bad).items)

    def test_campus_audience_and_registration(self):
        url = CFG + "/details/88"
        raw = """<h1>Banking 101</h1> Students (excl. NUS Business School).
        Register by 02 February 2031. Date: Wednesday, 03 February 2031
        Event Venue: YIH Careerspace Industry: Banking Target Audience: All students
        <a href="https://campus.example/booking">Register</a>"""
        (item,) = page(url, raw).items
        self.assertTrue(match(item, "campus", DAY))
        self.assertEqual(item.deadline, "2031-02-02")
        self.assertEqual(item.url, "https://campus.example/booking")
        self.assertIn("Excludes", item.note)
        restricted = raw.replace(
            "Banking 101", "Point72: Get to Know the Market Intelligence"
        ).replace("All students", "All final year students")
        self.assertIsNone(evaluate(page(url, restricted).items[0], "campus", DAY))
        self.assertTrue(page(url, raw.replace("2031", "2030")).quiet)

    def test_virtual_programme_reuse_and_separate_streams(self):
        url = CFG + "/details/54"
        raw = """<h1>APAC Quant Strats Virtual Insight Day</h1>Goldman Sachs.
        Register by 20 May 2031. Date: 23 May 2031 Event Venue: Virtual/Online Industry: Finance
        <a href="https://employer.example/form">Register</a>"""
        self.assertTrue(page(url, raw.replace("2031", "2030")).quiet)
        (item,) = page(url, raw).items
        self.assertTrue(match(item, "campus", DAY))
        self.assertEqual(item.company, "Goldman Sachs")
        self.assertEqual(keys(item)[0], keys(page(url + "2", raw).items[0])[0])
        self.assertTrue(
            set(keys(item)).isdisjoint(
                keys(page(url, raw.replace("2031", "2032")).items[0])
            )
        )
        self.assertFalse(page(url, raw.replace("Register by 20 May 2031.", "")).items)

    def test_association_replaces_archive_queue_and_requires_registration(self):
        card = """<div class="event-card"><div class="content">
        <a href="/event/youth/">Fintech Youth Day</a><div class="info"><div class="txt">2031-01-09</div></div></div></div>"""
        archive = card.replace("youth", "old").replace("2031", "2030")
        detail = """<title>Fintech Youth Day – Singapore FinTech Association</title>
        <section class="desc">09 January 2031 in Singapore. Career networking.
        <a href="https://host.example/attend">Register here</a></section>"""
        target = SFA + "/youth"
        web = Mock()
        web.read.side_effect = [
            (SFA, card + archive, "text/html"),
            (target, detail, "text/html"),
        ]
        result = scan(
            dict(
                url=SFA,
                purpose="calendar",
                publisher="SFA",
                frontier=[SFA + "/old"],
                visited=[SFA],
            ),
            web,
            DAY,
        )
        self.assertEqual([c.args[0] for c in web.read.call_args_list], [SFA, target])
        self.assertEqual(result.found[0].date, "2031-01-09")
        self.assertTrue(page(SFA, archive).quiet)
        self.assertFalse(
            page(target, detail.replace("Register here", "Learn more")).items
        )
        self.assertFalse(
            page(
                target,
                detail.replace("Career", "Invitation only. Members only. Career"),
            ).items
        )

    def test_secondary_workday_evidence_only_confirms_exact_closed_id(self):
        from oppbot.routes import LEADERS_ARCHIVE

        url = CFG + "/details/15"
        application = "https://blackstone.wd1.myworkdayjobs.com/Blackstone_Campus_Careers/job/XMLNAME-2027-Blackstone-APAC-Future-Leaders-Program--Online-_45896"
        campus = f'<h1>2027 Blackstone APAC Future Leaders Program</h1>Date: 4 February 2027 Event Venue: Virtual/Online Industry: Finance <a href="{application}">Register</a>'
        from datetime import date

        day = date(2026, 12, 1)

        def check(raw):
            return extract(url, raw, "text/html", "NUS CFG", "campus", day=day)

        self.assertEqual(check(campus).links, [LEADERS_ARCHIVE])
        self.assertFalse(check(campus.replace("45896", "45897")).links)
        self.assertTrue(check(campus + " Applications reopened.").items)
        row = {
            "@type": "JobPosting",
            "title": "2027 Blackstone APAC Future Leaders Program (Online)",
            "description": "Application closes on Monday, November 16, 2026",
            "hiringOrganization": {"name": "Blackstone"},
        }
        raw = f'<script type="application/ld+json">{json.dumps(row)}</script><a href="{application}">Apply now</a>'
        self.assertTrue(page(LEADERS_ARCHIVE, raw).quiet)
        self.assertFalse(page(LEADERS_ARCHIVE, raw.replace("45896", "12345")).quiet)
        self.assertFalse(page(LEADERS_ARCHIVE, raw.replace("2026", "2031")).items)

    def test_calendar_data_only_accepts_published_local_links(self):
        from oppbot.routes import IDS

        script = '<script src="/assets/cfg-event.min.js"></script>'
        self.assertEqual(
            page(CFG, script).links, ["https://www.nus.edu.sg/assets/cfg-event.min.js"]
        )
        self.assertFalse(
            page(CFG, script.replace("/assets", "https://outside.example")).links
        )
        self.assertFalse(page(IDS, script).links)
        web = Mock()
        asset = page(CFG, script).links[0]
        detail = CFG + "/details/512"
        web.read.side_effect = [
            (CFG, script, "text/html"),
            (asset, '"/cfg/events/details/512"', "text/javascript"),
            (detail, "<h1>Banking 101</h1>", "text/html"),
        ]
        result = scan(dict(url=CFG, publisher="NUS CFG", purpose="campus"), web, DAY)
        self.assertEqual(
            [c.args[0] for c in web.read.call_args_list], [CFG, asset, detail]
        )
        self.assertFalse(result.readable)
        self.assertFalse(result.found)

    def test_cfa_uses_events_not_email_or_closed_course(self):
        from oppbot.routes import CFA

        card = '<a href="https://cvent.me/form"><div class="cat">CFA event</div><div class="title">University Networking</div><div class="date">3 Jan 2031</div><div class="location">Singapore</div></a>'
        self.assertTrue(page(CFA, card.replace("2031", "2030")).quiet)
        self.assertFalse(
            page(
                CFA,
                card.replace("https://cvent.me/form", "/cdn-cgi/l/email-protection"),
            ).items
        )
        self.assertEqual(page(CFA, card).items[0].date, "2031-01-03")

    def test_payment_internship_needs_current_official_form(self):
        from oppbot.routes import PAYMENTS_TRACKER

        detail = "https://joinbytedance.com/search/123"
        line = f"| **ByteDance** | Global Payment Intern | Singapore | [Apply]({detail}) | Dec 1 |"
        data = "Last updated: 2030-12-06\n" + line
        self.assertEqual(page(PAYMENTS_TRACKER, data).links, [detail])
        self.assertFalse(page(PAYMENTS_TRACKER, data.replace("12-06", "11-06")).links)
        self.assertFalse(
            page(PAYMENTS_TRACKER, data.replace(".com/", ".com.invalid/")).links
        )
        html = "<h2>Global Payment Intern</h2> Location : Singapore Team : Products Employment Type : Intern <button>Apply to this job</button> Responsibilities Build products"
        (role,) = page(detail, html).items
        self.assertTrue(match(role, "portal", DAY))
        self.assertEqual(role.company, "ByteDance")
        for change in [
            html.replace("Singapore", "Unspecified"),
            html.replace("<button>", "<button disabled>"),
            html + " for graduating students who are looking for full-time conversion",
        ]:
            self.assertFalse(page(detail, change).items)
        other = "https://lifeattiktok.com/search/321"
        form = '<h1>Machine Learning Intern</h1> Singapore Intern <a href="/resume/321/apply">Apply Now</a> Responsibilities Develop models'
        self.assertEqual(page(other, form).items[0].company, "TikTok")
        self.assertFalse(page(other, form.replace("321", "123")).items)

    def test_seminar_literals_and_replay(self):
        url = "https://ids.nus.edu.sg/data/seminars_22Nov30.js"
        row = """{ name: 'Quant Seminar', dateTime: "2031-05-10T14:00:00", location: 'NUS', link:'https://events.example/quant', description: 'Quantitative methods' }"""
        raw = (
            "const list = ["
            + row
            + ","
            + row
            + ","
            + row.replace("2031", "2030")
            + "];"
        )
        (item,) = page(url, raw).items
        self.assertEqual(item.date, "2031-05-10")
        self.assertTrue(match(item, "campus", DAY))
        self.assertFalse(
            page(
                url, row.replace("https://events.example/quant", "javascript:fake()")
            ).items
        )
        self.assertTrue(page(url, row.replace("2031", "2030")).quiet)
        self.assertFalse(page(url, row.replace("dateTime", "unknown")).quiet)

    def test_live_calendar_refresh_and_interrupted_work(self):
        from oppbot.routes import CFG_FEED

        landing = f'<script>const url="{CFG_FEED}"</script>'
        old = CFG + "/details/23"
        event = CFG + "/details/25"
        data = json.dumps(
            [
                dict(id=12, title="Old", start="2030-11-01"),
                dict(id=24, title="Other", start="2031-01-01"),
                dict(
                    id=25,
                    title="Goldman Sachs Insight",
                    start="2031-02-01",
                    url="https://outside.example/register",
                ),
                dict(id="../invalid", title="Ignore"),
            ]
        )
        self.assertEqual(page(CFG_FEED, data).links, [event, CFG + "/details/24"])
        web = Mock()
        url = CFG_FEED
        html = '<h1>Goldman Sachs Insight Day</h1>Date: 01 February 2031 Event Venue: Singapore Industry: Finance Register by 23 January 2031 <a href="https://issuer.example/apply">Register</a>'
        docs = {CFG: landing, url: data, old: "", event: html}
        web.read.side_effect = lambda u: (u, docs[u], "text/html")
        result = scan(
            dict(
                url=CFG,
                publisher="Campus",
                purpose="campus",
                frontier=[old],
                visited=[CFG, CFG_FEED],
            ),
            web,
            DAY,
            pages=4,
        )
        self.assertEqual(
            [x.args[0] for x in web.read.call_args_list], [CFG, url, event, old]
        )
        self.assertEqual(len(result.found), 1)
        self.assertEqual(result.remaining, [CFG + "/details/24"])
        self.assertFalse(page(url, "[]").quiet)

    def test_only_explicit_public_calendar_search_can_use_post(self):
        from oppbot.campus_calendar import calendar_uses_post
        from oppbot.routes import CFG_FEED
        from oppbot.web import Web, FetchError

        js = """$.ajax({type:'POST',url:'/cfg/calendar/events',data:{}})"""
        self.assertTrue(calendar_uses_post(js))
        self.assertFalse(calendar_uses_post(js.replace("events", "register")))
        self.assertFalse(calendar_uses_post(js.replace("POST", "GET")))
        self.assertFalse(
            calendar_uses_post(
                "const route='/cfg/calendar/events'; $.post('/register')"
            )
        )
        web = Web()
        with (
            patch(
                "oppbot.web.socket.getaddrinfo",
                return_value=[(None, None, None, None, ("8.8.8.8", 443))],
            ),
            patch.object(
                web,
                "_fetch",
                return_value=(
                    CFG,
                    "User-agent: *\nDisallow: /cfg/calendar/",
                    "text/plain",
                ),
            ),
            patch("oppbot.web.requests.post") as send,
        ):
            with self.assertRaisesRegex(FetchError, "Robots"):
                web.read_calendar()
            send.assert_not_called()
            web.robots.clear()
            web._fetch.return_value = (CFG, "", "text/plain")
            send.return_value.__enter__.return_value.is_redirect = True
            send.return_value.__enter__.return_value.headers = {
                "Location": "https://outside.example"
            }
            with self.assertRaisesRegex(FetchError, "redirected"):
                web.read_calendar()
            self.assertEqual(send.call_args.args, (CFG_FEED,))
            self.assertFalse(send.call_args.kwargs["allow_redirects"])
