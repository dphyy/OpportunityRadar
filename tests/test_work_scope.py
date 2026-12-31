"""A work choice is a hard constraint even for Smart matches and feedback samples."""

import json
import os
import unittest
from unittest.mock import patch

from oppbot.model import evaluate
from oppbot.profile import Profile
from tests.test_bot import DAY, role
from tests.test_singapore_indexes import run_scan, schema, job, WELLFOUND


class WorkScope(unittest.TestCase):
    def check(self, profile, **changes):
        with patch.dict(os.environ, MATCH_PROFILE=json.dumps({"version": 2} | profile)):
            item = role(
                **({"kind": "job", "title": "Assistant", "description": ""} | changes)
            )
            return evaluate(item, "portal", DAY), item

    def test_jobs_need_full_time_evidence_in_guided_search(self):
        profile = {"categories": ["job"], "full_time_jobs_only": True}
        for job_type in (
            "FULL_TIME",
            "FullTime",
            "Full-time",
            "Full time",
            "Full‑time",
        ):
            self.assertTrue(self.check(profile, employment=job_type)[0])
        for description in (
            "Employment type: Full-time.",
            "This is a full-time position.",
            "Full-time role",
        ):
            self.assertTrue(self.check(profile, description=description)[0])
        for change in (
            {},
            {"employment": "TEMPORARY"},
            {"employment": "PART_TIME"},
            {"description": "Full-time students welcome."},
            {"description": "Gain skills for a future full-time role."},
            {"description": "Part-time role. May convert to full time."},
            {"title": "Part-time Assistant", "description": "Job type: full-time"},
            {"title": "Full-time Research Intern", "employment": "FULL_TIME"},
            {"title": "Research Assistant", "employment": "INTERN"},
            {"title": "Summer Analyst", "employment": "FULL_TIME"},
        ):
            with self.subTest(change=change):
                self.assertIsNone(self.check(profile, **change)[0])
        self.assertTrue(self.check({"categories": ["job"]}, employment="PART_TIME")[0])
        with self.assertRaises(ValueError):
            Profile.parse({"full_time_jobs_only": "yes"})

    def test_internships_can_have_full_time_hours(self):
        profile = {"categories": ["internship"], "ai_mode": "smart"}
        for fields in [
            {"title": "Full-Time Design Intern"},
            {"employment": "INTERN"},
            {"title": "Summer Analyst"},
            {"description": "As an intern, you will design posters."},
            {"description": "This internship lasts three months."},
        ]:
            result, item = self.check(profile, **({"employment": "FULL_TIME"} | fields))
            self.assertTrue(result)
            self.assertEqual(item.category, "internship")
        for fields in [
            {"description": "Previous experience as an intern preferred."},
            {"description": "We are hiring an internal auditor."},
            {"description": "Our team supervises interns."},
            {"title": "Graduate Programme"},
            {"kind": "internship", "title": "Permanent Researcher"},
        ]:
            self.assertIsNone(self.check(profile, employment="FULL_TIME", **fields)[0])

    def test_running_an_internship_programme_is_not_a_placement(self):
        for title, description in [
            ("Internship Coordinator", ""),
            ("Internship Programme Manager", "This internship offers mentoring."),
            ("Assistant", "We are looking for an intern coordinator."),
        ]:
            fields = dict(title=title, employment="FULL_TIME", description=description)
            with self.subTest(title=title):
                self.assertIsNone(
                    self.check({"categories": ["internship"]}, **fields)[0]
                )
                accepted, item = self.check(
                    {
                        "categories": ["job"],
                        "full_time_jobs_only": True,
                        "experience": "any",
                    },
                    **fields,
                )
                self.assertTrue(accepted)
                self.assertEqual(item.category, "job")
        self.assertIsNone(
            self.check(
                {"categories": ["internship", "job"]},
                title="Internship Programme Manager",
                employment="FULL_TIME",
            )[0]
        )
        self.assertTrue(
            self.check(
                {"categories": ["internship"]},
                title="Product Manager Intern",
                employment="FULL_TIME",
            )[0]
        )

    def test_full_time_placements_with_generic_titles_are_not_regular_jobs(self):
        for description in (
            "This is a 6-month internship.",
            "This is an internship role for students.",
            "This position is a paid summer internship.",
            "As a Marketing Intern, you will assist our team.",
            "We are recruiting a marketing intern.",
            "About the internship: support our design team.",
        ):
            with self.subTest(description=description):
                fields = dict(employment="FULL_TIME", description=description)
                self.assertTrue(self.check({"categories": ["internship"]}, **fields)[0])
                self.assertIsNone(
                    self.check(
                        {"categories": ["job"], "full_time_jobs_only": True}, **fields
                    )[0]
                )

    def test_conflicting_hours_and_future_conversions_are_not_full_time_jobs(self):
        profile = {"categories": ["job"], "full_time_jobs_only": True}
        for fields in (
            {"title": "Full-time students wanted", "employment": "PART_TIME"},
            {"title": "Full-time students wanted"},
            {"title": "Part-time Assistant", "employment": "FULL_TIME"},
            {"employment": "FULL_TIME", "description": "Job type: part-time only."},
            {
                "description": "Part-time only. Full-time role may be offered after six months."
            },
            {
                "description": "Part-time role. Full-time position possible after six months."
            },
            {"description": "Full-time role may be offered after training."},
        ):
            with self.subTest(fields=fields):
                self.assertIsNone(self.check(profile, **fields)[0])
        self.assertTrue(self.check(profile, employment="PART_TIME, FULL_TIME")[0])
        self.assertTrue(
            self.check(profile, title="Part-time or full-time Assistant")[0]
        )

    def test_mixed_work_and_events_apply_hours_to_the_right_category(self):
        profile = {
            "categories": ["internship", "job", "event"],
            "full_time_jobs_only": True,
            "part_time": "only",
            "part_time_windows": [{"start": "2031-07", "end": "2031-08"}],
        }
        result, item = self.check(
            profile, employment="FULL_TIME", description="January to April 2031"
        )
        self.assertTrue(result)
        self.assertNotIn("part-time", item.note)
        self.assertIsNone(
            self.check(profile, title="Analyst Intern", employment="FULL_TIME")[0]
        )
        self.assertTrue(
            self.check(
                profile,
                title="Analyst Intern",
                employment="PART_TIME",
                description="July to August 2031",
            )[0]
        )
        self.assertTrue(
            self.check(
                profile, title="Careers Workshop", kind="event", date="2031-05-01"
            )[0]
        )

    def test_only_selected_work_reaches_both_scoring_paths(self):
        urls = [f"https://wellfound.com/jobs/{n}" for n in range(1, 5)]
        pages = {WELLFOUND: "".join(f'<a href="{url}">Details</a>' for url in urls)}
        for url, title, hours in zip(
            urls,
            [
                "Design Intern",
                "Design Associate",
                "Design Assistant",
                "Junior Designer",
            ],
            ["FULL_TIME", "FULL_TIME", "PART_TIME", ""],
        ):
            pages[url] = schema(
                job(
                    url,
                    title=title,
                    employmentType=hours,
                    description="Prior internship experience welcome.",
                )
            )
        for choices, expected in [
            (["internship"], urls[:1]),
            (["job"], urls[1:2]),
            (["internship", "job"], urls[:2]),
            (["event"], []),
        ]:
            with (
                self.subTest(choices=choices),
                patch.dict(
                    os.environ,
                    MATCH_PROFILE=json.dumps(
                        {
                            "version": 2,
                            "ai_mode": "personalised",
                            "categories": choices,
                            "full_time_jobs_only": "job" in choices,
                        }
                    ),
                ),
            ):
                result, _ = run_scan(WELLFOUND, pages, 5)
                self.assertCountEqual(
                    [item.url for item, _ in result.eligible], expected
                )
                self.assertCountEqual([item.url for item in result.found], expected)
