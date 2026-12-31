"""Validated single-owner settings. Both JSON and database records use this model."""

from dataclasses import asdict, dataclass, fields
from datetime import date, datetime
from calendar import monthrange
from functools import lru_cache
import hashlib
import json
import os
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .source_catalog import DEFAULT_PACKS, validate_settings


def boundary(value, end=False):
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}(?:-\d{2})?", value):
        if len(value) == 7:
            first = date.fromisoformat(value + "-01")
            return (
                first.replace(day=monthrange(first.year, first.month)[1])
                if end
                else first
            )
        return date.fromisoformat(value)
    raise ValueError("expected YYYY-MM or YYYY-MM-DD")


@dataclass(frozen=True)
class Window:
    start: str
    end: str
    type: str = "custom"

    def __post_init__(self):
        if self.type not in (
            "custom",
            "summer",
            "spring",
            "winter",
            "autumn",
            "fall",
            "off-cycle",
        ):
            raise ValueError("unknown window type")
        if boundary(self.start) > boundary(self.end, True):
            raise ValueError("start must precede end")


@dataclass(frozen=True)
class Profile:
    version: int = 2
    university: str = ""
    graduation_year: int | None = None
    degree_level: str = ""
    field_of_study: str = ""
    job_titles: tuple = ()
    interests: tuple = ()
    industries: tuple = ()
    skills: tuple = ()
    keywords: tuple = ()
    descriptions: tuple = ()
    preferred_employers: tuple = ()
    excluded_employers: tuple = ()
    excluded_keywords: tuple = ()
    countries: tuple = ("Singapore",)
    cities: tuple = ()
    work_authorisation: tuple | None = None
    experience: str = "early"
    full_time_jobs_only: bool = False
    remote: str = "allow"
    hybrid: bool = True
    relocation: bool = False
    part_time: str = "allow"
    windows: tuple = ()
    part_time_windows: tuple = ()
    categories: tuple = ("internship", "event", "hackathon")
    require_known: tuple = ()
    timezone: str = "Asia/Singapore"
    frequency: str = "daily"
    delivery_time: str = "07:30"
    weekday: int = 0
    source_groups: tuple = ("portal", "directory", "calendar", "campus", "seasonal")
    source_packs: tuple | None = DEFAULT_PACKS
    custom_sources: tuple = ()
    ai_mode: str | None = None

    @classmethod
    def parse(cls, raw):
        try:
            obj = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            raise ValueError("MATCH_PROFILE must be valid JSON") from None
        if not isinstance(obj, dict):
            raise ValueError("MATCH_PROFILE must be an object")
        obj = dict(obj)
        version = obj.pop("version", 1)
        if type(version) != int or version not in (1, 2):
            raise ValueError("version must be 1 or 2")
        if version == 2:
            # Do not turn an older source-less v2 profile into a daily alert.
            obj.setdefault("frequency", "off")
        # Omission selects the general Singapore indexes. An explicit empty
        # list is the advanced opt-out, including for custom-only profiles.
        if "source_packs" in obj and obj["source_packs"] is None:
            obj["source_packs"] = DEFAULT_PACKS
        if "institution" in obj:
            if "university" in obj:
                raise ValueError("use either institution or university")
            obj["university"] = obj.pop("institution")
        if (
            version == 1
            and isinstance(obj.get("graduation_year"), str)
            and re.fullmatch(r"\d{4}", obj["graduation_year"])
        ):
            obj["graduation_year"] = int(obj["graduation_year"])
        choices = {
            "experience": ("early", "any"),
            "remote": ("allow", "exclude", "only"),
            "part_time": ("allow", "exclude", "only"),
            "ai_mode": ("basic", "smart", "personalised"),
            "frequency": ("daily", "weekly", "off"),
            "source_groups": cls.source_groups,
            "categories": ("job", "internship", "event", "hackathon", "scholarship"),
            "require_known": (
                "location",
                "schedule",
                "graduation",
                "degree",
                "authorisation",
            ),
        }
        defaults = {f.name: f.default for f in fields(cls)}
        for key, v in obj.items():
            if key not in defaults:
                raise ValueError(f"Unknown profile field: {key}")
            if v is None and defaults[key] is None:
                continue
            if key in ("windows", "part_time_windows"):
                if not isinstance(v, (tuple, list)):
                    raise ValueError(f"{key} must be an array")
                try:
                    obj[key] = tuple(Window(**w) for w in v)
                except (ValueError, TypeError) as e:
                    raise ValueError(f"Invalid {key}: {e}") from None
                continue
            if key in ("graduation_year", "weekday"):
                lo, hi = (1900, 2200) if key == "graduation_year" else (0, 6)
                if type(v) != int or not lo <= v <= hi:
                    raise ValueError(f"{key} must be an integer from {lo} to {hi}")
            elif isinstance(defaults[key], tuple) or key in (
                "work_authorisation",
                "source_packs",
            ):
                if (
                    not isinstance(v, (list, tuple))
                    or len(v) > 100
                    or any(
                        not isinstance(x, str)
                        or not x.strip()
                        or len(x) > 400
                        or "\x00" in x
                        for x in v
                    )
                ):
                    raise ValueError(
                        f"{key} must be an array of up to 100 nonempty strings (max 400 characters each)"
                    )
                obj[key] = tuple(dict.fromkeys(x.strip() for x in v))
            elif isinstance(defaults[key], bool):
                if type(v) != bool:
                    raise ValueError(f"{key} must be a boolean")
            elif not isinstance(v, str) or len(v) > 400 or "\x00" in v:
                raise ValueError(f"{key} must be text (max 400 characters)")
            else:
                obj[key] = v.strip()
            if key in choices and any(
                x not in choices[key]
                for x in (obj[key] if isinstance(obj[key], tuple) else [obj[key]])
            ):
                raise ValueError(f"{key} must use {', '.join(choices[key])}")
        result = cls(**obj)
        if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", result.delivery_time):
            raise ValueError("delivery_time must be HH:MM")
        try:
            ZoneInfo(result.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("timezone must be an IANA timezone") from None
        validate_settings(result.source_packs, result.custom_sources)
        return result

    def record(self):
        return asdict(self)

    def match_hash(self):
        values = self.record()
        for key in ("frequency", "delivery_time", "weekday", "timezone", "ai_mode"):
            values.pop(key)
        return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()

    @property
    def topics(self):
        return (
            self.job_titles
            + self.interests
            + self.industries
            + self.skills
            + self.keywords
            + self.descriptions
        )

    def fits(self, start, end):
        return not self.windows or any(
            boundary(w.start)
            <= boundary(start)
            <= boundary(end, True)
            <= boundary(w.end, True)
            for w in self.windows
        )

    def due(self, instant):
        local = instant.astimezone(ZoneInfo(self.timezone))
        return (
            self.frequency == "daily"
            or self.frequency == "weekly"
            and local.weekday() == self.weekday
        ) and local.strftime("%H:%M") >= self.delivery_time


@lru_cache(maxsize=4)
def _load(raw):
    return Profile.parse(raw)


@lru_cache(maxsize=1)
def _database_profile(dsn):
    # A single CLI invocation uses one immutable snapshot, including scan workers.
    import psycopg

    with psycopg.connect(dsn, connect_timeout=10) as db:
        db.execute("SET LOCAL search_path TO opportunity_bot")
        profile = load_profile(db)
    if profile is None:
        raise ValueError("Set up owner_profile before selecting database settings")
    return profile


def configured():
    source = os.getenv("PROFILE_SOURCE", "environment")
    if source == "database":
        return _database_profile(os.environ["DATABASE_URL"])
    if source != "environment":
        raise ValueError("PROFILE_SOURCE must be environment or database")
    return _load(os.environ.get("MATCH_PROFILE", "{}"))


def local_day():
    return datetime.now(ZoneInfo(configured().timezone)).date()


def interests():
    p = configured()
    return p.topics or (p.field_of_study or "Career opportunities",)


def scheduled(p, instant):
    """First half-hourly check crossing the requested wall time, including DST gaps."""
    from datetime import timedelta, timezone

    instant = instant.astimezone(timezone.utc)
    previous = instant - timedelta(minutes=30)
    zone = ZoneInfo(p.timezone)
    return (
        not instant.astimezone(zone).fold
        and p.due(instant)
        and (
            previous.astimezone(zone).date() != instant.astimezone(zone).date()
            or not p.due(previous)
        )
    )


def save_profile(db, settings):
    """Write an explicitly supplied profile on a connection using the private schema."""
    from psycopg.types.json import Jsonb

    p = Profile.parse(settings)
    db.execute(
        """INSERT INTO owner_profile(singleton,settings) VALUES(true,%s)
        ON CONFLICT(singleton) DO UPDATE SET settings=excluded.settings""",
        (Jsonb(p.record()),),
    )


def load_profile(db):
    from psycopg.rows import dict_row

    with db.cursor(row_factory=dict_row) as cursor:
        row = cursor.execute(
            "SELECT settings FROM owner_profile WHERE singleton"
        ).fetchone()
    return Profile.parse(row["settings"]) if row else None


if __name__ == "__main__":
    from datetime import timezone
    import sys

    p = configured()
    if "--inference" in sys.argv:
        selected = p.ai_mode or os.getenv("SEMANTIC_MODE", "rules")
        print("false" if selected in ("basic", "rules") else "true")
    elif "--scheduled" in sys.argv:
        print("true" if scheduled(p, datetime.now(timezone.utc)) else "false")
    else:
        print(f"Valid version {p.version} profile")
