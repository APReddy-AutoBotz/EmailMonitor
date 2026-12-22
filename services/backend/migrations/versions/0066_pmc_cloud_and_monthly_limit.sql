-- Owner decision 2026-12-22 (documents 19 and 113): searches started in the app may read
-- article full text from the PMC Cloud Service, and the monthly limit is 50,000 articles.
--
-- The live source stays 'europe-pmc-live': Europe PMC search finds the articles, and an
-- article's full text is one of two exact URLs, on www.ebi.ac.uk or in NLM's public bucket.
-- A bucket URL is admitted only when the tenant's current approved live policy names the
-- bucket's host as well; a policy approved for www.ebi.ac.uk alone keeps working and
-- admits nothing new. No policy or tenant row is changed here.
--
-- Every replaced function is its current definition edited by exact, count-checked
-- substitutions; a definition that does not match stops the migration.
SET ROLE emailmonitor_owner;

ALTER TABLE emailmonitor.source_catalog DROP CONSTRAINT source_catalog_live_scope;
UPDATE emailmonitor.source_catalog SET
 allowed_hosts=ARRAY['www.ebi.ac.uk','pmc-oa-opendata.s3.amazonaws.com'],
 support=jsonb_set(support,'{known_limits}','["Live Europe PMC search, and full text from Europe PMC or the PMC Cloud Service, through the egress proxy only", "Per-tenant enablement (tenant_live_sources) and an approved live source policy required", "PMC Cloud Service full text: article version 1 only", "Raw full text kept 0 hours"]'::jsonb)
 WHERE source_id='europe-pmc-live';
ALTER TABLE emailmonitor.source_catalog ADD CONSTRAINT source_catalog_live_scope
 CHECK(execution_mode='fixture' OR (source_id='europe-pmc-live'
  AND allowed_hosts=ARRAY['www.ebi.ac.uk','pmc-oa-opendata.s3.amazonaws.com']));

-- The one bucket URL shape: article version 1, the same PMCID in folder and file.
CREATE FUNCTION emailmonitor.pmc_cloud_pmcid(p_url text) RETURNS text
 LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (regexp_match(p_url,'^https://pmc-oa-opendata\.s3\.amazonaws\.com/(PMC[0-9]{1,10})\.1/\1\.1\.xml$'))[1]
$$;
-- True for a URL that is not in the bucket, or when the tenant's current approved live
-- policy names the bucket. Only ever combined with the existing live admission checks.
CREATE FUNCTION emailmonitor.live_policy_covers(p_org uuid,p_source text,p_url text) RETURNS boolean
 LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT emailmonitor.pmc_cloud_pmcid(p_url) IS NULL OR EXISTS(
  SELECT 1 FROM emailmonitor.source_policies p
  JOIN emailmonitor.source_policy_heads h USING(organization_id,source_id)
  WHERE p.organization_id=p_org AND p.source_id=p_source AND p.version=h.current_version
  AND p.state='approved' AND p.valid_until>clock_timestamp()
  AND p.policy->'allowed_hosts' ? 'pmc-oa-opendata.s3.amazonaws.com')
$$;
REVOKE ALL ON FUNCTION emailmonitor.pmc_cloud_pmcid(text),
 emailmonitor.live_policy_covers(uuid,text,text) FROM PUBLIC,emailmonitor_authenticator;
-- Used by the URL CHECK constraints below, which run as the writing role.
GRANT EXECUTE ON FUNCTION emailmonitor.pmc_cloud_pmcid(text)
 TO emailmonitor_runtime,emailmonitor_worker,emailmonitor_publisher;

DO $do$
DECLARE
 edit record; definition text; found integer;
 article constant text := $q$p_url ~ '^https://www\.ebi\.ac\.uk/europepmc/webservices/rest/PMC[0-9]{1,10}/fullTextXML$'$q$;
 policy_one constant text := $q$p.policy->'allowed_hosts'='["www.ebi.ac.uk"]'::jsonb$q$;
 policy_two constant text := $q$p.policy->'allowed_hosts' IN ('["www.ebi.ac.uk"]'::jsonb,'["www.ebi.ac.uk","pmc-oa-opendata.s3.amazonaws.com"]'::jsonb)$q$;
 hosts_one constant text := $q$ARRAY['www.ebi.ac.uk']$q$;
 hosts_two constant text := $q$ARRAY['www.ebi.ac.uk','pmc-oa-opendata.s3.amazonaws.com']$q$;
BEGIN
 FOR edit IN SELECT * FROM (VALUES
  (1,'live_source_enabled(uuid,text)',policy_one,policy_two,1),
  (2,'live_source_enabled(uuid,text)',hosts_one,hosts_two,1),
  (3,'service_delegation_current(uuid,uuid)',policy_one,policy_two,1),
  (4,'service_delegation_current(uuid,uuid)',hosts_one,hosts_two,1),
  (5,'live_source_listed(uuid,text,text)',policy_one,policy_two,1),
  (6,'live_source_listed(uuid,text,text)',hosts_one,hosts_two,1),
  (7,'live_source_listed(uuid,text,text)',article,article||' OR emailmonitor.pmc_cloud_pmcid(p_url) IS NOT NULL',1),
  (8,'live_source_listed(uuid,text,text)',$q$ AND p_source='europe-pmc-live'$q$,
   $q$ AND p_source='europe-pmc-live' AND emailmonitor.live_policy_covers(p_org,p_source,p_url)$q$,1),
  (9,'live_source_admitted(uuid,text,text)',article,article||' OR emailmonitor.pmc_cloud_pmcid(p_url) IS NOT NULL',1),
  (10,'live_source_admitted(uuid,text,text)',$q$ AND emailmonitor.live_source_enabled(p_org,p_source)$q$,
   $q$ AND emailmonitor.live_source_enabled(p_org,p_source) AND emailmonitor.live_policy_covers(p_org,p_source,p_url)$q$,1),
  (11,'live_open_access_document(uuid,text,text,text)',' WHERE '||article,
   ' WHERE ('||article||' OR emailmonitor.pmc_cloud_pmcid(p_url) IS NOT NULL)',1),
  (12,'live_open_access_document(uuid,text,text,text)',$q$'provider','europe-pmc'$q$,
   $q$'provider',CASE WHEN emailmonitor.pmc_cloud_pmcid(p_url) IS NULL THEN 'europe-pmc' ELSE 'pmc-cloud' END$q$,1),
  (13,'live_open_access_document(uuid,text,text,text)',$q$substring(p_url from 'rest/(PMC[0-9]{1,10})/fullTextXML$')$q$,
   $q$COALESCE(emailmonitor.pmc_cloud_pmcid(p_url),substring(p_url from 'rest/(PMC[0-9]{1,10})/fullTextXML$'))$q$,1),
  (14,'fixture_acquisition_operation(text)',article,article||' OR emailmonitor.pmc_cloud_pmcid(p_url) IS NOT NULL',1),
  -- The record names the service the text was read from.
  (15,'guard_article_observation()',$q$NEW.observation->>'full_text_provider' IS DISTINCT FROM 'europe-pmc'$q$,
   $q$NEW.observation->>'full_text_provider' IS DISTINCT FROM oa->>'provider'$q$,1),
  (16,'guard_source_policy()',$q$p->'allowed_hosts'<>'["www.ebi.ac.uk"]'::jsonb$q$,
   $q$p->'allowed_hosts' NOT IN ('["www.ebi.ac.uk"]'::jsonb,'["www.ebi.ac.uk","pmc-oa-opendata.s3.amazonaws.com"]'::jsonb)$q$,1),
  (17,'administration_validate(jsonb)',$q$WHEN 'monthly_resolution_units' THEN 5000$q$,
   $q$WHEN 'monthly_resolution_units' THEN 50000$q$,1),
  (18,'administration_default()',$q$"monthly_resolution_units":5000,$q$,
   $q$"monthly_resolution_units":50000,$q$,1)
 ) AS edits(position,signature,old,new,expected) ORDER BY position LOOP
  definition:=pg_get_functiondef(('emailmonitor.'||edit.signature)::regprocedure);
  found:=(length(definition)-length(replace(definition,edit.old,'')))/length(edit.old);
  IF found<>edit.expected THEN
   RAISE EXCEPTION 'MIGRATION_SOURCE_MISMATCH % edit % found %',edit.signature,edit.position,found; END IF;
  EXECUTE replace(definition,edit.old,edit.new);
 END LOOP;

 SELECT pg_get_constraintdef(oid) INTO STRICT definition FROM pg_constraint
  WHERE conname='article_observations_article_url_check' AND conrelid='emailmonitor.article_observations'::regclass;
 ALTER TABLE emailmonitor.article_observations DROP CONSTRAINT article_observations_article_url_check;
 EXECUTE format('ALTER TABLE emailmonitor.article_observations ADD CONSTRAINT article_observations_article_url_check CHECK ((%s) OR (source_id=%L AND emailmonitor.pmc_cloud_pmcid(article_url) IS NOT NULL))',
  substring(definition from '^CHECK \((.*)\)$'),'europe-pmc-live');
 SELECT pg_get_constraintdef(oid) INTO STRICT definition FROM pg_constraint
  WHERE conname='execution_items_input_url_check' AND conrelid='emailmonitor.execution_items'::regclass;
 ALTER TABLE emailmonitor.execution_items DROP CONSTRAINT execution_items_input_url_check;
 EXECUTE format('ALTER TABLE emailmonitor.execution_items ADD CONSTRAINT execution_items_input_url_check CHECK ((%s) OR emailmonitor.pmc_cloud_pmcid(input_url) IS NOT NULL)',
  substring(definition from '^CHECK \((.*)\)$'));
END $do$;

-- Organizations at the previous maximum move to the new one; a lower limit someone chose
-- stays. The revision moves too, so an open settings form cannot write the old value back.
UPDATE emailmonitor.tenant_configuration SET
 configuration=jsonb_set(configuration,'{entitlements,monthly_resolution_units}','50000'::jsonb),
 revision=revision+1,updated_at=clock_timestamp()
 WHERE configuration->'entitlements'->'monthly_resolution_units'='5000'::jsonb;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0066_pmc_cloud_and_monthly_limit' FROM public.alembic_version)
$$;

RESET ROLE;
