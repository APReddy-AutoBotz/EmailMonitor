-- WP-5.2 (NR-M04-M06): reply decisions. Rules decide first (bounce, automatic reply);
-- the remaining messages go to the tenant's decision provider only when the owner or
-- an admin switched it on and acknowledged that reply text leaves the deployment. A
-- decision is kept with its probabilities, provider version, tokens and cost; a low
-- confidence or a provider failure records "needs a person", never a guessed bucket.
-- Decisions are insert-only: a retry is a new attempt, and the latest attempt counts.
SET ROLE emailmonitor_owner;

CREATE TABLE emailmonitor.decision_settings (
 organization_id uuid PRIMARY KEY REFERENCES emailmonitor.organizations(id),
 provider text NOT NULL DEFAULT 'rules' CHECK(provider IN ('rules','jev')),
 notice_acknowledged_by uuid,
 notice_acknowledged_at timestamptz,
 thresholds jsonb NOT NULL DEFAULT '{}'::jsonb CHECK(jsonb_typeof(thresholds)='object'),
 revision integer NOT NULL DEFAULT 1 CHECK(revision>=1),
 updated_by uuid NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(organization_id,updated_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 CHECK((notice_acknowledged_by IS NULL)=(notice_acknowledged_at IS NULL)),
 CHECK(provider='rules' OR notice_acknowledged_at IS NOT NULL)
);

CREATE TABLE emailmonitor.reply_decisions (
 id uuid PRIMARY KEY,
 organization_id uuid NOT NULL,
 inbound_message_id uuid NOT NULL,
 attempt integer NOT NULL CHECK(attempt BETWEEN 1 AND 100),
 provider text NOT NULL CHECK(provider IN ('rules','jev')),
 provider_version text CHECK(provider_version IS NULL OR length(provider_version) BETWEEN 1 AND 200),
 outcome text NOT NULL CHECK(outcome IN ('decided','needs_person','provider_error')),
 bucket text NOT NULL CHECK(bucket IN ('submission','interested','reviewer_accepts','reviewer_declines',
   'question','unsubscribe','out_of_office','bounce','complaint','spam','needs_person')),
 suggested_bucket text CHECK(suggested_bucket IS NULL OR suggested_bucket IN ('submission','interested',
   'reviewer_accepts','reviewer_declines','question','unsubscribe','out_of_office','bounce','complaint',
   'spam','needs_person')),
 confidence numeric CHECK(confidence IS NULL OR confidence BETWEEN 0 AND 1),
 flags jsonb NOT NULL DEFAULT '{}'::jsonb CHECK(jsonb_typeof(flags)='object'),
 probabilities jsonb NOT NULL DEFAULT '{}'::jsonb CHECK(jsonb_typeof(probabilities)='object'),
 input_chars integer NOT NULL CHECK(input_chars>=0),
 input_tokens integer CHECK(input_tokens IS NULL OR input_tokens>=0),
 cost numeric CHECK(cost IS NULL OR cost>=0),
 latency_ms integer CHECK(latency_ms IS NULL OR latency_ms>=0),
 error text CHECK(error IS NULL OR error ~ '^[a-z0-9_]{1,64}$'),
 decided_at timestamptz NOT NULL DEFAULT now(),
 decided_by uuid NOT NULL,
 UNIQUE(organization_id,inbound_message_id,attempt),
 FOREIGN KEY(organization_id,inbound_message_id) REFERENCES emailmonitor.inbound_messages(organization_id,id),
 FOREIGN KEY(organization_id,decided_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 CHECK(outcome='decided' OR bucket='needs_person'),
 CHECK((outcome='provider_error')=(error IS NOT NULL))
);
CREATE INDEX reply_decision_message ON emailmonitor.reply_decisions(organization_id,inbound_message_id,attempt DESC);

CREATE FUNCTION emailmonitor.guard_reply_decision() RETURNS trigger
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
   IF role NOT IN ('owner','admin','operator') THEN RAISE EXCEPTION 'INBOX_ROLE_REQUIRED'; END IF;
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
CREATE TRIGGER reply_decision_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.reply_decisions
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_reply_decision();
CREATE TRIGGER decision_settings_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.decision_settings
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_reply_decision();

ALTER TABLE emailmonitor.decision_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.decision_settings FORCE ROW LEVEL SECURITY;
CREATE POLICY decision_settings_owner ON emailmonitor.decision_settings TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY decision_settings_tenant ON emailmonitor.decision_settings TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
ALTER TABLE emailmonitor.reply_decisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.reply_decisions FORCE ROW LEVEL SECURITY;
CREATE POLICY reply_decision_owner ON emailmonitor.reply_decisions TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY reply_decision_tenant ON emailmonitor.reply_decisions TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
REVOKE ALL ON emailmonitor.decision_settings, emailmonitor.reply_decisions FROM PUBLIC,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.guard_reply_decision() FROM PUBLIC,emailmonitor_authenticator;
GRANT SELECT,INSERT,UPDATE ON emailmonitor.decision_settings TO emailmonitor_runtime;
GRANT SELECT,INSERT ON emailmonitor.reply_decisions TO emailmonitor_runtime;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0044_reply_decisions' FROM public.alembic_version)
$$;

RESET ROLE;
