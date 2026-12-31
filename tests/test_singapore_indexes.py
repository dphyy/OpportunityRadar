"""Offline checks for the four baseline Singapore publishers."""

import json
import os
import unittest
from datetime import date
from unittest.mock import Mock, call, patch

from oppbot.collect import extract
from oppbot.engine import scan
from oppbot.model import keys
from oppbot.singapore_indexes import INTERNSG, WELLFOUND
from oppbot.source_policy import active_seeds, listing_page

DAY = date(2031, 3, 12)
BASE = "https://www.internsg.com/job/"
LUMA = "https://luma.com/singapore"
MEETUP = "https://www.meetup.com/find/sg--singapore"


def schema(data):
    return '<script type="application/ld+json">' + json.dumps(data) + "</script>"


def job(url, **changes):
    return {
        "@type": "JobPosting",
        "title": "Industrial Design Intern",
        "hiringOrganization": {"name": "Example Studio"},
        "url": url,
        "jobLocation": {"address": {"addressCountry": "SG"}},
        "validThrough": "2031-04-01",
    } | changes


def event(url, **changes):
    return {
        "@type": "Event",
        "name": "Industrial Design Workshop",
        "url": url,
        "organizer": {"name": "Example Studio"},
        "location": {"@type": "Place", "name": "Design Hall"},
        "startDate": "2031-03-11T23:30:00Z",
        "description": "Industrial design and prototype testing.",
    } | changes


def run_scan(root, pages, budget, **fields):
    web = Mock()
    web.read.side_effect = lambda url: (url, pages[url], "text/html")
    result = scan(active_seeds()[root] | fields, web, DAY, pages=budget)
    return result, web.read.call_args_list


@patch.dict(
    os.environ,
    PROFILE_SOURCE="environment",
    MATCH_PROFILE=json.dumps({"version": 2, "interests": ["industrial design"]}),
)
class SingaporeIndexes(unittest.TestCase):
    def test_internsg_next_page_and_local_topic_order(self):
        for suffix in ("/?paged=2", "/?f_p=2", "/page/2/"):
            with self.subTest(suffix=suffix):
                self.assertTrue(listing_page(INTERNSG, INTERNSG + suffix))
                cursor = (INTERNSG + suffix).replace("/?", "?").rstrip("/")
                body = f"""
                  <a href="/job/accounting-intern/">Accounting Intern</a>
                  <a href="/job/101/">Industrial Design Intern</a>
                  <a href="/job/101/">Apply</a>
                  <a href="/jobs{suffix}">2</a>
                  <a href="/jobs/?paged=9">9</a>
                  <a href="/jobs/?f_p=2&filter=all">Next</a>
                  <a href="/job/design/?apply=1">Apply</a>
                  <a href="https://board.example/job/new">Industrial Design</a>
                """
                pages = {
                    INTERNSG: body,
                    BASE + "101": schema(job(BASE + "101")),
                    BASE + "accounting-intern": schema(
                        job(BASE + "accounting-intern", title="Accounting Intern")
                    ),
                    cursor: '<a href="/job/102/">Industrial Design Intern</a>',
                    BASE + "102": schema(job(BASE + "102")),
                }
                result, reads = run_scan(INTERNSG, pages, 6)
                self.assertEqual(reads, [call(url) for url in pages])
                self.assertEqual(
                    [i.url for i in result.found], [BASE + "101", BASE + "102"]
                )
                self.assertFalse(result.errors)
                self.assertFalse(result.remaining)

    def test_internsg_closed_or_related_postings_do_not_leak_in(self):
        url = BASE + "101"
        other = job(BASE + "102")
        for body in (
            schema([job(url, validThrough="2031-03-11"), other]),
            '<div role="alert">This job has expired.</div>' + schema(job(url)),
        ):
            page = extract(url, body, "text/html", "INTERNSG", "portal", day=DAY)
            self.assertFalse(page.items)
            self.assertTrue(page.quiet)

    def test_targeted_internsg_search_reaches_the_next_page_within_budget(self):
        cursor = INTERNSG + "?paged=2"
        tail = [BASE + f"sales-{n}" for n in range(20)]
        wanted = BASE + "industrial-design"
        pages = {
            INTERNSG: "".join(f'<a href="{url}">Sales Intern</a>' for url in tail)
            + '<a href="/jobs/?paged=2">Next</a>',
            cursor: f'<a href="{wanted}">Industrial Design Intern</a>',
            wanted: schema(job(wanted)),
            **{url: schema(job(url, title="Sales Intern")) for url in tail},
        }
        result, reads = run_scan(INTERNSG, pages, 5)
        self.assertFalse(result.errors)
        self.assertEqual(len(reads), 5)
        self.assertEqual([item.url for item in result.found], [wanted])
        self.assertEqual(result.remaining, tail[2:])
        self.assertNotIn(wanted, result.remaining)
        # A saved queue still advances; the first page is refreshed, but no
        # detail just read is repeated on the second scan.
        again, reads = run_scan(
            INTERNSG, pages, 3, frontier=result.remaining, visited=result.visited
        )
        self.assertEqual(reads, [call(INTERNSG), call(tail[2]), call(tail[3])])
        self.assertFalse(again.found)

    def test_internsg_index_summary_yields_to_exact_detail_or_expiry(self):
        wanted, expired, unrelated = [BASE + key for key in ("1", "2", "3")]
        pages = {
            INTERNSG: schema(
                [
                    job(wanted),
                    job(expired),
                    job(unrelated, validThrough="2031-03-01"),
                ]
            ),
            wanted: schema(job(wanted, description="Design medical devices.")),
            expired: '<div class="alert">This job has expired.</div>',
        }
        result, reads = run_scan(INTERNSG, pages, 5)
        self.assertEqual(reads, [call(INTERNSG), call(wanted), call(expired)])
        self.assertEqual(len(result.eligible), 1)
        (item,) = result.found
        self.assertEqual(item.description, "Design medical devices.")

    def test_wellfound_partial_detail_cannot_erase_an_explicit_minimum(self):
        url = "https://wellfound.com/jobs/101"
        index = job(url, experienceRequirements={"monthsOfExperience": 36})
        unrelated = job("https://wellfound.com/jobs/102")
        result, reads = run_scan(
            WELLFOUND,
            {
                WELLFOUND: schema(index),
                url: schema([job(url), unrelated]),
            },
            2,
        )
        self.assertEqual(reads, [call(WELLFOUND), call(url)])
        self.assertFalse(result.errors)
        self.assertFalse(result.eligible)

    def test_schema_list_links_are_hints_not_candidates(self):
        for root, url, detail, name in (
            (INTERNSG, BASE + "101", job(BASE + "101"), "Industrial Design Intern"),
            (
                LUMA,
                "https://luma.com/test0001",
                event("https://luma.com/test0001", location="Singapore"),
                "Industrial Design Workshop",
            ),
        ):
            with self.subTest(root=root):
                links = [
                    {"@type": "ListItem", "item": {"@id": link, "name": title}}
                    for link, title in (
                        ("https://example.org/job/intern", name),
                        (url + "?token=private", name),
                        (url, name),
                    )
                ]
                pages = {
                    root: schema({"@type": "ItemList", "itemListElement": links}),
                    url: schema(detail),
                }
                result, reads = run_scan(root, pages, 5)
                self.assertFalse(result.errors)
                self.assertEqual(reads, [call(root), call(url)])
                self.assertEqual(result.records, 1)
                self.assertEqual([i.url for i in result.found], [url])

    def test_structured_experience_requirements_before_matching(self):
        url = BASE + "101"
        for minimum, accepted in (
            (0, True),
            (True, True),
            ("24", True),
            (25, False),
            ("36", False),
        ):
            with self.subTest(minimum=minimum):
                role = job(
                    url,
                    experienceRequirements=[
                        {
                            "@type": "OccupationalExperienceRequirements",
                            "monthsOfExperience": minimum,
                        }
                    ],
                )
                pages = {
                    INTERNSG: '<a href="/job/101/">Industrial Design Intern</a>',
                    url: schema(role),
                }
                result, _ = run_scan(INTERNSG, pages, 2)
                self.assertEqual(bool(result.eligible), accepted)
                if accepted:
                    (item,) = result.found
                    self.assertEqual(bool(item.description), minimum == "24")

    def test_previous_internship_does_not_turn_a_senior_job_into_a_placement(self):
        url = "https://wellfound.com/jobs/42"
        role = job(
            url,
            title="Senior Industrial Design Lead",
            description="Any previous internship experience is welcome.",
        )
        pages = {
            WELLFOUND: '<a href="/jobs/42">Industrial Design Lead</a>',
            url: schema(role),
        }
        result, _ = run_scan(WELLFOUND, pages, 2)
        self.assertEqual(result.records, 1)
        self.assertFalse(result.eligible)

    def test_recheck_for_new_posts_but_resume_a_saved_queue(self):
        old, fresh, spare = [BASE + key for key in ("old", "new", "spare")]
        pages = {
            INTERNSG: '<a href="/job/new">Industrial Design Intern</a><a href="/job/spare">Assistant Intern</a>',
            fresh: schema(job(fresh)),
            old: schema(job(old)),
        }
        result, reads = run_scan(
            INTERNSG,
            pages,
            3,
            frontier=[INTERNSG + "?paged=2&filter=a", old],
            visited=[INTERNSG],
        )
        self.assertEqual(reads, [call(INTERNSG), call(fresh), call(old)])
        self.assertEqual(result.remaining, [spare])

    def test_wellfound_prioritises_entry_level_details(self):
        url = "https://wellfound.com/jobs/42"
        pages = {
            WELLFOUND: '<a href="/jobs/17">Senior Industrial Design Lead</a><a href="/jobs/42">Industrial Design Intern</a>',
            url: schema(job(url)),
        }
        result, reads = run_scan(WELLFOUND, pages, 2)
        self.assertEqual(reads, [call(WELLFOUND), call(url)])
        self.assertEqual([item.url for item in result.found], [url])

    def test_city_cards_use_local_day_and_avoid_repeated_detail_requests(self):
        for root, url in (
            (LUMA, "https://luma.com/abcd1234"),
            (MEETUP, "https://www.meetup.com/studio/events/123"),
        ):
            with self.subTest(root=root):
                body = (
                    schema(
                        [
                            event(url),
                            event(
                                url + "2",
                                eventStatus="https://schema.org/EventPostponed",
                            ),
                        ]
                    )
                    + f'<a href="{url}">Workshop</a>'
                )
                result, reads = run_scan(root, {root: body}, 3)
                self.assertEqual(reads, [call(root)])
                (item,) = result.found
                self.assertEqual(item.date, "2031-03-12")
                self.assertIn("Singapore", item.location)
                self.assertIn("confirm venue", item.note)

    def test_confirmed_location_needs_more_than_a_calendar_name(self):
        strict = {"version": 2, "require_known": ["location"]}
        with patch.dict(os.environ, MATCH_PROFILE=json.dumps(strict)):
            for address, confirmed in (
                ({}, False),
                ({"streetAddress": "10 Example St, Singapore"}, True),
                ({"addressCountry": {"@type": "Country", "identifier": "SG"}}, True),
                ({"addressLocality": "Unknown"}, False),
            ):
                with self.subTest(address=address):
                    card = event(
                        "https://luma.com/abcd1234",
                        location={
                            "@type": "Place",
                            "name": "Studio",
                            "address": address,
                        },
                    )
                    result, _ = run_scan(LUMA, {LUMA: schema(card)}, 1)
                    self.assertEqual(result.records, 1)
                    self.assertEqual(bool(result.eligible), confirmed)

    def test_city_calendar_does_not_override_a_stated_address(self):
        card = event(
            "https://luma.com/abcd1234",
            location={
                "@type": "Place",
                "name": "Studio",
                "address": {"addressLocality": "Unconfirmed"},
            },
        )
        result, _ = run_scan(LUMA, {LUMA: schema(card)}, 1)
        self.assertEqual(result.records, 1)
        self.assertFalse(result.eligible)

    def test_offers_keep_distinct_origins_when_event_url_is_absent(self):
        cards = [
            event("", offers={"url": "https://luma.com/" + key}, name=title)
            for key, title in (
                ("abcd1234", "Industrial Design Workshop"),
                ("efgh5678", "Industrial Design Meetup"),
            )
        ]
        result, _ = run_scan(LUMA, {LUMA: schema(cards)}, 1)
        first, second = result.found
        self.assertTrue(set(keys(first)).isdisjoint(keys(second)))

    def test_calendar_details_prioritise_interests_and_merge_by_singapore_day(self):
        first = "https://www.meetup.com/studio/events/123"
        second = "https://www.meetup.com/studio/events/456"
        unrelated = event(first, name="Reading Group", description="")
        wanted = event(second, description="")
        later = event(second, startDate="2031-03-19", description="")
        detail = event(second, description="", startDate="2031-03-12T07:30:00+08:00")
        result, reads = run_scan(
            MEETUP,
            {
                MEETUP: schema([unrelated, wanted, wanted, later]),
                second: schema([detail, event(first)])
                + '<div data-testid="event-description">Prototype testing in teams.</div>',
            },
            2,
        )
        self.assertFalse(result.errors)
        self.assertEqual(reads, [call(MEETUP), call(second)])
        self.assertEqual(result.records, 5)
        self.assertEqual(len(result.eligible), 3)
        self.assertEqual([i.date for i in result.found], ["2031-03-12", "2031-03-19"])
        self.assertEqual(result.found[0].description, "Prototype testing in teams.")
        self.assertFalse(result.found[1].description)

    def test_event_metadata_does_not_leak_to_other_cards(self):
        url = "https://luma.com/abcd1234"
        other = "https://luma.com/efgh5678"
        index = [
            event(link, name="Evening Workshop", description="")
            for link in (url, other)
        ]
        result, _ = run_scan(
            LUMA,
            {
                LUMA: schema(index)
                + '<meta name="description" content="Industrial Design">',
                url: schema(index[0])
                + '<meta property="og:description" content="Industrial Design">',
            },
            2,
        )
        self.assertEqual([i.url for i in result.found], [url])
        for extra in (
            {"keywords": ["Industrial Design"]},
            {"about": {"name": "Industrial Design"}},
        ):
            result, _ = run_scan(LUMA, {LUMA: schema([index[0] | extra, index[1]])}, 1)
            self.assertEqual([i.url for i in result.found], [url])

    def test_event_description_survives_short_index_and_detail_teasers(self):
        url = "https://luma.com/abcd1234"
        title = "Open Studio"
        index = event(
            url, name=title, description="See our projects…", keywords=["Prototypes"]
        )
        detail = event(url, name=title, description="See our projects…")
        text = "See our projects in industrial design and test the new prototypes."
        pages = {
            LUMA: schema(index),
            url: schema(detail)
            + f'<main><section class="event-description">{text}</section></main>',
        }
        result, reads = run_scan(LUMA, pages, 2)
        self.assertEqual(reads, [call(LUMA), call(url)])
        self.assertFalse(result.errors)
        (item,) = result.found
        self.assertIn(text, item.description)
        self.assertIn("Prototypes", item.description)
        self.assertEqual(len(result.eligible), 1)
        pages[url] += '<p id="event-description">Registration is closed.</p>'
        result, _ = run_scan(LUMA, pages, 2)
        self.assertFalse(result.eligible)

    def test_session_dates_and_shared_checkout_are_not_shared_identities(self):
        one = "https://www.meetup.com/studio/events/101"
        two = "https://www.meetup.com/studio/events/102"
        shared = {"url": "https://tickets.example/checkout"}
        first = event(one, startDate="", description="", offers=shared)
        second = event(two, name="Industrial Design Workshop for Teams", offers=shared)
        result, reads = run_scan(
            MEETUP,
            {
                MEETUP: schema([first, second]),
                one: schema(event(one, offers=shared)),
            },
            3,
        )
        self.assertEqual(reads, [call(MEETUP), call(one)])
        self.assertEqual(len(result.eligible), 2)
        a, b = result.found
        self.assertEqual([a.url, b.url], [one, two])
        self.assertTrue(set(keys(a)).isdisjoint(keys(b)))
        self.assertEqual(a.date, "2031-03-12")

    def test_labelled_event_text_is_scoped_and_uses_only_explicit_fields(self):
        urls = ["https://luma.com/test000" + str(i) for i in range(5)]
        cards = [
            event(link, name="Open Studio", description="") | text
            for link, text in zip(
                urls,
                [
                    {"description": {"@value": "Industrial Design", "@language": "en"}},
                    {"abstract": {"text": "Industrial Design"}},
                    {"teaches": {"name": "Industrial Design"}},
                    {"unrelated": "Industrial Design"},
                    {
                        "description": "Industrial Design",
                        "eventStatus": "EventCancelled",
                    },
                ],
            )
        ]
        result, _ = run_scan(LUMA, {LUMA: schema(cards)}, 1)
        self.assertEqual([item.url for item in result.found], urls[:3])

    def test_old_and_cancelled_cards_do_not_consume_detail_slots(self):
        stale, cancelled, current = [
            "https://luma.com/test000" + str(i) for i in range(3)
        ]
        cards = [
            event(stale, startDate="2031-01-01", description=""),
            event(cancelled, eventStatus="EventCancelled"),
            event(current, name="Design Social", description=""),
        ]
        pages = {
            LUMA: schema(cards)
            + f'<a href="{cancelled}">Industrial Design Workshop</a>',
            current: schema(event(current)),
        }
        result, reads = run_scan(LUMA, pages, 2)
        self.assertEqual(reads, [call(LUMA), call(current)])
        self.assertEqual([i.url for i in result.found], [current])

    def test_event_details_can_disqualify_a_stale_card(self):
        url = "https://luma.com/abcd1234"
        index = event(url, description="")
        for constraint in (
            {"eventStatus": "https://schema.org/EventCancelled"},
            {"eventStatus": "EventPostponed"},
            {"location": {"@type": "Place", "name": "Unknown"}},
            {"validThrough": "2031-03-11"},
            {"description": "Registration is closed."},
        ):
            with self.subTest(constraint=constraint):
                result, _ = run_scan(
                    LUMA, {LUMA: schema(index), url: schema(index | constraint)}, 2
                )
                self.assertFalse(result.errors)
                self.assertFalse(result.eligible)

    def test_meta_only_summary_needs_the_exact_canonical_event(self):
        url = "https://www.meetup.com/studio/events/123"
        index = event(url, name="Open House", description="")
        for target in (url, url + "4", MEETUP, ""):
            detail = f'<link rel="canonical" href="{target}"><meta name="description" content="Industrial design">'
            result, _ = run_scan(MEETUP, {MEETUP: schema(index), url: detail}, 2)
            self.assertFalse(result.errors)
            self.assertEqual(bool(result.found), target == url)

    def test_event_subjects_from_work_interests(self):
        cards = [
            event("https://luma.com/test000" + str(i), name=title, description="")
            for i, title in enumerate(
                [
                    "AI in Finance Roundtable",
                    "The Future of Business Finance: Scaling with AI",
                    "Board Games Auction",
                    "Chair Design",
                    "Artificial Intelligence Talks",
                ]
            )
        ]
        for term, expected in (
            ("Artificial intelligence", {0, 1, 4}),
            ("Looking for an AI internship", {0, 1, 4}),
            ("UX and finance jobs", {0, 1}),
            ("board games", {2}),
            ("product design internships", set()),
        ):
            with (
                self.subTest(term=term),
                patch.dict(
                    os.environ,
                    MATCH_PROFILE=json.dumps({"version": 2, "interests": [term]}),
                ),
            ):
                result, _ = run_scan(LUMA, {LUMA: schema(cards)}, 1)
                self.assertEqual(
                    {i.title for i in result.found},
                    {cards[i]["name"] for i in expected},
                )
