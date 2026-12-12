-- The sending dispatcher (document 106, "Sender wiring"; owner go-live approval
-- 2026-12-12). Secret rows and OAuth apps stay visible to owner and admin sessions
-- alone (0041, 0050). Whoever may send for the tenant (an operator dispatching a
-- campaign, a manager or the scheduler sending the digest or an acknowledgement) gets
-- the sealed refresh token and the sealed app secret of a ready Microsoft 365 mailbox
-- through this function, and the application opens them with the deployment's key.
-- Nobody gets plain text from the database. IMAP/SMTP sending is not offered: SMTP
-- through the egress proxy has no approved host yet.
SET ROLE emailmonitor_owner;

CREATE FUNCTION emailmonitor.mailbox_sender_secret(p_org uuid, p_mailbox uuid)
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
    AND m.connector='microsoft_graph';
END $$;
REVOKE ALL ON FUNCTION emailmonitor.mailbox_sender_secret(uuid,uuid) FROM PUBLIC,emailmonitor_authenticator;
GRANT EXECUTE ON FUNCTION emailmonitor.mailbox_sender_secret(uuid,uuid) TO emailmonitor_runtime;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0060_mailbox_sender' FROM public.alembic_version)
$$;

RESET ROLE;
