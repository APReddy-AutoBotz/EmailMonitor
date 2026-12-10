-- Document 107 (owner decisions S1 to S3, 2026-12-10): the scheduler's own identity.
-- Each tenant gets one service principal, issuer 'urn:emailmonitor:scheduler' and the
-- organization id as subject, with a membership of role 'scheduler'. Only deployment
-- provisioning (the owner role) creates it, and only the authentication pool can mint
-- its sessions, for at most 5 minutes. No browser login reaches it. A person turns a
-- schedule on or off; the scheduler only runs due rows, and it can write only what the
-- inbox check, the decisions and the acknowledgements write. It never sends campaign
-- mail (S2), and inbox checks default to every 10 minutes, off until enabled (S3).
SET ROLE emailmonitor_owner;

ALTER TABLE emailmonitor.memberships DROP CONSTRAINT memberships_role_check;
ALTER TABLE emailmonitor.memberships ADD CONSTRAINT memberships_role_check
 CHECK (role IN ('owner','admin','data_steward','operator','reviewer','viewer','scheduler'));

-- No runtime session can create, change or take over a scheduler membership.
CREATE FUNCTION emailmonitor.guard_scheduler_membership() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog,emailmonitor AS $$
BEGIN
 IF current_user<>'emailmonitor_owner' AND (NEW.role='scheduler'
    OR (TG_OP='UPDATE' AND OLD.role='scheduler')) THEN
   RAISE EXCEPTION 'SCHEDULER_MEMBERSHIP_PROVISIONED'; END IF;
 IF NEW.role='scheduler' THEN
   IF NOT EXISTS(SELECT 1 FROM emailmonitor.identities i WHERE i.id=NEW.identity_id
      AND i.issuer='urn:emailmonitor:scheduler' AND i.subject=NEW.organization_id::text) THEN
     RAISE EXCEPTION 'SCHEDULER_IDENTITY_REQUIRED'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER membership_scheduler_guard BEFORE INSERT OR UPDATE ON emailmonitor.memberships
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_scheduler_membership();

-- Deployment provisioning only (no runtime or authentication grant). Idempotent.
CREATE FUNCTION emailmonitor.provision_scheduler(p_org uuid) RETURNS uuid
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE v_identity uuid;
BEGIN
 IF NOT EXISTS(SELECT 1 FROM emailmonitor.organizations WHERE id=p_org AND status<>'deleted') THEN
   RAISE EXCEPTION 'ORGANIZATION_UNAVAILABLE'; END IF;
 SELECT id INTO v_identity FROM emailmonitor.identities
  WHERE issuer='urn:emailmonitor:scheduler' AND subject=p_org::text;
 IF v_identity IS NULL THEN
   v_identity := gen_random_uuid();
   INSERT INTO emailmonitor.identities(id,issuer,subject) VALUES(v_identity,'urn:emailmonitor:scheduler',p_org::text);
 END IF;
 INSERT INTO emailmonitor.memberships VALUES(p_org,v_identity,'scheduler','active',1)
  ON CONFLICT(organization_id,identity_id) DO NOTHING;
 RETURN v_identity;
END $$;

-- The authentication pool mints a 5-minute session for one tenant's scheduler.
CREATE FUNCTION emailmonitor.establish_scheduler_session(p_org uuid,p_token text,p_csrf text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE v_identity uuid; v_revision bigint;
BEGIN
 SELECT i.id,i.permission_revision INTO v_identity,v_revision FROM emailmonitor.identities i
  JOIN emailmonitor.memberships m ON m.identity_id=i.id AND m.organization_id=p_org
   AND m.role='scheduler' AND m.status='active'
  JOIN emailmonitor.organizations o ON o.id=p_org AND o.status='active'
  WHERE i.issuer='urn:emailmonitor:scheduler' AND i.subject=p_org::text AND i.active;
 IF v_identity IS NULL THEN RAISE EXCEPTION 'SCHEDULER_UNAVAILABLE'; END IF;
 INSERT INTO emailmonitor.sessions VALUES(p_token,p_csrf,v_identity,v_revision,
   now()+interval '5 minutes',NULL);
END $$;

CREATE TABLE emailmonitor.schedules (
 organization_id uuid NOT NULL REFERENCES emailmonitor.organizations(id),
 id uuid NOT NULL,
 kind text NOT NULL CHECK(kind='inbox_check'),
 mailbox_id uuid NOT NULL,
 every text NOT NULL CHECK(every IN ('10_minutes','hourly')),
 enabled boolean NOT NULL DEFAULT false,
 next_due_at timestamptz,
 last_run_at timestamptz,
 last_outcome text CHECK(last_outcome IS NULL OR last_outcome ~ '^[a-z0-9_]{1,64}$'),
 revision integer NOT NULL DEFAULT 1 CHECK(revision>=1),
 created_by uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_by uuid NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(organization_id,id),
 UNIQUE(organization_id,kind,mailbox_id),
 FOREIGN KEY(organization_id,mailbox_id) REFERENCES emailmonitor.mailboxes(organization_id,id),
 FOREIGN KEY(organization_id,created_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 FOREIGN KEY(organization_id,updated_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 CHECK(NOT enabled OR next_due_at IS NOT NULL)
);
CREATE INDEX schedule_due ON emailmonitor.schedules(next_due_at) WHERE enabled;

CREATE FUNCTION emailmonitor.guard_schedule() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
 role text;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'SCHEDULE_IMMUTABLE'; END IF;
 role := emailmonitor.session_role(NEW.organization_id);
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF TG_OP='INSERT' THEN
   IF role NOT IN ('owner','admin') THEN RAISE EXCEPTION 'SCHEDULE_ROLE_REQUIRED'; END IF;
   IF NEW.created_by<>actor OR NEW.updated_by<>actor OR NEW.created_at<>now() OR NEW.updated_at<>now()
      OR NEW.revision<>1 OR NEW.last_run_at IS NOT NULL OR NEW.last_outcome IS NOT NULL THEN
     RAISE EXCEPTION 'SCHEDULE_INSERT_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF (NEW.organization_id,NEW.id,NEW.kind,NEW.mailbox_id,NEW.created_by,NEW.created_at) IS DISTINCT FROM
    (OLD.organization_id,OLD.id,OLD.kind,OLD.mailbox_id,OLD.created_by,OLD.created_at) THEN
   RAISE EXCEPTION 'SCHEDULE_IMMUTABLE'; END IF;
 IF role='scheduler' THEN
   -- The scheduler records a run of an enabled schedule; it never changes the settings.
   IF NOT OLD.enabled OR (NEW.every,NEW.enabled,NEW.revision,NEW.updated_by,NEW.updated_at) IS DISTINCT FROM
      (OLD.every,OLD.enabled,OLD.revision,OLD.updated_by,OLD.updated_at) THEN
     RAISE EXCEPTION 'SCHEDULE_SETTINGS_ROLE_REQUIRED'; END IF;
   IF NEW.last_run_at IS DISTINCT FROM OLD.last_run_at AND NEW.last_run_at<>now() THEN
     RAISE EXCEPTION 'SCHEDULE_RUN_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF role NOT IN ('owner','admin') THEN RAISE EXCEPTION 'SCHEDULE_ROLE_REQUIRED'; END IF;
 IF NEW.updated_by<>actor OR NEW.updated_at<>now() OR NEW.revision<>OLD.revision+1
    OR (NEW.last_run_at,NEW.last_outcome) IS DISTINCT FROM (OLD.last_run_at,OLD.last_outcome) THEN
   RAISE EXCEPTION 'SCHEDULE_UPDATE_REQUIRED'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER schedule_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.schedules
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_schedule();

ALTER TABLE emailmonitor.schedules ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.schedules FORCE ROW LEVEL SECURITY;
CREATE POLICY schedule_owner ON emailmonitor.schedules TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY schedule_tenant ON emailmonitor.schedules TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));

-- What is due, across tenants, for the authentication pool only: identifiers and the
-- due time, never tenant content. Suspended and deleted tenants are never due.
CREATE FUNCTION emailmonitor.due_schedules(p_limit integer)
RETURNS TABLE(organization_id uuid,schedule_id uuid,kind text,next_due_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT s.organization_id,s.id,s.kind,s.next_due_at FROM emailmonitor.schedules s
 JOIN emailmonitor.organizations o ON o.id=s.organization_id AND o.status='active'
 WHERE s.enabled AND s.next_due_at<=now()
 ORDER BY s.next_due_at,s.organization_id,s.id
 LIMIT least(greatest(p_limit,1),1000)
$$;

-- The tables an inbox check, its decisions and its acknowledgements write now accept
-- the scheduler role, each only for the write the manual route makes.
CREATE OR REPLACE FUNCTION emailmonitor.guard_inbound_message() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
 role text;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'INBOUND_MESSAGE_IMMUTABLE'; END IF;
 role := emailmonitor.session_role(NEW.organization_id);
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF role NOT IN ('owner','admin','operator','scheduler') THEN RAISE EXCEPTION 'INBOX_ROLE_REQUIRED'; END IF;
 IF NEW.stored_by<>actor OR NEW.stored_at<>now() THEN RAISE EXCEPTION 'INBOUND_INSERT_REQUIRED'; END IF;
 RETURN NEW;
END $$;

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
 -- The scheduler (0051) may only add a suppression: a failed bounce or an opt-out.
 IF role NOT IN ('owner','admin','operator') AND NOT (role='scheduler'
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

CREATE OR REPLACE FUNCTION emailmonitor.guard_reply_decision() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
 role text;
 org uuid;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'DECISION_RECORD_IMMUTABLE'; END IF;
 IF TG_TABLE_NAME='reply_decisions' THEN
   IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'DECISION_RECORD_IMMUTABLE'; END IF;
   org := NEW.organization_id;
 ELSE
   org := NEW.organization_id;
 END IF;
 role := emailmonitor.session_role(org);
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(org) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF TG_TABLE_NAME='reply_decisions' THEN
   IF role NOT IN ('owner','admin','operator','scheduler') THEN RAISE EXCEPTION 'INBOX_ROLE_REQUIRED'; END IF;
   IF NEW.decided_by<>actor OR NEW.decided_at<>now() THEN RAISE EXCEPTION 'DECISION_INSERT_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF role NOT IN ('owner','admin') THEN RAISE EXCEPTION 'DECISION_SETTINGS_ROLE_REQUIRED'; END IF;
 IF NEW.updated_by<>actor OR NEW.updated_at<>now() THEN RAISE EXCEPTION 'DECISION_SETTINGS_ACTOR_REQUIRED'; END IF;
 IF TG_OP='INSERT' THEN
   IF NEW.revision<>1 THEN RAISE EXCEPTION 'DECISION_SETTINGS_REVISION'; END IF;
 ELSE
   IF NEW.organization_id<>OLD.organization_id OR NEW.revision<>OLD.revision+1 THEN
     RAISE EXCEPTION 'DECISION_SETTINGS_REVISION'; END IF;
 END IF;
 IF NEW.notice_acknowledged_at IS NOT NULL AND (TG_OP='INSERT'
     OR OLD.notice_acknowledged_at IS DISTINCT FROM NEW.notice_acknowledged_at) THEN
   IF NEW.notice_acknowledged_by<>actor OR NEW.notice_acknowledged_at<>now() THEN
     RAISE EXCEPTION 'DECISION_NOTICE_ACTOR_REQUIRED'; END IF;
 END IF;
 RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION emailmonitor.guard_attention_item() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
 role text;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'ATTENTION_ITEM_IMMUTABLE'; END IF;
 role := emailmonitor.session_role(NEW.organization_id);
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 -- The scheduler (0051) only opens items; people work them.
 IF role NOT IN ('owner','admin','operator') AND NOT (role='scheduler' AND TG_OP='INSERT') THEN
   RAISE EXCEPTION 'INBOX_ROLE_REQUIRED'; END IF;
 IF NEW.updated_by<>actor OR NEW.updated_at<>now() THEN RAISE EXCEPTION 'ATTENTION_ACTOR_REQUIRED'; END IF;
 IF TG_OP='INSERT' THEN
   IF NEW.status<>'open' OR NEW.revision<>1 OR NEW.opened_at<>now() OR NEW.first_response_at IS NOT NULL
     THEN RAISE EXCEPTION 'ATTENTION_INSERT_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF (NEW.id,NEW.organization_id,NEW.inbound_message_id,NEW.opened_at) IS DISTINCT FROM
    (OLD.id,OLD.organization_id,OLD.inbound_message_id,OLD.opened_at) THEN
   RAISE EXCEPTION 'ATTENTION_ITEM_IMMUTABLE'; END IF;
 IF NEW.revision<>OLD.revision+1 THEN RAISE EXCEPTION 'ATTENTION_REVISION'; END IF;
 IF OLD.first_response_at IS NOT NULL AND NEW.first_response_at IS DISTINCT FROM OLD.first_response_at THEN
   RAISE EXCEPTION 'ATTENTION_ITEM_IMMUTABLE'; END IF;
 IF OLD.first_response_at IS NULL AND NEW.first_response_at IS NOT NULL AND NEW.first_response_at<>now() THEN
   RAISE EXCEPTION 'ATTENTION_ACTOR_REQUIRED'; END IF;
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
     JOIN emailmonitor.seed_addresses s ON s.organization_id=m.organization_id AND s.address=lower(m.from_address)
     WHERE m.organization_id=NEW.organization_id AND m.id=NEW.inbound_message_id AND m.kind IN ('reply','other')) THEN
   RAISE EXCEPTION 'ACKNOWLEDGEMENT_SEED_REQUIRED'; END IF;
 IF NEW.state='sent' AND EXISTS(SELECT 1 FROM emailmonitor.inbound_messages m
     JOIN emailmonitor.suppressions s ON s.organization_id=m.organization_id AND s.address=lower(m.from_address)
     WHERE m.organization_id=NEW.organization_id AND m.id=NEW.inbound_message_id) THEN
   RAISE EXCEPTION 'ACKNOWLEDGEMENT_SUPPRESSED'; END IF;
 RETURN NEW;
END $$;

REVOKE ALL ON emailmonitor.schedules FROM PUBLIC,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.guard_schedule(),emailmonitor.guard_scheduler_membership(),
 emailmonitor.provision_scheduler(uuid) FROM PUBLIC,emailmonitor_runtime,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.establish_scheduler_session(uuid,text,text),
 emailmonitor.due_schedules(integer) FROM PUBLIC,emailmonitor_runtime;
GRANT EXECUTE ON FUNCTION emailmonitor.establish_scheduler_session(uuid,text,text),
 emailmonitor.due_schedules(integer) TO emailmonitor_authenticator;
GRANT SELECT,INSERT,UPDATE ON emailmonitor.schedules TO emailmonitor_runtime;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0051_scheduler_identity' FROM public.alembic_version)
$$;

RESET ROLE;
