"""Offline checks of the single-message Singapore preview."""

from datetime import date
import re
import unittest

from oppbot.delivery import length, safe_notes
from oppbot.model import Listing
from scripts.pilot_message import format_digest
from scripts.pilot_telegram import PilotError

DAY = date(2031, 1, 5)
INTERN = "https://www.internsg.com/job/example-studio-intern/"
JOB = "https://wellfound.com/jobs/101-graduate-development-programme"
EVENT = "https://luma.com/abcd1234"
MEETUP = "https://www.meetup.com/design/events/123/"


def listing(url, category="internship", **changes):
    fields = dict(
        title="R&D Intern",
        company="Example Studio",
        location="Singapore",
        category=category,
        source="https://example.org/private",
        note="private note",
        description="private details",
        req="private id",
    )
    return Listing(url=url, **(fields | changes))


class PilotMessageTests(unittest.TestCase):
    def test_public_details_only_and_internships_first(self):
        text, counts = format_digest(
            [
                listing(
                    EVENT,
                    "event",
                    title="Design clinic 30/31",
                    date="2031-02-10",
                    note="Random sample",
                ),
                listing(MEETUP, "hackathon", title="Build day"),
                listing(JOB, "job", title="IT Executive"),
                listing(
                    INTERN,
                    deadline="2031-02-22",
                    intake="May/June 2031",
                    note="Review sample · Confirm schedule · private note",
                ),
                listing(INTERN.rstrip("/")),
            ],
            DAY,
        )
        self.assertTrue(
            text.startswith(
                "<b>🚨 Internship Alert</b>\n\n"
                "💼 #1 R&amp;D Intern · May/June 2031\n\n"
                "🏢 Example Studio\n\n"
                "Apply by 2031-02-22\n\n"
                "Review sample · Confirm internship dates\n\n"
                f'<a href="{INTERN}">Apply</a>\n\n'
                "<b>💼 Job Alert</b>\n\n💼 #1 IT Executive"
            )
        )
        self.assertIn(
            "<b>🎟️ Event Alert</b>\n\n"
            "💼 #1 Design clinic 30/31 · 2031-02-10\n\n"
            "🏢 Example Studio\n\n"
            "Random sample\n\n"
            f'<a href="{EVENT}">Register / details</a>\n\n'
            "<b>💻 Hackathon Alert</b>",
            text,
        )
        self.assertIn(f'<a href="{JOB}">Apply</a>', text)
        self.assertIn("Alerts remain off", text)
        self.assertNotIn("private", text)
        self.assertEqual(
            re.findall(r'<a href="([^"]+)">', text),
            [INTERN, JOB, EVENT, MEETUP],
        )
        self.assertEqual(
            counts, {"internship": 1, "job": 1, "event": 1, "hackathon": 1}
        )

    def test_nine_internships_and_three_events_fit_one_reply(self):
        items = [
            listing(
                f"https://www.internsg.com/job/design-intern-{n}",
                title=f"Design Intern {n}",
                intake="May/June 2031",
                deadline="2031-03-05",
            )
            for n in range(1, 10)
        ] + [
            listing(
                f"https://luma.com/abcd123{n}",
                "event",
                title=f"Clinic {n}",
                date="2031-02-15",
            )
            for n in range(1, 4)
        ]
        text, counts = format_digest(items, DAY)
        self.assertEqual(counts, {"internship": 9, "event": 3})
        self.assertIn("💼 #9 Design Intern 9", text)
        self.assertIn("<b>🎟️ Event Alert</b>\n\n💼 #1 Clinic 1", text)
        self.assertIn("💼 #3 Clinic 3", text)
        self.assertNotIn("sample", text)
        self.assertNotIn("Confirm internship dates", text)
        self.assertEqual(text.count(">Apply</a>"), 9)
        self.assertEqual(text.count(">Register / details</a>"), 3)

    def test_limit_and_rank_leave_space_for_other_categories(self):
        title = "𠮷" * 250
        items = [
            listing(
                f"https://www.internsg.com/job/{n}-" + "x" * 160,
                title=title,
                company=title,
                location=title,
                deadline="2031-01-06",
            )
            for n in range(40)
        ]
        items.extend([listing(JOB, "job"), listing(EVENT, "event")])
        text, counts = format_digest(items, DAY)
        self.assertEqual(counts["event"], 1)
        self.assertEqual(counts["job"], 1)
        self.assertGreater(counts["internship"], 8)
        self.assertLessEqual(length(text), 4096)
        self.assertGreater(len(text.encode("utf-16-le")) // 2, 4096)
        self.assertEqual(text.count("</a>"), sum(counts.values()))
        self.assertEqual(
            re.findall(r'<a href="([^"]+)">', text),
            [i.url for i in items[: counts["internship"]]] + [JOB, EVENT],
        )

    def test_controls_and_extra_links_never_reach_telegram(self):
        item = listing(
            INTERN,
            title="Intern\nhttps://example.org @account t.me/secret +65 1234 5678",
            company="<Studio>\u202e\tcontact@example.org",
            intake="May/June 2031 /start ＠another",
            location="Singapore\x00 /start ＠another +65 1234 5678",
            deadline="https://example.org",
            note="Confirm schedule · <a href='https://example.org'>Apply</a> · private",
        )
        text, _ = format_digest([item], DAY)
        self.assertEqual(safe_notes(item), "Confirm internship dates")
        self.assertIn(
            "💼 #1 Intern · May/June 2031\n\n🏢 &lt;Studio&gt;\n\n"
            "Confirm internship dates\n\n" + f'<a href="{INTERN}">Apply</a>',
            text,
        )
        self.assertEqual(text.count("https://"), 1)

    def test_readable_subtitles_and_company_suffixes(self):
        item = listing(
            EVENT,
            "event",
            title="Design: Building a Portfolio",
            company="Example Pte. Ltd.",
        )
        text, _ = format_digest([item], DAY)
        self.assertIn(
            "💼 #1 Design: Building a Portfolio\n\n🏢 Example Pte. Ltd.", text
        )

    def test_full_time_is_never_inferred_from_being_a_job(self):
        item = listing(
            JOB, "job", title="Analyst", employment="FULL_TIME", note="Confirm schedule"
        )
        text, _ = format_digest([item], DAY)
        self.assertIn("<b>💼 Full-time Job Alert</b>", text)
        self.assertIn("Confirm start date", text)
        self.assertNotIn("internship dates", text)
        other = listing(
            "https://wellfound.com/jobs/102", "job", title="Part-time analyst"
        )
        text, _ = format_digest([item, other], DAY)
        self.assertIn("<b>💼 Job Alert</b>", text)
        self.assertNotIn("Full-time Job", text)

    def test_no_safe_current_listings(self):
        unsafe = [
            INTERN + "?token=test",
            INTERN + "#test",
            INTERN + "\n",
            "https://example.org/job/123",
            "http://www.internsg.com/job/intern/",
            "https://www.internsg.com@example.org/job/test",
            "https://user:password@wellfound.com/jobs/42",
            "https://wellfound.com.example.org/jobs/42",
            "https://wellfound.com/jobs/../account",
            "https://wellfound.com/jobs/%2F",
            "https://luma.com/singapore",
            "https://www.meetup.com/find/sg--singapore/",
        ]
        for rows in (
            [],
            [listing(x) for x in unsafe],
            [
                listing(INTERN, deadline="2031-01-04"),
                listing(EVENT, "event", date="2031-01-04"),
                listing(JOB, "unknown"),
            ],
        ):
            with self.assertRaisesRegex(PilotError, "No safe matches"):
                format_digest(rows, DAY)
