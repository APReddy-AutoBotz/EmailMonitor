-- A privacy request (document 11 lifecycle: contact or domain suppression) must also stop
-- sending. Found by the end-to-end flow test: a campaign approved before the request
-- still held the address in campaign_recipients. The send path now skips a recipient
-- whose contact is fenced; this guard refuses, in the database, any recipient row
-- becoming 'sent' while an active privacy rule matches its address or domain. Under an
-- active contact or domain rule, an address the privacy rules cannot canonicalise is
-- refused too (fail closed, as privacy_payload_allowed does).
SET ROLE emailmonitor_owner;

CREATE FUNCTION emailmonitor.guard_campaign_privacy() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
BEGIN
 IF NEW.state<>'sent' OR NOT EXISTS(SELECT 1 FROM emailmonitor.privacy_suppressions
    WHERE organization_id=NEW.organization_id AND active AND kind IN ('contact','domain')) THEN
   RETURN NEW; END IF;
 IF NOT emailmonitor.privacy_canonical_allowed('contact',NEW.address) OR EXISTS(
    SELECT 1 FROM emailmonitor.privacy_suppressions WHERE organization_id=NEW.organization_id AND active AND
    ((kind='contact' AND digest=emailmonitor.privacy_digest(NEW.organization_id,'contact',NEW.address)) OR
     (kind='domain' AND digest=emailmonitor.privacy_digest(NEW.organization_id,'domain',
       split_part(NEW.address,'@',2))))) THEN
   RAISE EXCEPTION 'ADDRESS_PRIVACY_SUPPRESSED'; END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION emailmonitor.guard_campaign_privacy() FROM PUBLIC,emailmonitor_authenticator;

CREATE TRIGGER campaign_recipient_privacy_guard BEFORE UPDATE ON emailmonitor.campaign_recipients
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_campaign_privacy();

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0048_campaign_privacy_guard' FROM public.alembic_version)
$$;

RESET ROLE;
