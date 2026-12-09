-- WP-3.2 (NR-F11): saved keyword searches per organization, with an optional daily or
-- weekly schedule. A member who may acquire sources (owner, admin, data_steward,
-- operator) saves a search; "run now" creates an ordinary draft job from it (the
-- usual plan, approval and start steps still apply) and, after the first run, asks
-- only for articles published since the previous run. The schedule is stored with
-- the time the next run is due; nothing here starts a job by itself.

SET ROLE emailmonitor_owner;

CREATE TABLE emailmonitor.saved_searches (
 id uuid PRIMARY KEY,
 organization_id uuid NOT NULL REFERENCES emailmonitor.organizations(id),
 name text NOT NULL CHECK(length(btrim(name)) BETWEEN 1 AND 100 AND name=btrim(name)),
 request jsonb NOT NULL CHECK(jsonb_typeof(request)='object' AND request->'input'->>'type'='keyword'
   AND NOT request ? 'reuse' AND octet_length(request::text)<=16384),
 schedule text NOT NULL CHECK(schedule IN ('none','daily','weekly')),
 state text NOT NULL CHECK(state IN ('active','archived')),
 created_by uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 last_run_at timestamptz,
 last_job_id uuid,
 next_run_at timestamptz,
 row_version bigint NOT NULL DEFAULT 1 CHECK(row_version>=1),
 FOREIGN KEY(organization_id,created_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 FOREIGN KEY(organization_id,last_job_id) REFERENCES emailmonitor.jobs(organization_id,id),
 CHECK((last_run_at IS NULL)=(last_job_id IS NULL)),
 CHECK((schedule='none' OR state='archived')=(next_run_at IS NULL))
);
CREATE UNIQUE INDEX saved_search_name ON emailmonitor.saved_searches(organization_id,lower(name))
 WHERE state='active';

CREATE FUNCTION emailmonitor.guard_saved_search() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
 role text := emailmonitor.session_role(NEW.organization_id);
BEGIN
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF role NOT IN ('owner','admin','data_steward','operator') THEN
   RAISE EXCEPTION 'SAVED_SEARCH_ROLE_REQUIRED'; END IF;
 IF TG_OP='INSERT' THEN
   IF NEW.state<>'active' OR NEW.created_by<>actor OR NEW.row_version<>1 OR NEW.created_at<>now()
      OR NEW.last_run_at IS NOT NULL THEN
     RAISE EXCEPTION 'SAVED_SEARCH_INSERT_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF (NEW.id,NEW.organization_id,NEW.request,NEW.created_by,NEW.created_at)
    IS DISTINCT FROM (OLD.id,OLD.organization_id,OLD.request,OLD.created_by,OLD.created_at) THEN
   RAISE EXCEPTION 'SAVED_SEARCH_IMMUTABLE'; END IF;
 IF OLD.state='archived' THEN RAISE EXCEPTION 'SAVED_SEARCH_ARCHIVED'; END IF;
 IF NEW.last_job_id IS DISTINCT FROM OLD.last_job_id AND (NEW.last_run_at IS DISTINCT FROM now()
    OR NOT EXISTS(SELECT 1 FROM emailmonitor.jobs j WHERE j.organization_id=NEW.organization_id
    AND j.id=NEW.last_job_id AND j.created_by=actor)) THEN
   RAISE EXCEPTION 'SAVED_SEARCH_RUN_REQUIRED'; END IF;
 IF NEW.last_job_id IS NOT DISTINCT FROM OLD.last_job_id AND NEW.last_run_at IS DISTINCT FROM OLD.last_run_at THEN
   RAISE EXCEPTION 'SAVED_SEARCH_RUN_REQUIRED'; END IF;
 NEW.row_version=OLD.row_version+1;
 RETURN NEW;
END $$;
CREATE TRIGGER saved_search_guard BEFORE INSERT OR UPDATE ON emailmonitor.saved_searches
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_saved_search();

ALTER TABLE emailmonitor.saved_searches ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.saved_searches FORCE ROW LEVEL SECURITY;
CREATE POLICY saved_search_owner ON emailmonitor.saved_searches TO emailmonitor_owner
 USING(true) WITH CHECK(true);
CREATE POLICY saved_search_read ON emailmonitor.saved_searches FOR SELECT
 TO emailmonitor_runtime USING(emailmonitor.tenant_allowed(organization_id));
CREATE POLICY saved_search_insert ON emailmonitor.saved_searches FOR INSERT
 TO emailmonitor_runtime WITH CHECK(emailmonitor.tenant_allowed(organization_id));
CREATE POLICY saved_search_update ON emailmonitor.saved_searches FOR UPDATE
 TO emailmonitor_runtime USING(emailmonitor.tenant_allowed(organization_id))
 WITH CHECK(emailmonitor.tenant_allowed(organization_id));
REVOKE ALL ON emailmonitor.saved_searches FROM PUBLIC,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.guard_saved_search() FROM PUBLIC,emailmonitor_authenticator;
GRANT SELECT,INSERT,UPDATE ON emailmonitor.saved_searches TO emailmonitor_runtime;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0038_saved_searches' FROM public.alembic_version)
$$;

RESET ROLE;
