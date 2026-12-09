-- WP-3.1 (NR-F01, F09): a job may ask to stop once it has found a target number of
-- contacts (`options.target_contacts`) or after a time budget
-- (`options.time_budget_minutes`, counted from the job's start). The check runs in
-- SQL when the next item is claimed, exactly like the resolution quota stop: every
-- pending, waiting or running item is skipped with the reason `target_reached` or
-- `time_budget_reached` (a running item's late result is then fenced), and the job
-- settles as it does after a quota stop. A worker restart cannot add contacts after the stop, because new
-- claims are refused at the same place.
SET ROLE emailmonitor_owner;

ALTER TABLE emailmonitor.execution_items DROP CONSTRAINT execution_items_reason_check;
ALTER TABLE emailmonitor.execution_items ADD CONSTRAINT execution_items_reason_check CHECK (reason = ANY (ARRAY[
 'scheduled','leased','observed','no_contact','requires_review','browser_not_completed',
 'source_policy_changed','worker_failure','lease_exhausted','user_cancelled','pagination_committed',
 'quota_exhausted','xml_partial','xml_unsupported','pdf_partial','pdf_unsupported',
 'target_reached','time_budget_reached']));

-- Contacts found: author-email associations of the job that are accepted or waiting
-- for review (the same count the progress view shows).
CREATE FUNCTION emailmonitor.execution_goal_reached(p_org uuid,p_job uuid) RETURNS text
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE j emailmonitor.jobs; target bigint; budget bigint; started timestamptz; found bigint;
BEGIN
 SELECT * INTO j FROM emailmonitor.jobs WHERE organization_id=p_org AND id=p_job;
 IF j.id IS NULL OR j.state NOT IN ('queued','running') THEN RETURN NULL; END IF;
 IF jsonb_typeof(j.request->'options'->'target_contacts')='number' THEN
  target:=(j.request->'options'->>'target_contacts')::bigint; END IF;
 IF jsonb_typeof(j.request->'options'->'time_budget_minutes')='number' THEN
  budget:=(j.request->'options'->>'time_budget_minutes')::bigint; END IF;
 IF target IS NULL AND budget IS NULL THEN RETURN NULL; END IF;
 IF target IS NOT NULL THEN
  SELECT count(*) INTO found FROM emailmonitor.author_email_associations a
  JOIN emailmonitor.association_batches b ON b.organization_id=a.organization_id AND b.id=a.batch_id
  WHERE a.organization_id=p_org AND a.state IN ('accepted','needs_review') AND (b.job_id=p_job OR EXISTS(
  SELECT 1 FROM emailmonitor.execution_items i WHERE i.organization_id=a.organization_id
  AND i.job_id=p_job AND i.batch_id=a.batch_id));
  IF found>=target THEN RETURN 'target_reached'; END IF;
 END IF;
 IF budget IS NOT NULL THEN
  SELECT created_at INTO started FROM emailmonitor.execution_runs WHERE organization_id=p_org AND job_id=p_job;
  IF started IS NOT NULL AND clock_timestamp()>=started+make_interval(mins=>budget::integer) THEN
   RETURN 'time_budget_reached'; END IF;
 END IF;
 RETURN NULL;
END $$;

CREATE FUNCTION emailmonitor.execution_goal_stop(p_org uuid,p_job uuid,p_event uuid,p_reason text) RETURNS void
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE j emailmonitor.jobs;
BEGIN
 IF p_reason IS NULL OR p_reason NOT IN ('target_reached','time_budget_reached') THEN
  RAISE EXCEPTION 'GOAL_STOP_REASON' USING ERRCODE='EM010'; END IF;
 PERFORM emailmonitor.execution_control_fence(p_org,p_job);
 SELECT * INTO j FROM emailmonitor.jobs WHERE organization_id=p_org AND id=p_job;
 IF j.state NOT IN ('queued','running') THEN RETURN; END IF;
 PERFORM emailmonitor.execution_sync(p_org,p_job);
 UPDATE emailmonitor.execution_items SET state='skipped',reason=p_reason,lease_token=NULL,
 lease_until=NULL,lease_generation=NULL,lease_deletion_generation=NULL,completed_at=clock_timestamp()
 WHERE organization_id=p_org AND job_id=p_job AND state IN ('pending','running','retry_wait');
 DELETE FROM emailmonitor.admission_requests WHERE organization_id=p_org AND job_id=p_job;
 UPDATE emailmonitor.resolution_accounts SET state='released' WHERE organization_id=p_org AND job_id=p_job AND state='reserved';
 PERFORM emailmonitor.execution_emit(p_org,p_job,p_event,'job.item_terminal');
 PERFORM emailmonitor.execution_settle(p_org,p_job,md5(p_event::text||':goal-finished')::uuid);
 INSERT INTO emailmonitor.audit_events(organization_id,id,actor_id,action,resource_id)
 VALUES(p_org,p_event,emailmonitor.work_actor(p_org),'job.'||p_reason,p_job);
END $$;
REVOKE ALL ON FUNCTION emailmonitor.execution_goal_reached(uuid,uuid),
 emailmonitor.execution_goal_stop(uuid,uuid,uuid,text) FROM PUBLIC;

-- The claim (current definition) checks the goal right after its admission cleanup,
-- before the resolution budget. It is re-created from its current definition with
-- that check added, and refused unless the anchor occurs exactly once.
DO $$
DECLARE f regprocedure:='emailmonitor.execution_claim(uuid,uuid,uuid,uuid,uuid,integer,bigint)'::regprocedure;
 def text; old text:='PERFORM emailmonitor.admission_cleanup();';
BEGIN
 def:=pg_get_functiondef(f);
 IF (length(def)-length(replace(def,old,'')))/length(old)<>1 THEN
   RAISE EXCEPTION 'EXACT_CLAIM_ANCHOR_REQUIRED';
 END IF;
 EXECUTE replace(def,old,old||E'\n IF emailmonitor.execution_goal_reached(p_org,p_job) IS NOT NULL THEN\n PERFORM emailmonitor.execution_goal_stop(p_org,p_job,p_event,emailmonitor.execution_goal_reached(p_org,p_job));RETURN; END IF;');
END $$;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0036_goal_stops' FROM public.alembic_version)
$$;

RESET ROLE;
