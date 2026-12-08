-- WP-2.4 follow-up: per-tenant publisher host approvals, stored and enforced in SQL.
-- Until now HostApprovals (fetching/publisher_policy.py) lived in memory only.
-- A member who may acquire sources (owner, admin, data_steward, operator) requests a
-- host for their own organisation; an owner or admin of the same organisation approves
-- it with a reference, or revokes it. Revocation is final for that row; the host can
-- be requested again as a new row. At most one live (requested or approved) row per
-- organisation and host. Nothing here fetches or changes the egress proxy allow list:
-- a host is fetched only when it is approved here AND on the proxy allow list that the
-- owner approved (D2), and the fetch path checks both.

SET ROLE emailmonitor_owner;

CREATE TABLE emailmonitor.publisher_host_approvals (
 id uuid PRIMARY KEY,
 organization_id uuid NOT NULL REFERENCES emailmonitor.organizations(id),
 host text NOT NULL CHECK(length(host) BETWEEN 4 AND 253
   AND host ~ '^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$'),
 state text NOT NULL CHECK(state IN ('requested','approved','revoked')),
 requested_by uuid NOT NULL,
 requested_at timestamptz NOT NULL DEFAULT now(),
 approved_by uuid, approved_at timestamptz,
 approval_reference text CHECK(approval_reference ~ '^[A-Za-z0-9_-]{1,100}$'),
 revoked_by uuid, revoked_at timestamptz,
 row_version bigint NOT NULL DEFAULT 1 CHECK(row_version BETWEEN 1 AND 3),
 FOREIGN KEY(organization_id,requested_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 FOREIGN KEY(organization_id,approved_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 FOREIGN KEY(organization_id,revoked_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 CHECK(state<>'requested' OR (approved_by IS NULL AND revoked_by IS NULL AND revoked_at IS NULL)),
 CHECK(state<>'approved' OR (approved_by IS NOT NULL AND approved_at IS NOT NULL
   AND approval_reference IS NOT NULL AND revoked_by IS NULL AND revoked_at IS NULL)),
 CHECK(state<>'revoked' OR (revoked_by IS NOT NULL AND revoked_at IS NOT NULL)),
 CHECK((approved_by IS NULL) = (approved_at IS NULL) AND (approved_by IS NULL) = (approval_reference IS NULL))
);
CREATE UNIQUE INDEX publisher_host_live ON emailmonitor.publisher_host_approvals(organization_id,host)
 WHERE state<>'revoked';

CREATE FUNCTION emailmonitor.publisher_host_actor() RETURNS uuid
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT identity_id FROM emailmonitor.resolve_session(current_setting('emailmonitor.session_hash',true))
$$;

CREATE FUNCTION emailmonitor.guard_publisher_host() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
 role text := emailmonitor.session_role(NEW.organization_id);
BEGIN
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF TG_OP='INSERT' THEN
   IF role NOT IN ('owner','admin','data_steward','operator') THEN
     RAISE EXCEPTION 'HOST_REQUEST_ROLE_REQUIRED'; END IF;
   IF NEW.state<>'requested' OR NEW.requested_by<>actor OR NEW.approved_by IS NOT NULL
      OR NEW.revoked_by IS NOT NULL OR NEW.row_version<>1 OR NEW.requested_at<>now() THEN
     RAISE EXCEPTION 'HOST_REQUEST_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF role NOT IN ('owner','admin') THEN RAISE EXCEPTION 'HOST_APPROVER_ROLE_REQUIRED'; END IF;
 IF (NEW.id,NEW.organization_id,NEW.host,NEW.requested_by,NEW.requested_at)
    IS DISTINCT FROM (OLD.id,OLD.organization_id,OLD.host,OLD.requested_by,OLD.requested_at) THEN
   RAISE EXCEPTION 'HOST_APPROVAL_IMMUTABLE'; END IF;
 IF OLD.state='requested' AND NEW.state='approved' THEN
   IF NEW.approved_by<>actor OR NEW.approved_at<>now() OR NEW.revoked_by IS NOT NULL THEN
     RAISE EXCEPTION 'HOST_APPROVAL_ACTOR_REQUIRED'; END IF;
 ELSIF OLD.state IN ('requested','approved') AND NEW.state='revoked' THEN
   IF NEW.revoked_by<>actor OR NEW.revoked_at<>now()
      OR (NEW.approved_by,NEW.approved_at,NEW.approval_reference)
         IS DISTINCT FROM (OLD.approved_by,OLD.approved_at,OLD.approval_reference) THEN
     RAISE EXCEPTION 'HOST_REVOCATION_ACTOR_REQUIRED'; END IF;
 ELSE
   RAISE EXCEPTION 'INVALID_HOST_TRANSITION';
 END IF;
 NEW.row_version=OLD.row_version+1;
 RETURN NEW;
END $$;
CREATE TRIGGER publisher_host_guard BEFORE INSERT OR UPDATE ON emailmonitor.publisher_host_approvals
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_publisher_host();

ALTER TABLE emailmonitor.publisher_host_approvals ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.publisher_host_approvals FORCE ROW LEVEL SECURITY;
CREATE POLICY publisher_host_owner ON emailmonitor.publisher_host_approvals TO emailmonitor_owner
 USING(true) WITH CHECK(true);
CREATE POLICY publisher_host_read ON emailmonitor.publisher_host_approvals FOR SELECT
 TO emailmonitor_runtime USING(emailmonitor.tenant_allowed(organization_id));
CREATE POLICY publisher_host_insert ON emailmonitor.publisher_host_approvals FOR INSERT
 TO emailmonitor_runtime WITH CHECK(emailmonitor.tenant_allowed(organization_id));
CREATE POLICY publisher_host_update ON emailmonitor.publisher_host_approvals FOR UPDATE
 TO emailmonitor_runtime USING(emailmonitor.tenant_allowed(organization_id))
 WITH CHECK(emailmonitor.tenant_allowed(organization_id));
REVOKE ALL ON emailmonitor.publisher_host_approvals FROM PUBLIC,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.publisher_host_actor(),emailmonitor.guard_publisher_host()
 FROM PUBLIC,emailmonitor_authenticator;
GRANT SELECT,INSERT,UPDATE ON emailmonitor.publisher_host_approvals TO emailmonitor_runtime;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0032_publisher_host_approvals' FROM public.alembic_version)
$$;

RESET ROLE;
