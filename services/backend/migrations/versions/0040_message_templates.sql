-- WP-4.2 (NR-R05): message templates for Reach, per organization, with immutable
-- versions. A template's subject and body may use only the allowlisted merge
-- fields, written {{field}}; anything else between double braces is refused here
-- as well as in the API. Templates send nothing: campaigns (WP-4.3) do that, behind
-- approval and the seed allowlist. Owner, admin and operator write; every member reads.
SET ROLE emailmonitor_owner;

CREATE FUNCTION emailmonitor.template_fields(p_text text) RETURNS text[]
 LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $$
 SELECT COALESCE(array_agg(DISTINCT m[1] ORDER BY m[1]),'{}')
 FROM regexp_matches(p_text,'\{\{\s*([^{}]*?)\s*\}\}','g') AS m
$$;

CREATE TABLE emailmonitor.message_templates (
 id uuid PRIMARY KEY,
 organization_id uuid NOT NULL REFERENCES emailmonitor.organizations(id),
 name text NOT NULL CHECK(length(name) BETWEEN 1 AND 100 AND name=btrim(name)),
 state text NOT NULL CHECK(state IN ('active','archived')),
 current_version bigint NOT NULL CHECK(current_version>=1),
 created_by uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 row_version bigint NOT NULL DEFAULT 1 CHECK(row_version>=1),
 UNIQUE(organization_id,id),
 FOREIGN KEY(organization_id,created_by) REFERENCES emailmonitor.memberships(organization_id,identity_id)
);
CREATE UNIQUE INDEX message_template_name ON emailmonitor.message_templates(organization_id,lower(name))
 WHERE state='active';

CREATE TABLE emailmonitor.message_template_versions (
 organization_id uuid NOT NULL,
 template_id uuid NOT NULL,
 version bigint NOT NULL CHECK(version>=1),
 subject text NOT NULL CHECK(length(subject) BETWEEN 1 AND 200 AND subject !~ '[\r\n\t\x00-\x1f\x7f]'),
 body text NOT NULL CHECK(length(body) BETWEEN 1 AND 20000 AND body !~ '[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]'),
 merge_fields text[] NOT NULL CHECK(merge_fields <@ ARRAY['name','first_name','last_name','article_title','affiliation']::text[]),
 created_by uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(organization_id,template_id,version),
 FOREIGN KEY(organization_id,template_id) REFERENCES emailmonitor.message_templates(organization_id,id),
 FOREIGN KEY(organization_id,created_by) REFERENCES emailmonitor.memberships(organization_id,identity_id),
 CHECK(merge_fields=emailmonitor.template_fields(subject||' '||body))
);

CREATE FUNCTION emailmonitor.guard_message_template() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE actor uuid := emailmonitor.publisher_host_actor();
 role text;
BEGIN
 IF TG_TABLE_NAME='message_template_versions' AND TG_OP<>'INSERT' THEN
   RAISE EXCEPTION 'TEMPLATE_VERSION_IMMUTABLE'; END IF;
 role := emailmonitor.session_role(NEW.organization_id);
 IF actor IS NULL OR NOT emailmonitor.tenant_allowed(NEW.organization_id) THEN
   RAISE EXCEPTION 'TENANT_SESSION_REQUIRED'; END IF;
 IF role NOT IN ('owner','admin','operator') THEN RAISE EXCEPTION 'TEMPLATE_ROLE_REQUIRED'; END IF;
 IF TG_TABLE_NAME='message_template_versions' THEN
   IF NEW.created_by<>actor OR NEW.created_at<>now() THEN RAISE EXCEPTION 'TEMPLATE_VERSION_INSERT_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF TG_OP='INSERT' THEN
   IF NEW.state<>'active' OR NEW.created_by<>actor OR NEW.row_version<>1 OR NEW.current_version<>1
      OR NEW.created_at<>now() THEN RAISE EXCEPTION 'TEMPLATE_INSERT_REQUIRED'; END IF;
   RETURN NEW;
 END IF;
 IF (NEW.id,NEW.organization_id,NEW.created_by,NEW.created_at)
    IS DISTINCT FROM (OLD.id,OLD.organization_id,OLD.created_by,OLD.created_at) THEN
   RAISE EXCEPTION 'TEMPLATE_IMMUTABLE'; END IF;
 IF OLD.state='archived' THEN RAISE EXCEPTION 'TEMPLATE_ARCHIVED'; END IF;
 IF NEW.current_version NOT IN (OLD.current_version,OLD.current_version+1) THEN
   RAISE EXCEPTION 'TEMPLATE_VERSION_ORDER'; END IF;
 IF NEW.current_version<>OLD.current_version AND NOT EXISTS(
   SELECT 1 FROM emailmonitor.message_template_versions v WHERE v.organization_id=NEW.organization_id
   AND v.template_id=NEW.id AND v.version=NEW.current_version) THEN
   RAISE EXCEPTION 'TEMPLATE_VERSION_REQUIRED'; END IF;
 NEW.row_version=OLD.row_version+1;
 RETURN NEW;
END $$;
CREATE TRIGGER message_template_guard BEFORE INSERT OR UPDATE ON emailmonitor.message_templates
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_message_template();
CREATE TRIGGER message_template_version_guard BEFORE INSERT OR UPDATE OR DELETE ON emailmonitor.message_template_versions
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_message_template();
-- A template's first version is inserted in the same transaction as the template.
ALTER TABLE emailmonitor.message_template_versions DROP CONSTRAINT message_template_versions_organization_id_template_id_fkey;
ALTER TABLE emailmonitor.message_template_versions ADD FOREIGN KEY(organization_id,template_id)
 REFERENCES emailmonitor.message_templates(organization_id,id) DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE emailmonitor.message_templates ADD CONSTRAINT message_template_current_version
 FOREIGN KEY(organization_id,id,current_version)
 REFERENCES emailmonitor.message_template_versions(organization_id,template_id,version) DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE emailmonitor.message_templates ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.message_templates FORCE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.message_template_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.message_template_versions FORCE ROW LEVEL SECURITY;
CREATE POLICY message_template_owner ON emailmonitor.message_templates TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY message_template_read ON emailmonitor.message_templates FOR SELECT
 TO emailmonitor_runtime USING(emailmonitor.tenant_allowed(organization_id));
CREATE POLICY message_template_insert ON emailmonitor.message_templates FOR INSERT
 TO emailmonitor_runtime WITH CHECK(emailmonitor.tenant_allowed(organization_id));
CREATE POLICY message_template_update ON emailmonitor.message_templates FOR UPDATE
 TO emailmonitor_runtime USING(emailmonitor.tenant_allowed(organization_id))
 WITH CHECK(emailmonitor.tenant_allowed(organization_id));
CREATE POLICY message_template_version_owner ON emailmonitor.message_template_versions TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY message_template_version_read ON emailmonitor.message_template_versions FOR SELECT
 TO emailmonitor_runtime USING(emailmonitor.tenant_allowed(organization_id));
CREATE POLICY message_template_version_insert ON emailmonitor.message_template_versions FOR INSERT
 TO emailmonitor_runtime WITH CHECK(emailmonitor.tenant_allowed(organization_id));
REVOKE ALL ON emailmonitor.message_templates, emailmonitor.message_template_versions
 FROM PUBLIC,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.guard_message_template() FROM PUBLIC,emailmonitor_authenticator;
GRANT SELECT,INSERT,UPDATE ON emailmonitor.message_templates TO emailmonitor_runtime;
GRANT SELECT,INSERT ON emailmonitor.message_template_versions TO emailmonitor_runtime;
REVOKE ALL ON FUNCTION emailmonitor.template_fields(text) FROM PUBLIC,emailmonitor_authenticator;
GRANT EXECUTE ON FUNCTION emailmonitor.template_fields(text) TO emailmonitor_runtime;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0040_message_templates' FROM public.alembic_version)
$$;

RESET ROLE;
