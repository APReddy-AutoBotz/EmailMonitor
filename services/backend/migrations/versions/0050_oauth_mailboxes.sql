-- WP-4.1 part 2 (NR-R02, NR-R03): OAuth sign-in for Microsoft 365 (Graph) and Gmail
-- mailboxes. Each tenant registers its own OAuth app per provider (D5, document 101):
-- the client ID is stored as text and the client secret sealed with the tenant's key,
-- never returned. A sign-in starts with a one-time state (stored only as a SHA-256
-- hash) and a sealed PKCE verifier, valid for 10 minutes, usable once and only by the
-- member who started it. The refresh token goes into mailbox_secrets, sealed like a
-- password. Rows here are never deleted.
SET ROLE emailmonitor_owner;

CREATE TABLE emailmonitor.oauth_clients (
 organization_id uuid NOT NULL,
 provider text NOT NULL CHECK(provider IN ('microsoft_graph','gmail')),
 client_id text NOT NULL CHECK(client_id ~ '^[A-Za-z0-9._-]{8,200}$'),
 directory text NOT NULL CHECK(directory ~ '^[a-z0-9][a-z0-9.-]{0,63}$'),
 key_version integer NOT NULL CHECK(key_version>=1),
 nonce bytea NOT NULL CHECK(length(nonce)=12),
 ciphertext bytea NOT NULL CHECK(length(ciphertext) BETWEEN 17 AND 4096),
 revision integer NOT NULL DEFAULT 1 CHECK(revision>=1),
 updated_by uuid NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(organization_id,provider),
 FOREIGN KEY(organization_id,updated_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 CHECK(provider='microsoft_graph' OR directory='common')
);

CREATE TABLE emailmonitor.oauth_states (
 organization_id uuid NOT NULL,
 state_hash bytea NOT NULL CHECK(length(state_hash)=32),
 mailbox_id uuid NOT NULL,
 key_version integer NOT NULL CHECK(key_version>=1),
 nonce bytea NOT NULL CHECK(length(nonce)=12),
 ciphertext bytea NOT NULL CHECK(length(ciphertext) BETWEEN 17 AND 512),
 created_by uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 expires_at timestamptz NOT NULL,
 used_at timestamptz,
 PRIMARY KEY(organization_id,state_hash),
 FOREIGN KEY(organization_id,mailbox_id) REFERENCES emailmonitor.mailboxes(organization_id,id),
 FOREIGN KEY(organization_id,created_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 CHECK(expires_at=created_at+interval '10 minutes'),
 CHECK(used_at IS NULL OR used_at>=created_at)
);
CREATE INDEX oauth_state_mailbox ON emailmonitor.oauth_states(organization_id,mailbox_id,created_at DESC);

CREATE FUNCTION emailmonitor.guard_oauth_client() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'OAUTH_CLIENT_IMMUTABLE'; END IF;
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF emailmonitor.session_role(NEW.organization_id) NOT IN ('owner','admin') THEN
   RAISE EXCEPTION 'MAILBOX_ROLE_REQUIRED'; END IF;
 IF NEW.updated_by<>actor OR NEW.updated_at<>now() THEN RAISE EXCEPTION 'OAUTH_ACTOR_REQUIRED'; END IF;
 IF TG_OP='INSERT' THEN
   IF NEW.revision<>1 THEN RAISE EXCEPTION 'OAUTH_REVISION'; END IF;
   RETURN NEW;
 END IF;
 IF (NEW.organization_id,NEW.provider) IS DISTINCT FROM (OLD.organization_id,OLD.provider) THEN
   RAISE EXCEPTION 'OAUTH_CLIENT_IMMUTABLE'; END IF;
 IF NEW.revision<>OLD.revision+1 THEN RAISE EXCEPTION 'OAUTH_REVISION'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER oauth_client_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.oauth_clients
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_oauth_client();

CREATE FUNCTION emailmonitor.guard_oauth_state() RETURNS trigger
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
CREATE TRIGGER oauth_state_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.oauth_states
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_oauth_state();

ALTER TABLE emailmonitor.oauth_clients ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.oauth_clients FORCE ROW LEVEL SECURITY;
CREATE POLICY oauth_client_owner ON emailmonitor.oauth_clients TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY oauth_client_tenant ON emailmonitor.oauth_clients TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)
   AND emailmonitor.session_role(organization_id) IN ('owner','admin'))
 WITH CHECK(emailmonitor.tenant_allowed(organization_id));
ALTER TABLE emailmonitor.oauth_states ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.oauth_states FORCE ROW LEVEL SECURITY;
CREATE POLICY oauth_state_owner ON emailmonitor.oauth_states TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY oauth_state_tenant ON emailmonitor.oauth_states TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)
   AND emailmonitor.session_role(organization_id) IN ('owner','admin'))
 WITH CHECK(emailmonitor.tenant_allowed(organization_id));
REVOKE ALL ON emailmonitor.oauth_clients, emailmonitor.oauth_states FROM PUBLIC,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.guard_oauth_client() FROM PUBLIC,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.guard_oauth_state() FROM PUBLIC,emailmonitor_authenticator;
GRANT SELECT,INSERT,UPDATE ON emailmonitor.oauth_clients, emailmonitor.oauth_states TO emailmonitor_runtime;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0050_oauth_mailboxes' FROM public.alembic_version)
$$;

RESET ROLE;
