-- Gmail mailboxes (owner decision D5, option A, 2026-12-12; document 101). Each
-- publisher registers its own Google app, stored like the Microsoft one: client ID as
-- text, secret sealed with the tenant's key. Gmail mailboxes may now start a sign-in
-- and, once ready, send through the dispatcher. They are never read: the app asks for
-- gmail.send and openid email only, not a restricted Gmail scope.
SET ROLE emailmonitor_owner;

ALTER TABLE emailmonitor.oauth_clients DROP CONSTRAINT oauth_clients_provider_check;
ALTER TABLE emailmonitor.oauth_clients ADD CONSTRAINT oauth_clients_provider_check
 CHECK(provider IN ('microsoft_graph','gmail'));

CREATE OR REPLACE FUNCTION emailmonitor.guard_oauth_state() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'OAUTH_STATE_IMMUTABLE'; END IF;
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF emailmonitor.session_role(NEW.organization_id) NOT IN ('owner','admin') THEN
   RAISE EXCEPTION 'MAILBOX_ROLE_REQUIRED'; END IF;
 IF TG_OP='INSERT' THEN
   IF NEW.created_by<>actor OR NEW.created_at<>now() OR NEW.used_at IS NOT NULL THEN
     RAISE EXCEPTION 'OAUTH_STATE_INSERT_REQUIRED'; END IF;
   IF NOT EXISTS(SELECT 1 FROM emailmonitor.mailboxes m WHERE m.organization_id=NEW.organization_id
       AND m.id=NEW.mailbox_id AND m.connector IN ('microsoft_graph','gmail') AND m.state<>'disabled') THEN
     RAISE EXCEPTION 'OAUTH_MAILBOX_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 -- The only change: marking an unused, unexpired state used, by the member who made it.
 IF (NEW.organization_id,NEW.state_hash,NEW.mailbox_id,NEW.key_version,NEW.nonce,NEW.ciphertext,
     NEW.created_by,NEW.created_at,NEW.expires_at) IS DISTINCT FROM
    (OLD.organization_id,OLD.state_hash,OLD.mailbox_id,OLD.key_version,OLD.nonce,OLD.ciphertext,
     OLD.created_by,OLD.created_at,OLD.expires_at)
    OR OLD.used_at IS NOT NULL OR NEW.used_at IS DISTINCT FROM now()
    OR OLD.created_by<>actor OR OLD.expires_at<now() THEN
   RAISE EXCEPTION 'OAUTH_STATE_IMMUTABLE'; END IF;
 RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION emailmonitor.mailbox_sender_secret(p_org uuid, p_mailbox uuid)
 RETURNS TABLE(connector text, address text, key_version integer, nonce bytea, ciphertext bytea,
   client_id text, directory text, client_key_version integer, client_nonce bytea,
   client_ciphertext bytea)
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
BEGIN
 IF emailmonitor.publisher_host_actor() IS NULL OR NOT emailmonitor.tenant_allowed(p_org) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF emailmonitor.session_role(p_org) NOT IN ('owner','admin','operator','manager','scheduler') THEN
   RAISE EXCEPTION 'SENDER_ROLE_REQUIRED'; END IF;
 RETURN QUERY SELECT m.connector::text,m.address::text,s.key_version::integer,s.nonce,s.ciphertext,
   o.client_id::text,o.directory::text,o.key_version::integer,o.nonce,o.ciphertext
  FROM emailmonitor.mailboxes m
  JOIN emailmonitor.mailbox_secrets s ON s.organization_id=m.organization_id AND s.mailbox_id=m.id
  JOIN emailmonitor.oauth_clients o ON o.organization_id=m.organization_id AND o.provider=m.connector
  WHERE m.organization_id=p_org AND m.id=p_mailbox AND m.state='ready'
    AND m.connector IN ('microsoft_graph','gmail');
END $$;
REVOKE ALL ON FUNCTION emailmonitor.guard_oauth_state() FROM PUBLIC,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.mailbox_sender_secret(uuid,uuid) FROM PUBLIC,emailmonitor_authenticator;
GRANT EXECUTE ON FUNCTION emailmonitor.mailbox_sender_secret(uuid,uuid) TO emailmonitor_runtime;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0061_gmail_mailboxes' FROM public.alembic_version)
$$;

RESET ROLE;
