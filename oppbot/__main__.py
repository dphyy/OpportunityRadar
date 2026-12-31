import argparse
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
import psycopg
from pathlib import Path
from .profile import local_day

from .delivery import deliver, render
from .feedback import enabled, concise, delivery_enabled
from .admin import COMMANDS, run_admin
from .policy import plan
from .engine import collect, discover
from .store import Store
from .source_policy import reviewed
from .semantic import mode, review
from .web import Web


COLLECTION_SECONDS = 20 * 60


def collect_for_daily(args):
    # Isolate collection (including DNS and database writes) from the
    # delivery process. Killing it rolls back only its uncommitted transaction.
    command = [
        sys.executable,
        "-u",
        "-m",
        "oppbot",
        "collect",
        "--pages",
        str(args.pages),
        "--output",
        str(args.output),
    ]
    for source in args.source:
        command.extend(["--source", source])
    try:
        result = subprocess.run(command, timeout=COLLECTION_SECONDS, check=False)
    except subprocess.TimeoutExpired:
        return "Collection cutoff reached; using committed checkpoints", False
    if result.returncode:
        return (
            f"Collection exited with status {result.returncode}; using committed checkpoints",
            True,
        )
    return "Collection completed", False


def run(args):
    if args.command in COMMANDS:
        return run_admin(args)
    pilot = args.command == "pilot"
    preview = args.command == "preview" or pilot
    daily = args.command == "daily"
    scanning = preview or args.command == "collect"
    if daily and not delivery_enabled():
        print(
            "Delivery paused. Enable delivery and select a notification frequency to send."
        )
        return 0
    if daily or scanning:
        from .profile import configured

        profile = configured()
        if daily and (
            profile.frequency == "off"
            or getattr(args, "scheduled", False)
            and not profile.due(datetime.now(timezone.utc))
        ):
            return 0
        if not profile.source_groups or (
            profile.source_packs == () and not profile.custom_sources
        ):
            print(
                "Collection paused. Choose a source pack or a custom index and enable its source group."
            )
            return 0
    if daily:
        if os.getenv(
            "PROFILE_SOURCE", "environment"
        ) == "environment" and not os.getenv("MATCH_PROFILE"):
            raise SystemExit("Set MATCH_PROFILE explicitly before delivery")
        for key in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
            if not os.environ.get(key):
                raise SystemExit("Missing " + key)
    if not os.environ.get("DATABASE_URL"):
        raise SystemExit("Set DATABASE_URL to a PostgreSQL connection string.")
    start = time.monotonic()
    deadline = start + COLLECTION_SECONDS
    report = []
    failures = []
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    day = local_day()
    if daily:
        summary, failed = collect_for_daily(args)
        report.append(summary)
        print(summary, flush=True)
        if failed:
            failures.append("Collection failed; check collector logs")
    if daily and day != local_day():
        print(
            "Local day changed during collection. Keeping matches for the next digest."
        )
        return 0
    print("Opening database and syncing the source registry", flush=True)
    store = Store(os.environ["DATABASE_URL"], lock_wait=30 if daily else 0)
    print("Source registry ready", flush=True)
    web = Web()
    try:
        if preview:
            last_id = store.one("SELECT COALESCE(max(id),0) AS id FROM opportunities")[
                "id"
            ]
        if pilot:
            rows = store.all(
                """SELECT url FROM sources WHERE NOT disabled AND cadence <> 'retired'
                AND purpose=ANY(%s) ORDER BY (purpose='portal') DESC,url""",
                (list(profile.source_groups),),
            )
            available = [row["url"] for row in rows if reviewed(row["url"])]
            requested = list(dict.fromkeys(args.source))
            if len(requested) > 5 or not set(requested).issubset(available):
                print("Select up to five exact, active publisher URLs for a pilot.")
                return 1
            if not available:
                print("Enable a source before running a pilot.")
                return 1
            args.source = requested or available[:5]
            args.pages = min(args.pages, 4)
        if scanning:
            comparisons = [] if mode() != "rules" else None
            count = 0
            for name, status, detail in collect(
                store,
                web,
                day,
                args.source,
                args.pages,
                deadline=deadline,
                persist=not preview,
                review=comparisons,
            ):
                print(f"Checked source {count + 1} ({status})", flush=True)
                report.append(f"{name} | {status} | {detail}")
                count += status in ("active", "partial", "quiet")
            if time.monotonic() >= deadline:
                report.append(
                    "Collection cutoff reached; uncheckpointed sites will resume"
                )
            if comparisons is not None:
                metrics = review(store, comparisons, day, deadline)
                metrics.extend(plan(store, comparisons, day, deadline))
                (out / "relevance.txt").write_text("\n".join(metrics) + "\n")
                report.extend(
                    line
                    for line in metrics
                    if not line.startswith(("Sample |", "Review pair |"))
                )
                if not preview:
                    store.db.commit()
            if count == 0 and time.monotonic() < deadline:
                failures.append("No readable web sources this run.")
        if preview:
            additions = store.all(
                """WITH additions AS (
                     SELECT data->>'company' AS firm, data->>'kind' AS kind, count(*) AS n
                     FROM opportunities WHERE id > %s GROUP BY 1,2
                   )
                   SELECT firm, kind, n, NOT EXISTS (
                     SELECT 1 FROM opportunities old WHERE old.id <= %s
                       AND lower(trim(old.data->>'company')) = lower(trim(firm))
                   ) AS first_seen FROM additions ORDER BY firm,kind""",
                (last_id, last_id),
            )
            for row in additions:
                report.append(
                    f"Preview additions | {row['firm']} | {row['kind']} | {row['n']} | first seen {row['first_seen']}"
                )
        if daily or preview:
            store.recover(day, preview=preview)
            for kind in ("internship", "event"):
                bid, items = store.bundle(day, kind, preview)
                if not items:
                    report.append(kind + " | no pending digest")
                    continue
                payload = render(
                    kind,
                    items,
                    day,
                    numbered=enabled() if preview else bool(store.tokens(bid)),
                    summary=concise(),
                    reminders=store.reminders(day, kind) if concise() else 0,
                )
                if preview:
                    (out / (kind + ".html")).write_text(
                        '<meta charset="utf-8"><div style="white-space:pre-wrap">'
                        + payload.text
                        + "</div>"
                    )
                    if payload.pdf:
                        (out / (kind + ".pdf")).write_bytes(payload.pdf)
                    report.append(f"{kind} | preview | {len(items)} entries")
                else:
                    state = deliver(
                        store,
                        bid,
                        kind,
                        day,
                        payload,
                        os.environ["TELEGRAM_BOT_TOKEN"],
                        os.environ["TELEGRAM_CHAT_ID"],
                    )
                    report.append(f"{kind} | {state} | {len(items)} entries")
                    if state != "sent":
                        failures.append(kind + " delivery " + state)
        if args.command == "discover":
            for url, result in discover(store, web, day):
                report.append(url + " | " + result)
        report.extend(
            f"Receipt {r['day']} {r['kind']} | {r['state']} | {r['message_id'] or ''} {r['detail']}"
            for r in store.all(
                "SELECT * FROM digests ORDER BY day DESC,id DESC LIMIT 20"
            )
        )
        for s in store.all(
            "SELECT url,publisher,status,purpose,cadence,success_at,detail FROM sources ORDER BY publisher,url"
        ):
            report.append(
                f"{s['publisher']} | {s['purpose']} | {s['cadence']} | {s['status']} | last success {s['success_at'] or 'none'} | {s['detail']} | {s['url']}"
            )
        if preview:
            store.db.rollback()
        else:
            store.db.commit()
    finally:
        store.db.close()
        report.extend(failures)
        report.append(f"Elapsed {time.monotonic() - start:.1f} seconds")
        summary = "\n".join(report) + "\n"
        filename = "collection.txt" if args.command == "collect" else "coverage.txt"
        (out / filename).write_text(summary)
        print("Run finished. Detailed coverage is in the private output directory.")
    return 1 if failures else 0


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="OpportunityRadar digest")
    cli.add_argument(
        "command",
        choices=(
            "preview",
            "daily",
            "collect",
            "discover",
            "report",
            "pilot",
            *COMMANDS,
        ),
    )
    cli.add_argument("--action", choices=("enable", "disable", "retry", "dismiss"))
    cli.add_argument("--url")
    cli.add_argument("--confirm", choices=("delete-data", "reset-learning"))
    cli.add_argument("--scheduled", action="store_true")
    cli.add_argument("--output", default="run-output")
    cli.add_argument(
        "--source",
        action="append",
        default=[],
        help="Exact seed URL for a targeted pilot",
    )
    cli.add_argument(
        "--pages",
        type=int,
        default=12,
        choices=range(1, 101),
        metavar="1..100",
        help="Page budget per source",
    )
    try:
        sys.exit(run(cli.parse_args()))
    except (ValueError, PermissionError, FileExistsError) as exc:
        sys.exit(str(exc))
    except psycopg.Error as exc:
        sys.exit(
            f"Database error ({type(exc).__name__}). Check connection settings, permissions and schema setup."
        )
