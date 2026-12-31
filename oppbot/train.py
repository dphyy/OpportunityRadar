"""Sunday evaluation. No examples, features, model parameters or profile text in reports."""

import argparse
from datetime import timedelta
import json
import math
import os
import time
from psycopg.types.json import Jsonb

from .feedback import enabled, webhook_status
from .model import Listing
from .policy import KINDS, active, features, pause, predict, version, protect
from .semantic import THRESHOLD, mode, learning
from .profile import configured, local_day
from .store import Store


def fit(rows):
    """L2 logistic regression on unit embeddings and a profile similarity feature."""
    import numpy as np

    x = np.asarray([r["x"] for r in rows])
    y = np.asarray([r["label"] for r in rows], dtype=float)
    if len(set(y)) < 2:
        raise ValueError("Missing class")
    # Correct known inclusion probabilities with bounded weights. Non-response
    # is unknown, so the evaluation explicitly reports that limitation.
    w = np.asarray([min(10, 1 / r["p"]) for r in rows], dtype=float)
    w /= w.sum()
    coef = np.zeros(x.shape[1])
    intercept = 0.0
    for _ in range(220):
        residual = w * (1 / (1 + np.exp(-np.clip(x @ coef + intercept, -40, 40))) - y)
        coef -= 1.4 * (x.T @ residual + 0.02 * coef)
        intercept -= 1.4 * residual.sum()
    params = dict(
        weights=coef.tolist(), bias=float(intercept), version=version(), threshold=0.0
    )
    if not all(math.isfinite(x) for x in params["weights"] + [params["bias"]]):
        raise ValueError("Invalid fit")
    return params


def split(rows, last_test=None):
    """Group on delivered opportunity and keep entire local days together."""
    unique = {r["id"]: r for r in rows}
    ordered = sorted(unique.values(), key=lambda r: r["day"])
    if not ordered:
        return [], [], []
    test_day = ordered[int(0.75 * len(ordered))]["day"]
    if last_test:
        test_day = max(test_day, last_test + timedelta(days=1))
    earlier = [r for r in ordered if r["day"] < test_day and r["rated"] < test_day]
    test = [r for r in ordered if r["day"] >= test_day]
    if not earlier:
        return [], [], test
    validation = earlier[int(0.75 * len(earlier))]["day"]
    return (
        [r for r in earlier if r["day"] < validation and r["rated"] < validation],
        [r for r in earlier if r["day"] >= validation],
        test,
    )


def ranking(rows, score):
    if len(rows) < 10 or not any(r["label"] for r in rows):
        return {}
    top = sorted(rows, key=lambda r: -score(r))[:10]

    def dcg(labels):
        return sum(y / math.log2(i + 2) for i, y in enumerate(labels))

    truth = [r["label"] for r in top]
    ideal = sorted([r["label"] for r in rows], reverse=True)[:10]
    return dict(p10=sum(truth) / 10, ndcg10=dcg(truth) / dcg(ideal))


def measure(rows, decide):
    # The uncertainty stratum is deterministic. Only baseline and random
    # observations have usable marginal inclusion probabilities here.
    sample = [r for r in rows if r["reason"] not in ("uncertain", "organic")]
    tp = fp = fn = squared = 0.0
    missed = audit_positive = 0
    for r in sample:
        w = 1 / r["p"]
        take = decide(r)
        if r["label"]:
            squared += w * w
            audit_positive += int(r["reason"] == "random")
            if take:
                tp += w
            else:
                fn += w
                missed += 1
        elif take:
            fp += w
    recall = tp / (tp + fn) if tp + fn else 0.0
    effective = (tp + fn) ** 2 / squared if squared else 0.0
    z = 1.645
    n = max(1.0, effective)
    lower = (
        recall
        + z * z / (2 * n)
        - z * math.sqrt(recall * (1 - recall) / n + z * z / (4 * n * n))
    ) / (1 + z * z / n)
    return dict(
        n=len(sample),
        audit_positive=audit_positive,
        missed=missed,
        precision=tp / (tp + fp) if tp + fp else 0.0,
        recall=recall,
        lower=max(0.0, lower),
        effective_positive=effective,
        f2=5 * tp / (5 * tp + 4 * fn + fp) if tp + fn else 0.0,
    )


def baseline(row):
    # Apply the identical addition threshold and protection policy used in delivery.
    return row["rule"] or (mode() == "hybrid" and row["x"][-1] >= THRESHOLD)


def accept(row, score, threshold):
    default = baseline(row)
    if row["protected"]:
        return default
    return score >= (threshold if default else max(0.85, threshold))


def tune(validation, params, broad):
    grid = [0.05, 0.1, 0.15, 0.2] + ([0.25, 0.3, 0.35, 0.4, 0.45, 0.5] if broad else [])

    def evaluate(t):
        result = measure(validation, lambda r: accept(r, predict(params, r["x"]), t))
        return (result["recall"] >= 0.95, result["f2"], -t)

    return max(grid, key=evaluate)


def assess(rows, model, previous):
    train, valid, test = split(rows, previous and previous["test_end"])
    report = dict(
        labels=len(rows),
        positive=sum(r["label"] for r in rows),
        negative=sum(not r["label"] for r in rows),
        train=len(train),
        validation=len(valid),
        test=len(test),
        random=sum(r["reason"] == "random" for r in test),
    )
    rank_min = max(50, int(os.getenv("RANK_LABELS") or 50))
    report["rank_min"] = rank_min
    filter_min = max(100, int(os.getenv("FILTER_LABELS") or 100))
    optimise_min = max(200, int(os.getenv("OPTIMISE_LABELS") or 200))
    if (
        model
        and model["stage"] == "rank"
        and len(test) >= 10
        and report["random"]
        and len({r["label"] for r in test}) == 2
    ):
        deployed_rank = ranking(test, lambda r: predict(model["parameters"], r["x"]))
        reference = ranking(
            test, lambda r: r["x"][-1] if mode() == "hybrid" else float(r["rule"])
        )
        if (
            deployed_rank["ndcg10"] < reference["ndcg10"]
            and deployed_rank["p10"] < reference["p10"]
        ):
            report["ranking"] = {"active": deployed_rank, "baseline": reference}
            return "demote", None, report
    if model and model["stage"] != "rank" and len(test) >= 10:
        deployed = measure(
            test,
            lambda r: accept(
                r,
                predict(model["parameters"], r["x"]),
                model["parameters"]["threshold"],
            ),
        )
        if deployed["missed"] and deployed["recall"] < 0.95:
            report["metrics"] = {"active": deployed}
            return "demote", None, report
    if (
        len(rows) < rank_min
        or min(report["positive"], report["negative"]) < 10
        or len(test) < 10
        or len(valid) < 6
        or any(
            len({r["label"] for r in split_rows}) < 2
            for split_rows in (train, valid, test)
        )
    ):
        return "hold", None, report
    params = fit(train)
    broad = len(rows) >= optimise_min
    params["threshold"] = tune(valid, params, broad)
    scores = {
        "rules": lambda r: float(r["rule"]),
        "semantic": lambda r: r["x"][-1],
        "challenger": lambda r: predict(params, r["x"]),
    }
    classifiers = {
        "rules": lambda r: r["rule"],
        "semantic": lambda r: r["x"][-1] >= THRESHOLD,
        "challenger": lambda r: accept(r, scores["challenger"](r), params["threshold"]),
    }
    if model:
        scores["active"] = lambda r: predict(model["parameters"], r["x"])
        classifiers["active"] = lambda r: (
            accept(r, scores["active"](r), model["parameters"]["threshold"])
            if model["stage"] != "rank"
            else baseline(r)
        )
    if mode() == "hybrid":
        classifiers["hybrid"] = baseline
    ranks = {k: ranking(test, v) for k, v in scores.items()}
    metrics = {k: measure(test, v) for k, v in classifiers.items()}
    report.update(ranking=ranks, metrics=metrics, threshold=params["threshold"])
    if (
        model
        and model["stage"] != "rank"
        and (
            metrics["active"]["recall"] < 0.95
            or metrics["active"]["f2"] < (0.85 if model["stage"] == "optimise" else 0.8)
        )
    ):
        return "demote", None, report
    candidate = ranks["challenger"]
    baselines = [v for k, v in ranks.items() if k != "challenger"]
    improves = all(
        candidate["ndcg10"] > b["ndcg10"] and candidate["p10"] >= b["p10"]
        for b in baselines
    )
    if not improves or not report["random"]:
        return "hold", None, report
    checked = metrics["challenger"]
    stage = "rank"
    if (
        len(rows) >= filter_min
        and checked["audit_positive"] >= 10
        and checked["lower"] >= 0.95
        and checked["recall"] >= 0.95
        and checked["f2"] >= (0.85 if broad else 0.80)
        and all(
            checked["f2"] > m["f2"] for k, m in metrics.items() if k != "challenger"
        )
    ):
        stage = "optimise" if broad else "filter"
    if model and model["stage"] != "rank" and stage == "rank":
        return "hold", None, report
    return stage, params, report


def choose(store, kind, week, stage, params, report, previous, test_end):
    decision = "hold"
    # Only store this fingerprint in Postgres. Do not print it in evaluation logs.
    signature = version()
    if stage == "demote":
        pause(store, kind)
        decision = "demote to baseline"
    elif params:
        decision = "await independent confirmation"
        if (
            previous
            and previous["week"] == week - timedelta(days=7)
            and previous["stage"] == stage
            and previous["report"].get("signature") == signature
            and previous["test_end"]
            and test_end > previous["test_end"]
        ):
            mid = store.one(
                """INSERT INTO learning_models(kind,week,stage,parameters) VALUES(%s,%s,%s,%s)
                             RETURNING id""",
                (kind, week, stage, Jsonb(params)),
            )["id"]
            store.db.execute(
                """INSERT INTO learning_state(kind,active) VALUES (%s,%s)
                              ON CONFLICT(kind) DO UPDATE SET previous=learning_state.active, active=excluded.active, paused=false""",
                (kind, mid),
            )
            decision = "promote " + stage
    # A sparse week does not consume unjudged days. Never test a used holdout twice.
    end = (
        test_end
        if report.get("metrics") or report.get("ranking")
        else previous and previous["test_end"]
    )
    store.db.execute(
        "INSERT INTO learning_runs(kind,week,stage,decision,test_end,report) VALUES(%s,%s,%s,%s,%s,%s)",
        (kind, week, stage, decision, end, Jsonb(dict(report, signature=signature))),
    )
    return decision


def weekly(store, kind, week, deadline):
    previous = store.one(
        "SELECT * FROM learning_runs WHERE kind=%s ORDER BY week DESC LIMIT 1", (kind,)
    )
    if previous and previous["week"] >= week:
        return {"decision": "already evaluated"}
    model = active(store, kind)
    rows = store.all(
        """SELECT v.opportunity id,v.snapshot,d.day,r.policy,r.interested AS label,(r.changed_at AT TIME ZONE %s)::date rated
       FROM ratings r JOIN deliveries v USING(opportunity) JOIN digests d ON d.id=v.digest
       WHERE d.kind=%s AND d.state='sent' AND r.interested IS NOT NULL AND d.day<%s
         AND (r.changed_at AT TIME ZONE %s)::date<%s
       ORDER BY d.day DESC,v.opportunity LIMIT 900""",
        (configured().timezone, kind, week, configured().timezone, week),
    )
    count = store.one(
        """SELECT count(*) n FROM ratings r JOIN deliveries v USING(opportunity)
                         JOIN digests d ON d.id=v.digest WHERE d.kind=%s AND d.state='sent' AND d.day<%s""",
        (kind, week),
    )["n"]
    items = [Listing(**r["snapshot"]) for r in rows]
    for r, item in zip(rows, items):
        policy = r["policy"]
        r.update(
            reason=policy["reason"],
            p=policy["probability"],
            rule=policy["rule"],
            protected=protect(item, r["day"]),
        )
    if (len(rows) >= 50 and len({r["label"] for r in rows}) == 2) or (model and rows):
        vectors = features(items, min(150, deadline - time.monotonic() - 4))
        for r, x in zip(rows, vectors, strict=True):
            r["x"] = x
    stage, params, report = assess(rows, model, previous)
    report.update(
        displayed=count,
        stage=stage,
        active_before=model["id"] if model else None,
        labelled_fraction=len(rows) / count if count else 0.0,
    )
    if time.monotonic() > deadline:
        raise TimeoutError
    decision = choose(
        store,
        kind,
        week,
        stage,
        params,
        report,
        previous,
        max((r["day"] for r in rows), default=None),
    )
    current = active(store, kind)
    return dict(
        report, decision=decision, active_after=current["id"] if current else None
    )


def rollback(store, kind):
    store.db.execute(
        """UPDATE learning_state SET active=previous,previous=NULL,paused=(previous IS NULL)
                       WHERE kind=%s""",
        (kind,),
    )
    return active(store, kind)


def run(action):
    start = time.monotonic()
    today = local_day()
    week = today - timedelta(days=(today.weekday() + 1) % 7)
    store = Store(os.environ["DATABASE_URL"], lock_wait=20)
    dry = action == "dry-run"
    print(
        "Private evaluation",
        action,
        week,
        "semantic mode",
        mode(),
        "feedback enabled",
        enabled(),
    )
    print(
        "Inverse-probability estimates among respondents only. Non-response bias remains. No population recall estimate."
    )
    failed = False
    # Open an outer transaction before per-category savepoints, including
    # a cold-start dry run where there are no model queries yet.
    store.db.execute("SELECT 1")
    try:
        for kind in KINDS:
            try:
                with store.db.transaction():
                    if action == "rollback-" + kind:
                        restored = rollback(store, kind)
                        print(
                            kind,
                            "rolled back to",
                            restored["stage"] if restored else "baseline",
                        )
                    elif action in ("dry-run", "train") and (
                        dry or (enabled() and learning())
                    ):
                        result = weekly(store, kind, week, start + 320)
                        print(kind, json.dumps(result, allow_nan=False))
            except Exception as exc:
                pause(store, kind)
                print(kind, "baseline fallback", type(exc).__name__)
                failed = True
        if dry:
            store.db.rollback()
        else:
            store.db.execute(
                "DELETE FROM callback_updates WHERE received_at<now()-interval '30 days'"
            )
            store.db.execute(
                "DELETE FROM ratings USING deliveries v,digests d WHERE ratings.opportunity=v.opportunity AND v.digest=d.id AND d.day < %s::date-365",
                (today,),
            )
            store.db.execute(
                "DELETE FROM learning_models WHERE week<%s::date-180 AND NOT EXISTS(SELECT 1 FROM learning_state s WHERE active=learning_models.id OR previous=learning_models.id)",
                (today,),
            )
            store.db.commit()
    finally:
        store.db.close()
    print("Runtime seconds", round(time.monotonic() - start, 1))
    return int(failed)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument(
        "action", choices=["dry-run", "train", "rollback-event", "rollback-internship"]
    )
    args = cli.parse_args()
    if args.action == "dry-run":
        print("Telegram webhook", webhook_status())
        try:
            features(
                [
                    Listing(
                        "Example student workshop",
                        "Example",
                        "https://example.org",
                        "https://example.org",
                    )
                ],
                30,
            )
            print("Private CPU feature check passed")
        except Exception as exc:
            print("CPU unavailable, baseline fallback", type(exc).__name__)
    raise SystemExit(run(args.action))
