-- Refresh tokens that a provider rotates (document 106, "Sender wiring", known limit).
-- Microsoft may return a new refresh token with each refresh, and the old one then
-- expires on its own schedule. Until now the dispatcher dropped the new token, so the
-- owner had to sign the mailbox in again before the first one expired.
--
-- Whoever may send for the tenant (0060) may now store the newer token, sealed by the
-- application with the tenant's key, through one SECURITY DEFINER function. Nobody
-- reads this table directly: the effective token is the newest rotation made on top of
-- the mailbox's current secret row (same row_version), else the secret row itself.
-- When an owner or admin signs the mailbox in again, the secret row's row_version
-- changes and every older rotation stops counting. Rows are insert-only.
SET ROLE emailmonitor_owner;

CREATE TABLE emailmonitor.mailbox_token_rotations (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 organization_id uuid NOT NULL,
 mailbox_id uuid NOT NULL,
 base_row_version bigint NOT NULL CHECK(base_row_version>=1),
 key_version integer NOT NULL CHECK(key_version>=1),
 nonce bytea NOT NULL CHECK(length(nonce)=12),
 ciphertext bytea NOT NULL CHECK(length(ciphertext) BETWEEN 17 AND 16384),
 created_by uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(organization_id,mailbox_id) REFERENCES emailmonitor.mailboxes(organization_id,id),
 FOREIGN KEY(organization_id,created_by) REFERENCES emailmonitor.memberships(organization_id,identity_id)
);
CREATE INDEX mailbox_token_rotations_current
 ON emailmonitor.mailbox_token_rotations(organization_id,mailbox_id,base_row_version,id DESC);

CREATE FUNCTION emailmonitor.guard_mailbox_token_rotation() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
BEGIN
 RAISE EXCEPTION 'MAILBOX_TOKEN_ROTATION_IMMUTABLE';
END $$;
CREATE TRIGGER mailbox_token_rotation_guard BEFORE UPDATE OR DELETE
 ON emailmonitor.mailbox_token_rotations
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_mailbox_token_rotation();

ALTER TABLE emailmonitor.mailbox_token_rotations ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.mailbox_token_rotations FORCE ROW LEVEL SECURITY;
CREATE POLICY mailbox_token_rotation_owner ON emailmonitor.mailbox_token_rotations
 TO emailmonitor_owner USING(true) WITH CHECK(true);
-- No runtime policy and no grant: the runtime reaches rows only through the functions.
REVOKE ALL ON emailmonitor.mailbox_token_rotations FROM PUBLIC,emailmonitor_authenticator,emailmonitor_runtime;

-- The sender's view now also names the secret row's version, so that a rotation can be
-- stored on top of exactly the token that was used.
DROP FUNCTION emailmonitor.mailbox_sender_secret(uuid,uuid);
CREATE FUNCTION emailmonitor.mailbox_sender_secret(p_org uuid, p_mailbox uuid)
 RETURNS TABLE(connector text, address text, key_version integer, nonce bytea, ciphertext bytea,
   client_id text, directory text, client_key_version integer, client_nonce bytea,
   client_ciphertext bytea, secret_row_version bigint)
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
BEGIN
 IF emailmonitor.publisher_host_actor() IS NULL OR NOT emailmonitor.tenant_allowed(p_org) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF emailmonitor.session_role(p_org) NOT IN ('owner','admin','operator','manager','scheduler') THEN
   RAISE EXCEPTION 'SENDER_ROLE_REQUIRED'; END IF;
 RETURN QUERY SELECT m.connector::text,m.address::text,
   COALESCE(r.key_version,s.key_version)::integer,COALESCE(r.nonce,s.nonce),
   COALESCE(r.ciphertext,s.ciphertext),
   o.client_id::text,o.directory::text,o.key_version::integer,o.nonce,o.ciphertext,
   s.row_version::bigint
  FROM emailmonitor.mailboxes m
  JOIN emailmonitor.mailbox_secrets s ON s.organization_id=m.organization_id AND s.mailbox_id=m.id
  JOIN emailmonitor.oauth_clients o ON o.organization_id=m.organization_id AND o.provider=m.connector
  LEFT JOIN LATERAL (SELECT x.key_version,x.nonce,x.ciphertext
     FROM emailmonitor.mailbox_token_rotations x
     WHERE x.organization_id=s.organization_id AND x.mailbox_id=s.mailbox_id
       AND x.base_row_version=s.row_version
     ORDER BY x.id DESC LIMIT 1) r ON true
  WHERE m.organization_id=p_org AND m.id=p_mailbox AND m.state='ready'
    AND m.connector IN ('microsoft_graph','gmail');
END $$;
REVOKE ALL ON FUNCTION emailmonitor.mailbox_sender_secret(uuid,uuid) FROM PUBLIC,emailmonitor_authenticator;
GRANT EXECUTE ON FUNCTION emailmonitor.mailbox_sender_secret(uuid,uuid) TO emailmonitor_runtime;

-- The newest sealed token for an OAuth mailbox that is not disabled, for the setup
-- check (owner and admin) as well as senders. Sealed material only.
CREATE FUNCTION emailmonitor.mailbox_oauth_secret(p_org uuid, p_mailbox uuid)
 RETURNS TABLE(key_version integer, nonce bytea, ciphertext bytea, secret_row_version bigint)
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
BEGIN
 IF emailmonitor.publisher_host_actor() IS NULL OR NOT emailmonitor.tenant_allowed(p_org) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF emailmonitor.session_role(p_org) NOT IN ('owner','admin','operator','manager','scheduler') THEN
   RAISE EXCEPTION 'SENDER_ROLE_REQUIRED'; END IF;
 RETURN QUERY SELECT COALESCE(r.key_version,s.key_version)::integer,COALESCE(r.nonce,s.nonce),
   COALESCE(r.ciphertext,s.ciphertext),s.row_version::bigint
  FROM emailmonitor.mailboxes m
  JOIN emailmonitor.mailbox_secrets s ON s.organization_id=m.organization_id AND s.mailbox_id=m.id
  LEFT JOIN LATERAL (SELECT x.key_version,x.nonce,x.ciphertext
     FROM emailmonitor.mailbox_token_rotations x
     WHERE x.organization_id=s.organization_id AND x.mailbox_id=s.mailbox_id
       AND x.base_row_version=s.row_version
     ORDER BY x.id DESC LIMIT 1) r ON true
  WHERE m.organization_id=p_org AND m.id=p_mailbox AND m.state<>'disabled'
    AND m.connector IN ('microsoft_graph','gmail');
END $$;
REVOKE ALL ON FUNCTION emailmonitor.mailbox_oauth_secret(uuid,uuid) FROM PUBLIC,emailmonitor_authenticator;
GRANT EXECUTE ON FUNCTION emailmonitor.mailbox_oauth_secret(uuid,uuid) TO emailmonitor_runtime;

-- Store a rotated token, sealed by the application, on top of the secret row version
-- that was used. Refused once the mailbox was signed in again (a newer row version) or
-- disabled. Returns false, storing nothing, when the base version is no longer current.
CREATE FUNCTION emailmonitor.store_rotated_refresh_token(p_org uuid, p_mailbox uuid,
   p_base_row_version bigint, p_key_version integer, p_nonce bytea, p_ciphertext bytea)
 RETURNS boolean
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
BEGIN
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(p_org) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF emailmonitor.session_role(p_org) NOT IN ('owner','admin','operator','manager','scheduler') THEN
   RAISE EXCEPTION 'SENDER_ROLE_REQUIRED'; END IF;
 IF NOT EXISTS(SELECT 1 FROM emailmonitor.mailboxes m WHERE m.organization_id=p_org
     AND m.id=p_mailbox AND m.state<>'disabled' AND m.connector IN ('microsoft_graph','gmail')) THEN
   RAISE EXCEPTION 'OAUTH_MAILBOX_REQUIRED'; END IF;
 -- Lock the secret row so a concurrent sign-in either lands first or waits.
 PERFORM 1 FROM emailmonitor.mailbox_secrets s
  WHERE s.organization_id=p_org AND s.mailbox_id=p_mailbox AND s.row_version=p_base_row_version
  FOR SHARE;
 IF NOT FOUND THEN RETURN false; END IF;
 INSERT INTO emailmonitor.mailbox_token_rotations(organization_id,mailbox_id,base_row_version,
   key_version,nonce,ciphertext,created_by)
  VALUES(p_org,p_mailbox,p_base_row_version,p_key_version,p_nonce,p_ciphertext,actor);
 RETURN true;
END $$;
REVOKE ALL ON FUNCTION emailmonitor.store_rotated_refresh_token(uuid,uuid,bigint,integer,bytea,bytea)
 FROM PUBLIC,emailmonitor_authenticator;
GRANT EXECUTE ON FUNCTION emailmonitor.store_rotated_refresh_token(uuid,uuid,bigint,integer,bytea,bytea)
 TO emailmonitor_runtime;
REVOKE ALL ON FUNCTION emailmonitor.guard_mailbox_token_rotation() FROM PUBLIC,emailmonitor_authenticator;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0062_rotated_refresh_tokens' FROM public.alembic_version)
$$;

RESET ROLE;
