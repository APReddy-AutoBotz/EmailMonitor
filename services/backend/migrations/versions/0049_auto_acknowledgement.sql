-- WP-5.4b (NR-M07): automatic acknowledgements of decided replies. Off unless the
-- deployment switches them on AND an owner or admin enables a rule for a bucket whose
-- measured precision (WP-5.3, document 104) is at least 0.97. Only five answerable
-- buckets can have a rule: never unsubscribe, complaint, spam, bounce or automatic
-- replies. The acknowledgement goes out from the mailbox that received the reply.
-- Each attempt is recorded once per inbound message, and at most one is sent per
-- thread. Records are never changed or deleted.
SET ROLE emailmonitor_owner;

CREATE TABLE emailmonitor.acknowledgement_rules (
 organization_id uuid NOT NULL,
 bucket text NOT NULL CHECK(bucket IN ('submission','interested','reviewer_accepts','reviewer_declines','question')),
 enabled boolean NOT NULL,
 template_id uuid NOT NULL,
 template_version bigint NOT NULL,
 min_confidence numeric(4,3) NOT NULL CHECK(min_confidence BETWEEN 0.97 AND 1),
 measured_precision numeric(4,3) NOT NULL CHECK(measured_precision BETWEEN 0.97 AND 1),
 revision integer NOT NULL DEFAULT 1 CHECK(revision>=1),
 updated_by uuid NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(organization_id,bucket),
 FOREIGN KEY(organization_id,template_id,template_version)
   REFERENCES emailmonitor.message_template_versions(organization_id,template_id,version),
 FOREIGN KEY(organization_id,updated_by) REFERENCES emailmonitor.memberships(organization_id,identity_id)
);

CREATE TABLE emailmonitor.acknowledgements (
 id uuid PRIMARY KEY,
 organization_id uuid NOT NULL,
 inbound_message_id uuid NOT NULL,
 bucket text NOT NULL CHECK(bucket IN ('submission','interested','reviewer_accepts','reviewer_declines','question')),
 thread_key text NOT NULL CHECK(thread_key ~ '^[0-9a-f]{64}$'),
 state text NOT NULL CHECK(state IN ('sent','skipped','failed')),
 outcome text NOT NULL CHECK(outcome ~ '^[a-z0-9_]{1,64}$'),
 message_id text CHECK(message_id IS NULL OR (length(message_id) BETWEEN 3 AND 998 AND message_id !~ '[\s\x00-\x1f]')),
 created_by uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(organization_id,inbound_message_id),
 FOREIGN KEY(organization_id,inbound_message_id) REFERENCES emailmonitor.inbound_messages(organization_id,id),
 FOREIGN KEY(organization_id,created_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 CHECK((state='sent')=(message_id IS NOT NULL))
);
CREATE UNIQUE INDEX acknowledgement_one_per_thread ON emailmonitor.acknowledgements(organization_id,thread_key)
 WHERE state='sent';
CREATE INDEX acknowledgement_recent ON emailmonitor.acknowledgements(organization_id,created_at DESC);

CREATE FUNCTION emailmonitor.guard_acknowledgement_rule() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'ACKNOWLEDGEMENT_RULE_IMMUTABLE'; END IF;
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF emailmonitor.session_role(NEW.organization_id) NOT IN ('owner','admin') THEN
   RAISE EXCEPTION 'DECISION_ROLE_REQUIRED'; END IF;
 IF NEW.updated_by<>actor OR NEW.updated_at<>now() THEN RAISE EXCEPTION 'ACKNOWLEDGEMENT_ACTOR_REQUIRED'; END IF;
 IF TG_OP='INSERT' THEN
   IF NEW.revision<>1 THEN RAISE EXCEPTION 'ACKNOWLEDGEMENT_REVISION'; END IF;
   RETURN NEW;
 END IF;
 IF (NEW.organization_id,NEW.bucket) IS DISTINCT FROM (OLD.organization_id,OLD.bucket) THEN
   RAISE EXCEPTION 'ACKNOWLEDGEMENT_RULE_IMMUTABLE'; END IF;
 IF NEW.revision<>OLD.revision+1 THEN RAISE EXCEPTION 'ACKNOWLEDGEMENT_REVISION'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER acknowledgement_rule_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.acknowledgement_rules
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_acknowledgement_rule();

CREATE FUNCTION emailmonitor.guard_acknowledgement() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'ACKNOWLEDGEMENT_IMMUTABLE'; END IF;
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF emailmonitor.session_role(NEW.organization_id) NOT IN ('owner','admin','operator') THEN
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
CREATE TRIGGER acknowledgement_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.acknowledgements
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_acknowledgement();

ALTER TABLE emailmonitor.acknowledgement_rules ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.acknowledgement_rules FORCE ROW LEVEL SECURITY;
CREATE POLICY acknowledgement_rule_owner ON emailmonitor.acknowledgement_rules TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY acknowledgement_rule_tenant ON emailmonitor.acknowledgement_rules TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
ALTER TABLE emailmonitor.acknowledgements ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.acknowledgements FORCE ROW LEVEL SECURITY;
CREATE POLICY acknowledgement_owner ON emailmonitor.acknowledgements TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY acknowledgement_tenant ON emailmonitor.acknowledgements TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
REVOKE ALL ON emailmonitor.acknowledgement_rules, emailmonitor.acknowledgements FROM PUBLIC,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.guard_acknowledgement_rule() FROM PUBLIC,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.guard_acknowledgement() FROM PUBLIC,emailmonitor_authenticator;
GRANT SELECT,INSERT,UPDATE ON emailmonitor.acknowledgement_rules TO emailmonitor_runtime;
GRANT SELECT,INSERT ON emailmonitor.acknowledgements TO emailmonitor_runtime;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0049_auto_acknowledgement' FROM public.alembic_version)
$$;

RESET ROLE;
