-- WP-3.2 (NR-F12): an export can ask for the research layout (`layout`: `research`),
-- the columns of document 93 section 7. The contacts in the snapshot are unchanged;
-- the export adds `research_rows`, one per contact in the same order, with the
-- article's journal, DOI and publication date as the parser recorded them, the job's
-- keyword or source link, the first evidence excerpt, and whether the address was
-- already in an earlier export of the same organization. Without `layout`, or with
-- `standard`, exports and their stored requests are unchanged.
SET ROLE emailmonitor_owner;

CREATE OR REPLACE FUNCTION emailmonitor.export_request_validate(p_request jsonb)
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'emailmonitor'
AS $function$
BEGIN
 IF p_request IS NULL
 OR jsonb_typeof(p_request) IS DISTINCT FROM 'object'
 OR p_request-'job_id'-'format'-'purpose'-'include_unresolved'-'include_article_outcomes'-'author_target'-'query'-'ttl_seconds'-'optional_contact_fields'-'item_id'-'article_outcome_presence'-'paper_doi'-'source_id'-'new_contacts_only'-'layout'<>'{}'::jsonb
 OR NOT p_request ?& ARRAY['job_id','format','purpose','include_unresolved','include_article_outcomes','author_target','query','ttl_seconds']
 OR NOT COALESCE(p_request->>'format' IN ('csv','xlsx'),false)
 OR p_request->>'purpose' IS DISTINCT FROM 'academic_contact_research'
 OR jsonb_typeof(p_request->'include_unresolved')<>'boolean' OR jsonb_typeof(p_request->'include_article_outcomes')<>'boolean'
 OR (p_request ? 'new_contacts_only' AND jsonb_typeof(p_request->'new_contacts_only') IS DISTINCT FROM 'boolean')
 OR (p_request ? 'layout' AND NOT COALESCE(p_request->'layout' IN ('"standard"'::jsonb,'"research"'::jsonb),false))
 OR jsonb_typeof(p_request->'ttl_seconds')<>'number' OR p_request->>'ttl_seconds'!~'^[0-9]+$'
 OR (p_request->>'ttl_seconds')::integer NOT BETWEEN 1 AND 86400 THEN RAISE EXCEPTION 'EXPORT_REQUEST_INVALID'; END IF;
 IF NOT emailmonitor.result_filters_valid(jsonb_build_object('job_id',p_request->'job_id',
 'states','["accepted"]'::jsonb,'author_target',p_request->'author_target','query',p_request->'query')
 ||(p_request-ARRAY['format','purpose','include_unresolved','include_article_outcomes','ttl_seconds','optional_contact_fields','new_contacts_only','layout']))
 THEN RAISE EXCEPTION 'EXPORT_REQUEST_INVALID'; END IF;
 IF p_request ? 'optional_contact_fields' THEN
 IF jsonb_typeof(p_request->'optional_contact_fields') IS DISTINCT FROM 'array' THEN RAISE EXCEPTION 'EXPORT_REQUEST_INVALID'; END IF;
 IF jsonb_array_length(p_request->'optional_contact_fields')>2 OR EXISTS(
 SELECT 1 FROM jsonb_array_elements(p_request->'optional_contact_fields') x
 WHERE jsonb_typeof(x)<>'string' OR x#>>'{}' NOT IN ('affiliations','article_title'))
 OR (SELECT count(*) FROM jsonb_array_elements(p_request->'optional_contact_fields'))<>
 (SELECT count(DISTINCT value) FROM jsonb_array_elements(p_request->'optional_contact_fields'))
 THEN RAISE EXCEPTION 'EXPORT_REQUEST_INVALID'; END IF;
 END IF;
END $function$;

-- One research row per contact document, same order. Text values are bounded; a
-- value the parser did not record is null. Status is 'already_exported' when the
-- address (comparison key) is in an earlier export of the same organization that
-- was not revoked or failed, otherwise 'new'.
CREATE FUNCTION emailmonitor.export_research_rows(p_org uuid,p_contacts jsonb) RETURNS jsonb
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
  'status',CASE WHEN EXISTS(
   SELECT 1 FROM emailmonitor.association_candidates earlier
   JOIN emailmonitor.author_email_associations ea ON ea.organization_id=p_org
    AND ea.batch_id=earlier.batch_id AND ea.candidate_id=earlier.id
   JOIN emailmonitor.export_members em ON em.organization_id=p_org
    AND em.batch_id=ea.batch_id AND em.association_id=ea.id
   JOIN emailmonitor.exports ex ON ex.organization_id=p_org AND ex.id=em.export_id
    AND ex.state NOT IN ('revoked','failed')
   WHERE earlier.organization_id=p_org AND earlier.comparison_key=c.comparison_key)
   THEN 'already_exported' ELSE 'new' END) ORDER BY x.ordinality),'[]'::jsonb)
 FROM jsonb_array_elements(p_contacts) WITH ORDINALITY x(value,ordinality)
 JOIN emailmonitor.author_email_associations a ON a.organization_id=p_org
  AND a.batch_id=(x.value->>'batch_id')::uuid AND a.id=(x.value->>'association_id')::uuid
 JOIN emailmonitor.association_candidates c ON c.organization_id=a.organization_id
  AND c.batch_id=a.batch_id AND c.id=a.candidate_id
 JOIN emailmonitor.association_batches b ON b.organization_id=a.organization_id AND b.id=a.batch_id
 JOIN emailmonitor.jobs j ON j.organization_id=b.organization_id AND j.id=b.job_id
$$;
REVOKE ALL ON FUNCTION emailmonitor.export_research_rows(uuid,jsonb) FROM PUBLIC;

-- Creation (current definition): a 'standard' layout is dropped from the stored request
-- so it matches earlier requests; 'research' adds the rows to the snapshot.
DO $$
DECLARE f regprocedure:='emailmonitor.exports_create_pre_entitlement(uuid,uuid,text,jsonb,uuid)'::regprocedure;
 def text;
 a text:='IF p_request->>''source_id'' IS NULL THEN p_request:=p_request-''source_id''; END IF;';
 b text:='''created_at'',stamp,''expires_at'',expiry,''synthetic'',true,''technical_checks_performed'',false,''outreach_approved'',false);';
BEGIN
 def:=pg_get_functiondef(f);
 IF (length(def)-length(replace(def,a,'')))/length(a)<>1 OR (length(def)-length(replace(def,b,'')))/length(b)<>1 THEN
   RAISE EXCEPTION 'EXACT_EXPORT_CREATE_ANCHOR_REQUIRED';
 END IF;
 def:=replace(def,a,a||E'\n IF COALESCE(p_request->>''layout'',''standard'')=''standard'' THEN p_request:=p_request-''layout''; END IF;');
 def:=replace(def,b,b||E'\n IF p_request->>''layout''=''research'' THEN doc:=doc||jsonb_build_object(''layout'',''research'',''research_rows'',emailmonitor.export_research_rows(p_org,contacts)); END IF;');
 EXECUTE def;
END $$;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0039_research_export' FROM public.alembic_version)
$$;

RESET ROLE;
