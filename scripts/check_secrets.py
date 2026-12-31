"""Offline Git scan with an optional read-only check of GitHub Actions metadata."""

import argparse
from pathlib import PurePosixPath
import re
import subprocess


PATTERNS = {
    "private key": rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----",
    "age private key": rb"\bAGE-SECRET-KEY-1[0-9A-Z]{58}\b",
    "Telegram bot token": rb"\b[0-9]{6,15}:[a-zA-Z0-9_-]{30,}",
    "private project endpoint": rb"(?i)\b(?:postgres\.[a-z0-9]{20}[:@]|[a-z0-9]{20}\.supabase\.co\b)",
    "pilot project": rb"""(?i)\bPILOT_PROJECT_REF["']?\s*[:=]\s*["']?[a-z0-9]{20}\b""",
    "pilot chat challenge": rb"""(?i)\bPILOT_CHAT_CODE["']?\s*[:=]\s*["']?[a-z0-9_-]{22,64}\b""",
    "pilot password": rb"""(?i)\bPILOT_DB_PASSWORD["']?\s*[:=]\s*["']?[^\s"'$<>{}]{16,}""",
    "shell password": rb"""(?i)^(?:\s*export\s+)?PILOT_DB_PASSWORD=["']?[^\s"'$<>{}]+""",
    "Telegram chat ID": rb"""(?i)TELEGRAM_CHAT_ID["']?\s*[:=]\s*["']?-?\d{5,}\b""",
    "webhook secret": rb"""(?i)FEEDBACK_SECRET["']?\s*[:=]\s*["']?[\w-]{32,}""",
    "GitHub token": rb"\b(?:gh[pousr]_[a-zA-Z0-9]{30,}|github_pat_[a-zA-Z0-9_]{35,})",
    "AWS key": rb"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
    "Supabase secret": rb"\bsb_secret_[A-Za-z0-9_-]{20,}",
    "JWT": rb"\beyJ[\w-]{10,}\.[\w-]{16,}\.[\w-]{10,}",
    "Postgres password": rb"""(?i)postgres(?:ql)?://[^:/\s]+:[^/\s@]+@""",
    "personal email": rb"(?i)[\w.+-]+@(?:gmail|outlook|hotmail|protonmail|yahoo)\.com\b",
}
RULES = {name: re.compile(pattern) for name, pattern in PATTERNS.items()}


def private_path(path):
    """Ignore public templates but block credential containers and local state."""
    name = PurePosixPath(path).name.lower()
    return (
        name == ".env"
        or name.startswith(".env.")
        and name != ".env.example"
        or name.endswith(
            (
                ".key",
                ".pem",
                ".p12",
                ".pfx",
                ".db",
                ".dump",
                ".sqlite",
                ".sqlite3",
                ".age",
            )
        )
        or name
        in (
            "profile.local.json",
            "private-export.json",
            "id_rsa",
            "id_ed25519",
            "preview-key.txt",
            "preview.json",
        )
        or "run-output" in PurePosixPath(path).parts
    )


def matches(data):
    for line_no, line in enumerate(data.splitlines(), start=1):
        for rule, pattern in RULES.items():
            if pattern.search(line):
                yield line_no, rule


def git(*args):
    return subprocess.check_output(["git", *args])


def tracked_paths(history):
    """Check every name. A private file may reuse a public blob byte for byte."""
    for entry in git("ls-files", "--stage", "-z").split(b"\0"):
        if entry:
            meta, path = entry.split(b"\t", 1)
            mode, oid, _ = meta.split()
            yield mode, oid, path
    if history:
        # Each addition/change is a raw header and a NUL-terminated path.
        # Compare merges to each parent and treat renames as new paths.
        changes = git(
            "log",
            "--all",
            "--root",
            "-m",
            "--format=",
            "--no-abbrev",
            "-z",
            "--raw",
            "--no-renames",
            "--diff-filter=AMT",
        )
        records = iter(changes.removesuffix(b"\0").split(b"\0") if changes else [])
        for meta in records:
            _, mode, _, oid, _ = meta.split()
            yield mode, oid, next(records)


def scan(history=False):
    """Scan each path once and each reachable object once, without checking out files."""
    objects = {}
    paths = set()
    for mode, oid, path in tracked_paths(history):
        if path not in paths:
            paths.add(path)
            label = oid[:12].decode("ascii")
            if private_path(path.decode("utf-8", errors="replace")):
                yield label, 0, "private file"
            for _, rule in matches(path):
                yield label, 0, rule + " in filename"
        if mode != b"160000":
            objects[oid] = None
    if history:
        for oid in git(
            "rev-list", "--objects", "--no-object-names", "--all"
        ).splitlines():
            objects[oid] = None
    with subprocess.Popen(
        ["git", "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as batch:
        for oid in objects:
            batch.stdin.write(oid + b"\n")
            batch.stdin.flush()
            _, kind, size = batch.stdout.readline().split()
            data = batch.stdout.read(int(size))
            batch.stdout.read(1)
            if kind not in (b"blob", b"commit", b"tag"):
                continue
            label = oid[:12].decode("ascii")
            for line, rule in matches(data):
                yield label, line, rule
        batch.stdin.close()
        batch.stdout.close()
        if batch.wait():
            raise RuntimeError("Git object check failed")


def github_counts(repository):
    """Report repository-level counts only. Never log API data or error bodies."""
    paths = {
        "Actions secrets": "actions/secrets",
        "Actions variables": "actions/variables",
        "Deployment environments": "environments",
        "Actions artifacts": "actions/artifacts",
    }
    for workflow in (
        "pilot-setup",
        "pilot-preview",
        "pilot-sources",
        "pilot-digest",
        "pilot-miniapp",
        "telegram-setup",
    ):
        paths[f"{workflow} runs"] = f"actions/workflows/{workflow}.yml/runs"
    for label, path in paths.items():
        try:
            result = subprocess.run(
                [
                    "gh",
                    "api",
                    "--hostname",
                    "github.com",
                    "--method",
                    "GET",
                    f"repos/{repository}/{path}?per_page=1",
                    "--jq",
                    ".total_count",
                ],
                capture_output=True,
                check=True,
                timeout=30,
            )
            yield (
                label,
                int(result.stdout.strip()) if result.stdout.strip().isdigit() else None,
            )
        except (subprocess.SubprocessError, OSError):
            yield label, None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--history", action="store_true", help="Also check all reachable history"
    )
    parser.add_argument(
        "--github",
        metavar="OWNER/REPO",
        help="Use your signed-in GitHub CLI to check pilot residue before publishing",
    )
    args = parser.parse_args()
    if args.github and not re.fullmatch(
        r"[A-Za-z0-9-]+/[\w-][\w.-]*", args.github, re.ASCII
    ):
        parser.error("Use a GitHub owner/repository name")
    if args.history and git("rev-parse", "--is-shallow-repository").strip() == b"true":
        raise SystemExit("Fetch full history before running --history")
    count = 0
    for oid, line, rule in scan(args.history):
        print(f"{oid} line {line} — possible {rule}")
        count += 1
    print(f"Credential scan completed with {count} finding(s)")
    if args.github:
        for label, value in github_counts(args.github):
            if value is None:
                print(
                    f"{label} — UNVERIFIED (check CLI access and repository permissions)"
                )
            else:
                print(f"{label} — {value}")
            if value != 0:
                count += 1
        if count:
            print("Review nonzero or unverified checks before publishing.")
        else:
            print(
                "Checked counts are zero. Review other logs, integrations and provider access separately."
            )
    return int(bool(count))


if __name__ == "__main__":
    raise SystemExit(main())
