-- Keep suggestions isolated from the automatic discovery allowlist.
ALTER TABLE sources ADD COLUMN IF NOT EXISTS disabled boolean NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS source_suggestions (
 url text PRIMARY KEY, parent text NOT NULL, label text NOT NULL,
 result text NOT NULL DEFAULT 'awaiting approval',
 created_at timestamptz NOT NULL DEFAULT now(), checked_at timestamptz
);
REVOKE ALL ON source_suggestions FROM PUBLIC;
