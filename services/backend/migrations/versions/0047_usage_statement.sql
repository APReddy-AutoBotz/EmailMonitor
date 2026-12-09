-- WP-7.2: the monthly usage statement, the counting basis for hosted monthly pricing
-- (document 15). One read-only function for the owner or an admin of the tenant in the
-- current session; it counts only, returns no content and changes nothing. Billing
-- itself (prices, invoices, payment) is not implemented.
SET ROLE emailmonitor_owner;

CREATE FUNCTION emailmonitor.usage_statement(p_org uuid, p_month date) RETURNS jsonb
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE start_at timestamptz;
 end_at timestamptz;
 v_period date := date_trunc('month', p_month)::date;
 result jsonb;
BEGIN
 IF NOT emailmonitor.tenant_allowed(p_org) THEN RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF emailmonitor.session_role(p_org) NOT IN ('owner','admin') THEN
   RAISE EXCEPTION 'BILLING_ROLE_REQUIRED'; END IF;
 start_at := v_period::timestamp AT TIME ZONE 'UTC';
 end_at := (v_period + interval '1 month')::timestamp AT TIME ZONE 'UTC';
 SELECT jsonb_build_object(
  'organization_id', p_org,
  'month', to_char(v_period, 'YYYY-MM'),
  'find_jobs_created', (SELECT count(*) FROM emailmonitor.jobs
     WHERE organization_id=p_org AND created_at>=start_at AND created_at<end_at),
  'resolution_units_settled', (SELECT count(*) FROM emailmonitor.resolution_accounts
     WHERE organization_id=p_org AND period=v_period AND state='settled'),
  'emails_sent', (SELECT count(*) FROM emailmonitor.campaign_recipients
     WHERE organization_id=p_org AND state='sent' AND sent_at>=start_at AND sent_at<end_at),
  'digests_sent', (SELECT count(*) FROM emailmonitor.digest_sends
     WHERE organization_id=p_org AND sent_at>=start_at AND sent_at<end_at),
  'inbound_messages', (SELECT count(*) FROM emailmonitor.inbound_messages
     WHERE organization_id=p_org AND stored_at>=start_at AND stored_at<end_at),
  'external_decisions', (SELECT count(*) FROM emailmonitor.reply_decisions
     WHERE organization_id=p_org AND provider<>'rules' AND decided_at>=start_at AND decided_at<end_at),
  'decision_input_tokens', (SELECT coalesce(sum(input_tokens),0) FROM emailmonitor.reply_decisions
     WHERE organization_id=p_org AND provider<>'rules' AND decided_at>=start_at AND decided_at<end_at),
  'decision_provider_cost', (SELECT coalesce(sum(cost),0) FROM emailmonitor.reply_decisions
     WHERE organization_id=p_org AND provider<>'rules' AND decided_at>=start_at AND decided_at<end_at),
  'active_mailboxes', (SELECT count(*) FROM emailmonitor.mailboxes
     WHERE organization_id=p_org AND state<>'disabled'),
  'active_members', (SELECT count(*) FROM emailmonitor.memberships
     WHERE organization_id=p_org AND status='active')
 ) INTO result;
 RETURN result;
END $$;
REVOKE ALL ON FUNCTION emailmonitor.usage_statement(uuid,date) FROM PUBLIC,emailmonitor_authenticator;
GRANT EXECUTE ON FUNCTION emailmonitor.usage_statement(uuid,date) TO emailmonitor_runtime;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0047_usage_statement' FROM public.alembic_version)
$$;

RESET ROLE;
