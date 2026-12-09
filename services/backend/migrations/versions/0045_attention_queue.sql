-- WP-5.4 (NR-M07, NR-M08): the attention queue. A reply that needs a person gets one
-- item, opened automatically when its decision is stored; a person assigns it and
-- marks it replied or closed. The first move out of "open" records the time of the
-- first human response (for the manager dashboard). Items are never deleted.
SET ROLE emailmonitor_owner;

CREATE TABLE emailmonitor.attention_items (
 id uuid PRIMARY KEY,
 organization_id uuid NOT NULL,
 inbound_message_id uuid NOT NULL,
 status text NOT NULL DEFAULT 'open' CHECK(status IN ('open','replied','closed')),
 assignee_id uuid,
 revision integer NOT NULL DEFAULT 1 CHECK(revision>=1),
 opened_at timestamptz NOT NULL DEFAULT now(),
 first_response_at timestamptz,
 updated_by uuid NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(organization_id,id),
 UNIQUE(organization_id,inbound_message_id),
 FOREIGN KEY(organization_id,inbound_message_id) REFERENCES emailmonitor.inbound_messages(organization_id,id),
 FOREIGN KEY(organization_id,assignee_id) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 FOREIGN KEY(organization_id,updated_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 CHECK(status='open' OR first_response_at IS NOT NULL),
 CHECK(first_response_at IS NULL OR first_response_at>=opened_at)
);
CREATE INDEX attention_item_open ON emailmonitor.attention_items(organization_id,status,opened_at);

CREATE FUNCTION emailmonitor.guard_attention_item() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
 role text;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'ATTENTION_ITEM_IMMUTABLE'; END IF;
 role := emailmonitor.session_role(NEW.organization_id);
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF role NOT IN ('owner','admin','operator') THEN RAISE EXCEPTION 'INBOX_ROLE_REQUIRED'; END IF;
 IF NEW.updated_by<>actor OR NEW.updated_at<>now() THEN RAISE EXCEPTION 'ATTENTION_ACTOR_REQUIRED'; END IF;
 IF TG_OP='INSERT' THEN
   IF NEW.status<>'open' OR NEW.revision<>1 OR NEW.opened_at<>now() OR NEW.first_response_at IS NOT NULL
     THEN RAISE EXCEPTION 'ATTENTION_INSERT_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF (NEW.id,NEW.organization_id,NEW.inbound_message_id,NEW.opened_at) IS DISTINCT FROM
    (OLD.id,OLD.organization_id,OLD.inbound_message_id,OLD.opened_at) THEN
   RAISE EXCEPTION 'ATTENTION_ITEM_IMMUTABLE'; END IF;
 IF NEW.revision<>OLD.revision+1 THEN RAISE EXCEPTION 'ATTENTION_REVISION'; END IF;
 IF OLD.first_response_at IS NOT NULL AND NEW.first_response_at IS DISTINCT FROM OLD.first_response_at THEN
   RAISE EXCEPTION 'ATTENTION_ITEM_IMMUTABLE'; END IF;
 IF OLD.first_response_at IS NULL AND NEW.first_response_at IS NOT NULL AND NEW.first_response_at<>now() THEN
   RAISE EXCEPTION 'ATTENTION_ACTOR_REQUIRED'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER attention_item_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.attention_items
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_attention_item();

ALTER TABLE emailmonitor.attention_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.attention_items FORCE ROW LEVEL SECURITY;
CREATE POLICY attention_item_owner ON emailmonitor.attention_items TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY attention_item_tenant ON emailmonitor.attention_items TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id)) WITH CHECK(emailmonitor.tenant_allowed(organization_id));
REVOKE ALL ON emailmonitor.attention_items FROM PUBLIC,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.guard_attention_item() FROM PUBLIC,emailmonitor_authenticator;
GRANT SELECT,INSERT,UPDATE ON emailmonitor.attention_items TO emailmonitor_runtime;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0045_attention_queue' FROM public.alembic_version)
$$;

RESET ROLE;
