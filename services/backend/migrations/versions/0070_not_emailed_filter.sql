-- Contacts nobody has emailed yet (document 122). The contacts list and downloads can
-- leave out every address that anyone in the company has already emailed, on any date.
SET ROLE emailmonitor_owner;

DO $$
DECLARE pair text[]; def text; f regprocedure;
 pairs text[][]:=ARRAY[
 ARRAY['emailmonitor.result_filters_valid(jsonb)',$x$-'new_only'-'journal_id'='{}'::jsonb$x$,
 $x$-'new_only'-'journal_id'-'not_emailed'='{}'::jsonb
 AND (NOT p_filters ? 'not_emailed' OR p_filters->'not_emailed'='true'::jsonb)$x$],
 -- The value itself is checked by result_filters_valid, which this function calls.
 ARRAY['emailmonitor.export_request_validate(jsonb)',$x$-'found_to'-'journal_id'<>'{}'::jsonb$x$,
 $x$-'found_to'-'journal_id'-'not_emailed'<>'{}'::jsonb$x$],
 ARRAY['emailmonitor.retained_export_filters(jsonb)',$x$ || CASE WHEN p_request->>'source_id' IS NOT NULL$x$,
 $x$ || CASE WHEN p_request ? 'not_emailed' THEN jsonb_build_object('not_emailed',p_request->'not_emailed') ELSE '{}'::jsonb END
 || CASE WHEN p_request->>'source_id' IS NOT NULL$x$],
 -- Campaigns keep an address in this same form.
 ARRAY['emailmonitor.result_contacts(uuid,jsonb,uuid,uuid,integer)',$x$ AND (p_filters->>'item_id' IS NULL OR a.batch_id=selected_batch)$x$,
 $x$ AND (NOT p_filters ? 'not_emailed' OR NOT EXISTS(SELECT 1 FROM emailmonitor.campaign_recipients cr
 WHERE cr.organization_id=p_org AND cr.state='sent'
 AND cr.address=lower(COALESCE(ca.normalized_address,ca.raw_address))))
 AND (p_filters->>'item_id' IS NULL OR a.batch_id=selected_batch)$x$]];
BEGIN
 FOREACH pair SLICE 1 IN ARRAY pairs LOOP
  f:=pair[1]::regprocedure; def:=pg_get_functiondef(f);
  IF (length(def)-length(replace(def,pair[2],'')))/length(pair[2])<>1 THEN
   RAISE EXCEPTION 'EXACT_NOT_EMAILED_ANCHOR_REQUIRED %',pair[1]; END IF;
  EXECUTE replace(def,pair[2],pair[3]);
 END LOOP;
END $$;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0070_not_emailed_filter' FROM public.alembic_version)
$$;

RESET ROLE;
