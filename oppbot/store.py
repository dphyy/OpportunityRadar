from collections import Counter
from .source_policy import sync_registry
import os
import time
from pathlib import Path
import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .model import Listing, keys, norm
from .feedback import enabled, bind_owner
from .semantic import mode, learning
from .profile import configured, load_profile

ROOT = Path(__file__).resolve().parent.parent


def _reservation_key():
    # A scheduling change alone does not invalidate the order or contents.
    return f"{configured().match_hash()}:{mode()}:{enabled() and learning()}"


def install_schema(db, schema, *, fresh=False):
    """Install tables in the caller's transaction. New pilot schemas must not exist."""
    command = "CREATE SCHEMA {}" if fresh else "CREATE SCHEMA IF NOT EXISTS {}"
    db.execute(sql.SQL(command).format(sql.Identifier(schema)))
    db.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
    for filename in ("schema.sql", "sources.sql", "settings.sql"):
        db.execute((ROOT / "oppbot" / filename).read_text())


class Store:
    def __init__(self, dsn, schema="opportunity_bot", *, lock_wait=0, operation="run"):
        self.db = psycopg.connect(dsn, row_factory=dict_row, connect_timeout=10)
        try:
            self._initialize(schema, lock_wait, operation)
        except BaseException:
            self.db.close()
            raise

    def _initialize(self, schema, lock_wait, operation):
        editable = os.getenv("PROFILE_SOURCE") == "database"
        # Read before DDL. The profile loader uses a separate read connection.
        profile = None if editable and operation != "run" else configured()
        self.db.execute("SET TIME ZONE 'UTC'")
        lock_deadline = time.monotonic() + lock_wait
        while not self.one(
            "SELECT pg_try_advisory_lock(hashtext('sg-opportunity-bot')) AS ok"
        )["ok"]:
            if time.monotonic() >= lock_deadline:
                self.db.close()
                raise RuntimeError("Another bot run is active")
            time.sleep(0.5)
        install_schema(self.db, schema)
        bind_owner(self.db, os.getenv("TELEGRAM_CHAT_ID"))
        if operation == "privacy":
            return
        if editable:
            current = load_profile(self.db)
            if operation == "run" and current != profile:
                raise RuntimeError(
                    "Settings changed during startup. Retry with the current profile."
                )
            profile = current
        selected = (
            (profile.ai_mode or os.getenv("SEMANTIC_MODE", "rules"))
            if profile
            else "basic"
        )
        display_mode = {"rules": "basic", "hybrid": "smart", "shadow": "basic"}.get(
            selected, selected
        )
        self.db.execute(
            """INSERT INTO runtime_settings(singleton,zone,editable,mode) VALUES(true,%s,%s,%s)
            ON CONFLICT(singleton) DO UPDATE SET zone=excluded.zone,editable=excluded.editable,mode=excluded.mode""",
            (profile.timezone if profile else "UTC", editable, display_mode),
        )
        if operation == "run":
            sync_registry(self)
        self.db.commit()

    def one(self, sql, params=()):
        return self.db.execute(sql, params).fetchone()

    def all(self, sql, params=()):
        return self.db.execute(sql, params).fetchall()

    def save(self, item, day, *, semantic_only=False, sample_only=False):
        fingerprint = configured().match_hash()
        ids = keys(item)
        hits = self.all(
            "SELECT DISTINCT opportunity FROM aliases WHERE key=ANY(%s)", (ids,)
        )
        if hits:
            # If aliases bridge older records, retain a delivered record in preference to a pending one.
            found = [h["opportunity"] for h in hits]
            oid = self.one(
                "SELECT o.id FROM opportunities o LEFT JOIN deliveries d ON d.opportunity=o.id WHERE o.id=ANY(%s) ORDER BY (d.opportunity IS NOT NULL) DESC,o.id LIMIT 1",
                (found,),
            )["id"]
            for other in found:
                if other != oid:
                    self.db.execute(
                        "UPDATE aliases SET opportunity=%s WHERE opportunity=%s",
                        (oid, other),
                    )
                    self.db.execute(
                        "DELETE FROM opportunities WHERE id=%s AND NOT EXISTS(SELECT 1 FROM deliveries WHERE opportunity=%s)",
                        (other, other),
                    )
            old = self.one(
                "SELECT data,semantic_only,sample_only,match_profile_hash FROM opportunities WHERE id=%s",
                (oid,),
            )
            # A semantic cross-post must not overwrite a rule-qualified listing.
            unchanged = old["match_profile_hash"] == fingerprint
            if (
                unchanged
                and not old["sample_only"]
                and (sample_only or semantic_only and not old["semantic_only"])
            ):
                # Keep the better listing but remember how the same opening
                # was advertised elsewhere, even if its original URL disappears.
                self._save_aliases(ids, oid)
                return oid
            old = old["data"]
            data = item.record()
            if unchanged and old["official"] and not item.official:
                data = {**data, **{k: v for k, v in old.items() if v}}
            self.db.execute(
                """UPDATE opportunities SET data=%s,last_seen=%s,semantic_only=%s,
                   sample_only=%s,match_profile_hash=%s,
                   selection=CASE WHEN %s THEN selection END,
                   ranked_on=CASE WHEN %s THEN ranked_on END,
                   relevance=CASE WHEN %s THEN relevance END WHERE id=%s""",
                (
                    Jsonb(data),
                    day,
                    semantic_only,
                    sample_only,
                    fingerprint,
                    unchanged,
                    unchanged,
                    unchanged,
                    oid,
                ),
            )
        else:
            oid = self.one(
                "INSERT INTO opportunities(data,first_seen,last_seen,semantic_only,sample_only,match_profile_hash) VALUES(%s,%s,%s,%s,%s,%s) RETURNING id",
                (
                    Jsonb(item.record()),
                    day,
                    day,
                    semantic_only,
                    sample_only,
                    fingerprint,
                ),
            )["id"]
        self._save_aliases(ids, oid)
        return oid

    def _save_aliases(self, ids, oid):
        self.db.execute(
            """INSERT INTO aliases(key,opportunity)
               SELECT key,%s FROM unnest(%s::text[]) AS names(key)
               ON CONFLICT DO NOTHING""",
            (oid, ids),
        )

    def pending(self, day, kind):
        rows = self.all(
            """SELECT id,data,sample_only,selection FROM opportunities o WHERE last_seen >= (%s::date - 7) AND data->>'kind'=%s
             AND COALESCE(NULLIF(data->>'deadline','')::date,%s::date)>=%s::date
             AND COALESCE(NULLIF(data->>'date','')::date,%s::date)>=%s::date
             AND match_profile_hash=%s
             AND (NOT semantic_only OR %s OR sample_only)
             AND NOT EXISTS(SELECT 1 FROM deliveries d WHERE d.opportunity=o.id)
             AND NOT EXISTS(
                 SELECT 1 FROM aliases a JOIN programme_checks c ON c.programme=a.key
                 WHERE a.opportunity=o.id AND c.state='closed'
                   AND NOT EXISTS(SELECT 1 FROM programme_checks n
                       WHERE n.programme=c.programme AND n.state='open' AND n.checked_at>c.checked_at))
             AND NOT (last_seen < %s::date AND EXISTS(
                 SELECT 1 FROM sources s WHERE s.retry_at IS NOT NULL
                   AND s.publisher IN ('Blackstone','Visa','PwC') AND s.publisher=o.data->>'company'
                   AND o.data->>'url' LIKE '%%.myworkdayjobs.com/%%'))
             ORDER BY NULLIF(data->>'deadline','') NULLS LAST,
             CASE WHEN %s AND ranked_on=%s THEN relevance END DESC NULLS LAST,data->>'title',id""",
            (
                day,
                kind,
                day,
                day,
                day,
                day,
                configured().match_hash(),
                mode() == "hybrid",
                day,
                mode() == "hybrid",
                day,
            ),
        )

        chosen = []
        for row in rows:
            plan = (row["selection"] or {}) if enabled() and learning() else {}
            if plan.get("day") != day.isoformat():
                plan = {}
            label = plan.get("reason")
            if row["sample_only"] and label not in ("random", "uncertain", "learned"):
                continue
            if label == "filtered":
                continue
            row["selection"] = plan
            if label in ("random", "uncertain", "learned"):
                data = row["data"]
                tag = {
                    "random": "Random sample",
                    "uncertain": "Review sample",
                    "learned": "Suggested match",
                }[label]
                data["note"] = " · ".join(filter(None, [tag, data.get("note")]))
            chosen.append(row)
        # Show each organisation's best match before its second within a
        # deadline and learned rank. The query already orders by similarity.
        repeats = Counter()
        order = {}
        for row in chosen:
            data = row["data"]
            group = (data.get("deadline") or "9999", -row["selection"].get("rank", 0))
            employer = group + (norm(data["company"]),)
            order[row["id"]] = (*group, repeats[employer])
            repeats[employer] += 1
        chosen.sort(key=lambda row: order[row["id"]])
        return chosen

    def reminders(self, day, kind):
        return self.one(
            """SELECT count(*) AS n FROM deliveries v JOIN digests d ON d.id=v.digest
           JOIN opportunities o ON o.id=v.opportunity
           WHERE d.state='sent' AND d.kind=%s AND v.saved AND v.tracking IS NULL
           AND NULLIF(o.data->>'deadline','')::date BETWEEN %s::date AND %s::date+3
           AND COALESCE(NULLIF(o.data->>'date','')::date,%s::date)>=%s::date
           AND NOT EXISTS(SELECT 1 FROM aliases a JOIN programme_checks c ON c.programme=a.key
              WHERE a.opportunity=v.opportunity AND c.state='closed' AND NOT EXISTS(
                SELECT 1 FROM programme_checks n WHERE n.programme=c.programme AND n.state='open' AND n.checked_at>c.checked_at))
           """,
            (kind, day, day, day, day),
        )["n"]

    def tokens(self, bid):
        if not enabled():
            return []
        return [
            r["token"]
            for r in self.all(
                "SELECT token FROM ratings JOIN deliveries USING(opportunity) WHERE digest=%s ORDER BY position",
                (bid,),
            )
        ]

    def bundle(self, day, kind, preview):
        batch = self.one("SELECT * FROM digests WHERE day=%s AND kind=%s", (day, kind))
        if batch:
            if batch["state"] != "reserved":
                return None, []
            rows = self.all(
                "SELECT snapshot AS data FROM deliveries LEFT JOIN ratings USING(opportunity) WHERE digest=%s ORDER BY display_pos,position, NULLIF(snapshot->>'deadline','') NULLS LAST, CASE WHEN %s THEN (SELECT relevance FROM opportunities WHERE id=opportunity AND ranked_on=%s) END DESC NULLS LAST,snapshot->>'title',opportunity",
                (batch["id"], mode() == "hybrid", day),
            )
            return batch["id"], [Listing(**r["data"]) for r in rows]
        rows = self.pending(day, kind)
        if not rows:
            return None, []
        bid = None
        if not preview:
            bid = self.one(
                """INSERT INTO digests(day,kind,semantic_mode,reservation_key)
                   VALUES(%s,%s,%s,%s) RETURNING id""",
                (day, kind, mode(), _reservation_key()),
            )["id"]
            self.db.execute(
                """INSERT INTO deliveries(opportunity,digest,snapshot,display_pos,provenance)
                   SELECT item,%s,snapshot,pos,policy FROM unnest(%s::bigint[],%s::jsonb[],%s::jsonb[])
                   WITH ORDINALITY as batch(item,snapshot,policy,pos)""",
                (
                    bid,
                    [row["id"] for row in rows],
                    [Jsonb(row["data"]) for row in rows],
                    [Jsonb(row["selection"]) for row in rows],
                ),
            )
            if enabled():
                self.db.execute(
                    """INSERT INTO ratings(opportunity,position,policy)
                   SELECT item,n,policy FROM unnest(%s::bigint[],%s::jsonb[]) WITH ORDINALITY AS x(item,policy,n)""",
                    (
                        [r["id"] for r in rows],
                        [
                            Jsonb(
                                r["selection"]
                                or {
                                    "reason": "baseline",
                                    "rule": True,
                                    "version": "rules",
                                    "probability": 1,
                                }
                            )
                            for r in rows
                        ],
                    ),
                )
            self.db.commit()
        return bid, [Listing(**r["data"]) for r in rows]

    def recover(self, day, *, preview=False):
        # Preview the same candidates a real run would see. The caller rolls
        # back the preview transaction, including any released reservations.
        if not preview:
            self.db.execute(
                "UPDATE digests SET state='review',detail='Interrupted during send' WHERE state='sending'"
            )
        # Only unsent batches can be replaced. A same-day retry must not reuse
        # a snapshot selected for different preferences or an earlier AI mode.
        stale = self.all(
            """SELECT id FROM digests WHERE state='reserved'
               AND (day<%s OR (day=%s AND reservation_key IS DISTINCT FROM %s))
               FOR UPDATE""",
            (day, day, _reservation_key()),
        )
        if stale:
            ids = [row["id"] for row in stale]
            self.db.execute("DELETE FROM deliveries WHERE digest=ANY(%s)", (ids,))
            self.db.execute("DELETE FROM digests WHERE id=ANY(%s)", (ids,))
        if not preview:
            self.db.commit()
