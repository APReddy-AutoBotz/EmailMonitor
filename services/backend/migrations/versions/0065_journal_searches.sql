-- Document 112: a search can be made for one of the company's own journals.
-- The journal is part of the job request (journal_id), so retries, saved searches and
-- scheduled runs keep it. Contacts, article outcomes and exports can be limited to it.
-- "New contacts only" and suppression stay company-wide.
SET ROLE emailmonitor_owner;

CREATE FUNCTION emailmonitor.guard_request_journal() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
BEGIN
 -- An archived journal is allowed: its saved searches and retries keep their journal.
 IF NEW.request ? 'journal_id' AND NOT EXISTS(SELECT 1 FROM emailmonitor.journals j
    WHERE j.organization_id=NEW.organization_id AND j.id::text=NEW.request->>'journal_id') THEN
   RAISE EXCEPTION 'REQUEST_JOURNAL_REQUIRED'; END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION emailmonitor.guard_request_journal() FROM PUBLIC,emailmonitor_authenticator;
CREATE TRIGGER job_journal_guard BEFORE INSERT ON emailmonitor.jobs
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_request_journal();
CREATE TRIGGER saved_search_journal_guard BEFORE INSERT ON emailmonitor.saved_searches
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_request_journal();
CREATE INDEX job_request_journal ON emailmonitor.jobs(organization_id,(request->>'journal_id'))
 WHERE request ? 'journal_id';

DO $$
DECLARE f regprocedure:='emailmonitor.result_filters_valid(jsonb)'::regprocedure; def text;
 a text:=$x$-'new_only'='{}'::jsonb$x$;
BEGIN
 def:=pg_get_functiondef(f);
 IF (length(def)-length(replace(def,a,'')))/length(a)<>1 THEN RAISE EXCEPTION 'EXACT_FILTER_ANCHOR_REQUIRED'; END IF;
 EXECUTE replace(def,a,$x$-'new_only'-'journal_id'='{}'::jsonb
 AND (NOT p_filters ? 'journal_id' OR (jsonb_typeof(p_filters->'journal_id')='string'
 AND p_filters->>'journal_id' ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'))$x$);
END $$;

DO $$
DECLARE f regprocedure:='emailmonitor.export_request_validate(jsonb)'::regprocedure; def text;
 a text:=$x$-'found_from'-'found_to'<>'{}'::jsonb$x$;
BEGIN
 -- The value itself is checked by result_filters_valid, which this function calls.
 def:=pg_get_functiondef(f);
 IF (length(def)-length(replace(def,a,'')))/length(a)<>1 THEN RAISE EXCEPTION 'EXACT_REQUEST_ANCHOR_REQUIRED'; END IF;
 EXECUTE replace(def,a,$x$-'found_from'-'found_to'-'journal_id'<>'{}'::jsonb$x$);
END $$;

DO $$
DECLARE f regprocedure:='emailmonitor.retained_export_filters(jsonb)'::regprocedure; def text;
 a text:=$x$ || CASE WHEN p_request->>'source_id' IS NOT NULL$x$;
BEGIN
 def:=pg_get_functiondef(f);
 IF (length(def)-length(replace(def,a,'')))/length(a)<>1 THEN RAISE EXCEPTION 'EXACT_EXPORT_FILTER_ANCHOR_REQUIRED'; END IF;
 EXECUTE replace(def,a,$x$ || CASE WHEN p_request->>'journal_id' IS NOT NULL THEN jsonb_build_object('journal_id',p_request->'journal_id') ELSE '{}'::jsonb END
$x$||a);
END $$;

-- A contact belongs to a journal when one of the journal's searches found it or, like
-- the job filter, reused it from an earlier search.
DO $$
DECLARE f regprocedure:='emailmonitor.result_contacts(uuid,jsonb,uuid,uuid,integer)'::regprocedure; def text;
 a text:=$x$ AND (p_filters->>'item_id' IS NULL OR a.batch_id=selected_batch)$x$;
BEGIN
 def:=pg_get_functiondef(f);
 IF (length(def)-length(replace(def,a,'')))/length(a)<>1 THEN RAISE EXCEPTION 'EXACT_CONTACTS_ANCHOR_REQUIRED'; END IF;
 EXECUTE replace(def,a,$x$ AND (p_filters->>'journal_id' IS NULL OR b.job_id IN (
 SELECT jj.id FROM emailmonitor.jobs jj WHERE jj.organization_id=p_org AND jj.request ? 'journal_id'
 AND jj.request->>'journal_id'=p_filters->>'journal_id') OR a.batch_id IN (
 SELECT i.batch_id FROM emailmonitor.jobs jj JOIN emailmonitor.execution_items i
 ON i.organization_id=jj.organization_id AND i.job_id=jj.id AND i.batch_id IS NOT NULL
 WHERE jj.organization_id=p_org AND jj.request ? 'journal_id'
 AND jj.request->>'journal_id'=p_filters->>'journal_id'))
$x$||a);
END $$;

DO $$
DECLARE f regprocedure:='emailmonitor.result_outcomes_filtered(uuid,jsonb,uuid,uuid,integer)'::regprocedure; def text; pair text[];
 pairs text[][]:=ARRAY[
 ARRAY[$x$ AND p_filters->>'paper_doi' IS NULL THEN$x$,$x$ AND p_filters->>'paper_doi' IS NULL AND p_filters->>'journal_id' IS NULL THEN$x$],
 ARRAY[$x$ AND (p_filters->>'item_id' IS NULL OR i.id=(p_filters->>'item_id')::uuid)$x$,
 $x$ AND (p_filters->>'item_id' IS NULL OR i.id=(p_filters->>'item_id')::uuid)
 AND (p_filters->>'journal_id' IS NULL OR i.job_id IN (SELECT jj.id FROM emailmonitor.jobs jj
 WHERE jj.organization_id=p_org AND jj.request ? 'journal_id' AND jj.request->>'journal_id'=p_filters->>'journal_id'))$x$]];
BEGIN
 def:=pg_get_functiondef(f);
 FOREACH pair SLICE 1 IN ARRAY pairs LOOP
  IF (length(def)-length(replace(def,pair[1],'')))/length(pair[1])<>1 THEN RAISE EXCEPTION 'EXACT_OUTCOMES_ANCHOR_REQUIRED'; END IF;
  def:=replace(def,pair[1],pair[2]);
 END LOOP;
 EXECUTE def;
END $$;

DO $$
DECLARE f regprocedure:='emailmonitor.export_metadata_pre_entitlement(uuid,uuid)'::regprocedure; def text;
 a text:=$x$'article_outcomes',jsonb_array_length(e.snapshot->'article_outcomes'),$x$;
BEGIN
 def:=pg_get_functiondef(f);
 IF (length(def)-length(replace(def,a,'')))/length(a)<>1 THEN RAISE EXCEPTION 'EXACT_METADATA_ANCHOR_REQUIRED'; END IF;
 EXECUTE replace(def,a,a||$x$'journal_id',e.request->'journal_id',$x$);
END $$;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0065_journal_searches' FROM public.alembic_version)
$$;

RESET ROLE;
