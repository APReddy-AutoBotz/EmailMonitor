-- Large contact downloads (document 111; WP-3.2, NR-F10 and NR-F12).
-- (1) Speed. Every contact in an export is checked several times against the caller's
--     session, the source policy and the retention rules. The small SQL-language
--     helpers behind those checks were planned again on every call, so an export of
--     500 contacts did not finish within the statement limit. They become PL/pgSQL with
--     the same expression, which keeps its plan (as 0015 did for service delegations)
--     and still reads current data on every call. Checks that depend only on the
--     organization or the job are made once per statement instead of once per contact.
-- (2) `new_contacts_only` is applied while contacts are selected. It used to be applied
--     to the first 2,001 contacts only, so later new contacts were left out silently.
--     When more than 2,000 are new, the file takes 2,000 and says that more remain.
-- (3) An export can be limited to contacts found in a time range (found_from
--     inclusive, found_to exclusive).
SET ROLE emailmonitor_owner;

DO $$
DECLARE f regprocedure; def text; body text; kind text; plain text;
BEGIN
 FOREACH f IN ARRAY ARRAY[
  'emailmonitor.resolve_session(text)','emailmonitor.session_role(uuid)',
  'emailmonitor.tenant_allowed(uuid)','emailmonitor.human_work_tenant_allowed(uuid)',
  'emailmonitor.job_actor()','emailmonitor.service_selected(uuid,text)',
  'emailmonitor.work_tenant_allowed(uuid)','emailmonitor.work_authority_current(uuid)',
  'emailmonitor.work_export_allowed(uuid,uuid)','emailmonitor.export_source(uuid,uuid)',
  'emailmonitor.privacy_source_allowed(uuid)','emailmonitor.privacy_source_allowed(uuid,text)',
  'emailmonitor.privacy_job_allowed(uuid,uuid)','emailmonitor.retained_reuse_current(uuid,uuid)',
  'emailmonitor.service_batch_visible(uuid,uuid)','emailmonitor.service_job_visible(uuid,uuid)',
  'emailmonitor.execution_read_allowed(uuid,uuid)',
  'emailmonitor.contact_key_status(uuid,text,timestamptz)']::regprocedure[] LOOP
  SELECT p.prosrc,l.lanname INTO body,kind FROM pg_proc p JOIN pg_language l ON l.oid=p.prolang WHERE p.oid=f;
  def:=pg_get_functiondef(f);
  IF kind<>'sql' OR (length(def)-length(replace(def,' LANGUAGE sql','')))/length(' LANGUAGE sql')<>1 THEN
   RAISE EXCEPTION 'EXACT_SQL_FUNCTION_REQUIRED'; END IF;
  plain:=rtrim(body,E'; \n\r\t');
  def:=replace(def,' LANGUAGE sql',' LANGUAGE plpgsql');
  def:=replace(def,body,CASE WHEN f='emailmonitor.resolve_session(text)'::regprocedure
   THEN E'\nBEGIN RETURN QUERY '||plain||E';\nEND ' ELSE E'\nBEGIN RETURN ('||plain||E');\nEND ' END);
  EXECUTE def;
 END LOOP;
END $$;

-- The caller's identity is looked up once per lock, not once per row compared.
DO $$
DECLARE f regprocedure:='emailmonitor.work_authority_fence(uuid)'::regprocedure; def text;
 a text:='=emailmonitor.job_actor()';
BEGIN
 def:=pg_get_functiondef(f);
 IF (length(def)-length(replace(def,a,'')))/length(a)<>2 THEN RAISE EXCEPTION 'EXACT_FENCE_ANCHOR_REQUIRED'; END IF;
 EXECUTE replace(def,a,'=(SELECT emailmonitor.job_actor())');
END $$;

-- Split association_visible: association_batch_current holds what depends on the batch.
-- association_visible keeps its meaning. Owner-only code that has already checked the
-- organization, the caller and the job can use the batch part alone.
DO $$
DECLARE f regprocedure:='emailmonitor.association_visible(uuid,uuid)'::regprocedure; def text; piece text;
 pieces text[]:=ARRAY[
  E' IF NOT COALESCE(emailmonitor.human_work_tenant_allowed(p_org),false) AND NOT emailmonitor.service_batch_visible(p_org,p_batch) THEN RETURN false; END IF;\n',
  E' IF NOT emailmonitor.privacy_job_allowed(p_org,(SELECT job_id FROM emailmonitor.association_batches WHERE organization_id=p_org AND id=p_batch)) THEN RETURN false; END IF;\n',
  E' IF NOT COALESCE(emailmonitor.work_tenant_allowed(p_org),false) THEN RETURN false; END IF;\n',
  ' AND emailmonitor.work_authority_current(p_org)',
  'FUNCTION emailmonitor.association_visible('];
BEGIN
 def:=pg_get_functiondef(f);
 FOREACH piece IN ARRAY pieces LOOP
  IF (length(def)-length(replace(def,piece,'')))/length(piece)<>1 THEN RAISE EXCEPTION 'EXACT_VISIBLE_ANCHOR_REQUIRED'; END IF;
  def:=replace(def,piece,CASE WHEN piece LIKE 'FUNCTION%' THEN 'FUNCTION emailmonitor.association_batch_current(' ELSE '' END);
 END LOOP;
 EXECUTE def;
END $$;
REVOKE ALL ON FUNCTION emailmonitor.association_batch_current(uuid,uuid) FROM PUBLIC,emailmonitor_authenticator;

CREATE OR REPLACE FUNCTION emailmonitor.association_visible(p_org uuid,p_batch uuid) RETURNS boolean
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
BEGIN
 IF NOT COALESCE(emailmonitor.human_work_tenant_allowed(p_org),false) AND NOT emailmonitor.service_batch_visible(p_org,p_batch) THEN RETURN false; END IF;
 IF NOT emailmonitor.privacy_job_allowed(p_org,(SELECT job_id FROM emailmonitor.association_batches WHERE organization_id=p_org AND id=p_batch)) THEN RETURN false; END IF;
 IF NOT COALESCE(emailmonitor.work_tenant_allowed(p_org),false) THEN RETURN false; END IF;
 RETURN emailmonitor.work_authority_current(p_org) AND emailmonitor.association_batch_current(p_org,p_batch);
END $$;

-- Split result_contact_document the same way: the row itself, and the checked document.
DO $$
DECLARE f regprocedure:='emailmonitor.result_contact_document(uuid,uuid,uuid)'::regprocedure; def text; body text;
 a text:=' AND emailmonitor.association_visible(p_org,p_batch)'; n text:='FUNCTION emailmonitor.result_contact_document(';
BEGIN
 def:=pg_get_functiondef(f); SELECT prosrc INTO body FROM pg_proc WHERE oid=f;
 IF (length(def)-length(replace(def,a,'')))/length(a)<>1 OR (length(def)-length(replace(def,n,'')))/length(n)<>1
 OR (length(def)-length(replace(def,' LANGUAGE sql','')))/length(' LANGUAGE sql')<>1 THEN
  RAISE EXCEPTION 'EXACT_DOCUMENT_ANCHOR_REQUIRED'; END IF;
 def:=replace(def,body,E'\nBEGIN RETURN ('||rtrim(replace(body,a,''),E'; \n\r\t')||E');\nEND ');
 def:=replace(def,n,'FUNCTION emailmonitor.result_contact_row(');
 EXECUTE replace(def,' LANGUAGE sql',' LANGUAGE plpgsql');
END $$;
REVOKE ALL ON FUNCTION emailmonitor.result_contact_row(uuid,uuid,uuid) FROM PUBLIC,emailmonitor_authenticator;

CREATE OR REPLACE FUNCTION emailmonitor.result_contact_document(p_org uuid,p_batch uuid,p_association uuid) RETURNS jsonb
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
BEGIN
 IF NOT COALESCE(emailmonitor.association_visible(p_org,p_batch),false) THEN RETURN NULL; END IF;
 RETURN emailmonitor.result_contact_row(p_org,p_batch,p_association);
END $$;

-- An export is valid while every member is: the caller and each job are checked once,
-- each member's batch individually. Same conditions as association_visible per member.
DO $$
DECLARE f regprocedure:='emailmonitor.export_valid(uuid,uuid)'::regprocedure; def text;
 a text:=' OR NOT emailmonitor.association_visible(p_org,em.batch_id)))';
BEGIN
 def:=pg_get_functiondef(f);
 IF (length(def)-length(replace(def,a,'')))/length(a)<>1 THEN RAISE EXCEPTION 'EXACT_EXPORT_ANCHOR_REQUIRED'; END IF;
 EXECUTE replace(def,a,$x$ OR NOT COALESCE(emailmonitor.association_batch_current(p_org,em.batch_id),false)))
 AND emailmonitor.work_authority_current(p_org)
 AND (COALESCE(emailmonitor.human_work_tenant_allowed(p_org),false) OR NOT EXISTS(
 SELECT 1 FROM emailmonitor.export_members em WHERE em.organization_id=p_org AND em.export_id=p_export
 AND NOT emailmonitor.service_batch_visible(p_org,em.batch_id)))
 AND NOT EXISTS(SELECT 1 FROM (SELECT DISTINCT bb.job_id FROM emailmonitor.export_members em
 JOIN emailmonitor.association_batches bb ON bb.organization_id=em.organization_id AND bb.id=em.batch_id
 WHERE em.organization_id=p_org AND em.export_id=p_export) member_jobs
 WHERE NOT COALESCE(emailmonitor.privacy_job_allowed(p_org,member_jobs.job_id),false))$x$);
END $$;

-- Which contacts are already in a file: looked up by contact, not by export.
CREATE INDEX export_member_contact ON emailmonitor.export_members(organization_id,batch_id,association_id);
-- 2,000 contacts with the research columns need more than the former 2 MiB.
ALTER TABLE emailmonitor.exports DROP CONSTRAINT exports_snapshot_check;
ALTER TABLE emailmonitor.exports ADD CONSTRAINT exports_snapshot_check CHECK(octet_length(snapshot::text)<=12582912);

-- Filters gain found_from, found_to and new_only; all three are optional.
DO $$
DECLARE f regprocedure:='emailmonitor.result_filters_valid(jsonb)'::regprocedure; def text;
 a text:=$x$-'paper_doi'-'source_id'='{}'::jsonb$x$;
BEGIN
 def:=pg_get_functiondef(f);
 IF (length(def)-length(replace(def,a,'')))/length(a)<>1 THEN RAISE EXCEPTION 'EXACT_FILTER_ANCHOR_REQUIRED'; END IF;
 EXECUTE replace(def,a,$x$-'paper_doi'-'source_id'-'found_from'-'found_to'-'new_only'='{}'::jsonb
 AND (NOT p_filters ? 'found_from' OR (jsonb_typeof(p_filters->'found_from')='string'
 AND p_filters->>'found_from' ~ '^20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,6})?Z$'))
 AND (NOT p_filters ? 'found_to' OR (jsonb_typeof(p_filters->'found_to')='string'
 AND p_filters->>'found_to' ~ '^20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,6})?Z$'))
 AND (NOT p_filters ? 'new_only' OR p_filters->'new_only'='true'::jsonb)$x$);
END $$;

DO $$
DECLARE f regprocedure:='emailmonitor.export_request_validate(jsonb)'::regprocedure; def text;
 a text:=$x$-'new_contacts_only'-'layout'<>'{}'::jsonb$x$;
BEGIN
 -- The dates themselves are checked by result_filters_valid, which this function calls.
 def:=pg_get_functiondef(f);
 IF (length(def)-length(replace(def,a,'')))/length(a)<>1 THEN RAISE EXCEPTION 'EXACT_REQUEST_ANCHOR_REQUIRED'; END IF;
 EXECUTE replace(def,a,$x$-'new_contacts_only'-'layout'-'found_from'-'found_to'<>'{}'::jsonb$x$);
END $$;

DO $$
DECLARE f regprocedure:='emailmonitor.retained_export_filters(jsonb)'::regprocedure; def text;
 a text:=$x$ || CASE WHEN p_request->>'source_id' IS NOT NULL$x$;
BEGIN
 def:=pg_get_functiondef(f);
 IF (length(def)-length(replace(def,a,'')))/length(a)<>1 THEN RAISE EXCEPTION 'EXACT_EXPORT_FILTER_ANCHOR_REQUIRED'; END IF;
 EXECUTE replace(def,a,$x$ || CASE WHEN p_request->>'found_from' IS NOT NULL THEN jsonb_build_object('found_from',p_request->'found_from') ELSE '{}'::jsonb END
 || CASE WHEN p_request->>'found_to' IS NOT NULL THEN jsonb_build_object('found_to',p_request->'found_to') ELSE '{}'::jsonb END
$x$||a);
END $$;

CREATE OR REPLACE FUNCTION emailmonitor.result_contacts(p_org uuid,p_filters jsonb,p_after_batch uuid DEFAULT NULL,p_after_association uuid DEFAULT NULL,p_limit integer DEFAULT 51) RETURNS SETOF jsonb
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE item record; document jsonb; selected_batch uuid; v_source text:=emailmonitor.result_source(p_filters);
 v_new boolean:=COALESCE(p_filters->'new_only'='true'::jsonb,false);
 v_from timestamptz; v_to timestamptz; v_human boolean; jobs jsonb:='{}'; last_batch uuid; last_current boolean;
 returned integer:=0;
BEGIN
 -- Which contacts are already in a file is export information, so new_only needs the export role.
 PERFORM emailmonitor.results_fence(p_org,v_new,NULL,true,v_source);
 IF NOT COALESCE(emailmonitor.result_filters_valid(p_filters),false) OR p_limit IS NULL
 OR p_limit NOT BETWEEN 1 AND 2001 OR (p_after_batch IS NULL)<>(p_after_association IS NULL)
 THEN RAISE EXCEPTION 'RESULT_FILTERS_INVALID'; END IF;
 v_from:=(p_filters->>'found_from')::timestamptz; v_to:=(p_filters->>'found_to')::timestamptz;
 IF p_filters->>'job_id' IS NOT NULL THEN
 PERFORM emailmonitor.execution_read_fence(p_org,(p_filters->>'job_id')::uuid); END IF;
 PERFORM emailmonitor.retained_article_selection_fence(p_org,p_filters);
 IF p_filters->>'item_id' IS NOT NULL THEN
 selected_batch:=(emailmonitor.retained_article_binding(p_org,(p_filters->>'job_id')::uuid,
 (p_filters->>'item_id')::uuid,NULL,false)->>'batch_id')::uuid;
 END IF;
 v_human:=COALESCE(emailmonitor.human_work_tenant_allowed(p_org),false);
 FOR item IN SELECT a.batch_id,a.id,b.job_id FROM emailmonitor.author_email_associations a
 JOIN emailmonitor.association_batches b ON b.organization_id=a.organization_id AND b.id=a.batch_id
 LEFT JOIN emailmonitor.association_authors au ON au.organization_id=a.organization_id
 AND au.batch_id=a.batch_id AND au.id=a.author_id JOIN emailmonitor.association_candidates ca
 ON ca.organization_id=a.organization_id AND ca.batch_id=a.batch_id AND ca.id=a.candidate_id
 -- Addresses already in a file of this organization that was not revoked and did not fail.
 LEFT JOIN (SELECT DISTINCT earlier.comparison_key FROM emailmonitor.exports e
 JOIN emailmonitor.export_members em ON em.organization_id=e.organization_id AND em.export_id=e.id
 JOIN emailmonitor.author_email_associations ea ON ea.organization_id=em.organization_id
 AND ea.batch_id=em.batch_id AND ea.id=em.association_id
 JOIN emailmonitor.association_candidates earlier ON earlier.organization_id=ea.organization_id
 AND earlier.batch_id=ea.batch_id AND earlier.id=ea.candidate_id
 WHERE v_new AND e.organization_id=p_org AND e.state NOT IN ('revoked','failed')) known
 ON known.comparison_key=ca.comparison_key
 WHERE a.organization_id=p_org AND known.comparison_key IS NULL
 AND EXISTS(SELECT 1 FROM emailmonitor.article_observations o WHERE o.organization_id=p_org AND o.job_id=b.job_id AND o.article_url=b.article_url AND o.source_id=v_source
 AND (v_from IS NULL OR o.observed_at>=v_from) AND (v_to IS NULL OR o.observed_at<v_to))
 AND a.state<>'suppressed' AND p_filters->'states' ? a.state
 AND (p_filters->>'job_id' IS NULL OR b.job_id=(p_filters->>'job_id')::uuid OR EXISTS(
 SELECT 1 FROM emailmonitor.execution_items i WHERE i.organization_id=p_org
 AND i.job_id=(p_filters->>'job_id')::uuid AND i.batch_id=a.batch_id))
 AND (p_filters->>'item_id' IS NULL OR a.batch_id=selected_batch)
 AND (p_filters->>'paper_doi' IS NULL OR emailmonitor.retained_paper_batch_matches(p_org,a.batch_id,p_filters->>'paper_doi'))
 AND (p_filters->>'author_target'='all' OR (p_filters->>'author_target'='first' AND au.first_role)
 OR (p_filters->>'author_target'='corresponding' AND au.correspondence_role))
 AND (p_filters->>'query'='' OR strpos(lower(COALESCE(au.display_name,'')),lower(p_filters->>'query'))>0
 OR strpos(lower(ca.raw_address),lower(p_filters->>'query'))>0
 OR strpos(lower(COALESCE(b.snapshot->'preferred_metadata'->>'title','')),lower(p_filters->>'query'))>0)
 AND (p_after_batch IS NULL OR (a.batch_id,a.id)>(p_after_batch,p_after_association))
 ORDER BY a.batch_id,a.id LOOP
 -- association_visible in three parts: the caller (fenced above), the job, the batch.
 IF NOT jobs ? item.job_id::text THEN jobs:=jobs||jsonb_build_object(item.job_id::text,
 COALESCE(emailmonitor.privacy_job_allowed(p_org,item.job_id),false)); END IF;
 CONTINUE WHEN NOT (jobs->>item.job_id::text)::boolean;
 IF last_batch IS DISTINCT FROM item.batch_id THEN last_batch:=item.batch_id;
 last_current:=(v_human OR emailmonitor.service_batch_visible(p_org,item.batch_id))
 AND COALESCE(emailmonitor.association_batch_current(p_org,item.batch_id),false); END IF;
 CONTINUE WHEN NOT last_current;
 PERFORM emailmonitor.lock_association_batch(p_org,item.batch_id);
 PERFORM 1 FROM emailmonitor.author_email_associations WHERE organization_id=p_org AND batch_id=item.batch_id AND id=item.id FOR SHARE NOWAIT;
 IF EXISTS(SELECT 1 FROM emailmonitor.author_email_associations a WHERE a.organization_id=p_org
 AND a.batch_id=item.batch_id AND a.id=item.id AND a.state<>'suppressed' AND p_filters->'states' ? a.state)
 AND EXISTS(SELECT 1 FROM emailmonitor.association_batches b JOIN emailmonitor.article_observations o ON o.organization_id=b.organization_id AND o.job_id=b.job_id AND o.article_url=b.article_url WHERE b.organization_id=p_org AND b.id=item.batch_id AND o.source_id=v_source)
 AND (p_filters->>'paper_doi' IS NULL OR emailmonitor.retained_paper_batch_matches(p_org,item.batch_id,p_filters->>'paper_doi'))
 AND COALESCE(emailmonitor.association_batch_current(p_org,item.batch_id),false)
 THEN document:=emailmonitor.result_contact_row(p_org,item.batch_id,item.id);
 IF document IS NOT NULL THEN RETURN NEXT document; returned:=returned+1; EXIT WHEN returned>=p_limit; END IF; END IF;
 END LOOP;
 IF p_filters->>'item_id' IS NOT NULL AND (emailmonitor.retained_article_binding(p_org,
 (p_filters->>'job_id')::uuid,(p_filters->>'item_id')::uuid,NULL,false)->>'batch_id')::uuid
 IS DISTINCT FROM selected_batch THEN RAISE EXCEPTION 'RESULT_SCOPE_DENIED' USING ERRCODE='EM011'; END IF;
 PERFORM emailmonitor.results_fence(p_org,v_new,NULL,true,v_source);
END $$;

-- The preview and the export count and take the same contacts.
DO $$
DECLARE f regprocedure:='emailmonitor.exports_preview_pre_entitlement(uuid,jsonb)'::regprocedure; def text; pair text[];
 pairs text[][]:=ARRAY[
 ARRAY[E' IF COALESCE((p_request->>\'new_contacts_only\')::boolean,false) THEN\n SELECT jsonb_array_length(emailmonitor.export_new_only(p_org,COALESCE(jsonb_agg(document),\'[]\'::jsonb)))\n INTO contacts FROM emailmonitor.result_contacts(p_org,filters,NULL,NULL,2001) AS rows(document);\n ELSE SELECT count(*) INTO contacts FROM emailmonitor.result_contacts(p_org,filters,NULL,NULL,2001); END IF;',
 E' v_new:=COALESCE((p_request->>\'new_contacts_only\')::boolean,false);\n SELECT count(*) INTO contacts FROM emailmonitor.result_contacts(p_org,filters||CASE WHEN v_new THEN \'{"new_only":true}\'::jsonb ELSE \'{}\'::jsonb END,NULL,NULL,2001);\n IF v_new AND contacts>2000 THEN contacts:=2000; more:=true; END IF;'],
 ARRAY['outcomes integer:=0;','outcomes integer:=0; more boolean:=false; v_new boolean;'],
 ARRAY[$x$'contacts',contacts,$x$,$x$'contacts',contacts,'more_contacts',more,$x$]];
BEGIN
 def:=pg_get_functiondef(f);
 FOREACH pair SLICE 1 IN ARRAY pairs LOOP
  IF (length(def)-length(replace(def,pair[1],'')))/length(pair[1])<>1 THEN RAISE EXCEPTION 'EXACT_PREVIEW_ANCHOR_REQUIRED'; END IF;
  def:=replace(def,pair[1],pair[2]);
 END LOOP;
 EXECUTE def;
END $$;

DO $$
DECLARE f regprocedure:='emailmonitor.exports_create_pre_entitlement(uuid,uuid,text,jsonb,uuid)'::regprocedure; def text; pair text[];
 pairs text[][]:=ARRAY[
 ARRAY[E' SELECT COALESCE(jsonb_agg(document),\'[]\'::jsonb) INTO contacts FROM emailmonitor.result_contacts(p_org,filters,NULL,NULL,2001) AS rows(document);\n IF (p_request->>\'new_contacts_only\')::boolean THEN contacts:=emailmonitor.export_new_only(p_org,contacts); END IF;',
 E' IF COALESCE((p_request->>\'new_contacts_only\')::boolean,false) THEN\n -- A full file: 2,000 contacts or 4 MB of contact data. The rest stay new for the next file.\n SELECT COALESCE(jsonb_agg(document ORDER BY n) FILTER(WHERE fits),\'[]\'::jsonb),COALESCE(bool_or(NOT fits),false) INTO contacts,more FROM (\n SELECT document,n,n=1 OR (n<=2000 AND sum(octet_length(document::text)) OVER(ORDER BY n)<=4000000) fits\n FROM emailmonitor.result_contacts(p_org,filters||\'{"new_only":true}\'::jsonb,NULL,NULL,2001) WITH ORDINALITY AS rows(document,n)) sized;\n ELSE\n SELECT COALESCE(jsonb_agg(document ORDER BY n),\'[]\'::jsonb) INTO contacts FROM emailmonitor.result_contacts(p_org,filters,NULL,NULL,2001) WITH ORDINALITY AS rows(document,n);\n END IF;'],
 ARRAY[E'binding jsonb;\nBEGIN',E'binding jsonb; more boolean:=false;\nBEGIN'],
 ARRAY[$x$ IF p_request->>'layout'='research' THEN doc:=$x$,E' IF more THEN doc:=doc||jsonb_build_object(\'more_contacts\',true); END IF;\n IF p_request->>\'layout\'=\'research\' THEN doc:=']];
BEGIN
 def:=pg_get_functiondef(f);
 FOREACH pair SLICE 1 IN ARRAY pairs LOOP
  IF (length(def)-length(replace(def,pair[1],'')))/length(pair[1])<>1 THEN RAISE EXCEPTION 'EXACT_CREATE_ANCHOR_REQUIRED'; END IF;
  def:=replace(def,pair[1],pair[2]);
 END LOOP;
 EXECUTE def;
END $$;
DROP FUNCTION emailmonitor.export_new_only(uuid,jsonb);

DO $$
DECLARE f regprocedure:='emailmonitor.export_metadata_pre_entitlement(uuid,uuid)'::regprocedure; def text;
 a text:=$x$'contacts',jsonb_array_length(e.snapshot->'contacts'),$x$;
BEGIN
 def:=pg_get_functiondef(f);
 IF (length(def)-length(replace(def,a,'')))/length(a)<>1 THEN RAISE EXCEPTION 'EXACT_METADATA_ANCHOR_REQUIRED'; END IF;
 EXECUTE replace(def,a,a||$x$'more_contacts',COALESCE((e.snapshot->>'more_contacts')::boolean,false),$x$);
END $$;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0064_large_downloads' FROM public.alembic_version)
$$;

RESET ROLE;
