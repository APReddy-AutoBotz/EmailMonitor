-- WP-6.2 (NR-M11): the manager digest. Settings (off by default; daily at a chosen UTC
-- hour, or hourly; the mailbox it is sent from; the recipients typed by an owner or
-- admin) and an insert-only send log, one row per period and recipient so a digest is
-- never sent twice. Until go-live every recipient must be one of the owner's seed
-- addresses: SQL refuses any other.
SET ROLE emailmonitor_owner;

CREATE TABLE emailmonitor.digest_settings (
 organization_id uuid PRIMARY KEY REFERENCES emailmonitor.organizations(id),
 enabled boolean NOT NULL DEFAULT false,
 frequency text NOT NULL DEFAULT 'daily' CHECK(frequency IN ('daily','hourly')),
 hour_utc integer NOT NULL DEFAULT 7 CHECK(hour_utc BETWEEN 0 AND 23),
 mailbox_id uuid,
 recipients text[] NOT NULL DEFAULT '{}' CHECK(cardinality(recipients)<=20),
 revision integer NOT NULL DEFAULT 1 CHECK(revision>=1),
 updated_by uuid NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(organization_id,mailbox_id) REFERENCES emailmonitor.mailboxes(organization_id,id),
 FOREIGN KEY(organization_id,updated_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 CHECK(NOT enabled OR (mailbox_id IS NOT NULL AND cardinality(recipients)>=1))
);

CREATE TABLE emailmonitor.digest_sends (
 id uuid PRIMARY KEY,
 organization_id uuid NOT NULL,
 period_start timestamptz NOT NULL,
 period_end timestamptz NOT NULL,
 recipient text NOT NULL CHECK(length(recipient) BETWEEN 3 AND 320 AND recipient=lower(recipient)),
 message_id text NOT NULL CHECK(message_id ~ '^<[^<>\s]+@[^<>\s]+>$'),
 sent_at timestamptz NOT NULL DEFAULT now(),
 sent_by uuid NOT NULL,
 UNIQUE(organization_id,period_end,recipient),
 FOREIGN KEY(organization_id,sent_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 CHECK(period_end>period_start)
);

CREATE FUNCTION emailmonitor.guard_manager_digest() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
 role text;
 address text;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'DIGEST_RECORD_IMMUTABLE'; END IF;
 role := emailmonitor.session_role(NEW.organization_id);
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF role NOT IN ('owner','admin') THEN RAISE EXCEPTION 'DIGEST_ROLE_REQUIRED'; END IF;
 IF TG_TABLE_NAME='digest_sends' THEN
   IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'DIGEST_RECORD_IMMUTABLE'; END IF;
   IF NEW.sent_by<>actor OR NEW.sent_at<>now() THEN RAISE EXCEPTION 'DIGEST_ACTOR_REQUIRED'; END IF;
   IF NOT EXISTS(SELECT 1 FROM emailmonitor.seed_addresses s
       WHERE s.organization_id=NEW.organization_id AND s.address=NEW.recipient) THEN
     RAISE EXCEPTION 'DIGEST_RECIPIENT_NOT_SEED'; END IF;
   RETURN NEW;
 END IF;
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
CREATE TRIGGER digest_settings_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.digest_settings
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_manager_digest();
CREATE TRIGGER digest_send_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.digest_sends
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_manager_digest();

ALTER TABLE emailmonitor.digest_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.digest_settings FORCE ROW LEVEL SECURITY;
CREATE POLICY digest_settings_owner ON emailmonitor.digest_settings TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY digest_settings_tenant ON emailmonitor.digest_settings TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
ALTER TABLE emailmonitor.digest_sends ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.digest_sends FORCE ROW LEVEL SECURITY;
CREATE POLICY digest_send_owner ON emailmonitor.digest_sends TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY digest_send_tenant ON emailmonitor.digest_sends TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
REVOKE ALL ON emailmonitor.digest_settings, emailmonitor.digest_sends FROM PUBLIC,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.guard_manager_digest() FROM PUBLIC,emailmonitor_authenticator;
GRANT SELECT,INSERT,UPDATE ON emailmonitor.digest_settings TO emailmonitor_runtime;
GRANT SELECT,INSERT ON emailmonitor.digest_sends TO emailmonitor_runtime;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0046_manager_digest' FROM public.alembic_version)
$$;

RESET ROLE;
