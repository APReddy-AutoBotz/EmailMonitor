-- Decision D6 and go-live (owner, 2026-12-12; document 101). Two things change:
-- 1. Go-live per tenant. Until a tenant is live, every campaign message, digest and
--    acknowledgement still goes only to its seed addresses (NR-R10). A tenant becomes
--    live only through a row in tenant_go_live, which no application role can write:
--    the deployment operator adds it with `provision go-live` and the administrator
--    login. It cannot be changed or removed; a tenant is taken off live by closing it.
-- 2. Sender details for the legal footer. A campaign can be approved only once the
--    tenant's owner or admin has entered the organisation's legal name and postal
--    address; every campaign message carries them (CAN-SPAM postal address).
-- The three guard functions below are their latest definitions (guard_campaign and
-- guard_manager_digest from 0057, guard_acknowledgement from 0051) with each seed
-- check replaced by emailmonitor.may_receive(org, address).
SET ROLE emailmonitor_owner;

CREATE TABLE emailmonitor.tenant_go_live (
 organization_id uuid PRIMARY KEY REFERENCES emailmonitor.organizations(id),
 reference text NOT NULL CHECK(length(reference) BETWEEN 3 AND 200 AND reference=btrim(reference)),
 live_at timestamptz NOT NULL DEFAULT now()
);
CREATE FUNCTION emailmonitor.guard_tenant_go_live() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog,emailmonitor AS $$
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'GO_LIVE_IMMUTABLE'; END IF;
 IF NEW.live_at<>now() THEN RAISE EXCEPTION 'GO_LIVE_TIME_REQUIRED'; END IF;
 IF NOT EXISTS(SELECT 1 FROM emailmonitor.organizations o WHERE o.id=NEW.organization_id AND o.status='active') THEN
   RAISE EXCEPTION 'ORGANIZATION_NOT_ACTIVE'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER tenant_go_live_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.tenant_go_live
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_tenant_go_live();
ALTER TABLE emailmonitor.tenant_go_live ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.tenant_go_live FORCE ROW LEVEL SECURITY;
CREATE POLICY go_live_owner ON emailmonitor.tenant_go_live TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY go_live_tenant ON emailmonitor.tenant_go_live FOR SELECT TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id));
GRANT SELECT ON emailmonitor.tenant_go_live TO emailmonitor_runtime;

CREATE FUNCTION emailmonitor.sending_live(p_org uuid) RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT EXISTS(SELECT 1 FROM emailmonitor.tenant_go_live g WHERE g.organization_id=p_org)
$$;
CREATE FUNCTION emailmonitor.may_receive(p_org uuid, p_address text) RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT emailmonitor.sending_live(p_org) OR EXISTS(SELECT 1 FROM emailmonitor.seed_addresses s
   WHERE s.organization_id=p_org AND s.address=p_address)
$$;
REVOKE ALL ON FUNCTION emailmonitor.guard_tenant_go_live() FROM PUBLIC;
REVOKE ALL ON FUNCTION emailmonitor.sending_live(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION emailmonitor.may_receive(uuid,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION emailmonitor.sending_live(uuid) TO emailmonitor_runtime;
GRANT EXECUTE ON FUNCTION emailmonitor.may_receive(uuid,text) TO emailmonitor_runtime;

CREATE TABLE emailmonitor.sending_profiles (
 organization_id uuid PRIMARY KEY REFERENCES emailmonitor.organizations(id),
 legal_name text NOT NULL CHECK(length(legal_name) BETWEEN 2 AND 200 AND legal_name=btrim(legal_name)
   AND legal_name !~ '[\x00-\x1f\x7f]'),
 postal_address text NOT NULL CHECK(length(postal_address) BETWEEN 10 AND 500
   AND postal_address=btrim(postal_address) AND postal_address !~ '[\x00-\x09\x0b-\x1f\x7f]'),
 updated_by uuid NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT now(),
 row_version bigint NOT NULL DEFAULT 1 CHECK(row_version>=1),
 FOREIGN KEY(organization_id,updated_by) REFERENCES emailmonitor.memberships(organization_id,identity_id)
);
CREATE FUNCTION emailmonitor.guard_sending_profile() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'SENDING_PROFILE_DELETE_DENIED'; END IF;
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF emailmonitor.session_role(NEW.organization_id) NOT IN ('owner','admin') THEN
   RAISE EXCEPTION 'SENDING_PROFILE_ROLE_REQUIRED'; END IF;
 IF NEW.updated_by<>actor OR NEW.updated_at<>now() THEN RAISE EXCEPTION 'SENDING_PROFILE_ACTOR_REQUIRED'; END IF;
 IF TG_OP='UPDATE' THEN
   IF NEW.organization_id<>OLD.organization_id OR NEW.row_version<>OLD.row_version+1 THEN
     RAISE EXCEPTION 'SENDING_PROFILE_VERSION_REQUIRED'; END IF;
 ELSIF NEW.row_version<>1 THEN RAISE EXCEPTION 'SENDING_PROFILE_VERSION_REQUIRED'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER sending_profile_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.sending_profiles
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_sending_profile();
ALTER TABLE emailmonitor.sending_profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.sending_profiles FORCE ROW LEVEL SECURITY;
CREATE POLICY sending_profile_owner ON emailmonitor.sending_profiles TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY sending_profile_tenant ON emailmonitor.sending_profiles TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
GRANT SELECT, INSERT, UPDATE ON emailmonitor.sending_profiles TO emailmonitor_runtime;

REVOKE ALL ON FUNCTION emailmonitor.guard_sending_profile() FROM PUBLIC;

-- A campaign is approved only once the tenant has its sender details (D6 legal footer).
CREATE FUNCTION emailmonitor.campaign_needs_sending_profile() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
BEGIN
 IF OLD.state='draft' AND NEW.state='approved' AND NOT EXISTS(SELECT 1 FROM emailmonitor.sending_profiles p
     WHERE p.organization_id=NEW.organization_id) THEN
   RAISE EXCEPTION 'SENDING_PROFILE_REQUIRED'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER campaign_sending_profile BEFORE UPDATE ON emailmonitor.campaigns
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.campaign_needs_sending_profile();
REVOKE ALL ON FUNCTION emailmonitor.campaign_needs_sending_profile() FROM PUBLIC;

CREATE OR REPLACE FUNCTION emailmonitor.guard_campaign() RETURNS trigger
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

 -- A manager (0057) may only approve a draft campaign, changing nothing else.
 IF role='manager' THEN
   IF TG_TABLE_NAME<>'campaigns' OR TG_OP<>'UPDATE' THEN RAISE EXCEPTION 'CAMPAIGN_ROLE_REQUIRED'; END IF;
   IF OLD.state<>'draft' OR NEW.state<>'approved'
      OR (to_jsonb(NEW)-'state'-'approved_by'-'approved_at'-'row_version')
         IS DISTINCT FROM (to_jsonb(OLD)-'state'-'approved_by'-'approved_at'-'row_version') THEN
     RAISE EXCEPTION 'CAMPAIGN_ROLE_REQUIRED'; END IF;
 -- The scheduler (0051) may only add a suppression: a failed bounce or an opt-out.
 ELSIF role NOT IN ('owner','admin','operator') AND NOT (role='scheduler'
    AND TG_TABLE_NAME='suppressions' AND TG_OP='INSERT') THEN
   RAISE EXCEPTION 'CAMPAIGN_ROLE_REQUIRED'; END IF;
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
      NEW.min_gap_seconds,NEW.window_start,NEW.window_end,NEW.time_zone,NEW.unsubscribe_url,NEW.warm_up,NEW.approved_by,
      NEW.approved_at) IS DISTINCT FROM (OLD.name,OLD.template_id,OLD.template_version,OLD.mailbox_id,
      OLD.daily_cap,OLD.min_gap_seconds,OLD.window_start,OLD.window_end,OLD.time_zone,OLD.unsubscribe_url,OLD.warm_up,
      OLD.approved_by,OLD.approved_at) THEN RAISE EXCEPTION 'CAMPAIGN_APPROVED_IMMUTABLE'; END IF;
   IF NEW.state<>OLD.state THEN
     IF NOT ((OLD.state,NEW.state) IN (('draft','approved'),('approved','paused'),('paused','approved'),
        ('approved','completed'),('draft','cancelled'),('approved','cancelled'),('paused','cancelled'))) THEN
       RAISE EXCEPTION 'CAMPAIGN_TRANSITION_DENIED'; END IF;
     IF OLD.state='draft' AND NEW.state='approved' THEN
       IF role NOT IN ('owner','admin','manager') THEN RAISE EXCEPTION 'CAMPAIGN_APPROVER_REQUIRED'; END IF;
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
 IF NEW.state='sent' AND NOT emailmonitor.may_receive(NEW.organization_id,NEW.address) THEN
   -- NR-R10: until the tenant's go-live, every send must be to a seed address.
   RAISE EXCEPTION 'SEED_ADDRESS_REQUIRED'; END IF;
 IF NEW.state='sent' AND EXISTS(SELECT 1 FROM emailmonitor.suppressions s
    WHERE s.organization_id=NEW.organization_id AND s.address=NEW.address) THEN
   RAISE EXCEPTION 'ADDRESS_SUPPRESSED'; END IF;
 NEW.row_version=OLD.row_version+1;
 RETURN NEW;
END $$;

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
   IF role NOT IN ('owner','admin','manager','scheduler') THEN RAISE EXCEPTION 'DIGEST_ROLE_REQUIRED'; END IF;
   IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'DIGEST_RECORD_IMMUTABLE'; END IF;
   IF NEW.sent_by<>actor OR NEW.sent_at<>now() THEN RAISE EXCEPTION 'DIGEST_ACTOR_REQUIRED'; END IF;
   IF NOT emailmonitor.may_receive(NEW.organization_id,NEW.recipient) THEN
     RAISE EXCEPTION 'DIGEST_RECIPIENT_NOT_SEED'; END IF;
   IF role='scheduler' AND NOT EXISTS(SELECT 1 FROM emailmonitor.digest_settings d
       WHERE d.organization_id=NEW.organization_id AND d.enabled
         AND NEW.recipient=ANY(d.recipients)) THEN
     RAISE EXCEPTION 'DIGEST_SCHEDULE_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF role NOT IN ('owner','admin','manager') THEN RAISE EXCEPTION 'DIGEST_ROLE_REQUIRED'; END IF;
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

CREATE OR REPLACE FUNCTION emailmonitor.guard_acknowledgement() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'ACKNOWLEDGEMENT_IMMUTABLE'; END IF;
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF emailmonitor.session_role(NEW.organization_id) NOT IN ('owner','admin','operator','scheduler') THEN
   RAISE EXCEPTION 'INBOX_ROLE_REQUIRED'; END IF;
 IF NEW.created_by<>actor OR NEW.created_at<>now() THEN RAISE EXCEPTION 'ACKNOWLEDGEMENT_ACTOR_REQUIRED'; END IF;
 IF NEW.state='sent' AND NOT EXISTS(SELECT 1 FROM emailmonitor.acknowledgement_rules r
     WHERE r.organization_id=NEW.organization_id AND r.bucket=NEW.bucket AND r.enabled) THEN
   RAISE EXCEPTION 'ACKNOWLEDGEMENT_RULE_REQUIRED'; END IF;
 IF NEW.state='sent' AND NOT EXISTS(SELECT 1 FROM emailmonitor.inbound_messages m
     WHERE m.organization_id=NEW.organization_id AND m.id=NEW.inbound_message_id AND m.kind IN ('reply','other')
       AND emailmonitor.may_receive(m.organization_id,lower(m.from_address))) THEN
   RAISE EXCEPTION 'ACKNOWLEDGEMENT_SEED_REQUIRED'; END IF;
 IF NEW.state='sent' AND EXISTS(SELECT 1 FROM emailmonitor.inbound_messages m
     JOIN emailmonitor.suppressions s ON s.organization_id=m.organization_id AND s.address=lower(m.from_address)
     WHERE m.organization_id=NEW.organization_id AND m.id=NEW.inbound_message_id) THEN
   RAISE EXCEPTION 'ACKNOWLEDGEMENT_SUPPRESSED'; END IF;
 RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0058_go_live' FROM public.alembic_version)
$$;

RESET ROLE;
