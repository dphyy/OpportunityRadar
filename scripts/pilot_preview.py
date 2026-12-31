"""Verify a saved pilot and optionally preview it in a credential-free process."""

from collections import Counter
from contextlib import redirect_stdout
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys

from oppbot.source_catalog import DEFAULT_PACKS
from oppbot.delivery import safe_notes
from oppbot.eligibility import full_time_job
from scripts.pilot_saved import read_saved
from scripts.pilot_sources import pilot
from scripts.pilot_telegram import PilotError

KINDS = ("internship", "job", "scholarship", "event", "hackathon")
STATUSES = ("active", "quiet", "partial", "blocked", "needs adapter")
PUBLIC_FIELDS = (
    "category",
    "title",
    "company",
    "location",
    "intake",
    "date",
    "deadline",
    "url",
)


def scan(raw, recipient, *, cards=False):
    """Child only. No credentials, inherited profile variables or hosted database."""
    if recipient:
        import pyrage

        key = pyrage.x25519.Recipient.from_str(recipient)
    with redirect_stdout(None):
        stats, items = pilot(saved=raw)
    stats["categories"] = dict(Counter(item.category for item in items))
    employers = Counter(" ".join(item.company.casefold().split()) for item in items)
    stats["organisations"] = len(employers)
    stats["largest"] = max(employers.values(), default=0)
    if recipient or cards:
        rows = [{k: getattr(item, k) for k in PUBLIC_FIELDS} for item in items]
    if cards:
        # Private pipe to the one-off sender. Never log these fields.
        stats["cards"] = [
            row
            | {
                "note": safe_notes(item),
                "employment": "FULL_TIME"
                if item.category == "job" and full_time_job(item)
                else "",
            }
            for row, item in zip(rows, items, strict=True)
        ]
    elif recipient:
        encrypted = pyrage.encrypt(json.dumps(rows).encode(), [key])
        path = Path("run-output/preview.json.age")
        path.parent.mkdir(exist_ok=True)
        with path.open("xb") as output:
            output.write(encrypted)
    return stats


def report(stats):
    # Only counts with fixed labels cross the workflow log boundary.
    def counts(field, labels):
        values = {key: int(stats[field].get(key, 0)) for key in labels}
        print(field.capitalize(), " | ".join(f"{k}={v}" for k, v in values.items()))
        return sum(values.values())

    completed = counts("statuses", STATUSES)
    expected = int(stats["expected"])
    records = int(stats["records"])
    print(
        f"Checked {completed}/{expected} roots. {int(stats['productive'])} returned {records} records."
    )
    method = stats["scoring"]
    if method not in ("rules", "MiniLM", "no eligible records", "rules fallback"):
        raise PilotError("Unexpected scoring result.")
    if stats["eligible"] is not None:
        print(
            f"Eligible before topic matching and deduplication {int(stats['eligible'])}."
        )
        counts("candidates", KINDS)
        if "events" in stats:
            counts(
                "events",
                ("records", "described", "rules", "scored", "semantic", "near"),
            )
    total = counts("categories", KINDS)
    print(
        f"Unsent matches {total} | rules baseline {int(stats['baseline'])} | scoring {method}"
    )
    print(
        f"Organisations {int(stats['organisations'])} | largest share {int(stats['largest'])}/{total}"
    )
    print("Preview rollback verified. No delivery or stored listings.")
    if completed != expected or not records:
        raise PilotError("Incomplete scan or no records parsed. Check source coverage.")


def baseline(profile):
    """Select the four general indexes in memory for this run only."""
    return replace(
        profile,
        source_packs=DEFAULT_PACKS,
        source_groups=("portal", "calendar"),
        custom_sources=(),
    )


def work_scope(profile):
    """Optional one-run choice for pilots saved before the work question."""
    choice = os.getenv("PILOT_WORK_SCOPE", "saved")
    if choice == "saved":
        return profile
    choices = {
        "internships": ("internship",),
        "full-time": ("job",),
        "both": ("internship", "job"),
        "neither": (),
    }
    if choice not in choices:
        raise PilotError("Invalid work choice.")
    extras = tuple(c for c in profile.categories if c not in ("internship", "job"))
    categories = choices[choice] + extras
    if not categories:
        raise PilotError("Keep at least one opportunity type.")
    return replace(
        profile, categories=categories, full_time_jobs_only="job" in categories
    )


def calendar_check(profile):
    """Show eligible events without the topic gate. Never used by the sender."""
    categories = tuple(c for c in profile.categories if c in ("event", "hackathon"))
    if not categories:
        raise PilotError("No events or hackathons are selected.")
    return replace(
        baseline(profile),
        source_groups=("calendar",),
        categories=categories,
        ai_mode="basic",
        interests=(),
        descriptions=(),
        industries=(),
        keywords=(),
        skills=(),
        field_of_study="",
        job_titles=(),
        preferred_employers=(),
    )


def run():
    action = os.getenv("PILOT_ACTION", "check")
    if action not in ("check", "preview", "baseline", "calendar"):
        raise PilotError("Choose check, preview, baseline or calendar.")
    profile = read_saved()
    print(
        "Verified dedicated bot, private owner binding, paused profile and matching runtime. Alerts off.",
        flush=True,
    )
    if action == "check":
        return
    if action == "baseline":
        # Compare the new general sources without rewriting earlier selections.
        profile = baseline(profile)
        print("Using the Singapore baseline for this preview only.")
    if action == "calendar":
        profile = calendar_check(profile)
        print(
            "Checking eligible calendar entries before topic matching. No recommendations sent."
        )
    else:
        profile = work_scope(profile)
    report(isolated_scan(profile))


def isolated_scan(profile, *, cards=False):
    # The hosted connection is closed. Keep settings out of process arguments,
    # workflow outputs and files. The scanner independently requires loopback.
    child = subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.pilot_preview",
            "--cards" if cards else "--scan",
        ],
        input=json.dumps(profile.record()),
        text=True,
        capture_output=True,
        timeout=330,
        check=True,
        env={
            "PATH": os.environ["PATH"],
            "TEST_DATABASE_URL": os.environ["TEST_DATABASE_URL"],
            "PILOT_SAMPLE": "private-profile",
            "PILOT_AGE_RECIPIENT": ""
            if cards
            else os.getenv("PILOT_AGE_RECIPIENT", ""),
        },
    )
    return json.loads(child.stdout)


def main():
    try:
        if sys.argv[1:] == ["--cards"]:
            print(json.dumps(scan(sys.stdin.read(), "", cards=True)))
        elif sys.argv[1:] == ["--scan"]:
            print(json.dumps(scan(sys.stdin.read(), os.environ["PILOT_AGE_RECIPIENT"])))
        else:
            run()
    except PilotError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception:  # noqa: BLE001 - no database, profile or subprocess diagnostics
        print(
            "Saved preview stopped. Check the connection, local database and optional public recipient.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
