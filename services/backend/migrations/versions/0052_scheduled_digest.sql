-- Document 107 and WP-6.2 (NR-M11): the scheduler sends the manager digest.
-- A digest schedule mirrors the digest settings an owner or admin saves: one per
-- organization, from the digest mailbox, hourly or daily. The scheduler may only
-- record digest sends, under the same rules as "send now": the digest's own switch, a
-- ready mailbox and, until go-live, seed recipients only. It never changes settings.
SET ROLE emailmonitor_owner;

ALTER TABLE emailmonitor.schedules DROP CONSTRAINT schedules_kind_check;
ALTER TABLE emailmonitor.schedules DROP CONSTRAINT schedules_every_check;
ALTER TABLE emailmonitor.schedules ADD CONSTRAINT schedules_kind_check
 CHECK(kind IN ('inbox_check','digest'));
ALTER TABLE emailmonitor.schedules ADD CONSTRAINT schedules_every_check CHECK(
 (kind='inbox_check' AND every IN ('10_minutes','hourly'))
 OR (kind='digest' AND every IN ('hourly','daily')));
CREATE UNIQUE INDEX schedule_one_digest ON emailmonitor.schedules(organization_id)
 WHERE kind='digest' AND enabled;

CREATE OR REPLACE FUNCTION emailmonitor.guard_manager_digest() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
 role text;
 address text;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'DIGEST_RECORD_IMMUTABLE'; END IF;
 role := emailmonitor.session_role(NEW.organization_id);
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF TG_TABLE_NAME='digest_sends' THEN
   -- The scheduler records a send exactly as a manager's "send now" does.
   IF role NOT IN ('owner','admin','scheduler') THEN RAISE EXCEPTION 'DIGEST_ROLE_REQUIRED'; END IF;
   IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'DIGEST_RECORD_IMMUTABLE'; END IF;
   IF NEW.sent_by<>actor OR NEW.sent_at<>now() THEN RAISE EXCEPTION 'DIGEST_ACTOR_REQUIRED'; END IF;
   IF NOT EXISTS(SELECT 1 FROM emailmonitor.seed_addresses s
       WHERE s.organization_id=NEW.organization_id AND s.address=NEW.recipient) THEN
     RAISE EXCEPTION 'DIGEST_RECIPIENT_NOT_SEED'; END IF;
   IF role='scheduler' AND NOT EXISTS(SELECT 1 FROM emailmonitor.digest_settings d
       WHERE d.organization_id=NEW.organization_id AND d.enabled
         AND NEW.recipient=ANY(d.recipients)) THEN
     RAISE EXCEPTION 'DIGEST_SCHEDULE_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF role NOT IN ('owner','admin') THEN RAISE EXCEPTION 'DIGEST_ROLE_REQUIRED'; END IF;
 IF NEW.updated_by<>actor OR NEW.updated_at<>now() THEN RAISE EXCEPTION 'DIGEST_ACTOR_REQUIRED'; END IF;
 IF TG_OP='INSERT' THEN
   IF NEW.revision<>1 THEN RAISE EXCEPTION 'DIGEST_REVISION'; END IF;
 ELSIF NEW.organization_id<>OLD.organization_id OR NEW.revision<>OLD.revision+1 THEN
   RAISE EXCEPTION 'DIGEST_REVISION';
 END IF;
 FOREACH address IN ARRAY NEW.recipients LOOP
   IF address IS NULL OR address<>lower(address) OR length(address) NOT BETWEEN 3 AND 320
      OR address !~ '^[^@\s]+@[^@\s]+\.[^@\s]+$' THEN RAISE EXCEPTION 'DIGEST_RECIPIENT_INVALID'; END IF;
 END LOOP;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION emailmonitor.guard_manager_digest() FROM PUBLIC,emailmonitor_authenticator;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0052_scheduled_digest' FROM public.alembic_version)
$$;

RESET ROLE;
