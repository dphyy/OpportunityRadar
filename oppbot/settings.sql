-- Bind explicitly during private setup. Legacy digests do not establish ownership.
CREATE TABLE IF NOT EXISTS owner_binding (
 singleton boolean PRIMARY KEY CHECK(singleton), owner_hash text NOT NULL
);
REVOKE ALL ON owner_binding, runtime_settings FROM PUBLIC;
ALTER TABLE runtime_settings ADD COLUMN IF NOT EXISTS editable boolean NOT NULL DEFAULT false;
ALTER TABLE runtime_settings ADD COLUMN IF NOT EXISTS mode text NOT NULL DEFAULT 'basic';
ALTER TABLE owner_profile ADD COLUMN IF NOT EXISTS revision integer NOT NULL DEFAULT 1;

-- A CLI edit must also invalidate a stale Mini App form.
CREATE OR REPLACE FUNCTION bump_profile_revision() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
 NEW.revision := OLD.revision + 1;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION bump_profile_revision() FROM PUBLIC;
CREATE OR REPLACE TRIGGER revise_profile BEFORE UPDATE ON owner_profile
FOR EACH ROW EXECUTE FUNCTION bump_profile_revision();

-- Callers verify the single-owner binding and take the collector lock first.
-- Keep the binding even after erasure to prevent a second account claiming this DB.
CREATE OR REPLACE FUNCTION purge_owner_data(erase boolean) RETURNS void
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
 DELETE FROM learning_state;
 DELETE FROM learning_models;
 DELETE FROM learning_runs;
 DELETE FROM semantic_scores;
 DELETE FROM app_requests;
 IF erase THEN
   DELETE FROM callback_updates;
   DELETE FROM deliveries; -- ratings cascade
   DELETE FROM digests;
   DELETE FROM aliases;
   DELETE FROM opportunities;
   DELETE FROM programme_checks;
   DELETE FROM discovery_runs;
   DELETE FROM source_suggestions;
   DELETE FROM candidates;
   DELETE FROM sources;
   DELETE FROM owner_profile;
   UPDATE runtime_settings SET zone='UTC',mode='basic' WHERE editable;
 ELSE
   -- Preserve the opaque callback references, invalidate delayed votes.
   UPDATE ratings SET interested=NULL, changed_at=NULL, last_update=NULL,
     origin=NULL, app_epoch=app_epoch+1;
   UPDATE deliveries SET revision=revision+1;
   UPDATE opportunities SET selection=NULL, ranked_on=NULL, relevance=NULL;
 END IF;
END $$;
REVOKE ALL ON FUNCTION purge_owner_data(boolean) FROM PUBLIC;
