-- Document 107 and WP-3.2 (NR-F11): the scheduler runs saved searches when they are due.
-- The schedule stays the one a person set on the saved search (daily or weekly). A due
-- run creates an ordinary draft job, exactly as "run now" does: planning, approval and
-- start remain a person's steps. The scheduler may only record that run on an active,
-- scheduled, due saved search; it never creates, renames, reschedules or archives one.
SET ROLE emailmonitor_owner;

CREATE OR REPLACE FUNCTION emailmonitor.guard_saved_search() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
 role text := emailmonitor.session_role(NEW.organization_id);
BEGIN
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF role NOT IN ('owner','admin','data_steward','operator','scheduler') THEN
   RAISE EXCEPTION 'SAVED_SEARCH_ROLE_REQUIRED'; END IF;
 IF TG_OP='INSERT' THEN
   IF role='scheduler' THEN RAISE EXCEPTION 'SAVED_SEARCH_ROLE_REQUIRED'; END IF;
   IF NEW.state<>'active' OR NEW.created_by<>actor OR NEW.row_version<>1 OR NEW.created_at<>now()
      OR NEW.last_run_at IS NOT NULL THEN
     RAISE EXCEPTION 'SAVED_SEARCH_INSERT_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF (NEW.id,NEW.organization_id,NEW.request,NEW.created_by,NEW.created_at)
    IS DISTINCT FROM (OLD.id,OLD.organization_id,OLD.request,OLD.created_by,OLD.created_at) THEN
   RAISE EXCEPTION 'SAVED_SEARCH_IMMUTABLE'; END IF;
 IF OLD.state='archived' THEN RAISE EXCEPTION 'SAVED_SEARCH_ARCHIVED'; END IF;
 IF role='scheduler' AND ((NEW.name,NEW.schedule,NEW.state) IS DISTINCT FROM (OLD.name,OLD.schedule,OLD.state)
    OR OLD.schedule='none' OR OLD.next_run_at IS NULL OR OLD.next_run_at>now()
    OR NEW.last_job_id IS NOT DISTINCT FROM OLD.last_job_id) THEN
   RAISE EXCEPTION 'SAVED_SEARCH_SCHEDULE_REQUIRED'; END IF;
 IF NEW.last_job_id IS DISTINCT FROM OLD.last_job_id AND (NEW.last_run_at IS DISTINCT FROM now()
    OR NOT EXISTS(SELECT 1 FROM emailmonitor.jobs j WHERE j.organization_id=NEW.organization_id
    AND j.id=NEW.last_job_id AND j.created_by=actor)) THEN
   RAISE EXCEPTION 'SAVED_SEARCH_RUN_REQUIRED'; END IF;
 IF NEW.last_job_id IS NOT DISTINCT FROM OLD.last_job_id AND NEW.last_run_at IS DISTINCT FROM OLD.last_run_at THEN
   RAISE EXCEPTION 'SAVED_SEARCH_RUN_REQUIRED'; END IF;
 NEW.row_version=OLD.row_version+1;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION emailmonitor.guard_saved_search() FROM PUBLIC,emailmonitor_authenticator;

-- The scheduler may create a draft job (and its items and idempotency record) and write
-- only the draft jobs it created itself. Planning, approval and start check the
-- people's roles as before, so a scheduler's job waits in draft for a person.
CREATE OR REPLACE FUNCTION emailmonitor.job_creator_allowed(p_org uuid,p_actor uuid) RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT emailmonitor.tenant_allowed(p_org) AND emailmonitor.session_role(p_org)
 IN ('owner','admin','data_steward','operator','scheduler') AND p_actor=emailmonitor.job_actor()
$$;
CREATE OR REPLACE FUNCTION emailmonitor.job_write_allowed(p_org uuid,p_job uuid) RETURNS boolean
 LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT emailmonitor.privacy_job_allowed(p_org,p_job) AND (emailmonitor.service_scope_allowed(p_org,p_job,'extraction') OR (emailmonitor.human_work_tenant_allowed(p_org) AND EXISTS(SELECT 1 FROM emailmonitor.jobs j
 WHERE j.organization_id=p_org AND j.id=p_job AND
 (emailmonitor.session_role(p_org) IN ('owner','admin','data_steward') OR
  (emailmonitor.session_role(p_org)='operator' AND j.created_by=emailmonitor.job_actor()) OR
  (emailmonitor.session_role(p_org)='scheduler' AND j.created_by=emailmonitor.job_actor()
   AND j.state='draft')))))
$$;

-- Due saved searches join the due list: identifiers and due times only.
CREATE OR REPLACE FUNCTION emailmonitor.due_schedules(p_limit integer)
RETURNS TABLE(organization_id uuid,schedule_id uuid,kind text,next_due_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT d.* FROM (
  SELECT s.organization_id,s.id,s.kind,s.next_due_at FROM emailmonitor.schedules s
  JOIN emailmonitor.organizations o ON o.id=s.organization_id AND o.status='active'
  WHERE s.enabled AND s.next_due_at<=now()
  UNION ALL
  SELECT q.organization_id,q.id,'saved_search',q.next_run_at FROM emailmonitor.saved_searches q
  JOIN emailmonitor.organizations o ON o.id=q.organization_id AND o.status='active'
  WHERE q.state='active' AND q.schedule<>'none' AND q.next_run_at<=now()
 ) d
 ORDER BY d.next_due_at,d.organization_id,d.id
 LIMIT least(greatest(p_limit,1),1000)
$$;
REVOKE ALL ON FUNCTION emailmonitor.due_schedules(integer) FROM PUBLIC,emailmonitor_runtime;
GRANT EXECUTE ON FUNCTION emailmonitor.due_schedules(integer) TO emailmonitor_authenticator;

CREATE INDEX IF NOT EXISTS saved_search_due ON emailmonitor.saved_searches(next_run_at)
 WHERE state='active' AND schedule<>'none';

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0053_scheduled_saved_search' FROM public.alembic_version)
$$;

RESET ROLE;
