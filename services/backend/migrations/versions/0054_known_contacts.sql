-- WP-3.2 part 4 (NR-F10, NR-F12): an address the organization already knows.
-- (1) The research export status gains 'already_contacted': a campaign of the same
--     organization has sent to that address (send log state 'sent'). It wins over
--     'already_exported', which wins over 'new'.
-- (2) A goal job may set options.count_new_contacts_only: contacts whose address was
--     exported (export not revoked or failed) or sent to before the job was created do
--     not count towards target_contacts. The stop and the goal view use one counting
--     function, so they cannot disagree.
-- Addresses are compared by the association candidate's comparison key, never by text
-- read from a message.
SET ROLE emailmonitor_owner;

-- 'already_contacted', 'already_exported' or 'new' for one comparison key, counting
-- only exports created and sends made before p_before (NULL: up to now).
CREATE FUNCTION emailmonitor.contact_key_status(p_org uuid,p_key text,p_before timestamptz) RETURNS text
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT CASE
  WHEN EXISTS(
   SELECT 1 FROM emailmonitor.association_candidates k
   JOIN emailmonitor.author_email_associations ea ON ea.organization_id=p_org
    AND ea.batch_id=k.batch_id AND ea.candidate_id=k.id
   JOIN emailmonitor.campaign_recipients r ON r.organization_id=p_org
    AND r.batch_id=ea.batch_id AND r.association_id=ea.id AND r.state='sent'
    AND (p_before IS NULL OR r.sent_at<p_before)
   WHERE k.organization_id=p_org AND k.comparison_key=p_key) THEN 'already_contacted'
  WHEN EXISTS(
   SELECT 1 FROM emailmonitor.association_candidates k
   JOIN emailmonitor.author_email_associations ea ON ea.organization_id=p_org
    AND ea.batch_id=k.batch_id AND ea.candidate_id=k.id
   JOIN emailmonitor.export_members em ON em.organization_id=p_org
    AND em.batch_id=ea.batch_id AND em.association_id=ea.id
   JOIN emailmonitor.exports ex ON ex.organization_id=p_org AND ex.id=em.export_id
    AND ex.state NOT IN ('revoked','failed') AND (p_before IS NULL OR ex.created_at<p_before)
   WHERE k.organization_id=p_org AND k.comparison_key=p_key) THEN 'already_exported'
  ELSE 'new' END
$$;
REVOKE ALL ON FUNCTION emailmonitor.contact_key_status(uuid,text,timestamptz) FROM PUBLIC,emailmonitor_authenticator;

-- Contacts found for a goal: accepted and review-waiting associations of the job;
-- with count_new_contacts_only, only those whose address was not known when the job
-- was created. Callable for the caller's own tenant only.
CREATE FUNCTION emailmonitor.job_contacts_found(p_org uuid,p_job uuid) RETURNS bigint
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT count(*) FROM emailmonitor.jobs j
 JOIN emailmonitor.author_email_associations a ON a.organization_id=j.organization_id
 JOIN emailmonitor.association_batches b ON b.organization_id=a.organization_id AND b.id=a.batch_id
 JOIN emailmonitor.association_candidates c ON c.organization_id=a.organization_id
  AND c.batch_id=a.batch_id AND c.id=a.candidate_id
 WHERE emailmonitor.live_caller_tenant(p_org) AND j.organization_id=p_org AND j.id=p_job
  AND a.state IN ('accepted','needs_review')
  AND (b.job_id=p_job OR EXISTS(SELECT 1 FROM emailmonitor.execution_items i
   WHERE i.organization_id=a.organization_id AND i.job_id=p_job AND i.batch_id=a.batch_id))
  AND (j.request->'options'->'count_new_contacts_only' IS DISTINCT FROM 'true'::jsonb
   OR emailmonitor.contact_key_status(p_org,c.comparison_key,j.created_at)='new')
$$;
REVOKE ALL ON FUNCTION emailmonitor.job_contacts_found(uuid,uuid) FROM PUBLIC,emailmonitor_authenticator;
GRANT EXECUTE ON FUNCTION emailmonitor.job_contacts_found(uuid,uuid)
 TO emailmonitor_runtime,emailmonitor_worker,emailmonitor_publisher;

CREATE OR REPLACE FUNCTION emailmonitor.execution_goal_reached(p_org uuid,p_job uuid) RETURNS text
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE j emailmonitor.jobs; target bigint; budget bigint; started timestamptz;
BEGIN
 SELECT * INTO j FROM emailmonitor.jobs WHERE organization_id=p_org AND id=p_job;
 IF j.id IS NULL OR j.state NOT IN ('queued','running') THEN RETURN NULL; END IF;
 IF jsonb_typeof(j.request->'options'->'target_contacts')='number' THEN
  target:=(j.request->'options'->>'target_contacts')::bigint; END IF;
 IF jsonb_typeof(j.request->'options'->'time_budget_minutes')='number' THEN
  budget:=(j.request->'options'->>'time_budget_minutes')::bigint; END IF;
 IF target IS NULL AND budget IS NULL THEN RETURN NULL; END IF;
 IF target IS NOT NULL AND emailmonitor.job_contacts_found(p_org,p_job)>=target THEN
  RETURN 'target_reached'; END IF;
 IF budget IS NOT NULL THEN
  SELECT created_at INTO started FROM emailmonitor.execution_runs WHERE organization_id=p_org AND job_id=p_job;
  IF started IS NOT NULL AND clock_timestamp()>=started+make_interval(mins=>budget::integer) THEN
   RETURN 'time_budget_reached'; END IF;
 END IF;
 RETURN NULL;
END $$;

-- Research rows: the 0039 definition with the status from contact_key_status.
CREATE OR REPLACE FUNCTION emailmonitor.export_research_rows(p_org uuid,p_contacts jsonb) RETURNS jsonb
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT COALESCE(jsonb_agg(jsonb_build_object(
  'association_id',a.id,'batch_id',a.batch_id,
  'journal',left(NULLIF(b.snapshot->'preferred_metadata'->>'journal',''),1000),
  'doi',left(NULLIF(b.snapshot->'preferred_metadata'->>'doi',''),1000),
  'publication_date',left(NULLIF(b.snapshot->'preferred_metadata'->>'publication_date',''),100),
  'keyword',left(COALESCE(j.request->'input'->>'original_query',j.request->'input'->>'url'),2048),
  'excerpt',(SELECT left(NULLIF(e.excerpt,''),1000) FROM jsonb_array_elements_text(a.record->'evidence_ids')
    WITH ORDINALITY ids(id,n) JOIN emailmonitor.association_evidence e ON e.organization_id=a.organization_id
    AND e.batch_id=a.batch_id AND e.id=ids.id::uuid WHERE NULLIF(e.excerpt,'') IS NOT NULL ORDER BY ids.n LIMIT 1),
  'status',emailmonitor.contact_key_status(p_org,c.comparison_key,NULL)) ORDER BY x.ordinality),'[]'::jsonb)
 FROM jsonb_array_elements(p_contacts) WITH ORDINALITY x(value,ordinality)
 JOIN emailmonitor.author_email_associations a ON a.organization_id=p_org
  AND a.batch_id=(x.value->>'batch_id')::uuid AND a.id=(x.value->>'association_id')::uuid
 JOIN emailmonitor.association_candidates c ON c.organization_id=a.organization_id
  AND c.batch_id=a.batch_id AND c.id=a.candidate_id
 JOIN emailmonitor.association_batches b ON b.organization_id=a.organization_id AND b.id=a.batch_id
 JOIN emailmonitor.jobs j ON j.organization_id=b.organization_id AND j.id=b.job_id
$$;
REVOKE ALL ON FUNCTION emailmonitor.export_research_rows(uuid,jsonb) FROM PUBLIC;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0054_known_contacts' FROM public.alembic_version)
$$;

RESET ROLE;
