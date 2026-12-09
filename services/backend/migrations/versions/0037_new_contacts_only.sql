-- WP-3.2 (NR-F10): an export can ask for new contacts only (`new_contacts_only`).
-- A contact is then left out when the same address (its comparison key) is already
-- in an earlier export of the same organization that was not revoked or failed. The
-- check is per tenant; other organizations' exports never count. Without the flag,
-- or with it false, exports and their stored requests are unchanged.
SET ROLE emailmonitor_owner;

-- Request validation (current definition) also accepts the optional boolean.
CREATE OR REPLACE FUNCTION emailmonitor.export_request_validate(p_request jsonb)
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'emailmonitor'
AS $function$
BEGIN
 IF p_request IS NULL
 OR jsonb_typeof(p_request) IS DISTINCT FROM 'object'
 OR p_request-'job_id'-'format'-'purpose'-'include_unresolved'-'include_article_outcomes'-'author_target'-'query'-'ttl_seconds'-'optional_contact_fields'-'item_id'-'article_outcome_presence'-'paper_doi'-'source_id'-'new_contacts_only'<>'{}'::jsonb
 OR NOT p_request ?& ARRAY['job_id','format','purpose','include_unresolved','include_article_outcomes','author_target','query','ttl_seconds']
 OR NOT COALESCE(p_request->>'format' IN ('csv','xlsx'),false)
 OR p_request->>'purpose' IS DISTINCT FROM 'academic_contact_research'
 OR jsonb_typeof(p_request->'include_unresolved')<>'boolean' OR jsonb_typeof(p_request->'include_article_outcomes')<>'boolean'
 OR (p_request ? 'new_contacts_only' AND jsonb_typeof(p_request->'new_contacts_only') IS DISTINCT FROM 'boolean')
 OR jsonb_typeof(p_request->'ttl_seconds')<>'number' OR p_request->>'ttl_seconds'!~'^[0-9]+$'
 OR (p_request->>'ttl_seconds')::integer NOT BETWEEN 1 AND 86400 THEN RAISE EXCEPTION 'EXPORT_REQUEST_INVALID'; END IF;
 IF NOT emailmonitor.result_filters_valid(jsonb_build_object('job_id',p_request->'job_id',
 'states','["accepted"]'::jsonb,'author_target',p_request->'author_target','query',p_request->'query')
 ||(p_request-ARRAY['format','purpose','include_unresolved','include_article_outcomes','ttl_seconds','optional_contact_fields','new_contacts_only']))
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

-- Contact documents whose address is not in an earlier, not revoked or failed, export
-- of the same organization. Order is kept.
CREATE FUNCTION emailmonitor.export_new_only(p_org uuid,p_contacts jsonb) RETURNS jsonb
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT COALESCE(jsonb_agg(x.value ORDER BY x.ordinality),'[]'::jsonb)
 FROM jsonb_array_elements(p_contacts) WITH ORDINALITY x(value,ordinality)
 WHERE NOT EXISTS(
  SELECT 1 FROM emailmonitor.author_email_associations a
  JOIN emailmonitor.association_candidates c ON c.organization_id=a.organization_id
   AND c.batch_id=a.batch_id AND c.id=a.candidate_id
  JOIN emailmonitor.association_candidates earlier ON earlier.organization_id=p_org
   AND earlier.comparison_key=c.comparison_key
  JOIN emailmonitor.author_email_associations ea ON ea.organization_id=p_org
   AND ea.batch_id=earlier.batch_id AND ea.candidate_id=earlier.id
  JOIN emailmonitor.export_members em ON em.organization_id=p_org
   AND em.batch_id=ea.batch_id AND em.association_id=ea.id
  JOIN emailmonitor.exports e ON e.organization_id=p_org AND e.id=em.export_id
   AND e.state NOT IN ('revoked','failed')
  WHERE a.organization_id=p_org AND a.batch_id=(x.value->>'batch_id')::uuid
   AND a.id=(x.value->>'association_id')::uuid)
$$;
REVOKE ALL ON FUNCTION emailmonitor.export_new_only(uuid,jsonb) FROM PUBLIC;

-- Creation and preview (current definitions) apply it; a false flag is dropped from
-- the stored request so it matches requests made before this change.
DO $$
DECLARE f regprocedure:='emailmonitor.exports_create_pre_entitlement(uuid,uuid,text,jsonb,uuid)'::regprocedure;
 def text;
 a text:='IF p_request->>''source_id'' IS NULL THEN p_request:=p_request-''source_id''; END IF;';
 b text:='SELECT COALESCE(jsonb_agg(document),''[]''::jsonb) INTO contacts FROM emailmonitor.result_contacts(p_org,filters,NULL,NULL,2001) AS rows(document);';
BEGIN
 def:=pg_get_functiondef(f);
 IF (length(def)-length(replace(def,a,'')))/length(a)<>1 OR (length(def)-length(replace(def,b,'')))/length(b)<>1 THEN
   RAISE EXCEPTION 'EXACT_EXPORT_CREATE_ANCHOR_REQUIRED';
 END IF;
 def:=replace(def,a,a||E'\n IF NOT COALESCE((p_request->>''new_contacts_only'')::boolean,false) THEN p_request:=p_request-''new_contacts_only''; END IF;');
 def:=replace(def,b,b||E'\n IF (p_request->>''new_contacts_only'')::boolean THEN contacts:=emailmonitor.export_new_only(p_org,contacts); END IF;');
 EXECUTE def;
END $$;

DO $$
DECLARE f regprocedure:='emailmonitor.exports_preview_pre_entitlement(uuid,jsonb)'::regprocedure;
 def text;
 a text:='SELECT count(*) INTO contacts FROM emailmonitor.result_contacts(p_org,filters,NULL,NULL,2001);';
BEGIN
 def:=pg_get_functiondef(f);
 IF (length(def)-length(replace(def,a,'')))/length(a)<>1 THEN
   RAISE EXCEPTION 'EXACT_EXPORT_PREVIEW_ANCHOR_REQUIRED';
 END IF;
 EXECUTE replace(def,a,'IF COALESCE((p_request->>''new_contacts_only'')::boolean,false) THEN
 SELECT jsonb_array_length(emailmonitor.export_new_only(p_org,COALESCE(jsonb_agg(document),''[]''::jsonb)))
 INTO contacts FROM emailmonitor.result_contacts(p_org,filters,NULL,NULL,2001) AS rows(document);
 ELSE '||a||' END IF;');
END $$;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0037_new_contacts_only' FROM public.alembic_version)
$$;

RESET ROLE;
