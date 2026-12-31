"""Bounded, opt-in personalisation. All learned state lives in private Postgres."""

import math
import random
import time
from datetime import timedelta
from psycopg.types.json import Jsonb
from . import semantic
from .feedback import enabled
from .model import has, keys, EVENT
from .profile import configured, interests

KINDS = ("internship", "event")
PREPROCESS = "mean-minilm-v1"
LIMIT = 300


def version():
    # A changed eligibility pool invalidates previous two-week confirmations.
    return semantic.digest(
        [PREPROCESS, configured().match_hash(), semantic.mode()], interests()
    )


def features(items, timeout):
    if timeout < 1:
        raise TimeoutError
    return semantic.worker(
        interests(),
        [semantic.chunks(item) for item in items],
        [],
        timeout,
        features=True,
    )


def valid_model(row):
    try:
        params = row["parameters"]
        weights = params["weights"]
        return (
            row["stage"] in ("rank", "filter", "optimise")
            and params["version"] == version()
            and len(weights) == 385
            and all(
                type(x) in (int, float) and math.isfinite(x) and abs(x) < 1000
                for x in weights + [params["bias"]]
            )
            and type(params["threshold"]) in (int, float)
            and 0 <= params["threshold"] <= 1
        )
    except (KeyError, TypeError, OverflowError):
        return False


def active(store, kind):
    row = store.one(
        """SELECT m.* FROM learning_state s JOIN learning_models m ON s.active=m.id
                     WHERE s.kind=%s AND m.kind=s.kind AND NOT s.paused""",
        (kind,),
    )
    if row and not valid_model(row):
        pause(store, kind)
        return None
    return row


def predict(params, vector):
    z = params["bias"] + sum(
        a * b for a, b in zip(params["weights"], vector, strict=True)
    )
    return 1 / (1 + math.exp(-max(-45, min(z, 45))))


def protect(item, day):
    return bool(
        (item.deadline and item.deadline <= (day + timedelta(days=3)).isoformat())
        or (item.date and item.date <= (day + timedelta(days=3)).isoformat())
        or (item.kind == "event" and has(EVENT, item.title))
    )


def pause(store, kind):
    store.db.execute(
        "UPDATE learning_state SET paused=true WHERE kind=%s AND active IS NOT NULL",
        (kind,),
    )


def select(pool, model, day, rng):
    """Draw an independent simple random sample before choosing uncertainty cases."""
    stage = model["stage"] if model else "cold"
    filtering = stage in ("filter", "optimise")
    excluded = []
    included = []
    for row in pool:
        item = row["item"]
        default = row["default"]
        score = row["score"]
        safe = protect(item, day)
        keep = default
        if filtering and not safe:
            if default:
                keep = score >= model["parameters"]["threshold"]
            else:
                keep = score >= max(0.85, model["parameters"]["threshold"])
        row.update(
            reason=("protected" if safe else "baseline")
            if keep and default
            else "learned"
            if keep
            else "filtered",
            probability=1.0 if keep else 0.0,
        )
        (included if keep else excluded).append(row)
    # Add reviews, never remove a deadline or a protected recommendation to fit them.
    slots = min(5, max(1, len(included) // 8)) if excluded else 0
    count = min(slots, len(excluded))
    audit = rng.sample(excluded, count)
    for row in audit:
        row.update(reason="random", probability=count / len(excluded))
    rest = sorted(
        (r for r in excluded if r["reason"] == "filtered"),
        key=lambda r: abs(r["score"] - (0.5 if model else semantic.THRESHOLD)),
    )
    for row in rest[: slots if len(included) >= 6 else 0]:
        # Conditional on the random draw, selection is deterministic.
        row.update(reason="uncertain", probability=1.0)
    return len(excluded)


def candidates(store, rows):
    seen = set()
    unique = []
    # Prefer the rules-qualified version of a cross-post. Exclude all prior receipts.
    for item, rule in sorted(rows, key=lambda row: not row[1]):
        aliases = keys(item)
        if not aliases or seen.intersection(aliases):
            continue
        seen.update(aliases)
        unique.append((item, rule, aliases))
    mapped = {
        r["key"]: r
        for r in store.all(
            """SELECT a.key,a.opportunity,d.opportunity IS NOT NULL AS sent,
                  o.match_profile_hash=%s AND NOT o.sample_only AND NOT o.semantic_only AS prior_rule FROM aliases a
                  JOIN opportunities o ON o.id=a.opportunity LEFT JOIN deliveries d USING(opportunity)
                  WHERE a.key=ANY(%s)""",
            (configured().match_hash(), list(seen)),
        )
    }
    out = []
    ids = set()
    for item, rule, aliases in unique:
        hits = [mapped[k] for k in aliases if k in mapped]
        if any(h["sent"] or h["opportunity"] in ids for h in hits):
            continue
        ids.update(h["opportunity"] for h in hits)
        if hits and not rule and any(h["prior_rule"] for h in hits):
            continue
        out.append(
            dict(item=item, rule=rule, oid=hits[0]["opportunity"] if hits else None)
        )
    return out


def plan(store, rows, day, deadline):
    if not enabled() or not semantic.learning() or not rows:
        return []
    reports = []
    rng = random.SystemRandom()
    for kind in KINDS:
        if store.one("SELECT id FROM digests WHERE day=%s AND kind=%s", (day, kind)):
            continue
        try:
            with store.db.transaction():
                if deadline - time.monotonic() < 8:
                    raise TimeoutError
                pool = candidates(store, [(i, r) for i, r in rows if i.kind == kind])
                total = len(pool)
                if not total:
                    continue
                pool = rng.sample(pool, min(total, LIMIT))
                model = active(store, kind)
                matrix = features(
                    [r["item"] for r in pool], min(40, deadline - time.monotonic() - 5)
                )
                for row, vec in zip(pool, matrix, strict=True):
                    row.update(
                        score=predict(model["parameters"], vec) if model else vec[-1],
                        default=row["rule"]
                        or (
                            semantic.mode() == "hybrid"
                            and vec[-1] >= semantic.THRESHOLD
                        ),
                    )
                excluded = select(pool, model, day, rng)
                ids = []
                plans = []
                for row in pool:
                    if time.monotonic() > deadline - 3:
                        raise TimeoutError
                    if row["reason"] == "filtered" and not row["default"]:
                        continue
                    oid = row["oid"]
                    if not row["default"] and row["reason"] != "filtered":
                        oid = store.save(row["item"], day, sample_only=True)
                    if not oid:
                        continue
                    ids.append(oid)
                    plans.append(
                        Jsonb(
                            dict(
                                day=day.isoformat(),
                                reason=row["reason"],
                                rule=row["rule"],
                                policy="audit-v1",
                                probability=row["probability"] * len(pool) / total,
                                eligible=total,
                                excluded=excluded,
                                version=str(model["id"]) if model else "cold",
                                rank=row["score"] if model else 0,
                            )
                        )
                    )
                store.db.execute(
                    """UPDATE opportunities o SET selection=p.data FROM unnest(%s::bigint[],%s::jsonb[]) AS p(id,data)
                                  WHERE o.id=p.id""",
                    (ids, plans),
                )
                reports.append(
                    f"Rating policy | {kind} | {total} eligible | {len(pool)} evaluated | {excluded} excluded before sampling"
                )
        except Exception as exc:
            if not isinstance(exc, TimeoutError):
                pause(store, kind)
            reports.append(
                f"Rating policy | {kind} | baseline fallback | {type(exc).__name__}"
            )
    return reports
