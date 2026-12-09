-- Document 98 work package 3 (owner decision L2, 2026-12-09): a live article attempt
-- that runs the landing-page step may hold its execution lease for 180 s instead of
-- 120 s. Only the bound changes: each function is re-created from its current
-- definition with the one occurrence of the 120 s bound replaced, and refused if
-- that bound is not found exactly once. Ownership, SECURITY DEFINER, search_path and
-- grants are kept by CREATE OR REPLACE.
SET ROLE emailmonitor_owner;

DO $$
DECLARE f regprocedure; def text; old text:='p_seconds NOT BETWEEN 1 AND 120';
BEGIN
 FOREACH f IN ARRAY ARRAY[
   'emailmonitor.execution_claim(uuid,uuid,uuid,uuid,uuid,integer,bigint)'::regprocedure,
   'emailmonitor.execution_claim_pre_admission(uuid,uuid,uuid,uuid,uuid,integer,bigint)'::regprocedure,
   'emailmonitor.admission_try(uuid,uuid,uuid,text,bigint,uuid,integer)'::regprocedure]
 LOOP
   def:=pg_get_functiondef(f);
   IF (length(def)-length(replace(def,old,'')))/length(old)<>1 THEN
     RAISE EXCEPTION 'EXACT_LEASE_BOUND_REQUIRED';
   END IF;
   EXECUTE replace(def,old,'p_seconds NOT BETWEEN 1 AND 180');
 END LOOP;
END $$;

-- The live worker reads its own tenant's approved publisher hosts before each
-- landing-page step, so a revocation applies to the next article. Read only, only
-- approved rows, only under the tenant's own worker delegation.
CREATE POLICY publisher_host_service_read ON emailmonitor.publisher_host_approvals
 FOR SELECT TO emailmonitor_worker
 USING(emailmonitor.service_selected(organization_id) AND state='approved');
GRANT SELECT(organization_id,host,state) ON emailmonitor.publisher_host_approvals
 TO emailmonitor_worker;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0034_live_page_lease' FROM public.alembic_version)
$$;

RESET ROLE;
