"""Compare eligible website records without delaying collection or sending messages."""

from collections import Counter, defaultdict
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time

from .embeddings import REVISION
from .model import edition, keys, norm
from .profile import configured, interests

THRESHOLD = 0.41
MAX_RECORDS = 450
VERSION = "chunks-v2"
BOILERPLATE = re.compile(
    r"equal opportunity|without regard|accommodation|privacy policy|our benefits|about (?:us|the company)|we are a (?:leading|global)|we do not discriminate|cookie policy|join our talent|all rights reserved",
    re.I,
)
DUTIES = re.compile(
    r"responsibilit|you will|you.ll|develop|implement|analy[sz]|design|assess|build|research|requirements|experience with|work on|test |train |evaluat|optimi[sz]|predict",
    re.I,
)


def mode():
    value = configured().ai_mode or os.getenv("SEMANTIC_MODE", "rules")
    if value not in ("basic", "rules", "shadow", "hybrid", "smart", "personalised"):
        raise ValueError("Unknown SEMANTIC_MODE")
    return {"basic": "rules", "smart": "hybrid", "personalised": "hybrid"}.get(
        value, value
    )


def learning():
    selected = configured().ai_mode or os.getenv("SEMANTIC_MODE")
    return selected != "smart" and mode() != "rules"


def chunks(item):
    title = " ".join(item.title.split())[:140]
    parts = re.split(
        r"(?<=[.!?])\s+|[•\n;]|(?i:responsibilities:|what you.ll do:)",
        item.description[:24000],
    )
    spans = []
    for part in parts:
        if BOILERPLATE.search(part):
            continue
        words = part.split()
        for start in range(0, len(words), 60):
            sentence = " ".join(words[start : start + 60])
            if len(sentence) > 16:
                spans.append(sentence)
    spans.sort(key=lambda line: not DUTIES.search(line))
    return [title] + [title + ". " + line for line in list(dict.fromkeys(spans))[:4]]


def digest(doc, topics):
    return hashlib.sha256(
        json.dumps([VERSION, REVISION, topics, doc]).encode()
    ).hexdigest()


def worker(topics, docs, pairs, timeout, *, features=False):
    # Pass no Telegram, database or profile environment to inference.
    env = {
        k: os.environ[k]
        for k in ("PATH", "PYTHONPATH", "MODEL_DIR", "SYSTEMROOT", "TMPDIR")
        if k in os.environ
    }
    env.update(
        OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="1", TOKENIZERS_PARALLELISM="false"
    )
    result = subprocess.run(
        [sys.executable, "-m", "oppbot.embeddings"],
        env=env,
        input=json.dumps(
            dict(interests=topics, documents=docs, pairs=pairs, features=features)
        ),
        capture_output=True,
        check=True,
        text=True,
        timeout=timeout,
    )
    scores, near = json.loads(result.stdout)
    if features:
        if len(scores) != len(docs) or any(
            len(v) != 385 or not all(math.isfinite(x) and abs(x) <= 1.001 for x in v)
            for v in scores
        ):
            raise ValueError("Invalid features")
        return scores
    if len(scores) != len(docs) or any(
        not math.isfinite(s) or abs(s) > 1.001 for s in scores
    ):
        raise ValueError("Invalid inference output")
    if not isinstance(near, list) or any(
        type(i) is not int or not 0 <= i < len(pairs) for i in near
    ):
        raise ValueError("Invalid comparison output")
    return scores, near


def comparisons(records):
    groups = defaultdict(list)
    pairs = []
    for item, _ in records:
        cycle = edition(item)
        if not cycle or not item.location:
            continue
        group = (norm(item.company), item.kind, norm(item.location), cycle)
        for prior in groups[group][:6]:
            if not set(keys(prior)).intersection(keys(item)):
                pairs.append((prior, item))
                if len(pairs) >= 40:
                    return pairs
        groups[group].append(item)
    return pairs


def example(item):
    # Only public labels. Omit full descriptions, personal contacts and URL queries.
    label = " ".join(f"{item.company} — {item.title}".split())
    return re.sub(r"https?://\S+|\S+@\S+|\d{7,}", "[redacted]", label)[:135]


def review(store, rows, day, deadline):
    start = time.monotonic()
    selected = mode()
    if selected == "rules" or not rows:
        return ["Relevance | rules only or no eligible records"]
    if deadline - start < 6:
        return ["Relevance | rules fallback | cutoff"]
    try:
        # Never leave a failed optional query or half a hybrid result in the
        # outer preview transaction. Daily checkpoints are already committed.
        with store.db.transaction():
            return compare(store, rows, day, selected, start, deadline)
    except Exception as exc:
        return ["Relevance | rules fallback | " + type(exc).__name__]


def compare(store, rows, day, selected, start, deadline):
    topics = interests()
    unique = {}
    for item, rule in rows:
        doc = chunks(item)
        key = digest(doc, topics)
        unique[(keys(item)[0], key, rule)] = (item, rule, key, doc)
    records = list(unique.values())[:MAX_RECORDS]
    docs = {k: doc for _, _, k, doc in records}
    cached = {
        r["fingerprint"]: r["score"]
        for r in store.all(
            """SELECT fingerprint,score FROM semantic_scores WHERE fingerprint=ANY(%s)
               AND created_at>=now()-interval '45 days' AND score BETWEEN -1.001 AND 1.001""",
            (list(docs),),
        )
    }
    missing = [k for k in docs if k not in cached]
    pairs = comparisons([(item, rule) for item, rule, _, _ in records])
    near = []
    if missing or pairs:
        timeout = min(45, deadline - time.monotonic() - 5)
        if timeout <= 0:
            raise TimeoutError
        values, near = worker(
            topics,
            [docs[k] for k in missing],
            [[a.title[:140], b.title[:140]] for a, b in pairs],
            timeout,
        )
        if time.monotonic() >= deadline - 4:
            raise TimeoutError
        if missing:
            store.db.execute(
                """INSERT INTO semantic_scores(fingerprint,score)
                SELECT * FROM unnest(%s::text[],%s::float8[])
                ON CONFLICT (fingerprint) DO UPDATE SET score=excluded.score,created_at=now()""",
                (missing, values),
            )
        cached.update(zip(missing, values))
    store.db.execute(
        "DELETE FROM semantic_scores WHERE created_at < now()-interval '45 days'"
    )
    counts = Counter()
    employers = defaultdict(set)
    samples = defaultdict(list)
    ranks = {}
    by_alias = {}
    for item, rule, key, _ in records:
        score = cached[key]
        semantic = score >= THRESHOLD
        if not rule and not semantic:
            continue
        label = (
            "shared" if rule and semantic else "rules-only" if rule else "semantic-only"
        )
        counts[label] += 1
        employers[label].add(norm(item.company))
        if len(samples[label]) < 4:
            samples[label].append(example(item))
        if selected == "hybrid":
            if time.monotonic() >= deadline - 3:
                raise TimeoutError
            if not rule:
                oid = store.save(item, day, semantic_only=True)
                ranks[oid] = max(ranks.get(oid, -1), score)
            else:
                for alias in keys(item):
                    by_alias[alias] = max(by_alias.get(alias, -1), score)
    if ranks or by_alias:
        aliases = list(by_alias)
        for row in store.all(
            "SELECT key,opportunity FROM aliases WHERE key=ANY(%s)", (aliases,)
        ):
            oid = row["opportunity"]
            ranks[oid] = max(ranks.get(oid, -1), by_alias[row["key"]])
        ids = list(ranks)
        store.db.execute(
            """UPDATE opportunities AS o SET ranked_on=%s,relevance=r.score
              FROM unnest(%s::bigint[],%s::float8[]) AS r(id,score) WHERE o.id=r.id""",
            (day, ids, [ranks[i] for i in ids]),
        )
    lines = [
        f"Relevance | {selected} | {len(records)} eligible records | {len(unique) - len(records)} beyond budget | {len(docs) - len(missing)}/{len(docs)} cached | {time.monotonic() - start:.2f}s"
    ]
    for label in ("rules-only", "semantic-only", "shared"):
        lines.append(
            f"{label} | {counts[label]} records | {len(employers[label])} employers"
        )
        lines.extend("Sample | " + label + " | " + s for s in samples[label])
    lines.append(
        f"Possible duplicates | {len(near)} of {len(pairs)} compared | review only"
    )
    for idx in near[:4]:
        a, b = pairs[idx]
        lines.append(f"Review pair | {example(a)} / {example(b)}")
    return lines
