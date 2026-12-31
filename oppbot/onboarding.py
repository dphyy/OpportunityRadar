"""In-memory setup and preference forms. No Telegram or database access."""

import re
from calendar import day_name, month_name
from datetime import datetime
from zoneinfo import ZoneInfo

from .profile import Profile

TITLES = {
    "university": "School",
    "graduation_year": "Graduation",
    "interests": "Interests",
    "work": "Work",
    "categories": "Other opportunities",
    "experience": "Experience",
    "remote": "Remote options",
    "windows": "Availability",
    "review": "Review",
}
STEPS = tuple(TITLES)
WORK = {
    "internship": ("internship",),
    "job": ("job",),
    "both": ("internship", "job"),
    "neither": (),
}
TYPES = {
    "event": "Events",
    "hackathon": "Hackathons",
    "scholarship": "Scholarships",
}
OPTIONAL = {"university", "graduation_year", "interests", "windows"}
CHOICES = {
    "work": {
        "internship": "Internships only",
        "job": "Full-time jobs only",
        "both": "Both",
        "neither": "Neither",
    },
    "remote": {
        "allow": "Include remote",
        "only": "Remote only",
        "exclude": "Exclude remote",
    },
    "experience": {
        "early": "Student or recent graduate",
        "any": "Include experienced roles",
    },
}
MONTHS = {
    alias.lower(): f"{month:02}"
    for month, name in enumerate(month_name)
    if month
    for alias in (name, name[:3])
}
MONTHS["sept"] = "09"


class InvalidReply(ValueError):
    """Only fixed instructions can be shown to the user on an input error."""


def _rows(options, width=2):
    return [options[i : i + width] for i in range(0, len(options), width)]


def _validate_text(text):
    if (
        not text
        or len(text) > 200
        or any(not (c.isprintable() or c == "\n") for c in text)
    ):
        raise InvalidReply("Send a short answer of up to 200 characters.")
    if re.search(
        r"(?i)(?:[a-z]+://|(?:t\.me|telegram\.me)/|(?:password|token|api_key)\s*[:=]|"
        r"eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}|(?:AKIA|ASIA)[A-Z0-9]{16}|"
        r"\d{6,}:[\w-]{20,}|gh[pousr]_|github_pat_|sb_secret_|^/)",
        text,
    ):
        raise InvalidReply(
            "Send only your answer. Leave out links, commands and credentials."
        )


def _ranges(text):
    dates = []
    for part in text.split(","):
        if len(dates) >= 5:
            raise InvalidReply("Use up to five date ranges, separated by commas.")
        part = part.strip().lower()
        named = re.fullmatch(
            r"([a-z]+)(?:\s+([0-9]{4}))?\s*(?:to|–|—|-)\s*([a-z]+)\s+([0-9]{4})",
            part,
        )
        if named and named[1] in MONTHS and named[3] in MONTHS:
            start = f"{named[2] or named[4]}-{MONTHS[named[1]]}"
            end = f"{named[4]}-{MONTHS[named[3]]}"
            dates.append({"start": start, "end": end})
            continue
        match = re.fullmatch(
            r"([0-9]{4}-[0-9]{2}(?:-[0-9]{2})?)\s*(?:to|–|—|/|\.\.|\s-\s|\s+)\s*([0-9]{4}-[0-9]{2}(?:-[0-9]{2})?)",
            part,
        )
        if not match:
            raise InvalidReply("Give a start and end month with the year, or tap Skip.")
        dates.append({"start": match[1], "end": match[2]})
    return dates


class Wizard:
    first_run = True

    def __init__(self):
        self.key = STEPS[0]
        self.previous = None
        self.editing = None
        self.draft = {
            "version": 2,
            "frequency": "off",
            # Leave work unselected until the owner makes an explicit choice.
            "categories": ["event", "hackathon"],
            "experience": Profile.experience,
            "remote": Profile.remote,
            "ai_mode": "smart",
        }

    @property
    def wants_work(self):
        return not {"job", "internship"}.isdisjoint(self.draft["categories"])

    @property
    def steps(self):
        if self.wants_work:
            return STEPS
        return tuple(k for k in STEPS if k not in ("experience", "windows"))

    def _display(self, key):
        if key == "work":
            selected = self.draft["categories"]
            if "job" in selected and not self.draft.get("full_time_jobs_only"):
                return (
                    "Internships and jobs (saved hours)"
                    if "internship" in selected
                    else "Jobs (saved hours)"
                )
            if "internship" in selected and "job" in selected:
                return "Internships and full-time jobs"
            if "internship" in selected:
                return "Internships only"
            return "Full-time jobs only" if "job" in selected else "Neither"
        if key == "categories":
            return ", ".join(TYPES[v] for v in self.draft[key] if v in TYPES) or "None"
        value = self.draft.get(key)
        if not value:
            return "Any" if key in ("windows", "interests") else "Skipped"
        if key == "windows":
            return ", ".join(w["start"] + " to " + w["end"] for w in value)
        if key in CHOICES:
            return CHOICES[key][value]
        return ", ".join(value) if isinstance(value, list) else str(value)

    def screen(self):
        """Plain text and rows of (label, action) pairs. Transport binds each action."""
        k = self.key
        if k == "change":
            return "Which answer would you like to change?", _rows(
                [(TITLES[key], f"edit{STEPS.index(key)}") for key in self.steps[:-1]]
            ) + [[("Review", "back")]]
        head = (
            f"{self.steps.index(k) + 1} · {TITLES[k]}" if self.first_run else TITLES[k]
        )
        if k == "review":
            lines = [head, "Check your profile before saving.", ""]
            lines.extend(
                f"{TITLES[key]} — {self._display(key)}" for key in self.steps[:-1]
            )
            lines.extend(
                [
                    "",
                    "I’ll check Singapore sites like INTERNSG automatically. Smart matching looks for your words and related ideas, so a listing can use different wording.",
                    "If you have the Mini App, you can change sites and matching in advanced settings.",
                    "",
                    "Tap Save profile to keep your answers. Alerts stay off.",
                ]
            )
            return "\n".join(lines), [
                [("Save profile", "save")],
                [("Change an answer", "change"), ("Cancel", "cancel")],
            ]
        yr = datetime.now(ZoneInfo(Profile.timezone)).year
        availability = {
            ("internship",): "a full-time internship",
            ("job",): "a full-time job",
        }.get(
            tuple(c for c in self.draft["categories"] if c in WORK["both"]),
            "a full-time internship or job",
        )
        prompts = {
            "university": "Which school, polytechnic or university do you attend? Send its name or tap Skip.",
            "graduation_year": "What year did you graduate or expect to graduate? Choose a year, type four digits or tap Skip.",
            "interests": "What would you like to do or learn about? I’ll use these interests for work and events. Describe them in your own words or separate topics with commas, like product design, illustration.",
            "work": "Which kind of work are you looking for? Choose one. Internships can have full-time or part-time hours. You can select events, hackathons and scholarships separately.",
            "categories": "Which other opportunities should I include? A tick means it’s selected. Tap to add or remove a choice, then tap Continue.",
            "experience": "What kind of roles should I look for? Choose the first option if you’re just starting out. The second also includes jobs that require professional experience.",
            "remote": "Should I include remote work and online activities you can do from Singapore?",
            "windows": f"When are you available for {availability}? For example, May to August {yr + 1}. Separate different periods with commas or tap Skip for any dates.",
        }
        lines = [head, prompts[k]]
        if k == "university" and not self.editing:
            lines.insert(
                0,
                "Welcome to OpportunityRadar! I’ll look for opportunities in Singapore.\n\nI only save your profile when you tap Save profile. Telegram keeps your chat. Never send passwords, tokens or codes. Use /cancel to discard your draft.",
            )
        buttons = []
        if k == "categories":
            if self.wants_work:
                lines.append("You can untick everything here if you only want work.")
            else:
                lines.append(
                    "You chose neither kind of work. Select at least one option here."
                )
            buttons = _rows(
                [
                    (("✓ " if key in self.draft[k] else "") + label, key)
                    for key, label in TYPES.items()
                ]
            )
            buttons.append([("Continue", "next")])
        elif k in CHOICES:
            if k == "work" and "full_time_jobs_only" in self.draft:
                lines.append("Current answer — " + self._display(k))
            buttons = [[(label, key)] for key, label in CHOICES[k].items()]
        elif k == "graduation_year":
            buttons = [[(str(y), str(y)) for y in range(yr, yr + 4)]]
        if k in OPTIONAL and k in self.draft:
            lines.append("Current answer — " + self._display(k))
            buttons.append([("Keep this answer", "keep")])
        nav = []
        if k != STEPS[0] or self.editing:
            nav.append(("Back", "back"))
        if k in OPTIONAL:
            nav.append(("Skip" if self.first_run else "Clear interests", "skip"))
        nav.append(("Cancel", "cancel"))
        buttons.append(nav)
        return "\n\n".join(lines), buttons

    def _next(self):
        if self.editing == "work" and self.key == "experience":
            # Keep the remote preference already given for events.
            self.key = "windows"
            return
        self.key = (
            "review" if self.editing else self.steps[self.steps.index(self.key) + 1]
        )
        self.editing = self.previous = None

    def choose(self, action):
        """Only accept actions currently offered, including during edits."""
        if action not in {a for row in self.screen()[1] for _, a in row}:
            raise InvalidReply("Use the buttons on the latest question.")
        if action in ("cancel", "save"):
            return action
        if action == "back":
            if self.editing == "work" and self.key == "windows":
                self.key = "experience"
            elif self.editing == "work" and self.key == "experience":
                self.key = "work"
                self.draft = self.previous.copy()
            elif self.editing or self.key == "change":
                if self.previous is not None:
                    self.draft = self.previous
                self.key = "review"
                self.editing = self.previous = None
            else:
                self.key = self.steps[self.steps.index(self.key) - 1]
        elif action == "change":
            self.key = "change"
        elif action.startswith("edit"):
            self.key = STEPS[int(action[4:])]
            self.editing = self.key
            if self.key in ("work", "categories"):
                # Changing Work can also require a new choice of other opportunities.
                self.previous = self.draft | {
                    "categories": self.draft["categories"].copy()
                }
        elif action == "skip":
            self.draft.pop(self.key, None)
            self._next()
        elif action == "keep":
            self._next()
        elif action == "next":
            if not self.draft[self.key]:
                raise InvalidReply("Select at least one option first.")
            self._next()
        elif self.key == "categories":
            selected = self.draft[self.key]
            if action in selected:
                selected.remove(action)
            else:
                selected.append(action)
            return "toggle"
        else:
            self.reply(action)
        return "prompt"

    def reply(self, text):
        k = self.key
        text = text.strip()
        if k in ("categories", "review", "change"):
            raise InvalidReply("Use the buttons on the latest question.")
        _validate_text(text)
        value = " ".join(text.split())
        if k == "interests":
            value = list(
                dict.fromkeys(v.strip() for v in re.split("[,\n]", text) if v.strip())
            )
            if not value:
                raise InvalidReply("Send at least one phrase or use the buttons.")
        elif k == "graduation_year":
            if not re.fullmatch(r"[0-9]{4}", text) or not 1900 <= int(text) <= 2200:
                raise InvalidReply("Choose a four-digit year between 1900 and 2200.")
            value = int(text)
        elif k == "windows":
            value = _ranges(text)
        elif k in CHOICES:
            labels = {label.casefold(): code for code, label in CHOICES[k].items()}
            value = labels.get(value.casefold(), value.casefold())
            if value not in CHOICES[k]:
                raise InvalidReply("Choose one of the options below.")
        if k == "work":
            had_work = self.wants_work
            extras = [v for v in self.draft["categories"] if v in TYPES]
            self.draft["categories"] = [*WORK[value], *extras]
            self.draft["full_time_jobs_only"] = "job" in WORK[value]
            if value == "neither":
                if self.first_run:
                    self.draft["experience"] = Profile.experience
                    self.draft.pop("windows", None)
                if self.editing and not extras:
                    self.key = "categories"
                    return
            elif self.first_run and self.editing and not had_work:
                self.key = "experience"
                return
            self._next()
            return
        try:
            Profile.parse(self.draft | {k: value})
        except ValueError:
            raise InvalidReply(
                "Check the dates and make sure the end follows the start."
            ) from None
        self.draft[k] = value
        self._next()

    def profile(self):
        if self.key != "review" or not self.draft["categories"]:
            raise InvalidReply("Finish setup and review your profile first.")
        return Profile.parse(self.draft).record()


class Preferences(Wizard):
    """Edit four answers. Never copy the rest of the stored profile into chat."""

    first_run = False
    frequencies = {"off": "Off (pause)", "daily": "Daily", "weekly": "Weekly"}

    def __init__(self, profile: Profile):
        super().__init__()
        self.key = "review"
        zone = (
            "Singapore time"
            if profile.timezone == "Asia/Singapore"
            else profile.timezone
        )
        self.when = f"{profile.delivery_time} ({zone})"
        self.weekday = day_name[profile.weekday]
        self.initial = {
            "interests": list(profile.interests),
            "categories": list(profile.categories),
            "full_time_jobs_only": profile.full_time_jobs_only,
            "frequency": profile.frequency,
        }
        self.draft = self.initial | {
            "categories": list(profile.categories),
            "version": 2,
        }

    def _display(self, key):
        if key == "frequency":
            value = self.draft[key]
            if value == "off":
                return "Off"
            when = f"Every {self.weekday}" if value == "weekly" else "Daily"
            return f"{when} at {self.when}"
        if key == "interests":
            values = self.draft.get(key, [])
            if not values:
                return "None listed"
            # A profile edited elsewhere may contain large or sensitive fields.
            try:
                _validate_text(",".join(values))
            except InvalidReply:
                return f"{len(values)} saved topics (hidden)"
            return ", ".join(" ".join(v.split()) for v in values)
        return super()._display(key)

    def screen(self):
        if self.key == "frequency":
            text = (
                "How often should you get alerts?\n\n"
                f"Daily at {self.when} or weekly on {self.weekday} at the same time. "
                "Choose Off to pause. Choose Daily or Weekly to resume. "
                "Automatic alerts also require an active collector and delivery."
            )
            rows = [[(label, value)] for value, label in self.frequencies.items()]
            return text, rows + [[("Back", "back"), ("Cancel", "cancel")]]
        if self.key != "review":
            return super().screen()
        fields = ("work", "categories", "interests")
        lines = [
            "Review your preferences",
            "",
            *(f"{TITLES[k]} — {self._display(k)}" for k in fields),
            "Notifications — " + self._display("frequency"),
            "",
            "Tap an answer to change it. Your other settings stay the same. "
            "Telegram keeps this chat. Never send passwords or tokens.",
        ]
        rows = [[(TITLES[k], f"edit{STEPS.index(k)}")] for k in fields]
        rows.append([("Notifications", "frequency")])
        if self.profile():
            lines.append("Tap Save changes to confirm or Cancel to discard this draft.")
            if self.draft["frequency"] != "off":
                lines.append(
                    "Alerts can run if delivery and the collector are enabled."
                )
            rows.append([("Save changes", "save")])
        return "\n".join(lines), rows + [[("Cancel", "cancel")]]

    def choose(self, action):
        if self.key == "review" and action == "frequency":
            self.key = self.editing = "frequency"
        elif self.key == "frequency" and action in self.frequencies:
            self.draft["frequency"] = action
            self._next()
        else:
            return super().choose(action)
        return "prompt"

    def reply(self, text):
        if self.key == "frequency":
            raise InvalidReply("Choose a notification option below.")
        super().reply(text)

    def profile(self):
        """Return just the changed keys. Skip clears the interests list."""
        if self.key != "review" or not self.draft["categories"]:
            raise InvalidReply("Review your preferences first.")
        return {
            key: self.draft.get(key, [])
            for key, value in self.initial.items()
            if self.draft.get(key, []) != value
        }
