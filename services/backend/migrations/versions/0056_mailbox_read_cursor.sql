-- WP-5.1 (NR-M01): where the IMAP reader last read each mailbox up to. The reader
-- remembers the folder's UIDVALIDITY and the highest UID it handed to the message
-- store, so the next check asks only for newer messages. The cursor moves in the same
-- transaction that stores the messages, so a failed check reads them again; the
-- store keeps each Message-ID once. No message content is kept here.
SET ROLE emailmonitor_owner;

CREATE TABLE emailmonitor.mailbox_read_cursors (
 organization_id uuid NOT NULL,
 mailbox_id uuid NOT NULL,
 folder text NOT NULL CHECK(folder='INBOX'),
 uid_validity bigint NOT NULL CHECK(uid_validity BETWEEN 1 AND 4294967295),
 last_uid bigint NOT NULL CHECK(last_uid BETWEEN 0 AND 4294967295),
 updated_at timestamptz NOT NULL DEFAULT now(),
 updated_by uuid NOT NULL,
 PRIMARY KEY(organization_id,mailbox_id,folder),
 FOREIGN KEY(organization_id,mailbox_id) REFERENCES emailmonitor.mailboxes(organization_id,id),
 FOREIGN KEY(organization_id,updated_by) REFERENCES emailmonitor.memberships(organization_id,identity_id)
);

CREATE FUNCTION emailmonitor.guard_mailbox_read_cursor() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
 role text;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'READ_CURSOR_IMMUTABLE'; END IF;
 role := emailmonitor.session_role(NEW.organization_id);
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF role NOT IN ('owner','admin','operator','scheduler') THEN RAISE EXCEPTION 'INBOX_ROLE_REQUIRED'; END IF;
 IF NEW.updated_by<>actor OR NEW.updated_at<>now() THEN RAISE EXCEPTION 'READ_CURSOR_WRITE_REQUIRED'; END IF;
 IF TG_OP='UPDATE' AND (NEW.organization_id<>OLD.organization_id OR NEW.mailbox_id<>OLD.mailbox_id
   OR NEW.folder<>OLD.folder) THEN RAISE EXCEPTION 'READ_CURSOR_IMMUTABLE'; END IF;
 -- Within one UIDVALIDITY the cursor only moves forward.
 IF TG_OP='UPDATE' AND NEW.uid_validity=OLD.uid_validity AND NEW.last_uid<OLD.last_uid THEN
   RAISE EXCEPTION 'READ_CURSOR_BACKWARDS'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER mailbox_read_cursor_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.mailbox_read_cursors
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_mailbox_read_cursor();

ALTER TABLE emailmonitor.mailbox_read_cursors ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.mailbox_read_cursors FORCE ROW LEVEL SECURITY;
CREATE POLICY mailbox_read_cursor_owner ON emailmonitor.mailbox_read_cursors TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY mailbox_read_cursor_tenant ON emailmonitor.mailbox_read_cursors TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
REVOKE ALL ON emailmonitor.mailbox_read_cursors FROM PUBLIC,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.guard_mailbox_read_cursor() FROM PUBLIC,emailmonitor_authenticator;
GRANT SELECT,INSERT,UPDATE ON emailmonitor.mailbox_read_cursors TO emailmonitor_runtime;

-- The sealed login of a ready IMAP mailbox, for the reader only. Secret rows stay
-- visible to owner and admin sessions alone (0041); an operator or the scheduler
-- may check a mailbox, so the reader gets the ciphertext through this function and
-- opens it in the application with the deployment's key. Nobody gets the plain text.
CREATE FUNCTION emailmonitor.mailbox_reader_secret(p_org uuid, p_mailbox uuid)
 RETURNS TABLE(key_version integer, nonce bytea, ciphertext bytea)
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
BEGIN
 IF emailmonitor.publisher_host_actor() IS NULL OR NOT emailmonitor.tenant_allowed(p_org) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF emailmonitor.session_role(p_org) NOT IN ('owner','admin','operator','scheduler') THEN
   RAISE EXCEPTION 'INBOX_ROLE_REQUIRED'; END IF;
 RETURN QUERY SELECT s.key_version::integer,s.nonce,s.ciphertext
  FROM emailmonitor.mailbox_secrets s JOIN emailmonitor.mailboxes m
    ON m.organization_id=s.organization_id AND m.id=s.mailbox_id
  WHERE s.organization_id=p_org AND s.mailbox_id=p_mailbox
    AND m.state='ready' AND m.connector='imap_smtp';
END $$;
REVOKE ALL ON FUNCTION emailmonitor.mailbox_reader_secret(uuid,uuid) FROM PUBLIC,emailmonitor_authenticator;
GRANT EXECUTE ON FUNCTION emailmonitor.mailbox_reader_secret(uuid,uuid) TO emailmonitor_runtime;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0056_mailbox_read_cursor' FROM public.alembic_version)
$$;

RESET ROLE;
