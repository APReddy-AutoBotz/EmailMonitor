-- WP-4.1 part 1 (NR-R01-R04): journals, their mailboxes and the mailbox secrets.
-- A tenant has journals; a journal has one or more mailboxes, used later for both
-- sending (Reach) and monitoring (Monitor). A mailbox secret (an IMAP/SMTP password
-- or app password now, OAuth tokens later) is stored only as AES-GCM ciphertext made
-- by the application with a per-tenant key; SQL never sees the plain text, and only
-- an owner or admin session can read the ciphertext. Nothing here sends or connects.
SET ROLE emailmonitor_owner;

CREATE TABLE emailmonitor.journals (
 id uuid PRIMARY KEY,
 organization_id uuid NOT NULL REFERENCES emailmonitor.organizations(id),
 name text NOT NULL CHECK(length(name) BETWEEN 1 AND 200 AND name=btrim(name)),
 state text NOT NULL CHECK(state IN ('active','archived')),
 created_by uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 row_version bigint NOT NULL DEFAULT 1 CHECK(row_version>=1),
 UNIQUE(organization_id,id),
 FOREIGN KEY(organization_id,created_by) REFERENCES emailmonitor.memberships(organization_id,identity_id)
);
CREATE UNIQUE INDEX journal_name ON emailmonitor.journals(organization_id,lower(name)) WHERE state='active';

CREATE TABLE emailmonitor.mailboxes (
 id uuid PRIMARY KEY,
 organization_id uuid NOT NULL,
 journal_id uuid NOT NULL,
 address text NOT NULL CHECK(length(address) BETWEEN 3 AND 320 AND address=lower(address)
   AND address ~ '^[a-z0-9.!#$%&''*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$'),
 display_name text CHECK(display_name IS NULL OR (length(display_name) BETWEEN 1 AND 100
   AND display_name !~ '[\x00-\x1f\x7f"<>]')),
 connector text NOT NULL CHECK(connector IN ('imap_smtp','microsoft_graph','gmail')),
 imap_host text CHECK(imap_host IS NULL OR imap_host ~ '^[a-z0-9-]{1,63}(\.[a-z0-9-]{1,63})+$'),
 imap_port integer CHECK(imap_port IS NULL OR imap_port IN (993)),
 smtp_host text CHECK(smtp_host IS NULL OR smtp_host ~ '^[a-z0-9-]{1,63}(\.[a-z0-9-]{1,63})+$'),
 smtp_port integer CHECK(smtp_port IS NULL OR smtp_port IN (465,587)),
 username text CHECK(username IS NULL OR (length(username) BETWEEN 1 AND 320 AND username !~ '[\x00-\x1f\x7f]')),
 state text NOT NULL CHECK(state IN ('needs_secret','needs_check','ready','disabled')),
 last_check_at timestamptz,
 last_check jsonb CHECK(last_check IS NULL OR jsonb_typeof(last_check)='object'),
 created_by uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 row_version bigint NOT NULL DEFAULT 1 CHECK(row_version>=1),
 UNIQUE(organization_id,id),
 FOREIGN KEY(organization_id,journal_id) REFERENCES emailmonitor.journals(organization_id,id),
 FOREIGN KEY(organization_id,created_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 -- IMAP/SMTP needs both servers and a user name; OAuth connectors use none of them.
 CHECK((connector='imap_smtp')=(imap_host IS NOT NULL AND imap_port IS NOT NULL
   AND smtp_host IS NOT NULL AND smtp_port IS NOT NULL AND username IS NOT NULL)),
 CHECK(connector='imap_smtp' OR (imap_host IS NULL AND imap_port IS NULL AND smtp_host IS NULL
   AND smtp_port IS NULL AND username IS NULL))
);
CREATE UNIQUE INDEX mailbox_address ON emailmonitor.mailboxes(organization_id,address) WHERE state<>'disabled';

CREATE TABLE emailmonitor.mailbox_secrets (
 organization_id uuid NOT NULL,
 mailbox_id uuid NOT NULL,
 key_version integer NOT NULL CHECK(key_version>=1),
 nonce bytea NOT NULL CHECK(length(nonce)=12),
 ciphertext bytea NOT NULL CHECK(length(ciphertext) BETWEEN 17 AND 16384),
 created_by uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 row_version bigint NOT NULL DEFAULT 1 CHECK(row_version>=1),
 PRIMARY KEY(organization_id,mailbox_id),
 FOREIGN KEY(organization_id,mailbox_id) REFERENCES emailmonitor.mailboxes(organization_id,id),
 FOREIGN KEY(organization_id,created_by) REFERENCES emailmonitor.memberships(organization_id,identity_id)
);

CREATE FUNCTION emailmonitor.guard_mailbox() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
 role text;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'MAILBOX_DELETE_DENIED'; END IF;
 role := emailmonitor.session_role(NEW.organization_id);
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF role NOT IN ('owner','admin') THEN RAISE EXCEPTION 'MAILBOX_ROLE_REQUIRED'; END IF;
 IF TG_OP='INSERT' THEN
   IF NEW.created_by<>actor OR NEW.row_version<>1 OR NEW.created_at<>now() THEN
     RAISE EXCEPTION 'MAILBOX_INSERT_REQUIRED'; END IF;
   -- Each table's fields are read only in its own branch (PL/pgSQL resolves them late).
   IF TG_TABLE_NAME='journals' THEN
     IF NEW.state<>'active' THEN RAISE EXCEPTION 'MAILBOX_INSERT_REQUIRED'; END IF;
   ELSIF TG_TABLE_NAME='mailboxes' THEN
     IF NEW.state<>'needs_secret' OR NEW.last_check IS NOT NULL OR NEW.last_check_at IS NOT NULL THEN
       RAISE EXCEPTION 'MAILBOX_INSERT_REQUIRED'; END IF;
   END IF;
   RETURN NEW;
 END IF;
 IF (NEW.organization_id,NEW.created_by,NEW.created_at)
    IS DISTINCT FROM (OLD.organization_id,OLD.created_by,OLD.created_at) THEN
   RAISE EXCEPTION 'MAILBOX_IMMUTABLE'; END IF;
 IF TG_TABLE_NAME='journals' THEN
   IF NEW.id<>OLD.id OR OLD.state='archived' THEN RAISE EXCEPTION 'MAILBOX_IMMUTABLE'; END IF;
 ELSIF TG_TABLE_NAME='mailboxes' THEN
   -- Where a mailbox sends from is fixed; a different address is a new mailbox.
   IF (NEW.id,NEW.journal_id,NEW.address,NEW.connector,NEW.imap_host,NEW.imap_port,NEW.smtp_host,
       NEW.smtp_port,NEW.username) IS DISTINCT FROM (OLD.id,OLD.journal_id,OLD.address,OLD.connector,
       OLD.imap_host,OLD.imap_port,OLD.smtp_host,OLD.smtp_port,OLD.username) THEN
     RAISE EXCEPTION 'MAILBOX_IMMUTABLE'; END IF;
   IF OLD.state='disabled' THEN RAISE EXCEPTION 'MAILBOX_DISABLED'; END IF;
   IF NEW.state='ready' AND NOT EXISTS(SELECT 1 FROM emailmonitor.mailbox_secrets s
      WHERE s.organization_id=NEW.organization_id AND s.mailbox_id=NEW.id) THEN
     RAISE EXCEPTION 'MAILBOX_SECRET_REQUIRED'; END IF;
 ELSE
   IF NEW.mailbox_id<>OLD.mailbox_id THEN RAISE EXCEPTION 'MAILBOX_IMMUTABLE'; END IF;
   IF EXISTS(SELECT 1 FROM emailmonitor.mailboxes m WHERE m.organization_id=NEW.organization_id
      AND m.id=NEW.mailbox_id AND m.state='disabled') THEN RAISE EXCEPTION 'MAILBOX_DISABLED'; END IF;
 END IF;
 NEW.row_version=OLD.row_version+1;
 RETURN NEW;
END $$;
CREATE TRIGGER journal_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.journals
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_mailbox();
CREATE TRIGGER mailbox_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.mailboxes
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_mailbox();
CREATE TRIGGER mailbox_secret_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.mailbox_secrets
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_mailbox();

ALTER TABLE emailmonitor.journals ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.journals FORCE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.mailboxes ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.mailboxes FORCE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.mailbox_secrets ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.mailbox_secrets FORCE ROW LEVEL SECURITY;
CREATE POLICY journal_owner ON emailmonitor.journals TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY journal_tenant ON emailmonitor.journals TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
CREATE POLICY mailbox_owner ON emailmonitor.mailboxes TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY mailbox_tenant ON emailmonitor.mailboxes TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
CREATE POLICY mailbox_secret_owner ON emailmonitor.mailbox_secrets TO emailmonitor_owner USING(true) WITH CHECK(true);
-- Only an owner or admin session of the same tenant can see a secret row at all.
CREATE POLICY mailbox_secret_tenant ON emailmonitor.mailbox_secrets TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)
   AND emailmonitor.session_role(organization_id) IN ('owner','admin'))
 WITH CHECK(emailmonitor.tenant_allowed(organization_id)
   AND emailmonitor.session_role(organization_id) IN ('owner','admin'));
REVOKE ALL ON emailmonitor.journals, emailmonitor.mailboxes, emailmonitor.mailbox_secrets
 FROM PUBLIC,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.guard_mailbox() FROM PUBLIC,emailmonitor_authenticator;
GRANT SELECT,INSERT,UPDATE ON emailmonitor.journals, emailmonitor.mailboxes, emailmonitor.mailbox_secrets
 TO emailmonitor_runtime;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0041_mailboxes' FROM public.alembic_version)
$$;

RESET ROLE;
