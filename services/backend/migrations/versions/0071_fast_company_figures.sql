-- Figures for a large company (document 123). The rule that a member sees only their own
-- company's rows ran a check for every row; with 3 million emails a month's figures took
-- 36 seconds. The check is the same, but now runs once per query for the four tables
-- that grow with every email. Writing a row is checked as before.
SET ROLE emailmonitor_owner;

-- The session's company if this session may see it now, otherwise NULL, which matches no row.
CREATE FUNCTION emailmonitor.allowed_tenant() RETURNS uuid
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE chosen text:=current_setting('emailmonitor.organization_id',true);
BEGIN
 IF COALESCE(chosen,'') !~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' THEN RETURN NULL; END IF;
 IF COALESCE(emailmonitor.tenant_allowed(chosen::uuid),false) THEN RETURN chosen::uuid; END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION emailmonitor.allowed_tenant() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION emailmonitor.allowed_tenant() TO emailmonitor_runtime;

DO $$
DECLARE pair text[]; found integer;
BEGIN
 FOREACH pair SLICE 1 IN ARRAY ARRAY[
  ARRAY['campaign_recipients','campaign_recipient_tenant'],
  ARRAY['inbound_messages','inbound_message_tenant'],
  ARRAY['reply_decisions','reply_decision_tenant'],
  ARRAY['attention_items','attention_item_tenant']] LOOP
  SELECT count(*) INTO found FROM pg_policies WHERE schemaname='emailmonitor' AND tablename=pair[1]
   AND policyname=pair[2] AND cmd='ALL' AND roles='{emailmonitor_runtime}'
   AND qual='emailmonitor.tenant_allowed(organization_id)' AND with_check=qual;
  IF found<>1 THEN RAISE EXCEPTION 'EXACT_TENANT_POLICY_REQUIRED %',pair[1]; END IF;
  EXECUTE format('ALTER POLICY %I ON emailmonitor.%I USING(organization_id=(SELECT emailmonitor.allowed_tenant()))',
   pair[2],pair[1]);
 END LOOP;
END $$;

-- The figures read only these columns, so they no longer visit the table.
DROP INDEX emailmonitor.campaign_recipient_sent;
CREATE INDEX campaign_recipient_sent ON emailmonitor.campaign_recipients(organization_id,sent_at)
 INCLUDE (campaign_id,sent_by) WHERE state='sent';

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0071_fast_company_figures' FROM public.alembic_version)
$$;

RESET ROLE;
