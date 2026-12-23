-- One author, many journals (document 116). Once anyone in a company has emailed an
-- address, every campaign of that company skips it for a number of days: 30 unless the
-- owner or an admin sets another number (0 switches the rule off). The company's own test
-- addresses are exempt, so test campaigns can be repeated. The rule is enforced again
-- when a send is recorded, with a lock per address, so two mailboxes cannot both send.
SET ROLE emailmonitor_owner;

CREATE TABLE emailmonitor.recontact_rules (
 organization_id uuid PRIMARY KEY REFERENCES emailmonitor.organizations(id),
 days integer NOT NULL CHECK(days BETWEEN 0 AND 365),
 updated_by uuid NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT now(),
 row_version bigint NOT NULL DEFAULT 1 CHECK(row_version>=1),
 FOREIGN KEY(organization_id,updated_by) REFERENCES emailmonitor.memberships(organization_id,identity_id)
);
CREATE FUNCTION emailmonitor.guard_recontact_rule() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'RECONTACT_RULE_DELETE_DENIED'; END IF;
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF COALESCE(emailmonitor.session_role(NEW.organization_id),'') NOT IN ('owner','admin') THEN
   RAISE EXCEPTION 'RECONTACT_RULE_ROLE_REQUIRED'; END IF;
 IF NEW.updated_by<>actor OR NEW.updated_at<>now() THEN RAISE EXCEPTION 'RECONTACT_RULE_ACTOR_REQUIRED'; END IF;
 IF TG_OP='UPDATE' THEN
   IF NEW.organization_id<>OLD.organization_id OR NEW.row_version<>OLD.row_version+1 THEN
     RAISE EXCEPTION 'RECONTACT_RULE_VERSION_REQUIRED'; END IF;
 ELSIF NEW.row_version<>1 THEN RAISE EXCEPTION 'RECONTACT_RULE_VERSION_REQUIRED'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER recontact_rule_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.recontact_rules
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_recontact_rule();
ALTER TABLE emailmonitor.recontact_rules ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.recontact_rules FORCE ROW LEVEL SECURITY;
CREATE POLICY recontact_rule_owner ON emailmonitor.recontact_rules TO emailmonitor_owner
 USING(true) WITH CHECK(true);
CREATE POLICY recontact_rule_tenant ON emailmonitor.recontact_rules TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
GRANT SELECT, INSERT, UPDATE ON emailmonitor.recontact_rules TO emailmonitor_runtime;

CREATE INDEX campaign_recipient_address_sent ON emailmonitor.campaign_recipients(organization_id,address,sent_at)
 WHERE state='sent';

-- When the address was last emailed, if that is recent enough to skip it now; NULL if it
-- may be emailed. Holds a lock on the address until the caller's transaction ends.
CREATE FUNCTION emailmonitor.recent_contact(p_org uuid, p_address text, p_at timestamptz) RETURNS timestamptz
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE pause integer; last timestamptz;
BEGIN
 IF NOT COALESCE(emailmonitor.tenant_allowed(p_org),false) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF p_address IS NULL OR p_at IS NULL THEN RAISE EXCEPTION 'RECENT_CONTACT_INPUT'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('recent-contact:'||p_org::text||':'||p_address,0));
 SELECT days INTO pause FROM emailmonitor.recontact_rules WHERE organization_id=p_org;
 pause:=COALESCE(pause,30);
 IF pause=0 OR EXISTS(SELECT 1 FROM emailmonitor.seed_addresses s
    WHERE s.organization_id=p_org AND s.address=p_address) THEN RETURN NULL; END IF;
 SELECT max(r.sent_at) INTO last FROM emailmonitor.campaign_recipients r
  WHERE r.organization_id=p_org AND r.address=p_address AND r.state='sent'
  AND r.sent_at>p_at-make_interval(days=>pause);
 RETURN last;
END $$;
REVOKE ALL ON FUNCTION emailmonitor.guard_recontact_rule() FROM PUBLIC;
REVOKE ALL ON FUNCTION emailmonitor.recent_contact(uuid,text,timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION emailmonitor.recent_contact(uuid,text,timestamptz) TO emailmonitor_runtime;

DO $do$
DECLARE listed text; definition text; anchor constant text := $q$ IF NEW.state='sent' AND EXISTS(SELECT 1 FROM emailmonitor.suppressions s$q$;
BEGIN
 SELECT pg_get_constraintdef(oid) INTO STRICT listed FROM pg_constraint
  WHERE conrelid='emailmonitor.campaign_recipients'::regclass AND conname='campaign_recipients_state_check';
 IF listed NOT LIKE '%''skipped_not_seed''::text, ''failed''::text]%' THEN
   RAISE EXCEPTION 'MIGRATION_SOURCE_MISMATCH %',listed; END IF;
 ALTER TABLE emailmonitor.campaign_recipients DROP CONSTRAINT campaign_recipients_state_check;
 EXECUTE 'ALTER TABLE emailmonitor.campaign_recipients ADD CONSTRAINT campaign_recipients_state_check '||
  replace(listed,'''skipped_not_seed''::text','''skipped_not_seed''::text, ''skipped_recent''::text');

 definition:=pg_get_functiondef('emailmonitor.guard_campaign()'::regprocedure);
 IF (length(definition)-length(replace(definition,anchor,'')))/length(anchor)<>1 THEN
   RAISE EXCEPTION 'EXACT_GUARD_ANCHOR_REQUIRED'; END IF;
 EXECUTE replace(definition,anchor,$q$ IF NEW.state='sent' THEN
   IF emailmonitor.recent_contact(NEW.organization_id,NEW.address,NEW.sent_at) IS NOT NULL THEN
     RAISE EXCEPTION 'RECENTLY_CONTACTED'; END IF;
 END IF;
$q$||anchor);
END $do$;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0068_recent_contact_rule' FROM public.alembic_version)
$$;

RESET ROLE;
