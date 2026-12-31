"""Data-only pack catalogue. This module also runs in the stdlib-only profile check."""

import csv
from functools import lru_cache
from pathlib import Path
import re
from urllib.parse import urlsplit

DEFAULT_PACKS = ("singapore",)
PACKS = {
    path.stem: path
    for path in sorted(
        (Path(__file__).resolve().parents[1] / "sources").glob("*/*.tsv")
    )
}


def public_index(url):
    """Syntax check only. Never resolve names while validating settings."""
    if not isinstance(url, str) or not url.isascii() or len(url) > 400:
        return False
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?:/[a-zA-Z0-9._~/-]*)?", url):
        return False
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    labels = host.split(".")
    return (
        1 < len(labels)
        and len(host) <= 253
        and all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in labels
        )
        and bool(re.fullmatch("[a-z]{2,63}", labels[-1]))
        and labels[-1]
        not in {"local", "internal", "localhost", "home", "lan", "invalid", "onion"}
        and not set(parsed.path.split("/")) & {".", ".."}
    )


def validate_settings(packs, custom):
    if packs is not None and not set(packs) <= PACKS.keys():
        raise ValueError(f"source_packs must use {', '.join(sorted(PACKS))}")
    if len(custom) > 20 or not all(public_index(u) for u in custom):
        raise ValueError(
            "custom_sources accepts up to 20 public HTTPS indexes with simple paths and no ports, credentials, queries or fragments"
        )
    if len(
        {(urlsplit(u).hostname, urlsplit(u).path.rstrip("/")) for u in custom}
    ) != len(custom):
        raise ValueError("Duplicate custom source")


@lru_cache(maxsize=128)
def pack_rows(packs):
    rows = []
    for pack in packs:
        with PACKS[pack].open(encoding="utf-8") as stream:
            for row in csv.DictReader(stream, delimiter="\t"):
                if (
                    not public_index(row["url"])
                    or row["purpose"]
                    not in {"portal", "directory", "campus", "calendar"}
                    or not row["publisher"].strip()
                ):
                    raise ValueError(f"Invalid registry entry in {pack}")
                rows.append(row)
    return tuple(rows)
