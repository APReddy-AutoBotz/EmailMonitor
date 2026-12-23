-- Who did what (document 117). Accounts hold only an id, so managers could not tell people
-- apart. A company gives its own people a name; it is never taken from the sign-in
-- service, and another company never sees it. Each sent email also keeps who sent it.
SET ROLE emailmonitor_owner;

CREATE TABLE emailmonitor.member_names (
 organization_id uuid NOT NULL,
 identity_id uuid NOT NULL,
 name text CHECK(name=btrim(name) AND length(name) BETWEEN 1 AND 80 AND name !~ '[[:cntrl:]]'),
 updated_by uuid NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT now(),
 row_version bigint NOT NULL DEFAULT 1 CHECK(row_version>=1),
 PRIMARY KEY(organization_id,identity_id),
 FOREIGN KEY(organization_id,identity_id) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 FOREIGN KEY(organization_id,updated_by) REFERENCES emailmonitor.memberships(organization_id,identity_id)
);
-- Owners and admins name anyone in their company; everyone else only themselves.
CREATE FUNCTION emailmonitor.guard_member_name() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'MEMBER_NAME_DELETE_DENIED'; END IF;
 IF actor IS NULL OR NOT COALESCE(emailmonitor.tenant_allowed(NEW.organization_id),false) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF NEW.identity_id<>actor
    AND COALESCE(emailmonitor.session_role(NEW.organization_id),'') NOT IN ('owner','admin') THEN
   RAISE EXCEPTION 'MEMBER_NAME_ROLE_REQUIRED'; END IF;
 IF NEW.updated_by<>actor OR NEW.updated_at<>now() THEN RAISE EXCEPTION 'MEMBER_NAME_ACTOR_REQUIRED'; END IF;
 IF TG_OP='UPDATE' THEN
   IF (NEW.organization_id,NEW.identity_id) IS DISTINCT FROM (OLD.organization_id,OLD.identity_id)
      OR NEW.row_version<>OLD.row_version+1 THEN RAISE EXCEPTION 'MEMBER_NAME_VERSION_REQUIRED'; END IF;
 ELSIF NEW.row_version<>1 THEN RAISE EXCEPTION 'MEMBER_NAME_VERSION_REQUIRED'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER member_name_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.member_names
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_member_name();
ALTER TABLE emailmonitor.member_names ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.member_names FORCE ROW LEVEL SECURITY;
CREATE POLICY member_name_owner ON emailmonitor.member_names TO emailmonitor_owner
 USING(true) WITH CHECK(true);
CREATE POLICY member_name_tenant ON emailmonitor.member_names TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
GRANT SELECT, INSERT, UPDATE ON emailmonitor.member_names TO emailmonitor_runtime;

-- NULL for emails sent before this migration: who sent those was not recorded.
ALTER TABLE emailmonitor.campaign_recipients ADD COLUMN sent_by uuid;
ALTER TABLE emailmonitor.campaign_recipients ADD CONSTRAINT campaign_recipients_sent_by_fkey
 FOREIGN KEY(organization_id,sent_by) REFERENCES emailmonitor.memberships(organization_id,identity_id);
ALTER TABLE emailmonitor.campaign_recipients ADD CONSTRAINT campaign_recipients_sent_by_check
 CHECK(sent_by IS NULL OR state='sent');
-- The database fills it from the session, so the application cannot name someone else.
CREATE FUNCTION emailmonitor.record_campaign_sender() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
BEGIN
 IF TG_OP='INSERT' THEN NEW.sent_by:=NULL;
 ELSIF NEW.state='sent' AND OLD.state<>'sent' THEN NEW.sent_by:=emailmonitor.publisher_host_actor();
 ELSE NEW.sent_by:=OLD.sent_by; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER campaign_recipient_sender BEFORE INSERT OR UPDATE ON emailmonitor.campaign_recipients
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.record_campaign_sender();
REVOKE ALL ON FUNCTION emailmonitor.guard_member_name() FROM PUBLIC;
REVOKE ALL ON FUNCTION emailmonitor.record_campaign_sender() FROM PUBLIC;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0069_staff_names' FROM public.alembic_version)
$$;

RESET ROLE;
