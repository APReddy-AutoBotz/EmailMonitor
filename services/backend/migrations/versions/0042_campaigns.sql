-- WP-4.3 (NR-R06-R10): campaigns, the seed allowlist, suppression and the send log.
-- A campaign joins one template version, one mailbox and accepted contacts. It is
-- dispatched only after an owner or admin (the Manager role of document 93) approves
-- it; approval fixes the template version, the mailbox and the recipient list. Until
-- the owner's go-live, a message may go only to an address on the tenant's seed
-- allowlist (NR-R10); the application checks that and suppression again inside the
-- transaction that records each send. Suppressions are never deleted.
SET ROLE emailmonitor_owner;

CREATE TABLE emailmonitor.seed_addresses (
 organization_id uuid NOT NULL REFERENCES emailmonitor.organizations(id),
 address text NOT NULL CHECK(length(address) BETWEEN 3 AND 320 AND address=lower(address) AND address ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'),
 added_by uuid NOT NULL,
 added_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(organization_id,address),
 FOREIGN KEY(organization_id,added_by) REFERENCES emailmonitor.memberships(organization_id,identity_id)
);

CREATE TABLE emailmonitor.suppressions (
 organization_id uuid NOT NULL REFERENCES emailmonitor.organizations(id),
 address text NOT NULL CHECK(length(address) BETWEEN 3 AND 320 AND address=lower(address)),
 reason text NOT NULL CHECK(reason IN ('opt_out','bounce','complaint','manual')),
 added_by uuid NOT NULL,
 added_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(organization_id,address),
 FOREIGN KEY(organization_id,added_by) REFERENCES emailmonitor.memberships(organization_id,identity_id)
);

CREATE TABLE emailmonitor.campaigns (
 id uuid PRIMARY KEY,
 organization_id uuid NOT NULL,
 name text NOT NULL CHECK(length(name) BETWEEN 1 AND 100 AND name=btrim(name)),
 template_id uuid NOT NULL,
 template_version bigint NOT NULL,
 mailbox_id uuid NOT NULL,
 state text NOT NULL CHECK(state IN ('draft','approved','paused','completed','cancelled')),
 daily_cap integer NOT NULL CHECK(daily_cap BETWEEN 1 AND 1000),
 min_gap_seconds integer NOT NULL CHECK(min_gap_seconds BETWEEN 10 AND 86400),
 window_start smallint NOT NULL CHECK(window_start BETWEEN 0 AND 23),
 window_end smallint NOT NULL CHECK(window_end BETWEEN 1 AND 24 AND window_end>window_start),
 time_zone text NOT NULL CHECK(length(time_zone) BETWEEN 1 AND 64),
 unsubscribe_url text CHECK(unsubscribe_url IS NULL OR unsubscribe_url ~ '^https://[^\s]{1,2040}$'),
 created_by uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 approved_by uuid,
 approved_at timestamptz,
 row_version bigint NOT NULL DEFAULT 1 CHECK(row_version>=1),
 UNIQUE(organization_id,id),
 FOREIGN KEY(organization_id,template_id,template_version)
   REFERENCES emailmonitor.message_template_versions(organization_id,template_id,version),
 FOREIGN KEY(organization_id,mailbox_id) REFERENCES emailmonitor.mailboxes(organization_id,id),
 FOREIGN KEY(organization_id,created_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 FOREIGN KEY(organization_id,approved_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 CHECK((approved_by IS NULL)=(approved_at IS NULL)),
 CHECK(state='draft' OR state='cancelled' OR approved_by IS NOT NULL)
);

CREATE TABLE emailmonitor.campaign_recipients (
 organization_id uuid NOT NULL,
 campaign_id uuid NOT NULL,
 association_id uuid NOT NULL,
 batch_id uuid NOT NULL,
 address text NOT NULL CHECK(length(address) BETWEEN 3 AND 320 AND address=lower(address)),
 state text NOT NULL CHECK(state IN ('pending','sent','skipped_suppressed','skipped_not_seed','failed')),
 message_id text CHECK(message_id IS NULL OR (length(message_id) BETWEEN 5 AND 998 AND message_id ~ '^<[^<>\s]+@[^<>\s]+>$')),
 outcome text CHECK(outcome IS NULL OR outcome ~ '^[a-z0-9_]{1,64}$'),
 sent_at timestamptz,
 row_version bigint NOT NULL DEFAULT 1 CHECK(row_version>=1),
 PRIMARY KEY(organization_id,campaign_id,association_id),
 UNIQUE(organization_id,campaign_id,address),
 FOREIGN KEY(organization_id,campaign_id) REFERENCES emailmonitor.campaigns(organization_id,id),
 CHECK((state='sent')=(message_id IS NOT NULL AND sent_at IS NOT NULL))
);
CREATE INDEX campaign_recipient_sent ON emailmonitor.campaign_recipients(organization_id,sent_at)
 WHERE state='sent';

CREATE FUNCTION emailmonitor.guard_campaign() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
 org uuid;
 role text;
 parent text;
BEGIN
 IF TG_OP='DELETE' THEN
   IF TG_TABLE_NAME<>'seed_addresses' THEN RAISE EXCEPTION 'CAMPAIGN_DELETE_DENIED'; END IF;
   org := OLD.organization_id;
 ELSE
   org := NEW.organization_id;
 END IF;
 role := emailmonitor.session_role(org);
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(org) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF TG_TABLE_NAME='seed_addresses' THEN
   -- Only the owner decides who may receive test messages before go-live.
   IF role<>'owner' THEN RAISE EXCEPTION 'SEED_OWNER_REQUIRED'; END IF;
   IF TG_OP='UPDATE' THEN RAISE EXCEPTION 'CAMPAIGN_IMMUTABLE'; END IF;
   IF TG_OP='DELETE' THEN RETURN OLD; END IF;
   IF NEW.added_by<>actor OR NEW.added_at<>now() THEN RAISE EXCEPTION 'CAMPAIGN_INSERT_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF role NOT IN ('owner','admin','operator') THEN RAISE EXCEPTION 'CAMPAIGN_ROLE_REQUIRED'; END IF;
 IF TG_TABLE_NAME='suppressions' THEN
   IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'CAMPAIGN_IMMUTABLE'; END IF;
   IF NEW.added_by<>actor OR NEW.added_at<>now() THEN RAISE EXCEPTION 'CAMPAIGN_INSERT_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF TG_TABLE_NAME='campaigns' THEN
   IF TG_OP='INSERT' THEN
     IF NEW.state<>'draft' OR NEW.created_by<>actor OR NEW.created_at<>now() OR NEW.row_version<>1
        OR NEW.approved_by IS NOT NULL THEN RAISE EXCEPTION 'CAMPAIGN_INSERT_REQUIRED'; END IF;
     RETURN NEW;
   END IF;
   IF (NEW.id,NEW.organization_id,NEW.created_by,NEW.created_at) IS DISTINCT FROM
      (OLD.id,OLD.organization_id,OLD.created_by,OLD.created_at) THEN RAISE EXCEPTION 'CAMPAIGN_IMMUTABLE'; END IF;
   IF OLD.state IN ('completed','cancelled') THEN RAISE EXCEPTION 'CAMPAIGN_CLOSED'; END IF;
   IF OLD.state<>'draft' AND (NEW.name,NEW.template_id,NEW.template_version,NEW.mailbox_id,NEW.daily_cap,
      NEW.min_gap_seconds,NEW.window_start,NEW.window_end,NEW.time_zone,NEW.unsubscribe_url,NEW.approved_by,
      NEW.approved_at) IS DISTINCT FROM (OLD.name,OLD.template_id,OLD.template_version,OLD.mailbox_id,
      OLD.daily_cap,OLD.min_gap_seconds,OLD.window_start,OLD.window_end,OLD.time_zone,OLD.unsubscribe_url,
      OLD.approved_by,OLD.approved_at) THEN RAISE EXCEPTION 'CAMPAIGN_APPROVED_IMMUTABLE'; END IF;
   IF NEW.state<>OLD.state THEN
     IF NOT ((OLD.state,NEW.state) IN (('draft','approved'),('approved','paused'),('paused','approved'),
        ('approved','completed'),('draft','cancelled'),('approved','cancelled'),('paused','cancelled'))) THEN
       RAISE EXCEPTION 'CAMPAIGN_TRANSITION_DENIED'; END IF;
     IF OLD.state='draft' AND NEW.state='approved' THEN
       IF role NOT IN ('owner','admin') THEN RAISE EXCEPTION 'CAMPAIGN_APPROVER_REQUIRED'; END IF;
       IF NEW.approved_by IS DISTINCT FROM actor OR NEW.approved_at IS DISTINCT FROM now() THEN
         RAISE EXCEPTION 'CAMPAIGN_APPROVAL_REQUIRED'; END IF;
       IF NOT EXISTS(SELECT 1 FROM emailmonitor.campaign_recipients r WHERE r.organization_id=NEW.organization_id
          AND r.campaign_id=NEW.id) THEN RAISE EXCEPTION 'CAMPAIGN_RECIPIENTS_REQUIRED'; END IF;
     END IF;
   ELSIF OLD.state='draft' AND (NEW.approved_by IS NOT NULL OR NEW.approved_at IS NOT NULL) THEN
     RAISE EXCEPTION 'CAMPAIGN_APPROVAL_REQUIRED';
   END IF;
   NEW.row_version=OLD.row_version+1;
   RETURN NEW;
 END IF;
 -- campaign_recipients
 SELECT state INTO parent FROM emailmonitor.campaigns c
  WHERE c.organization_id=NEW.organization_id AND c.id=NEW.campaign_id FOR SHARE;
 IF TG_OP='INSERT' THEN
   IF parent IS DISTINCT FROM 'draft' OR NEW.state<>'pending' OR NEW.row_version<>1 THEN
     RAISE EXCEPTION 'CAMPAIGN_RECIPIENT_INSERT_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF (NEW.organization_id,NEW.campaign_id,NEW.association_id,NEW.batch_id,NEW.address) IS DISTINCT FROM
    (OLD.organization_id,OLD.campaign_id,OLD.association_id,OLD.batch_id,OLD.address) THEN
   RAISE EXCEPTION 'CAMPAIGN_IMMUTABLE'; END IF;
 IF OLD.state<>'pending' THEN RAISE EXCEPTION 'CAMPAIGN_RECIPIENT_FINAL'; END IF;
 IF NEW.state<>'pending' AND parent<>'approved' THEN RAISE EXCEPTION 'CAMPAIGN_NOT_APPROVED'; END IF;
 IF NEW.state='sent' AND NOT EXISTS(SELECT 1 FROM emailmonitor.seed_addresses s
    WHERE s.organization_id=NEW.organization_id AND s.address=NEW.address) THEN
   -- NR-R10: no go-live switch exists yet, so every send must be to a seed address.
   RAISE EXCEPTION 'SEED_ADDRESS_REQUIRED'; END IF;
 IF NEW.state='sent' AND EXISTS(SELECT 1 FROM emailmonitor.suppressions s
    WHERE s.organization_id=NEW.organization_id AND s.address=NEW.address) THEN
   RAISE EXCEPTION 'ADDRESS_SUPPRESSED'; END IF;
 NEW.row_version=OLD.row_version+1;
 RETURN NEW;
END $$;
CREATE TRIGGER seed_address_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.seed_addresses
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_campaign();
CREATE TRIGGER suppression_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.suppressions
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_campaign();
CREATE TRIGGER campaign_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.campaigns
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_campaign();
CREATE TRIGGER campaign_recipient_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.campaign_recipients
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_campaign();

ALTER TABLE emailmonitor.seed_addresses ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.seed_addresses FORCE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.suppressions ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.suppressions FORCE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.campaigns ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.campaigns FORCE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.campaign_recipients ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.campaign_recipients FORCE ROW LEVEL SECURITY;
CREATE POLICY seed_owner ON emailmonitor.seed_addresses TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY seed_tenant ON emailmonitor.seed_addresses TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
CREATE POLICY suppression_owner ON emailmonitor.suppressions TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY suppression_tenant ON emailmonitor.suppressions TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
CREATE POLICY campaign_owner ON emailmonitor.campaigns TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY campaign_tenant ON emailmonitor.campaigns TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
CREATE POLICY campaign_recipient_owner ON emailmonitor.campaign_recipients TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY campaign_recipient_tenant ON emailmonitor.campaign_recipients TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
REVOKE ALL ON emailmonitor.seed_addresses, emailmonitor.suppressions, emailmonitor.campaigns,
 emailmonitor.campaign_recipients FROM PUBLIC,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.guard_campaign() FROM PUBLIC,emailmonitor_authenticator;
GRANT SELECT,INSERT,DELETE ON emailmonitor.seed_addresses TO emailmonitor_runtime;
GRANT SELECT,INSERT ON emailmonitor.suppressions TO emailmonitor_runtime;
GRANT SELECT,INSERT,UPDATE ON emailmonitor.campaigns, emailmonitor.campaign_recipients TO emailmonitor_runtime;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0042_campaigns' FROM public.alembic_version)
$$;

RESET ROLE;
