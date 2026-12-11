-- Document 109 (decision R1): a Manager role. A manager reads like every member, approves
-- a draft campaign (NR-R06) without changing anything else in it, sets up and sends the
-- manager digest (NR-M11) and its schedule, and reads the usage statement. A manager
-- cannot prepare or dispatch campaigns, manage members, mailboxes or their secrets,
-- choose the decision provider, work the attention queue or export.
SET ROLE emailmonitor_owner;

-- guard_campaign below is the 0051 definition with 0055's warm_up kept among the values
-- fixed at approval, plus the manager branch.

ALTER TABLE emailmonitor.memberships DROP CONSTRAINT memberships_role_check;
ALTER TABLE emailmonitor.memberships ADD CONSTRAINT memberships_role_check
 CHECK (role IN ('owner','admin','data_steward','operator','manager','reviewer','viewer','scheduler'));

CREATE OR REPLACE FUNCTION emailmonitor.guard_campaign() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
 org uuid;
 role text;
 parent text;
BEGIN
 IF TG_OP='DELETE' THEN
   IF TG_TABLE_NAME<>'seed_addresses' THEN RAISE EXCEPTION 'CAMPAIGN_DELETE_DENIED'; END IF;
   org := OLD.organization_id;
 ELSE
   org := NEW.organization_id;
 END IF;
 role := emailmonitor.session_role(org);
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(org) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF TG_TABLE_NAME='seed_addresses' THEN
   -- Only the owner decides who may receive test messages before go-live.
   IF role<>'owner' THEN RAISE EXCEPTION 'SEED_OWNER_REQUIRED'; END IF;
   IF TG_OP='UPDATE' THEN RAISE EXCEPTION 'CAMPAIGN_IMMUTABLE'; END IF;
   IF TG_OP='DELETE' THEN RETURN OLD; END IF;
   IF NEW.added_by<>actor OR NEW.added_at<>now() THEN RAISE EXCEPTION 'CAMPAIGN_INSERT_REQUIRED'; END IF;
   RETURN NEW;
 END IF;

 -- A manager (0057) may only approve a draft campaign, changing nothing else.
 IF role='manager' THEN
   IF TG_TABLE_NAME<>'campaigns' OR TG_OP<>'UPDATE' THEN RAISE EXCEPTION 'CAMPAIGN_ROLE_REQUIRED'; END IF;
   IF OLD.state<>'draft' OR NEW.state<>'approved'
      OR (to_jsonb(NEW)-'state'-'approved_by'-'approved_at'-'row_version')
         IS DISTINCT FROM (to_jsonb(OLD)-'state'-'approved_by'-'approved_at'-'row_version') THEN
     RAISE EXCEPTION 'CAMPAIGN_ROLE_REQUIRED'; END IF;
 -- The scheduler (0051) may only add a suppression: a failed bounce or an opt-out.
 ELSIF role NOT IN ('owner','admin','operator') AND NOT (role='scheduler'
    AND TG_TABLE_NAME='suppressions' AND TG_OP='INSERT') THEN
   RAISE EXCEPTION 'CAMPAIGN_ROLE_REQUIRED'; END IF;
 IF TG_TABLE_NAME='suppressions' THEN
   IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'CAMPAIGN_IMMUTABLE'; END IF;
   IF NEW.added_by<>actor OR NEW.added_at<>now() THEN RAISE EXCEPTION 'CAMPAIGN_INSERT_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF TG_TABLE_NAME='campaigns' THEN
   IF TG_OP='INSERT' THEN
     IF NEW.state<>'draft' OR NEW.created_by<>actor OR NEW.created_at<>now() OR NEW.row_version<>1
        OR NEW.approved_by IS NOT NULL THEN RAISE EXCEPTION 'CAMPAIGN_INSERT_REQUIRED'; END IF;
     RETURN NEW;
   END IF;
   IF (NEW.id,NEW.organization_id,NEW.created_by,NEW.created_at) IS DISTINCT FROM
      (OLD.id,OLD.organization_id,OLD.created_by,OLD.created_at) THEN RAISE EXCEPTION 'CAMPAIGN_IMMUTABLE'; END IF;
   IF OLD.state IN ('completed','cancelled') THEN RAISE EXCEPTION 'CAMPAIGN_CLOSED'; END IF;
   IF OLD.state<>'draft' AND (NEW.name,NEW.template_id,NEW.template_version,NEW.mailbox_id,NEW.daily_cap,
      NEW.min_gap_seconds,NEW.window_start,NEW.window_end,NEW.time_zone,NEW.unsubscribe_url,NEW.warm_up,NEW.approved_by,
      NEW.approved_at) IS DISTINCT FROM (OLD.name,OLD.template_id,OLD.template_version,OLD.mailbox_id,
      OLD.daily_cap,OLD.min_gap_seconds,OLD.window_start,OLD.window_end,OLD.time_zone,OLD.unsubscribe_url,OLD.warm_up,
      OLD.approved_by,OLD.approved_at) THEN RAISE EXCEPTION 'CAMPAIGN_APPROVED_IMMUTABLE'; END IF;
   IF NEW.state<>OLD.state THEN
     IF NOT ((OLD.state,NEW.state) IN (('draft','approved'),('approved','paused'),('paused','approved'),
        ('approved','completed'),('draft','cancelled'),('approved','cancelled'),('paused','cancelled'))) THEN
       RAISE EXCEPTION 'CAMPAIGN_TRANSITION_DENIED'; END IF;
     IF OLD.state='draft' AND NEW.state='approved' THEN
       IF role NOT IN ('owner','admin','manager') THEN RAISE EXCEPTION 'CAMPAIGN_APPROVER_REQUIRED'; END IF;
       IF NEW.approved_by IS DISTINCT FROM actor OR NEW.approved_at IS DISTINCT FROM now() THEN
         RAISE EXCEPTION 'CAMPAIGN_APPROVAL_REQUIRED'; END IF;
       IF NOT EXISTS(SELECT 1 FROM emailmonitor.campaign_recipients r WHERE r.organization_id=NEW.organization_id
          AND r.campaign_id=NEW.id) THEN RAISE EXCEPTION 'CAMPAIGN_RECIPIENTS_REQUIRED'; END IF;
     END IF;
   ELSIF OLD.state='draft' AND (NEW.approved_by IS NOT NULL OR NEW.approved_at IS NOT NULL) THEN
     RAISE EXCEPTION 'CAMPAIGN_APPROVAL_REQUIRED';
   END IF;
   NEW.row_version=OLD.row_version+1;
   RETURN NEW;
 END IF;
 -- campaign_recipients
 SELECT state INTO parent FROM emailmonitor.campaigns c
  WHERE c.organization_id=NEW.organization_id AND c.id=NEW.campaign_id FOR SHARE;
 IF TG_OP='INSERT' THEN
   IF parent IS DISTINCT FROM 'draft' OR NEW.state<>'pending' OR NEW.row_version<>1 THEN
     RAISE EXCEPTION 'CAMPAIGN_RECIPIENT_INSERT_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF (NEW.organization_id,NEW.campaign_id,NEW.association_id,NEW.batch_id,NEW.address) IS DISTINCT FROM
    (OLD.organization_id,OLD.campaign_id,OLD.association_id,OLD.batch_id,OLD.address) THEN
   RAISE EXCEPTION 'CAMPAIGN_IMMUTABLE'; END IF;
 IF OLD.state<>'pending' THEN RAISE EXCEPTION 'CAMPAIGN_RECIPIENT_FINAL'; END IF;
 IF NEW.state<>'pending' AND parent<>'approved' THEN RAISE EXCEPTION 'CAMPAIGN_NOT_APPROVED'; END IF;
 IF NEW.state='sent' AND NOT EXISTS(SELECT 1 FROM emailmonitor.seed_addresses s
    WHERE s.organization_id=NEW.organization_id AND s.address=NEW.address) THEN
   -- NR-R10: no go-live switch exists yet, so every send must be to a seed address.
   RAISE EXCEPTION 'SEED_ADDRESS_REQUIRED'; END IF;
 IF NEW.state='sent' AND EXISTS(SELECT 1 FROM emailmonitor.suppressions s
    WHERE s.organization_id=NEW.organization_id AND s.address=NEW.address) THEN
   RAISE EXCEPTION 'ADDRESS_SUPPRESSED'; END IF;
 NEW.row_version=OLD.row_version+1;
 RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION emailmonitor.guard_manager_digest() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
 role text;
 address text;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'DIGEST_RECORD_IMMUTABLE'; END IF;
 role := emailmonitor.session_role(NEW.organization_id);
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF TG_TABLE_NAME='digest_sends' THEN
   -- The scheduler records a send exactly as a manager's "send now" does.
   IF role NOT IN ('owner','admin','manager','scheduler') THEN RAISE EXCEPTION 'DIGEST_ROLE_REQUIRED'; END IF;
   IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'DIGEST_RECORD_IMMUTABLE'; END IF;
   IF NEW.sent_by<>actor OR NEW.sent_at<>now() THEN RAISE EXCEPTION 'DIGEST_ACTOR_REQUIRED'; END IF;
   IF NOT EXISTS(SELECT 1 FROM emailmonitor.seed_addresses s
       WHERE s.organization_id=NEW.organization_id AND s.address=NEW.recipient) THEN
     RAISE EXCEPTION 'DIGEST_RECIPIENT_NOT_SEED'; END IF;
   IF role='scheduler' AND NOT EXISTS(SELECT 1 FROM emailmonitor.digest_settings d
       WHERE d.organization_id=NEW.organization_id AND d.enabled
         AND NEW.recipient=ANY(d.recipients)) THEN
     RAISE EXCEPTION 'DIGEST_SCHEDULE_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF role NOT IN ('owner','admin','manager') THEN RAISE EXCEPTION 'DIGEST_ROLE_REQUIRED'; END IF;
 IF NEW.updated_by<>actor OR NEW.updated_at<>now() THEN RAISE EXCEPTION 'DIGEST_ACTOR_REQUIRED'; END IF;
 IF TG_OP='INSERT' THEN
   IF NEW.revision<>1 THEN RAISE EXCEPTION 'DIGEST_REVISION'; END IF;
 ELSIF NEW.organization_id<>OLD.organization_id OR NEW.revision<>OLD.revision+1 THEN
   RAISE EXCEPTION 'DIGEST_REVISION';
 END IF;
 FOREACH address IN ARRAY NEW.recipients LOOP
   IF address IS NULL OR address<>lower(address) OR length(address) NOT BETWEEN 3 AND 320
      OR address !~ '^[^@\s]+@[^@\s]+\.[^@\s]+$' THEN RAISE EXCEPTION 'DIGEST_RECIPIENT_INVALID'; END IF;
 END LOOP;
 RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION emailmonitor.guard_schedule() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
 role text;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'SCHEDULE_IMMUTABLE'; END IF;
 role := emailmonitor.session_role(NEW.organization_id);
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF TG_OP='INSERT' THEN
   IF role NOT IN ('owner','admin') AND NOT (role='manager' AND NEW.kind='digest') THEN
     RAISE EXCEPTION 'SCHEDULE_ROLE_REQUIRED'; END IF;
   IF NEW.created_by<>actor OR NEW.updated_by<>actor OR NEW.created_at<>now() OR NEW.updated_at<>now()
      OR NEW.revision<>1 OR NEW.last_run_at IS NOT NULL OR NEW.last_outcome IS NOT NULL THEN
     RAISE EXCEPTION 'SCHEDULE_INSERT_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF (NEW.organization_id,NEW.id,NEW.kind,NEW.mailbox_id,NEW.created_by,NEW.created_at) IS DISTINCT FROM
    (OLD.organization_id,OLD.id,OLD.kind,OLD.mailbox_id,OLD.created_by,OLD.created_at) THEN
   RAISE EXCEPTION 'SCHEDULE_IMMUTABLE'; END IF;
 IF role='scheduler' THEN
   -- The scheduler records a run of an enabled schedule; it never changes the settings.
   IF NOT OLD.enabled OR (NEW.every,NEW.enabled,NEW.revision,NEW.updated_by,NEW.updated_at) IS DISTINCT FROM
      (OLD.every,OLD.enabled,OLD.revision,OLD.updated_by,OLD.updated_at) THEN
     RAISE EXCEPTION 'SCHEDULE_SETTINGS_ROLE_REQUIRED'; END IF;
   IF NEW.last_run_at IS DISTINCT FROM OLD.last_run_at AND NEW.last_run_at<>now() THEN
     RAISE EXCEPTION 'SCHEDULE_RUN_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF role NOT IN ('owner','admin') AND NOT (role='manager' AND NEW.kind='digest') THEN
     RAISE EXCEPTION 'SCHEDULE_ROLE_REQUIRED'; END IF;
 IF NEW.updated_by<>actor OR NEW.updated_at<>now() OR NEW.revision<>OLD.revision+1
    OR (NEW.last_run_at,NEW.last_outcome) IS DISTINCT FROM (OLD.last_run_at,OLD.last_outcome) THEN
   RAISE EXCEPTION 'SCHEDULE_UPDATE_REQUIRED'; END IF;
 RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION emailmonitor.usage_statement(p_org uuid, p_month date) RETURNS jsonb
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE start_at timestamptz;
 end_at timestamptz;
 v_period date := date_trunc('month', p_month)::date;
 result jsonb;
BEGIN
 IF NOT emailmonitor.tenant_allowed(p_org) THEN RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF emailmonitor.session_role(p_org) NOT IN ('owner','admin','manager') THEN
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

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0057_manager_role' FROM public.alembic_version)
$$;

RESET ROLE;
