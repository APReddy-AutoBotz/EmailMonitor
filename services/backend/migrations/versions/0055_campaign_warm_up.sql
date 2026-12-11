-- WP-4.3 (NR-R07): an optional warm-up ramp for a new mailbox. A campaign may set
-- warm_up; it is fixed once the campaign is approved, like the other pacing values.
-- The ramp itself is applied in Python before each send, from the send log: on the
-- n-th local day since the mailbox's first sent message the mailbox may send at most
-- 20 * 2^n messages (20, 40, 80, ...), never more than the campaign's daily cap.
SET ROLE emailmonitor_owner;

ALTER TABLE emailmonitor.campaigns ADD COLUMN warm_up boolean NOT NULL DEFAULT false;

-- guard_campaign (current definition, 0051): warm_up joins the values that cannot
-- change after approval. Each anchor must occur exactly once.
DO $$
DECLARE f regprocedure:='emailmonitor.guard_campaign()'::regprocedure; def text;
 a text:='NEW.time_zone,NEW.unsubscribe_url,'; b text:='OLD.time_zone,OLD.unsubscribe_url,';
BEGIN
 def:=pg_get_functiondef(f);
 IF (length(def)-length(replace(def,a,'')))/length(a)<>1 OR (length(def)-length(replace(def,b,'')))/length(b)<>1 THEN
   RAISE EXCEPTION 'EXACT_GUARD_ANCHOR_REQUIRED';
 END IF;
 def:=replace(def,a,a||'NEW.warm_up,');
 def:=replace(def,b,b||'OLD.warm_up,');
 EXECUTE def;
END $$;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0055_campaign_warm_up' FROM public.alembic_version)
$$;

RESET ROLE;
