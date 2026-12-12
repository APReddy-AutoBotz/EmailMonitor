-- Reading Microsoft 365 inboxes through Graph (WP-5.1; documents 106 and 108). The
-- reader walks the Inbox's message delta; this row keeps the next delta or page link
-- Microsoft returned, saved in the same transaction as the messages, like the IMAP
-- cursor (0056). The link holds no credential: it is useless without an access token.
-- Only the roles that may check an inbox write it, only for a Microsoft 365 mailbox of
-- their own tenant, and rows cannot be deleted.
SET ROLE emailmonitor_owner;

CREATE TABLE emailmonitor.mailbox_delta_cursors (
 organization_id uuid NOT NULL,
 mailbox_id uuid NOT NULL,
 link text NOT NULL CHECK(length(link) BETWEEN 40 AND 2048
   AND link LIKE 'https://graph.microsoft.com/v1.0/me/mailFolders%'
   AND link !~ '[^\x21-\x7e]'),
 updated_at timestamptz NOT NULL DEFAULT now(),
 updated_by uuid NOT NULL,
 PRIMARY KEY(organization_id,mailbox_id),
 FOREIGN KEY(organization_id,mailbox_id) REFERENCES emailmonitor.mailboxes(organization_id,id),
 FOREIGN KEY(organization_id,updated_by) REFERENCES emailmonitor.memberships(organization_id,identity_id)
);

CREATE FUNCTION emailmonitor.guard_mailbox_delta_cursor() RETURNS trigger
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
 IF TG_OP='UPDATE' AND (NEW.organization_id<>OLD.organization_id OR NEW.mailbox_id<>OLD.mailbox_id) THEN
   RAISE EXCEPTION 'READ_CURSOR_IMMUTABLE'; END IF;
 IF NOT EXISTS(SELECT 1 FROM emailmonitor.mailboxes m WHERE m.organization_id=NEW.organization_id
     AND m.id=NEW.mailbox_id AND m.connector='microsoft_graph' AND m.state='ready') THEN
   RAISE EXCEPTION 'GRAPH_MAILBOX_REQUIRED'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER mailbox_delta_cursor_guard BEFORE INSERT OR UPDATE OR DELETE
 ON emailmonitor.mailbox_delta_cursors
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_mailbox_delta_cursor();

ALTER TABLE emailmonitor.mailbox_delta_cursors ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.mailbox_delta_cursors FORCE ROW LEVEL SECURITY;
CREATE POLICY mailbox_delta_cursor_owner ON emailmonitor.mailbox_delta_cursors
 TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY mailbox_delta_cursor_tenant ON emailmonitor.mailbox_delta_cursors TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
REVOKE ALL ON emailmonitor.mailbox_delta_cursors FROM PUBLIC,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.guard_mailbox_delta_cursor() FROM PUBLIC,emailmonitor_authenticator;
GRANT SELECT,INSERT,UPDATE ON emailmonitor.mailbox_delta_cursors TO emailmonitor_runtime;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0063_graph_read_cursor' FROM public.alembic_version)
$$;

RESET ROLE;
