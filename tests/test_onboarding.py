"""Synthetic journeys through the questionnaire, without Telegram or a database."""

import json
import unittest

from oppbot.onboarding import STEPS, TYPES, InvalidReply, Wizard
from oppbot.profile import Profile, Window


def actions(wizard):
    return [action for row in wizard.screen()[1] for _, action in row]


def pending(step="review"):
    """Take the shortest valid path to a named question using offered buttons."""
    wizard = Wizard()
    answers = {
        "work": "internship",
        "categories": "next",
        "experience": "early",
        "remote": "allow",
    }
    for key in STEPS:
        if wizard.key == step:
            return wizard
        wizard.choose(answers.get(key, "skip"))
    raise AssertionError("Question was never reached")


def parse(wizard):
    return Profile.parse(json.dumps(wizard.profile()))


def edit(wizard, key):
    wizard.choose("change")
    wizard.choose(f"edit{STEPS.index(key)}")


class Questionnaire(unittest.TestCase):
    def test_cancel_returns_control_without_sharing_answers_with_new_session(self):
        draft = pending("categories")
        draft.choose("scholarship")
        self.assertEqual(draft.choose("cancel"), "cancel")
        with self.assertRaises(InvalidReply):
            draft.profile()
        fresh = pending("categories")
        self.assertNotIn("scholarship", fresh.draft["categories"])

    def test_skip_optional_and_save_only_from_review(self):
        wizard = Wizard()
        self.assertIn("Telegram keeps your chat", wizard.screen()[0])
        for action in ("back", "save", "keep", "edit0", "next", "unknown"):
            with self.assertRaises(InvalidReply):
                wizard.choose(action)
        with self.assertRaises(InvalidReply):
            wizard.profile()
        self.assertEqual(wizard.choose("cancel"), "cancel")
        wizard = pending()
        self.assertIn("Alerts stay off", wizard.screen()[0])
        with self.assertRaises(InvalidReply):
            wizard.reply("save")
        self.assertEqual(wizard.choose("cancel"), "cancel")
        self.assertEqual(wizard.choose("save"), "save")
        self.assertEqual(
            parse(wizard),
            Profile(
                source_packs=("singapore",),
                countries=("Singapore",),
                cities=(),
                custom_sources=(),
                frequency="off",
                timezone="Asia/Singapore",
                ai_mode="smart",
                experience="early",
            ),
        )

    def test_written_profile_and_button_years(self):
        wizard = Wizard()
        wizard.reply("  Fictional   Arts\nInstitute  ")
        years = [a for a in actions(wizard) if a.isdigit()]
        self.assertEqual(len(years), 4)
        wizard.choose(years[-1])
        wizard.reply("Design, audio\nDesign, ,Editing")
        wizard.choose("job")
        wizard.choose("next")
        wizard.reply("INCLUDE EXPERIENCED ROLES")
        wizard.reply("Remote only")
        wizard.reply("2032-02-29 to 2032-06, 2032-10 – 2033-01-31")
        p = parse(wizard)
        self.assertEqual(p.university, "Fictional Arts Institute")
        self.assertEqual(p.graduation_year, int(years[-1]))
        self.assertEqual(p.interests, ("Design", "audio", "Editing"))
        self.assertIn("job", p.categories)
        self.assertNotIn("internship", p.categories)
        self.assertTrue(p.full_time_jobs_only)
        self.assertEqual(p.experience, "any")
        self.assertEqual(p.remote, "only")
        self.assertEqual(
            p.windows,
            (Window("2032-02-29", "2032-06"), Window("2032-10", "2033-01-31")),
        )
        self.assertEqual(p.source_packs, ("singapore",))
        self.assertEqual(p.ai_mode, "smart")
        self.assertEqual(p.timezone, "Asia/Singapore")
        self.assertEqual(p.frequency, "off")
        for phrase in (
            "Fictional Arts Institute",
            "Editing",
            "Include experienced roles",
            "Singapore",
            "Full-time jobs only",
            "2032-02-29",
            "Smart matching",
            "advanced settings",
        ):
            self.assertIn(phrase, wizard.screen()[0])

    def test_back_keep_edit_skip_and_unoffered_controls(self):
        wizard = Wizard()
        wizard.reply("Example school")
        wizard.choose("back")
        self.assertIn("Example school", wizard.screen()[0])
        wizard.choose("keep")
        wizard.reply("2035")
        self.assertEqual(wizard.key, "interests")
        wizard = pending()
        original = parse(wizard)
        wizard.choose("change")
        with self.assertRaises(InvalidReply):
            wizard.choose("save")
        wizard.choose("back")
        self.assertEqual(parse(wizard), original)
        edit(wizard, "graduation_year")
        wizard.reply("2036")
        self.assertEqual(parse(wizard).graduation_year, 2036)
        edit(wizard, "graduation_year")
        wizard.choose("skip")
        self.assertEqual(parse(wizard), original)
        edit(wizard, "remote")
        wizard.choose("exclude")
        self.assertEqual(parse(wizard).remote, "exclude")
        self.assertNotIn("skip", actions(wizard))

    def test_multiple_selection_requires_continue_and_back_discards_edits(self):
        wizard = pending()
        edit(wizard, "work")
        wizard.choose("neither")
        original = parse(wizard)
        edit(wizard, "categories")
        with self.assertRaises(InvalidReply):
            wizard.reply("next")
        for selected in original.categories:
            self.assertEqual(wizard.choose(selected), "toggle")
        with self.assertRaises(InvalidReply):
            wizard.choose("next")
        self.assertEqual(wizard.key, "categories")
        wizard.choose("back")
        self.assertEqual(parse(wizard), original)
        edit(wizard, "categories")
        wizard.choose("scholarship")
        wizard.choose("next")
        self.assertIn("scholarship", parse(wizard).categories)

    def test_one_work_choice_is_required_and_extras_remain_independent(self):
        wizard = pending("work")
        self.assertEqual(wizard.draft["categories"], ["event", "hackathon"])
        for value in ("next", "skip", "event", "keep"):
            with self.assertRaises(InvalidReply):
                wizard.choose(value)
        for choice, work, full_time in (
            ("Internships only", ("internship",), False),
            ("Full-time jobs only", ("job",), True),
            ("Both", ("internship", "job"), True),
            ("Neither", (), False),
        ):
            with self.subTest(choice=choice):
                wizard = pending("work")
                wizard.reply(choice)
                self.assertEqual(wizard.key, "categories")
                self.assertNotIn("job", actions(wizard))
                self.assertNotIn("internship", actions(wizard))
                self.assertEqual(
                    wizard.draft["categories"], [*work, "event", "hackathon"]
                )
                wizard.choose("event")
                wizard.choose("hackathon")
                if not work:
                    with self.assertRaises(InvalidReply):
                        wizard.choose("next")
                    wizard.choose("scholarship")
                wizard.choose("next")
                if work:
                    wizard.choose("early")
                wizard.choose("allow")
                if work:
                    prompt = wizard.screen()[0]
                    self.assertEqual("internship" in prompt, "internship" in work)
                    self.assertEqual("job" in prompt, "job" in work)
                    wizard.choose("skip")
                profile = parse(wizard)
                self.assertEqual(profile.categories, work or ("scholarship",))
                self.assertIs(profile.full_time_jobs_only, full_time)
                if work:
                    self.assertIn("Other opportunities — None", wizard.screen()[0])

    def test_editing_work_only_to_neither_requires_another_choice_or_back(self):
        wizard = pending("work")
        wizard.choose("both")
        wizard.choose("event")
        wizard.choose("hackathon")
        wizard.choose("next")
        wizard.choose("any")
        wizard.choose("allow")
        wizard.reply("May to July 2031")
        original = parse(wizard)
        self.assertIn("Work — Internships and full-time jobs", wizard.screen()[0])
        edit(wizard, "work")
        wizard.choose("neither")
        self.assertEqual(wizard.key, "categories")
        for value in ("next", "save"):
            with self.assertRaises(InvalidReply):
                wizard.choose(value)
        wizard.choose("back")
        self.assertEqual(parse(wizard), original)
        edit(wizard, "work")
        wizard.choose("neither")
        wizard.choose("event")
        wizard.choose("next")
        profile = parse(wizard)
        self.assertEqual(profile.categories, ("event",))
        self.assertFalse(profile.full_time_jobs_only)
        self.assertEqual(profile.windows, ())
        self.assertEqual(profile.experience, "early")
        self.assertNotIn("Experience", wizard.screen()[0])
        self.assertNotIn("Availability", wizard.screen()[0])
        edit(wizard, "work")
        wizard.choose("job")
        self.assertEqual(wizard.key, "experience")
        wizard.choose("early")
        self.assertEqual(wizard.key, "windows")
        wizard.choose("skip")
        self.assertEqual(parse(wizard).categories, ("job", "event"))
        self.assertTrue(parse(wizard).full_time_jobs_only)
        edit(wizard, "work")
        wizard.choose("internship")
        self.assertEqual(parse(wizard).categories, ("internship", "event"))
        self.assertFalse(parse(wizard).full_time_jobs_only)

    def test_technical_options_are_absent_from_first_run_and_edits(self):
        removed = {"source_packs", "ai_mode", "timezone", "countries", "cities"}
        self.assertTrue(removed.isdisjoint(STEPS))
        wizard = pending()
        self.assertIn("related ideas", wizard.screen()[0])
        wizard.choose("change")
        labels = {label for row in wizard.screen()[1] for label, _ in row}
        self.assertTrue(
            {"Publishers", "Matching", "Time zone", "Countries", "Cities"}.isdisjoint(
                labels
            )
        )
        for value in ["smart", "singapore", "Asia/Singapore", "edit9"]:
            with self.assertRaises(InvalidReply):
                wizard.choose(value)

    def test_events_skip_work_questions_in_both_directions_and_during_edits(self):
        wizard = pending("work")
        wizard.choose("neither")
        wizard.choose("next")
        self.assertEqual(wizard.key, "remote")
        wizard.choose("back")
        self.assertEqual(wizard.key, "categories")
        wizard.choose("next")
        wizard.choose("allow")
        self.assertEqual(wizard.key, "review")
        original = parse(wizard)
        edit(wizard, "work")
        wizard.choose("job")
        self.assertEqual(wizard.key, "experience")
        wizard.choose("any")
        wizard.choose("back")
        self.assertEqual(wizard.key, "experience")
        wizard.choose("back")
        self.assertEqual(wizard.key, "work")
        wizard.choose("back")
        self.assertEqual(parse(wizard), original)
        edit(wizard, "work")
        wizard.choose("job")
        wizard.choose("any")
        self.assertEqual(wizard.key, "windows")
        wizard.reply("May to August 2031, Dec 2031 - Feb 2032")
        edit(wizard, "remote")
        wizard.choose("only")
        p = parse(wizard)
        self.assertEqual(
            p.windows, (Window("2031-05", "2031-08"), Window("2031-12", "2032-02"))
        )
        self.assertEqual(p.experience, "any")
        edit(wizard, "work")
        wizard.choose("neither")
        p = parse(wizard)
        self.assertEqual(p.windows, ())
        self.assertEqual(p.experience, "early")
        self.assertEqual(p.remote, "only")
        wizard.choose("change")
        for key in ("experience", "windows"):
            with self.assertRaises(InvalidReply):
                wizard.choose(f"edit{STEPS.index(key)}")

    def test_rejected_replies_leave_question_and_draft_unchanged(self):
        for key, invalid in (
            ("university", [" ", "x" * 201, "hidden\x00text", "\u202etext"]),
            ("graduation_year", ["1899", "2201", "year 2031", "2.0"]),
            ("interests", [", ,\n,"]),
            ("work", ["all", "jobs and events", "next"]),
            ("experience", ["advanced"]),
            ("remote", ["anywhere"]),
            (
                "windows",
                [
                    "2031-02-29 to 2031-03",
                    "2031-12/2031-11",
                    "soon",
                    "May to October",
                    "May to invalid 2031",
                    "August to May 2031",
                    ",".join(["2031-05..2031-07"] * 6),
                ],
            ),
        ):
            wizard = pending(key)
            before = json.dumps(wizard.draft)
            for text in invalid:
                with self.subTest(key=key, length=len(text)):
                    with self.assertRaises(InvalidReply):
                        wizard.reply(text)
                    self.assertEqual(wizard.key, key)
                    self.assertEqual(json.dumps(wizard.draft), before)

    def test_sensitive_replies_are_never_echoed_or_retained(self):
        wizard = pending("interests")
        for value in (
            "/start fake_challenge",
            "https://example.org/jobs",
            "postgresql://" + "demo:dummy@example.org",
            "123456789:" + "x" * 35,
            "ghp_" + "x" * 36,
            "github_pat_" + "x" * 40,
            "sb_secret_" + "x" * 24,
            "AKIA" + "A" * 16,
            "eyJ" + ".".join(["x" * 30] * 3),
            "password=example",
            "t.me/examplebot?start=private",
        ):
            with self.assertRaises(InvalidReply) as error:
                wizard.reply(value)
            self.assertEqual(wizard.key, "interests")
            self.assertNotIn(value, str(error.exception))
            self.assertNotIn("interests", wizard.draft)
            self.assertNotIn(value, wizard.screen()[0])

    def test_largest_answers_and_all_buttons_fit_telegram(self):
        wizard = Wizard()
        phrases = ",".join(chr(0x1F300 + i) for i in range(100))
        replies = {
            "university": "🌐" * 200,
            "graduation_year": "2200",
            "interests": phrases,
            "work": "both",
            "experience": "early",
            "windows": ",".join(["2032-01-01 to 2032-12-31"] * 5),
            "remote": "allow",
        }
        for key in (*STEPS, "change"):
            self.assertEqual(wizard.key, key)
            text, rows = wizard.screen()
            self.assertEqual(len(actions(wizard)), len(set(actions(wizard))))
            self.assertLessEqual(len(text.encode("utf-16-le")) // 2, 4096)
            self.assertLessEqual(sum(map(len, rows)), 100)
            for row in rows:
                self.assertTrue(1 <= len(row) <= 8)
                for label, action in row:
                    self.assertTrue(label.strip())
                    self.assertTrue(1 <= len(action.encode("ascii")) <= 64)
            if key == "categories":
                for option in TYPES:
                    if option not in wizard.draft[key]:
                        wizard.choose(option)
                wizard.choose("next")
            elif key == "review":
                self.assertEqual(len(parse(wizard).windows), 5)
                wizard.choose("change")
            elif key == "change":
                wizard.choose("back")
            else:
                wizard.reply(replies[key])
