"""Bounded, aggregate-only smoke test of public publishers."""

from collections import Counter
import json
import os
import re
import time
import uuid
import psycopg
from psycopg import sql

from oppbot.delivery import render
from oppbot.model import matching_text
from oppbot.engine import collect
from oppbot.profile import Profile, configured, interests, local_day
from oppbot.source_policy import active_seeds
from oppbot.eligibility import relevant
from oppbot.semantic import THRESHOLD, chunks, digest, review
from oppbot.source_catalog import DEFAULT_PACKS, PACKS, pack_rows
from oppbot.store import Store
from oppbot.web import Web


def diagnostic(detail):
    # Web content can contain untrusted text. Print only known status codes.
    counts = re.match(
        r"(\d+) pages, (\d+) matches, (\d+) queued, (\d+) records", detail
    )
    if not counts:
        raise ValueError("Unexpected collector statistics")
    reasons = sorted(
        set(
            re.findall(
                r"HTTP [45][0-9]{2}|Robots exclusion|Unreviewed redirect|Response budget exceeded|Non-public destination|Redirect limit",
                detail,
            )
        )
    )
    return [int(n) for n in counts.groups()], reasons


# Replay the same eligible sample without fetching a second time per profile.
SAMPLE = {
    "INTERNSG",
    "Luma Singapore",
    "Meetup Singapore",
    "Figma",
    "Point72",
    "Wellfound",
}
TOPICS = {
    "design": ["graphic design", "illustration", "product design", "typography"],
    "engineering": [
        "software engineering",
        "backend development",
        "distributed systems",
    ],
    "marketing": ["marketing", "social media", "brand strategy"],
}


def compare_profiles(store, day, profile, eligible):
    # The pilot profiles differ only in topical relevance. They share the
    # same hard eligibility checks, source set, calendar and delivery limits.
    for label, phrases in TOPICS.items():
        os.environ["MATCH_PROFILE"] = json.dumps(dict(profile, interests=phrases))
        rows = []
        for item, _ in eligible:
            match = relevant(configured(), item, matching_text(item))
            if match:
                store.save(item, day)
            rows.append((item, match))
        kinds = ("internship", "event")
        basic = [len(store.bundle(day, k, True)[1]) for k in kinds]
        os.environ["MATCH_PROFILE"] = json.dumps(
            dict(profile, interests=phrases, ai_mode="smart")
        )
        report = review(store, rows, day, time.monotonic() + 65)
        if not report[0].startswith("Relevance | hybrid |"):
            raise RuntimeError("Real MiniLM comparison did not complete")
        smart = [len(store.bundle(day, k, True)[1]) for k in kinds]
        print(
            f"Comparison {label} | Basic internships={basic[0]} events={basic[1]} | Smart internships={smart[0]} events={smart[1]}",
            flush=True,
        )
        store.db.rollback()


def private_settings(raw):
    # Reject ambiguous null pack settings or an accidentally active profile.
    try:
        obj = json.loads(raw)
        if not isinstance(obj, dict) or obj.get("version") != 2:
            raise ValueError
        profile = Profile.parse(obj)
        if (
            obj.get("frequency") != "off"
            or ("source_packs" in obj and obj["source_packs"] is None)
            or not (profile.source_packs or profile.custom_sources)
            or not profile.source_groups
            or not profile.categories
        ):
            raise ValueError
    except (TypeError, ValueError, RecursionError):
        raise ValueError(
            "Use a paused version 2 pilot profile with selected sources."
        ) from None
    return profile


def event_counts(store, eligible, scoring):
    """Count event records at each gate before dropping the disposable scan."""
    events = [(item, rule) for item, rule in eligible if item.kind == "event"]
    stats = {
        "records": len(events),
        "described": sum(bool(i.description.strip()) for i, _ in events),
        "rules": sum(bool(rule) for _, rule in events),
        "scored": 0,
        "semantic": 0,
        "near": 0,
    }
    if events and scoring == "MiniLM":
        # This database starts empty for every pilot. Read the scores obtained
        # during this run without re-encoding documents or printing their text.
        scores = {
            r["fingerprint"]: r["score"]
            for r in store.all("SELECT fingerprint,score FROM semantic_scores")
        }
        topics = interests()
        for item, _ in events:
            score = scores.get(digest(chunks(item), topics))
            if score is not None:
                stats["scored"] += 1
                stats["semantic"] += int(score >= THRESHOLD)
                stats["near"] += int(THRESHOLD - 0.05 <= score < THRESHOLD)
    return stats


def pilot(*, saved=None):
    dsn = os.getenv("TEST_DATABASE_URL", "")
    if not re.fullmatch(r"postgresql://tester@127\.0\.0\.1:[0-9]{1,5}/testdb", dsn):
        raise ValueError("Use the disposable loopback testdb")
    if any(key.startswith("PG") and os.getenv(key) for key in os.environ):
        raise ValueError("Remove inherited PostgreSQL settings")
    if any(
        os.getenv(k)
        for k in (
            "DATABASE_URL",
            "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_CHAT_ID",
            "MINI_APP_URL",
            "PILOT_DB_PASSWORD",
            "PILOT_TELEGRAM_BOT_TOKEN",
            "PILOT_CHAT_CODE",
            "PILOT_PROFILE",
        )
    ):
        raise ValueError("Remove deployment credentials from this isolated process")
    sample = os.getenv("PILOT_SAMPLE", "coverage")
    if sample not in ("coverage", "profiles", "private-profile"):
        raise ValueError("Choose a supported sample")
    compare = sample == "profiles"
    private = saved is not None
    if private != (sample == "private-profile"):
        raise ValueError("Only the saved preview accepts a private profile")
    packs = sorted(PACKS)
    profile = dict(
        version=2,
        timezone="Asia/Singapore",
        frequency="off",
        ai_mode="basic",
        categories=["internship", "event", "hackathon"],
        source_packs=packs,
    )
    if private:
        profile = private_settings(saved).record()
    semantic = private and profile["ai_mode"] in ("smart", "personalised")
    eligible = [] if compare or private else None
    os.environ.update(
        MATCH_PROFILE=json.dumps(profile),
        PROFILE_SOURCE="environment",
        FEEDBACK_ENABLED="false",
        DELIVERY_ENABLED="false",
        BOT_ENABLED="false",
    )
    if private:
        groups = configured().source_groups
        selections = {
            "private": [
                s["url"] for s in active_seeds().values() if s["purpose"] in groups
            ]
        }
        if not selections["private"]:
            raise ValueError("Choose a pack compatible with an enabled source group")
    else:
        selections = {
            pack: [
                s["url"]
                for s in pack_rows((pack,))
                if not compare or s["publisher"] in SAMPLE
            ]
            for pack in packs
        }
    schema = "pilot_" + uuid.uuid4().hex
    day = local_day()
    statuses = Counter()
    total = 0
    productive = 0
    listings = []
    scoring = "rules"
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            store = Store(dsn, schema)
            try:
                web = Web()
                deadline = time.monotonic() + 230
                # Keep packs separate so a sector board cannot rescue a regional check.
                expected = 0
                for pack, selected in selections.items():
                    if not selected:
                        continue
                    expected += len(selected)
                    for name, status, detail in collect(
                        store,
                        web,
                        day,
                        selected,
                        # Use the normal search depth for general sites. A
                        # two-page check only sees one posting on a jobs board.
                        pages=12 if private or pack in DEFAULT_PACKS else 2,
                        deadline=deadline,
                        persist=False,
                        review=eligible,
                    ):
                        counts, reasons = diagnostic(detail)
                        pages, matches, queued, records = counts
                        if not private:
                            print(
                                f"{pack} | {name} | {status} | pages={pages} records={records} matches={matches} queued={queued} | {', '.join(reasons)}",
                                flush=True,
                            )
                        statuses[status] += 1
                        total += records
                        productive += int(records > 0)
                print("Source totals", dict(statuses), "records", total)
                kinds = ("internship", "event")
                if private:
                    baseline = sum(len(store.bundle(day, k, True)[1]) for k in kinds)
                if semantic:
                    first = review(store, eligible, day, time.monotonic() + 65)[0]
                    if first.startswith("Relevance | hybrid |"):
                        scoring = "MiniLM"
                        print("Verified MiniLM scoring without personal history.")
                    elif not eligible:
                        scoring = "no eligible records"
                        print("No eligible records for semantic scoring.")
                    else:
                        scoring = "rules fallback"
                        print("MiniLM unavailable. Preview used the rules fallback.")
                if private:
                    events = event_counts(store, eligible, scoring)
                for kind in kinds:
                    _, items = store.bundle(day, kind, True)
                    if private:
                        listings.extend(items)
                    preview = render(kind, items, day) if items else None
                    print(
                        "Unsent", kind, len(items), "PDF", bool(preview and preview.pdf)
                    )
                store.db.rollback()
                if compare:
                    if not eligible or expected != len(SAMPLE):
                        raise RuntimeError("Incomplete comparison sample")
                    compare_profiles(store, day, profile, eligible)
                for table in (
                    "semantic_scores",
                    "opportunities",
                    "digests",
                    "deliveries",
                    "source_suggestions",
                    "candidates",
                ):
                    if store.one(
                        sql.SQL("SELECT count(*) AS n FROM {}").format(
                            sql.Identifier(table)
                        )
                    )["n"]:
                        raise RuntimeError("Unexpected saved pilot data")
                print("Preview rollback verified. No delivery or stored listings.")
                if private:
                    return {
                        "expected": expected,
                        "statuses": dict(statuses),
                        "productive": productive,
                        "records": total,
                        "baseline": baseline,
                        "scoring": scoring,
                        "eligible": len(eligible),
                        "events": events,
                        "candidates": dict(
                            Counter(item.category for item, _ in eligible)
                        ),
                    }, listings
                if sum(statuses.values()) != expected or not total:
                    raise RuntimeError("Source checks incomplete or no records parsed")
            finally:
                store.db.close()
        finally:
            admin.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))
            )


if __name__ == "__main__":
    try:
        pilot()
    except Exception as exc:
        raise SystemExit(
            "Publisher pilot failed ("
            + type(exc).__name__
            + "). Review the aggregate checks."
        ) from None
