CREATE TABLE IF NOT EXISTS sources (
 url text PRIMARY KEY, publisher text NOT NULL, purpose text NOT NULL,
 cadence text NOT NULL DEFAULT 'daily', status text NOT NULL DEFAULT 'unverified',
 checked_at timestamptz, success_at timestamptz, detail text NOT NULL DEFAULT '',
 discovered_from text, frontier jsonb NOT NULL DEFAULT '[]', hits integer NOT NULL DEFAULT 0
);
-- Existing installations retain their queues and all delivery receipts.
ALTER TABLE sources ADD COLUMN IF NOT EXISTS visited jsonb NOT NULL DEFAULT '[]';
-- Retire the old mailbox registry entries and processed-message cache.
DELETE FROM sources WHERE cadence = 'email' OR purpose = 'email';
DROP TABLE IF EXISTS mail_seen;
-- The society's former domain now redirects to an unrelated publisher.
UPDATE sources SET cadence='retired', status='retired', detail='Publisher domain changed',
 frontier='[]', visited='[]'
 WHERE url ~* '^https?://(www\.)?nusinvest\.com(/|$)' AND cadence <> 'retired';
CREATE TABLE IF NOT EXISTS candidates (
 url text PRIMARY KEY, parent text NOT NULL, label text NOT NULL, checked_at timestamptz,
 result text, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS opportunities (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, data jsonb NOT NULL,
 first_seen date NOT NULL, last_seen date NOT NULL
);
CREATE TABLE IF NOT EXISTS aliases (
 key text PRIMARY KEY, opportunity bigint NOT NULL REFERENCES opportunities(id)
);
CREATE TABLE IF NOT EXISTS digests (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, day date NOT NULL, kind text NOT NULL,
 state text NOT NULL DEFAULT 'reserved', message_id bigint, detail text NOT NULL DEFAULT '',
 UNIQUE(day,kind)
);
CREATE TABLE IF NOT EXISTS deliveries (
 opportunity bigint PRIMARY KEY REFERENCES opportunities(id), digest bigint NOT NULL REFERENCES digests(id),
 snapshot jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS discovery_runs (week date PRIMARY KEY, attempts integer NOT NULL DEFAULT 0);

-- Cache only content fingerprints and scalar similarities, never embeddings.
CREATE TABLE IF NOT EXISTS semantic_scores (
 fingerprint text PRIMARY KEY, score double precision NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE opportunities ADD COLUMN IF NOT EXISTS ranked_on date;
ALTER TABLE opportunities ADD COLUMN IF NOT EXISTS relevance double precision;
ALTER TABLE opportunities ADD COLUMN IF NOT EXISTS semantic_only boolean NOT NULL DEFAULT false;

ALTER TABLE sources ADD COLUMN IF NOT EXISTS retry_at timestamptz;
CREATE TABLE IF NOT EXISTS programme_checks (
 programme text NOT NULL, source text NOT NULL, state text NOT NULL,
 evidence_date date NOT NULL, checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (programme,source,state)
);

-- Only a sent delivery can receive feedback. The opaque key is scoped
-- to its private Telegram message and contains no opportunity metadata.
ALTER TABLE opportunities ADD COLUMN IF NOT EXISTS selection jsonb;
ALTER TABLE opportunities ADD COLUMN IF NOT EXISTS sample_only boolean NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS ratings (
 opportunity bigint PRIMARY KEY REFERENCES deliveries(opportunity) ON DELETE CASCADE,
 token uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
 position integer NOT NULL CHECK(position>0),
 policy jsonb NOT NULL, interested boolean, changed_at timestamptz, last_update bigint
);
CREATE TABLE IF NOT EXISTS callback_updates (
 update_id bigint PRIMARY KEY, received_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS learning_models (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 kind text NOT NULL, stage text NOT NULL, week date NOT NULL,
 parameters jsonb NOT NULL, UNIQUE (kind,week)
);
CREATE TABLE IF NOT EXISTS learning_state (
 kind text PRIMARY KEY, active bigint REFERENCES learning_models(id),
 previous bigint REFERENCES learning_models(id), paused boolean NOT NULL DEFAULT false
);
CREATE TABLE IF NOT EXISTS learning_runs (
 kind text NOT NULL, week date NOT NULL, decision text NOT NULL,
 stage text NOT NULL, test_end date, report jsonb NOT NULL, PRIMARY KEY(kind,week)
);

-- Private Mini App. Backfill stable identifiers without touching sent snapshots.
ALTER TABLE digests ADD COLUMN IF NOT EXISTS batch_key uuid NOT NULL DEFAULT gen_random_uuid();
CREATE UNIQUE INDEX IF NOT EXISTS digest_batch ON digests(batch_key);
ALTER TABLE digests ADD COLUMN IF NOT EXISTS owner_hash text;
ALTER TABLE digests ADD COLUMN IF NOT EXISTS app_url text;
ALTER TABLE digests ADD COLUMN IF NOT EXISTS rating_buttons boolean NOT NULL DEFAULT false;
ALTER TABLE digests ADD COLUMN IF NOT EXISTS semantic_mode text;
-- Only unsent reservations need to be rebuilt after matching settings change.
ALTER TABLE digests ADD COLUMN IF NOT EXISTS reservation_key text;
ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS item_key uuid NOT NULL DEFAULT gen_random_uuid();
CREATE UNIQUE INDEX IF NOT EXISTS delivery_item ON deliveries(item_key);
CREATE INDEX IF NOT EXISTS delivery_batch ON deliveries(digest);
ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS saved boolean NOT NULL DEFAULT false;
ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS tracking text;
ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS revision bigint NOT NULL DEFAULT 0;
ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS display_pos integer;
ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS provenance jsonb;
ALTER TABLE ratings ADD COLUMN IF NOT EXISTS origin text;
ALTER TABLE ratings ADD COLUMN IF NOT EXISTS app_epoch integer NOT NULL DEFAULT 0;
WITH ordered AS (
  SELECT v.opportunity, row_number() OVER (PARTITION BY v.digest ORDER BY r.position,
    NULLIF(v.snapshot->>'deadline','') NULLS LAST, v.snapshot->>'title',v.opportunity) AS pos
  FROM deliveries v LEFT JOIN ratings r USING(opportunity)
  WHERE v.display_pos IS NULL
)
UPDATE deliveries v SET display_pos=o.pos FROM ordered o WHERE o.opportunity=v.opportunity;
CREATE TABLE IF NOT EXISTS app_requests (
 request uuid PRIMARY KEY, item uuid NOT NULL, expected bigint NOT NULL, action text NOT NULL,
 created_at timestamptz DEFAULT now()
);
DELETE FROM app_requests WHERE created_at<now()-interval '2 days';

CREATE OR REPLACE FUNCTION record_rating(mid bigint, item uuid, seq bigint, action text)
RETURNS TABLE(token_id uuid, ordinal integer, verdict boolean, selected boolean)
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE target bigint; batch bigint;
BEGIN
 IF action NOT IN ('y','n','c','p') THEN RETURN; END IF;
 SELECT r.opportunity,d.id INTO target,batch FROM ratings r
 JOIN deliveries v ON v.opportunity=r.opportunity JOIN digests d ON d.id=v.digest
 WHERE r.token=item AND d.state='sent' AND d.message_id=mid FOR UPDATE OF d;
 IF NOT FOUND THEN RETURN; END IF;
 INSERT INTO callback_updates(update_id) VALUES (seq) ON CONFLICT DO NOTHING;
 IF FOUND AND action <> 'p' THEN
   -- Telegram may restart the update counter after a week without updates.
   UPDATE ratings SET interested=CASE action WHEN 'y' THEN true WHEN 'n' THEN false END,
      last_update=seq,changed_at=clock_timestamp(),origin='telegram'
   WHERE opportunity=target AND (last_update IS NULL OR last_update<seq OR changed_at<now()-interval '7 days');
   IF FOUND THEN UPDATE deliveries SET revision=revision+1 WHERE opportunity=target; END IF;
 END IF;
 RETURN QUERY SELECT r.token,r.position,r.interested,r.opportunity=target
 FROM ratings r JOIN deliveries v USING(opportunity)
 WHERE v.digest=batch ORDER BY r.position;
END $$;
REVOKE ALL ON FUNCTION record_rating(bigint,uuid,bigint,text) FROM PUBLIC;


-- The existing callback RPC stays available for older deployments. A delayed
-- tap from before an app rating refreshes the keyboard without changing it.
CREATE OR REPLACE FUNCTION record_choice(mid bigint,item uuid,seq bigint,action text,epoch integer)
RETURNS TABLE(token_id uuid,ordinal integer,verdict boolean,selected boolean,version integer)
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE current_epoch integer;
BEGIN
 SELECT r.app_epoch INTO current_epoch FROM ratings r
 JOIN deliveries v ON v.opportunity=r.opportunity JOIN digests d ON d.id=v.digest
 WHERE r.token=item AND d.state='sent' AND d.message_id=mid FOR UPDATE OF d;
 IF NOT FOUND THEN RETURN; END IF;
 RETURN QUERY SELECT x.token_id,x.ordinal,x.verdict,x.selected,r.app_epoch
 FROM record_rating(mid,item,seq,CASE WHEN current_epoch=epoch THEN action ELSE 'p' END) x
 JOIN ratings r ON r.token=x.token_id ORDER BY x.ordinal;
END $$;
REVOKE ALL ON FUNCTION record_choice(bigint,uuid,bigint,text,integer) FROM PUBLIC;

-- Expose only the local calendar required by the authenticated Mini App.
CREATE TABLE IF NOT EXISTS runtime_settings (
 singleton boolean PRIMARY KEY CHECK(singleton), zone text NOT NULL
);

-- Optional single-owner settings. Never copy environment secrets here implicitly.
CREATE TABLE IF NOT EXISTS owner_profile (
 singleton boolean PRIMARY KEY CHECK(singleton), settings jsonb NOT NULL
);
REVOKE ALL ON owner_profile FROM PUBLIC;
ALTER TABLE opportunities ADD COLUMN IF NOT EXISTS match_profile_hash text;
