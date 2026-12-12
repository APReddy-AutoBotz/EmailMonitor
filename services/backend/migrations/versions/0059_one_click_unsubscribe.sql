-- Decision D6, part 2: HTTPS one-click unsubscribe (RFC 8058).
-- When the deployment has a public unsubscribe origin, each campaign message carries a
-- link with a random token. Only its SHA-256 is stored, in unsubscribe_links, which the
-- runtime may insert into (one row per message, its own tenant only) but never read.
-- Opening the link shows the sender's name; confirming it (or a mail provider's
-- one-click POST) calls emailmonitor.unsubscribe_by_link, which adds a 'one_click'
-- suppression for that tenant and address. guard_campaign (latest from 0058) is
-- restated to accept that suppression only with a matching link in the same
-- transaction. added_by is the member who approved the campaign that carried the link.
SET ROLE emailmonitor_owner;

ALTER TABLE emailmonitor.suppressions DROP CONSTRAINT suppressions_reason_check;
ALTER TABLE emailmonitor.suppressions ADD CONSTRAINT suppressions_reason_check
 CHECK(reason IN ('opt_out','bounce','complaint','manual','one_click'));

CREATE TABLE emailmonitor.unsubscribe_links (
 token_hash text PRIMARY KEY CHECK(token_hash ~ '^[0-9a-f]{64}$'),
 organization_id uuid NOT NULL REFERENCES emailmonitor.organizations(id),
 campaign_id uuid NOT NULL,
 address text NOT NULL CHECK(length(address) BETWEEN 3 AND 320 AND address=lower(address)),
 created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(organization_id,campaign_id,address)
   REFERENCES emailmonitor.campaign_recipients(organization_id,campaign_id,address)
);
CREATE FUNCTION emailmonitor.guard_unsubscribe_link() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'UNSUBSCRIBE_LINK_IMMUTABLE'; END IF;
 IF emailmonitor.publisher_host_actor() IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id)
    OR emailmonitor.session_role(NEW.organization_id) NOT IN ('owner','admin','operator') THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF NEW.created_at<>now() OR NOT EXISTS(SELECT 1 FROM emailmonitor.campaigns c
     WHERE c.organization_id=NEW.organization_id AND c.id=NEW.campaign_id AND c.state='approved') THEN
   RAISE EXCEPTION 'CAMPAIGN_NOT_APPROVED'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER unsubscribe_link_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.unsubscribe_links
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_unsubscribe_link();
REVOKE ALL ON FUNCTION emailmonitor.guard_unsubscribe_link() FROM PUBLIC;
ALTER TABLE emailmonitor.unsubscribe_links ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.unsubscribe_links FORCE ROW LEVEL SECURITY;
CREATE POLICY unsubscribe_link_owner ON emailmonitor.unsubscribe_links TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY unsubscribe_link_tenant ON emailmonitor.unsubscribe_links FOR INSERT TO emailmonitor_runtime
 WITH CHECK(emailmonitor.tenant_allowed(organization_id));
GRANT INSERT ON emailmonitor.unsubscribe_links TO emailmonitor_runtime;

-- The confirmation page: the sender's legal name for a known link, else NULL.
CREATE FUNCTION emailmonitor.unsubscribe_link_sender(p_hash text) RETURNS text
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT coalesce(p.legal_name,'the sender') FROM emailmonitor.unsubscribe_links u
 LEFT JOIN emailmonitor.sending_profiles p ON p.organization_id=u.organization_id
 WHERE u.token_hash=p_hash
$$;
-- The opt-out itself: true for a known link (again true if already suppressed).
CREATE FUNCTION emailmonitor.unsubscribe_by_link(p_hash text) RETURNS boolean
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE link record;
BEGIN
 SELECT u.organization_id,u.address,c.approved_by INTO link FROM emailmonitor.unsubscribe_links u
   JOIN emailmonitor.campaigns c ON c.organization_id=u.organization_id AND c.id=u.campaign_id
   WHERE u.token_hash=p_hash;
 IF NOT FOUND OR link.approved_by IS NULL THEN RETURN false; END IF;
 PERFORM set_config('emailmonitor.one_click_link',p_hash,true);
 INSERT INTO emailmonitor.suppressions(organization_id,address,reason,added_by)
   VALUES(link.organization_id,link.address,'one_click',link.approved_by) ON CONFLICT DO NOTHING;
 PERFORM set_config('emailmonitor.one_click_link','',true);
 RETURN true;
END $$;
REVOKE ALL ON FUNCTION emailmonitor.unsubscribe_link_sender(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION emailmonitor.unsubscribe_by_link(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION emailmonitor.unsubscribe_link_sender(text) TO emailmonitor_runtime;
GRANT EXECUTE ON FUNCTION emailmonitor.unsubscribe_by_link(text) TO emailmonitor_runtime;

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
 -- 0059: a one-click opt-out from an emailed link, recorded by
 -- emailmonitor.unsubscribe_by_link inside the same transaction as the link's check.
 -- (Nested: PL/pgSQL does not short-circuit, and only suppressions have a reason.)
 IF TG_TABLE_NAME='suppressions' AND TG_OP='INSERT' THEN
   IF NEW.reason='one_click' THEN
     IF NEW.added_at<>now() OR NOT EXISTS(SELECT 1 FROM emailmonitor.unsubscribe_links u
         WHERE u.token_hash=current_setting('emailmonitor.one_click_link',true)
         AND u.organization_id=NEW.organization_id AND u.address=NEW.address) THEN
       RAISE EXCEPTION 'ONE_CLICK_LINK_REQUIRED'; END IF;
     RETURN NEW;
   END IF;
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
 IF NEW.state='sent' AND NOT emailmonitor.may_receive(NEW.organization_id,NEW.address) THEN
   -- NR-R10: until the tenant's go-live, every send must be to a seed address.
   RAISE EXCEPTION 'SEED_ADDRESS_REQUIRED'; END IF;
 IF NEW.state='sent' AND EXISTS(SELECT 1 FROM emailmonitor.suppressions s
    WHERE s.organization_id=NEW.organization_id AND s.address=NEW.address) THEN
   RAISE EXCEPTION 'ADDRESS_SUPPRESSED'; END IF;
 NEW.row_version=OLD.row_version+1;
 RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0059_one_click_unsubscribe' FROM public.alembic_version)
$$;

RESET ROLE;
