-- WP-5.1 (NR-M01-M03): the inbound message store. Each message read from a connected
-- mailbox is stored once per mailbox and Message-ID. Rules decide, before any AI,
-- whether it is a bounce or an automatic reply and whether it has real attachments;
-- a reply is linked to the campaign message it answers through In-Reply-To or
-- References. Message text is data (NR-M09): nothing in it changes settings or
-- triggers an action here. Rows are insert-only in this migration.
SET ROLE emailmonitor_owner;

CREATE TABLE emailmonitor.inbound_messages (
 id uuid PRIMARY KEY,
 organization_id uuid NOT NULL,
 mailbox_id uuid NOT NULL,
 message_id text NOT NULL CHECK(length(message_id) BETWEEN 3 AND 998 AND message_id !~ '[\s\x00-\x1f]'),
 received_at timestamptz NOT NULL,
 stored_at timestamptz NOT NULL DEFAULT now(),
 from_address text CHECK(from_address IS NULL OR length(from_address) BETWEEN 3 AND 320),
 subject text NOT NULL CHECK(length(subject)<=998),
 kind text NOT NULL CHECK(kind IN ('reply','bounce','auto_reply','other')),
 has_attachments boolean NOT NULL,
 bounce_action text CHECK(bounce_action IS NULL OR bounce_action IN ('failed','delayed','delivered','relayed','expanded')),
 bounced_address text CHECK(bounced_address IS NULL OR length(bounced_address) BETWEEN 3 AND 320),
 campaign_id uuid,
 association_id uuid,
 body_text text NOT NULL CHECK(length(body_text)<=20000 AND body_text !~ '\x00'),
 stored_by uuid NOT NULL,
 UNIQUE(organization_id,id),
 UNIQUE(organization_id,mailbox_id,message_id),
 FOREIGN KEY(organization_id,mailbox_id) REFERENCES emailmonitor.mailboxes(organization_id,id),
 FOREIGN KEY(organization_id,campaign_id,association_id)
   REFERENCES emailmonitor.campaign_recipients(organization_id,campaign_id,association_id),
 FOREIGN KEY(organization_id,stored_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 CHECK((campaign_id IS NULL)=(association_id IS NULL)),
 CHECK(kind='bounce' OR (bounce_action IS NULL AND bounced_address IS NULL))
);
CREATE INDEX inbound_message_mailbox ON emailmonitor.inbound_messages(organization_id,mailbox_id,received_at DESC);

CREATE FUNCTION emailmonitor.guard_inbound_message() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
 role text;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'INBOUND_MESSAGE_IMMUTABLE'; END IF;
 role := emailmonitor.session_role(NEW.organization_id);
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF role NOT IN ('owner','admin','operator') THEN RAISE EXCEPTION 'INBOX_ROLE_REQUIRED'; END IF;
 IF NEW.stored_by<>actor OR NEW.stored_at<>now() THEN RAISE EXCEPTION 'INBOUND_INSERT_REQUIRED'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER inbound_message_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.inbound_messages
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_inbound_message();

ALTER TABLE emailmonitor.inbound_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.inbound_messages FORCE ROW LEVEL SECURITY;
CREATE POLICY inbound_message_owner ON emailmonitor.inbound_messages TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY inbound_message_tenant ON emailmonitor.inbound_messages TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
REVOKE ALL ON emailmonitor.inbound_messages FROM PUBLIC,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.guard_inbound_message() FROM PUBLIC,emailmonitor_authenticator;
GRANT SELECT,INSERT ON emailmonitor.inbound_messages TO emailmonitor_runtime;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0043_inbound_messages' FROM public.alembic_version)
$$;

RESET ROLE;
