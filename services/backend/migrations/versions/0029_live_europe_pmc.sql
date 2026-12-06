-- WP-1.5d part 1 (document 96 sections 3.4 and 7, Option A; owner decision at gate 1c).
-- A live Europe PMC source ('europe-pmc-live', execution_mode 'live', host www.ebi.ac.uk only)
-- beside the unchanged fixture sources. Each fixture fence on the open-access path is
-- widened to: the fixture condition exactly as before, OR live_source_admitted(), which
-- requires (1) a tenant_live_sources row for that organisation, not revoked, (2) the live
-- catalog row on www.ebi.ac.uk, (3) that tenant's current approved live source policy on
-- www.ebi.ac.uk, and (4) the exact Europe PMC fullTextXML or search URL grammar.
-- Settings.live_sources is checked in Python (part 2). No row is enabled here: the
-- catalog row exists, but no tenant row or policy does. Every replaced function is its
-- latest migration text edited by exact, count-checked substitutions
-- (scratchpad build_0029.py; the diff against the previous definition is the review).
SET ROLE emailmonitor_owner;

ALTER TABLE emailmonitor.source_catalog DROP CONSTRAINT source_catalog_execution_mode_check;
ALTER TABLE emailmonitor.source_catalog ADD CONSTRAINT source_catalog_execution_mode_check
 CHECK(execution_mode IN ('fixture','live'));
-- The only live row: Europe PMC on its one REST host.
ALTER TABLE emailmonitor.source_catalog ADD CONSTRAINT source_catalog_live_scope
 CHECK(execution_mode='fixture' OR (source_id='europe-pmc-live' AND allowed_hosts=ARRAY['www.ebi.ac.uk']));

INSERT INTO emailmonitor.source_catalog(source_id,manifest_version,enabled,execution_mode,allowed_hosts,allowed_operations,support)
VALUES('europe-pmc-live','1.0.0',true,'live',ARRAY['www.ebi.ac.uk'],
ARRAY['search','fetch_xml','extract_contacts','retain_excerpt','export_contacts'],
'{"input_types": ["keyword"], "known_limits": ["Live Europe PMC REST API through the egress proxy only", "Per-tenant enablement (tenant_live_sources) and an approved live source policy required", "Raw full text kept 0 hours"], "pdf_supported": false, "pdf_fixture_opt_in": false, "acquisition_implemented": true}'::jsonb);

-- Per-tenant enablement (replaces the WP-1.3 EM_LIVE_EUROPE_PMC_TENANTS flag in the
-- durable path). Written only by the owner role (provisioning); runtime reads its own.
CREATE TABLE emailmonitor.tenant_live_sources (
 organization_id uuid NOT NULL REFERENCES emailmonitor.organizations(id),
 source_id text NOT NULL REFERENCES emailmonitor.source_catalog(source_id) CHECK(source_id='europe-pmc-live'),
 approval_reference text NOT NULL CHECK(approval_reference ~ '^[a-zA-Z0-9_-]{1,100}$'),
 enabled_at timestamptz NOT NULL DEFAULT statement_timestamp(),
 revoked_at timestamptz,
 PRIMARY KEY(organization_id,source_id),
 CHECK(revoked_at IS NULL OR revoked_at>=enabled_at)
);
CREATE FUNCTION emailmonitor.guard_tenant_live_source() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
BEGIN
 -- Revocation is final; nothing else changes after insert.
 IF TG_OP='UPDATE' AND ((to_jsonb(NEW)-'revoked_at') IS DISTINCT FROM (to_jsonb(OLD)-'revoked_at')
    OR OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL) THEN
   RAISE EXCEPTION 'LIVE_SOURCE_IMMUTABLE'; END IF;
 IF TG_OP='INSERT' AND NEW.revoked_at IS NOT NULL THEN RAISE EXCEPTION 'LIVE_SOURCE_IMMUTABLE'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER tenant_live_source_guard BEFORE INSERT OR UPDATE ON emailmonitor.tenant_live_sources
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_tenant_live_source();
ALTER TABLE emailmonitor.tenant_live_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.tenant_live_sources FORCE ROW LEVEL SECURITY;
CREATE POLICY live_source_owner ON emailmonitor.tenant_live_sources TO emailmonitor_owner USING(true) WITH CHECK(true);
CREATE POLICY live_source_read ON emailmonitor.tenant_live_sources FOR SELECT TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id));
REVOKE ALL ON emailmonitor.tenant_live_sources FROM PUBLIC,emailmonitor_authenticator;
GRANT SELECT ON emailmonitor.tenant_live_sources TO emailmonitor_runtime;

-- The live helpers answer only about the caller's own tenant: a human runtime session
-- for that organization (tenant_allowed) or a selected worker/publisher service context
-- for it. Asked about any other organization they return false (owner review 2026-12-06).
CREATE FUNCTION emailmonitor.live_caller_tenant(p_org uuid) RETURNS boolean
 LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT COALESCE(p_org::text=current_setting('emailmonitor.organization_id',true)
 AND (emailmonitor.tenant_allowed(p_org) OR emailmonitor.service_selected(p_org,'worker')
   OR emailmonitor.service_selected(p_org,'publisher')),false)
$$;
CREATE FUNCTION emailmonitor.live_source_enabled(p_org uuid,p_source text) RETURNS boolean
 LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT emailmonitor.live_caller_tenant(p_org) AND p_source='europe-pmc-live'
 AND EXISTS(SELECT 1 FROM emailmonitor.tenant_live_sources t
   WHERE t.organization_id=p_org AND t.source_id=p_source AND t.revoked_at IS NULL)
 AND EXISTS(SELECT 1 FROM emailmonitor.source_catalog c
   WHERE c.source_id=p_source AND c.enabled AND c.execution_mode='live'
   AND c.allowed_hosts=ARRAY['www.ebi.ac.uk'])
 AND EXISTS(SELECT 1 FROM emailmonitor.source_policies p
   JOIN emailmonitor.source_policy_heads h USING(organization_id,source_id)
   WHERE p.organization_id=p_org AND p.source_id=p_source AND p.version=h.current_version
   AND p.state='approved' AND p.valid_until>clock_timestamp()
   AND p.policy->>'execution_mode'='live' AND p.policy->'allowed_hosts'='["www.ebi.ac.uk"]'::jsonb)
$$;
CREATE FUNCTION emailmonitor.live_source_admitted(p_org uuid,p_source text,p_url text) RETURNS boolean
 LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT COALESCE(p_url ~ '^https://www\.ebi\.ac\.uk/europepmc/webservices/rest/PMC[0-9]{1,10}/fullTextXML$' OR p_url ~ '^https://www\.ebi\.ac\.uk/europepmc/webservices/rest/search\?(?:[A-Za-z0-9%._~*+/=&-]{1,190}){1,10}$',false)
 AND emailmonitor.live_source_enabled(p_org,p_source)
$$;
-- The live counterpart of registered_open_access_document(): no registered digest exists,
-- so the document is the exact fullTextXML URL and the digest recorded at fetch time.
-- guard_article_observation then requires source, content and acquisition digests to be
-- that one value, the canonical URL to be the URL and the PMCID to be the URL's.
CREATE FUNCTION emailmonitor.live_open_access_document(p_org uuid,p_source text,p_url text,p_digest text) RETURNS jsonb
 LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT jsonb_build_object('source_id',p_source,'provider','europe-pmc',
   'pmcid',substring(p_url from 'rest/(PMC[0-9]{1,10})/fullTextXML$'),
   'source_url',p_url,'canonical_url',p_url,'content_digest',p_digest,'acquisition_mode','live_proxy')
 WHERE p_url ~ '^https://www\.ebi\.ac\.uk/europepmc/webservices/rest/PMC[0-9]{1,10}/fullTextXML$' AND COALESCE(p_digest ~ '^[0-9a-f]{64}$',false)
 AND emailmonitor.live_source_admitted(p_org,p_source,p_url)
$$;
REVOKE ALL ON FUNCTION emailmonitor.live_caller_tenant(uuid),
 emailmonitor.live_source_enabled(uuid,text),
 emailmonitor.live_source_admitted(uuid,text,text),
 emailmonitor.live_open_access_document(uuid,text,text,text),
 emailmonitor.guard_tenant_live_source() FROM PUBLIC,emailmonitor_authenticator;
GRANT EXECUTE ON FUNCTION emailmonitor.live_caller_tenant(uuid),
 emailmonitor.live_source_enabled(uuid,text),
 emailmonitor.live_source_admitted(uuid,text,text),
 emailmonitor.live_open_access_document(uuid,text,text,text)
 TO emailmonitor_runtime,emailmonitor_worker,emailmonitor_publisher;

ALTER TABLE emailmonitor.discovery DROP CONSTRAINT discovery_source_id_check;
ALTER TABLE emailmonitor.discovery ADD CONSTRAINT discovery_source_id_check CHECK ((source_id = ANY (ARRAY['synthetic-publisher'::text, 'europe-pmc'::text, 'europe-pmc-live'::text])));
ALTER TABLE emailmonitor.article_observations DROP CONSTRAINT article_observations_source_id_check;
ALTER TABLE emailmonitor.article_observations ADD CONSTRAINT article_observations_source_id_check CHECK ((source_id = ANY (ARRAY['synthetic-publisher'::text, 'europe-pmc'::text, 'europe-pmc-live'::text])));
ALTER TABLE emailmonitor.execution_runs DROP CONSTRAINT execution_runs_source_id_check;
ALTER TABLE emailmonitor.execution_runs ADD CONSTRAINT execution_runs_source_id_check CHECK ((source_id = ANY (ARRAY['synthetic-publisher'::text, 'europe-pmc'::text, 'europe-pmc-live'::text])));

-- URL CHECKs: the existing fixture lists exactly as defined, OR the live grammar.
DO $do$
DECLARE d text;
BEGIN
 SELECT pg_get_constraintdef(oid) INTO STRICT d FROM pg_constraint
  WHERE conname='article_observations_article_url_check' AND conrelid='emailmonitor.article_observations'::regclass;
 EXECUTE 'ALTER TABLE emailmonitor.article_observations DROP CONSTRAINT article_observations_article_url_check';
 EXECUTE format('ALTER TABLE emailmonitor.article_observations ADD CONSTRAINT article_observations_article_url_check CHECK ((%s) OR (source_id=%L AND article_url ~ %L))',
  substring(d from '^CHECK \((.*)\)$'),'europe-pmc-live','^https://www\.ebi\.ac\.uk/europepmc/webservices/rest/PMC[0-9]{1,10}/fullTextXML$');
 SELECT pg_get_constraintdef(oid) INTO STRICT d FROM pg_constraint
  WHERE conname='execution_items_input_url_check' AND conrelid='emailmonitor.execution_items'::regclass;
 EXECUTE 'ALTER TABLE emailmonitor.execution_items DROP CONSTRAINT execution_items_input_url_check';
 EXECUTE format('ALTER TABLE emailmonitor.execution_items ADD CONSTRAINT execution_items_input_url_check CHECK ((%s) OR input_url ~ %L OR input_url ~ %L)',
  substring(d from '^CHECK \((.*)\)$'),'^https://www\.ebi\.ac\.uk/europepmc/webservices/rest/PMC[0-9]{1,10}/fullTextXML$','^https://www\.ebi\.ac\.uk/europepmc/webservices/rest/search\?(?:[A-Za-z0-9%._~*+/=&-]{1,190}){1,10}$');
END $do$;
ALTER TABLE emailmonitor.execution_items DROP CONSTRAINT execution_item_route_kind;
ALTER TABLE emailmonitor.execution_items ADD CONSTRAINT execution_item_route_kind CHECK(
 (work_kind='discover' AND (input_url IN ('https://synthetic.publisher.example/search-page-1.html',
 'https://synthetic.publisher.example/search-page-2.html','https://synthetic.publisher.example/provider-search-0.json')
 OR input_url ~ '^https://www\.ebi\.ac\.uk/europepmc/webservices/rest/search\?(?:[A-Za-z0-9%._~*+/=&-]{1,190}){1,10}$'))
 OR (work_kind='article' AND input_url NOT IN ('https://synthetic.publisher.example/search-page-1.html',
 'https://synthetic.publisher.example/search-page-2.html','https://synthetic.publisher.example/provider-search-0.json')
 AND input_url !~ '^https://www\.ebi\.ac\.uk/europepmc/webservices/rest/search\?(?:[A-Za-z0-9%._~*+/=&-]{1,190}){1,10}$'));

CREATE OR REPLACE FUNCTION emailmonitor.fixture_acquisition_operation(p_url text)
 RETURNS text
 LANGUAGE sql
 IMMUTABLE
 SET search_path TO 'pg_catalog', 'emailmonitor'
AS $function$
 SELECT CASE WHEN p_url ~ '^https://www\.ebi\.ac\.uk/europepmc/webservices/rest/PMC[0-9]{1,10}/fullTextXML$' THEN 'fetch_xml'
 WHEN p_url ~ '^https://www\.ebi\.ac\.uk/europepmc/webservices/rest/search\?(?:[A-Za-z0-9%._~*+/=&-]{1,190}){1,10}$' THEN 'search'
 WHEN p_url IN ('https://synthetic.publisher.example/article-xml.xml',
 'https://synthetic.publisher.example/provider-doi.xml','https://synthetic.publisher.example/provider-pii.xml','https://synthetic.publisher.example/oa/PMC10293847.xml','https://synthetic.publisher.example/oa/PMC1234567.xml','https://synthetic.publisher.example/oa/PMC887766.xml','https://synthetic.publisher.example/oa/PMC7700001.xml') THEN 'fetch_xml'
 WHEN p_url='https://synthetic.publisher.example/provider-search-0.json' THEN 'search'
 WHEN p_url IN ('https://synthetic.publisher.example/ambiguous.pdf','https://synthetic.publisher.example/article-a.pdf','https://synthetic.publisher.example/article-b.pdf','https://synthetic.publisher.example/corrupt.pdf','https://synthetic.publisher.example/encrypted.pdf','https://synthetic.publisher.example/no-contact.pdf','https://synthetic.publisher.example/page-cap.pdf','https://synthetic.publisher.example/scanned.pdf','https://synthetic.publisher.example/wrapped.pdf') THEN 'parse_fixture_pdf' ELSE 'fetch_html' END
$function$;
CREATE OR REPLACE FUNCTION emailmonitor.guard_discovery()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'emailmonitor'
AS $function$
DECLARE parent emailmonitor.jobs;
BEGIN
 SELECT * INTO parent FROM emailmonitor.jobs WHERE organization_id=NEW.organization_id AND id=NEW.job_id FOR SHARE;
 IF TG_OP='UPDATE' AND NEW.generation<>OLD.generation THEN
 PERFORM emailmonitor.execution_control_fence(NEW.organization_id,NEW.job_id);
 IF parent.state<>'paused' OR NEW.generation<>parent.generation OR NEW.revision<>OLD.revision+1
 OR (to_jsonb(NEW)-'generation'-'revision') IS DISTINCT FROM (to_jsonb(OLD)-'generation'-'revision')
 THEN RAISE EXCEPTION 'DISCOVERY_REBASE_DENIED'; END IF;
 RETURN NEW;
 END IF;
 PERFORM emailmonitor.discovery_source_fence(NEW.organization_id,NEW.job_id,NEW.policy_version,NEW.source_id);
 IF NEW.source_id='europe-pmc' AND emailmonitor.registered_open_access_document('europe-pmc',NEW.plan->>'start_url') IS NULL
 THEN RAISE EXCEPTION 'DISCOVERY_POLICY_FENCE' USING ERRCODE='EM006'; END IF;
 IF NEW.source_id='europe-pmc-live' AND NOT COALESCE(emailmonitor.live_source_admitted(NEW.organization_id,'europe-pmc-live',NEW.plan->>'start_url'),false)
 THEN RAISE EXCEPTION 'DISCOVERY_POLICY_FENCE' USING ERRCODE='EM006'; END IF;
 SELECT * INTO parent FROM emailmonitor.jobs WHERE organization_id=NEW.organization_id AND id=NEW.job_id FOR SHARE;
 IF parent.state='running' AND NOT EXISTS(SELECT 1 FROM emailmonitor.execution_items i
 WHERE i.organization_id=NEW.organization_id AND i.job_id=NEW.job_id AND i.work_kind='discover'
 AND i.id::text=current_setting('emailmonitor.execution_item',true)
 AND i.input_url=OLD.checkpoint->>'next_url') THEN
 RAISE EXCEPTION 'EXECUTION_WORK_FENCE' USING ERRCODE='EM010'; END IF;
 IF parent.kind<>'extraction' OR NOT COALESCE(emailmonitor.execution_write_allowed(NEW.organization_id,NEW.job_id),false) OR NEW.generation<>parent.generation
 OR NEW.deletion_generation<>(SELECT deletion_generation FROM emailmonitor.organizations WHERE id=NEW.organization_id)
 THEN RAISE EXCEPTION 'DISCOVERY_JOB_FENCE'; END IF;
 IF NOT EXISTS(SELECT 1 FROM emailmonitor.source_policies p
 JOIN emailmonitor.source_policy_heads h USING(organization_id,source_id)
 JOIN emailmonitor.source_catalog s USING(source_id)
 WHERE p.organization_id=NEW.organization_id AND p.source_id=NEW.source_id
 AND p.version=NEW.policy_version AND p.version=h.current_version AND s.enabled
 AND p.state='approved' AND p.valid_until>clock_timestamp()
 AND p.policy->'allowed_operations' ? emailmonitor.fixture_acquisition_operation(NEW.plan->>'start_url')
 AND (NEW.plan->>'classification'<>'search_results' OR p.policy->'allowed_operations' ? 'search')
 AND NEW.max_articles<=(p.policy->'limits'->>'max_articles_per_job')::integer) THEN RAISE EXCEPTION 'DISCOVERY_POLICY_FENCE' USING ERRCODE='EM006'; END IF;
 IF NEW.plan->>'start_url' IN ('https://synthetic.publisher.example/ambiguous.pdf','https://synthetic.publisher.example/article-a.pdf','https://synthetic.publisher.example/article-b.pdf','https://synthetic.publisher.example/corrupt.pdf','https://synthetic.publisher.example/encrypted.pdf','https://synthetic.publisher.example/no-contact.pdf','https://synthetic.publisher.example/page-cap.pdf','https://synthetic.publisher.example/scanned.pdf','https://synthetic.publisher.example/wrapped.pdf') AND NOT COALESCE((parent.request->'options'->>'allow_pdf')::boolean,true) THEN RAISE EXCEPTION 'PDF_DISABLED' USING ERRCODE='EM006'; END IF;
 IF TG_OP='INSERT' THEN
 IF NEW.revision<>1 THEN RAISE EXCEPTION 'DISCOVERY_INITIAL_REVISION'; END IF;
 ELSE
 IF (NEW.organization_id,NEW.job_id,NEW.generation,NEW.deletion_generation,NEW.source_id,NEW.policy_version,NEW.plan,NEW.max_pages,NEW.max_articles)
 IS DISTINCT FROM (OLD.organization_id,OLD.job_id,OLD.generation,OLD.deletion_generation,OLD.source_id,OLD.policy_version,OLD.plan,OLD.max_pages,OLD.max_articles)
 THEN RAISE EXCEPTION 'DISCOVERY_PLAN_IMMUTABLE'; END IF;
 IF OLD.checkpoint->>'status'<>'pending' OR NEW.revision<>OLD.revision+1 THEN RAISE EXCEPTION 'DISCOVERY_REVISION_FENCE'; END IF;
 END IF;
 RETURN NEW;
END $function$;
CREATE OR REPLACE FUNCTION emailmonitor.guard_article_observation()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'emailmonitor'
AS $function$
DECLARE d emailmonitor.discovery; j emailmonitor.jobs; source_hash text; p jsonb; days integer; registered jsonb; provider_url text; provider_fingerprint text; reuse_bound boolean:=false; oa jsonb;
BEGIN
 registered:=emailmonitor.registered_provider_document(NEW.source_id,NEW.article_url);
 oa:=COALESCE(emailmonitor.registered_open_access_document(NEW.source_id,NEW.article_url),
   emailmonitor.live_open_access_document(NEW.organization_id,NEW.source_id,NEW.article_url,NEW.source_digest));
 IF NOT emailmonitor.privacy_payload_allowed(NEW.organization_id,NEW.observation) OR NOT emailmonitor.privacy_excerpt_allowed(NEW.organization_id,NEW.observed_at,NEW.observation) OR (jsonb_path_exists(NEW.observation,'$.**.excerpt ? (@ != "")') AND EXISTS(SELECT 1 FROM emailmonitor.lifecycle_job_deadlines deadline WHERE deadline.organization_id=NEW.organization_id AND deadline.job_id=NEW.job_id AND deadline.excerpt_deadline<=clock_timestamp())) THEN RAISE EXCEPTION 'PRIVACY_SUPPRESSED' USING ERRCODE='EM014'; END IF;
 PERFORM emailmonitor.discovery_source_fence(NEW.organization_id,NEW.job_id,NEW.policy_version);
 SELECT * INTO d FROM emailmonitor.discovery WHERE organization_id=NEW.organization_id
 AND job_id=NEW.job_id FOR SHARE;
 SELECT * INTO j FROM emailmonitor.jobs WHERE organization_id=NEW.organization_id
 AND id=NEW.job_id FOR SHARE;
 -- The observation's source is its job's server-chosen source; Europe PMC rows are
 -- registered Open Access documents only.
 IF NEW.source_id IS DISTINCT FROM d.source_id OR (NEW.source_id IN ('europe-pmc','europe-pmc-live') AND oa IS NULL)
 THEN RAISE EXCEPTION 'ARTICLE_OBSERVATION_FENCE'; END IF;
 -- BEGIN staged bound-reuse-only checks.
 IF NEW.reused_from_job IS NOT NULL AND NEW.observation->>'route' IN ('pdf','article_xml') THEN
  IF TG_OP<>'INSERT' OR j.state<>'draft' OR NEW.reused_from_job=NEW.job_id
   OR NOT COALESCE(emailmonitor.human_work_tenant_allowed(NEW.organization_id),false)
   OR NOT COALESCE(emailmonitor.job_write_allowed(NEW.organization_id,NEW.job_id),false)
   OR j.request->'reuse'->>'mode' IS DISTINCT FROM 'verified_retained'
  THEN RAISE EXCEPTION 'REUSE_BOUND_SOURCE_DENIED' USING ERRCODE='EM009'; END IF;
  PERFORM emailmonitor.association_parent_fence(NEW.organization_id,NEW.reused_from_job,
   NEW.article_url,NEW.reused_source_revision,false);
  SELECT EXISTS(SELECT 1 FROM emailmonitor.article_observations original
   WHERE original.organization_id=NEW.organization_id AND original.job_id=NEW.reused_from_job
   AND original.article_url=NEW.article_url AND original.revision=NEW.reused_source_revision
   AND original.reused_from_job IS NULL AND original.source_id=NEW.source_id
   AND original.policy_version=NEW.policy_version
   AND original.deletion_generation=NEW.deletion_generation
   AND original.source_digest=NEW.source_digest AND original.observation=NEW.observation
   AND emailmonitor.privacy_job_allowed(NEW.organization_id,original.job_id)
   AND emailmonitor.association_visible(NEW.organization_id,NEW.reused_source_batch)
   AND emailmonitor.retained_reuse_bound_source(NEW.organization_id,original.job_id,
    NEW.reused_source_batch,NEW.article_url)) INTO reuse_bound;
  IF NOT reuse_bound THEN RAISE EXCEPTION 'REUSE_BOUND_SOURCE_DENIED' USING ERRCODE='EM009'; END IF;
 END IF;
 -- END staged bound-reuse-only checks.
 IF j.state='running' AND NOT EXISTS(SELECT 1 FROM emailmonitor.execution_items i
 WHERE i.organization_id=NEW.organization_id AND i.job_id=NEW.job_id AND i.work_kind='article'
 AND i.input_url=NEW.article_url AND i.id::text=current_setting('emailmonitor.execution_item',true)) THEN
 RAISE EXCEPTION 'EXECUTION_WORK_FENCE' USING ERRCODE='EM010'; END IF;
 IF (NEW.generation<>d.generation AND NOT (TG_OP='UPDATE' AND NEW.generation=OLD.generation
 AND j.state='running' AND COALESCE(emailmonitor.execution_write_allowed(NEW.organization_id,NEW.job_id),false)))
 OR NEW.deletion_generation<>d.deletion_generation
 OR NEW.deletion_generation<>(SELECT deletion_generation FROM emailmonitor.organizations
 WHERE id=NEW.organization_id) OR NEW.policy_version<>d.policy_version
 OR NOT (d.checkpoint->'articles' ? NEW.article_url)
 OR NEW.discovery_revision>d.revision OR NEW.observation->>'url' IS DISTINCT FROM NEW.article_url
 OR NEW.observation->>'schema_version' IS DISTINCT FROM '1.0'

 OR NEW.observation->>'identity_association_implemented' IS DISTINCT FROM 'false'
 OR NOT COALESCE((((NEW.article_url='https://synthetic.publisher.example/article-xml.xml' OR registered IS NOT NULL)
 AND NEW.observation->>'parser_version'='elsevier-xml-head-v1'
 AND NEW.observation->>'route'='article_xml'
 AND NEW.observation->>'status' IN ('observed','no_contact','partial','unsupported'))
 OR (oa IS NOT NULL AND NEW.observation->>'parser_version'='open-access-jats-v2'
 AND NEW.observation->>'route'='jats_xml'
 AND NEW.observation->>'status' IN ('observed','no_contact','partial','unsupported'))
 OR ((NEW.article_url<>'https://synthetic.publisher.example/article-xml.xml' AND registered IS NULL AND oa IS NULL AND NEW.article_url NOT IN ('https://synthetic.publisher.example/ambiguous.pdf','https://synthetic.publisher.example/article-a.pdf','https://synthetic.publisher.example/article-b.pdf','https://synthetic.publisher.example/corrupt.pdf','https://synthetic.publisher.example/encrypted.pdf','https://synthetic.publisher.example/no-contact.pdf','https://synthetic.publisher.example/page-cap.pdf','https://synthetic.publisher.example/scanned.pdf','https://synthetic.publisher.example/wrapped.pdf'))
 AND NEW.observation->>'parser_version'='synthetic-html-v1'
 AND NEW.observation->>'route' IN ('html','browser_dom')
 AND NEW.observation->>'status' IN ('observed','no_contact','requires_browser'))
 OR (NEW.article_url IN ('https://synthetic.publisher.example/ambiguous.pdf','https://synthetic.publisher.example/article-a.pdf','https://synthetic.publisher.example/article-b.pdf','https://synthetic.publisher.example/corrupt.pdf','https://synthetic.publisher.example/encrypted.pdf','https://synthetic.publisher.example/no-contact.pdf','https://synthetic.publisher.example/page-cap.pdf','https://synthetic.publisher.example/scanned.pdf','https://synthetic.publisher.example/wrapped.pdf') AND NEW.observation->>'route'='pdf' AND NEW.observation->>'parser_version'='pypdf-6.20.1-synthetic-v1' AND NEW.observation->>'status' IN ('observed','no_contact','partial','unsupported'))),false)
 OR COALESCE(jsonb_typeof(NEW.observation->'authors'),'')<>'array'
 OR COALESCE(jsonb_typeof(NEW.observation->'candidates'),'')<>'array'
 OR jsonb_array_length(NEW.observation->'authors') NOT BETWEEN (CASE WHEN NEW.observation->>'status'='unsupported' THEN 0 ELSE 1 END) AND 100
 OR jsonb_array_length(NEW.observation->'candidates')>100
 OR COALESCE(NEW.observation->>'content_digest','') !~ '^[0-9a-f]{64}$'
 THEN RAISE EXCEPTION 'ARTICLE_OBSERVATION_FENCE'; END IF;
 SELECT policy INTO p FROM emailmonitor.source_policies WHERE organization_id=NEW.organization_id
 AND source_id=NEW.source_id AND version=NEW.policy_version;
 IF j.request->>'purpose' IS DISTINCT FROM p->>'purpose'
 OR NOT (p->'allowed_operations' ? 'extract_contacts')
 OR (p->'retention'->>'contact_days')::integer<=0
 OR NOT (p->'allowed_operations' ? emailmonitor.fixture_acquisition_operation(NEW.article_url))
 THEN RAISE EXCEPTION 'ARTICLE_OBSERVATION_PERMISSION'; END IF;
 days := (p->'retention'->>'contact_days')::integer;
 IF jsonb_path_exists(NEW.observation,'$.**.excerpt ? (@ != "")') THEN
 IF NOT (p->'allowed_operations' ? 'retain_excerpt')
 OR (p->'retention'->>'excerpt_days')::integer<=0
 THEN RAISE EXCEPTION 'ARTICLE_OBSERVATION_EXCERPT'; END IF;
 days := LEAST(days,(p->'retention'->>'excerpt_days')::integer);
 END IF;
 NEW.observed_at := clock_timestamp();
 NEW.expires_at := NEW.observed_at+make_interval(days=>days);
 source_hash := CASE NEW.article_url
 WHEN 'https://synthetic.publisher.example/ambiguous.pdf' THEN '7ff5d5fe802aa77b1ce845f9ebb2fcfbe98e556f96836716045e949ee7645306'
 WHEN 'https://synthetic.publisher.example/article-a.pdf' THEN 'a216f8bde348256ee912f592956dfc66ea83b106e2f4c05b3c6a28f5e6cfd9cc'
 WHEN 'https://synthetic.publisher.example/article-b.pdf' THEN 'e24a7228b39e04c6f56203317ef90300c6a8b622b16f3672c8cc83784d0d0b8a'
 WHEN 'https://synthetic.publisher.example/corrupt.pdf' THEN 'bfdd8c6384be76b5ab1ed6f2aa9a2a3fdcb49c8f62ffda3bdcb85091bc14b111'
 WHEN 'https://synthetic.publisher.example/encrypted.pdf' THEN '4e253514d7bb1007937cc7456821c9b5393a275e748658847208590029e4b18e'
 WHEN 'https://synthetic.publisher.example/no-contact.pdf' THEN '3db38695a632f805b3b56571f12c133bbd80c56d4cddcbc812a025876e8e1d59'
 WHEN 'https://synthetic.publisher.example/page-cap.pdf' THEN '8e64ad429519fe6f45c17902e032e57f4d0568f3809475bb350f6f532878cb59'
 WHEN 'https://synthetic.publisher.example/scanned.pdf' THEN 'a1c762aad46bd8f0eda32a51dee4d8026ac7800c38b4e1f04578d5d9ee98d089'
 WHEN 'https://synthetic.publisher.example/wrapped.pdf' THEN 'ee5449815873cca0eca7e919b340d0598b1863f4bf439a9b4eef14fae6b893fb'
 WHEN 'https://synthetic.publisher.example/article-xml.xml' THEN 'ecffa55455f07f6205a1bb2ab6bc30f7e2528845eae757a17c32d88c5fa4ec30'
 WHEN 'https://synthetic.publisher.example/article-a.html' THEN '33c3bddb62834da34acb300b7c0bd7bb4c8728fb57e5ece43b8fc4e81920c3f0'
 WHEN 'https://synthetic.publisher.example/article-b.html' THEN '87cd02138f7cc3dfa921ccdf9b2a1613e21529c1c89c3f36fcf36fd0ba8530b1'
 WHEN 'https://synthetic.publisher.example/tooltip.html' THEN 'f5ef425b50becc43b78b5a94c120c698d2c11d3d394325112d02355a0c27a893'
 WHEN 'https://synthetic.publisher.example/no-contact.html' THEN 'e743113b240ab1e931df471a9a3d8bd0137fc89157d69803a9238de3c8985b01' END;
 IF registered IS NOT NULL THEN source_hash:=registered->>'content_digest'; END IF;
 IF oa IS NOT NULL THEN source_hash:=oa->>'content_digest'; END IF;
 -- Exact new authored bytes; prior pinned bytes remain valid retained history.
 IF NEW.article_url='https://synthetic.publisher.example/article-a.html' AND NEW.source_digest='a776106710399f4aa596f42430b5a5283b0d0ea8efafd55460ef2c83782884df' THEN source_hash:='a776106710399f4aa596f42430b5a5283b0d0ea8efafd55460ef2c83782884df'; END IF;
 IF NEW.source_digest IS DISTINCT FROM source_hash
 OR (NEW.observation->>'route'='html' AND NEW.observation->>'content_digest'<>source_hash)
 OR (NEW.observation->>'route'='html' AND NEW.observation->>'acquisition_digest' IS DISTINCT FROM source_hash)
 OR (NEW.observation->>'route'='browser_dom' AND NEW.observation->>'acquisition_digest'
 IS DISTINCT FROM '7c26b49fe73a02899f77c88ebea70abb1f256399b66ed9c3b41eab12b587f9e3')
 OR (NEW.observation->>'route'='browser_dom' AND (
 NEW.article_url<>'https://synthetic.publisher.example/tooltip.html'
 OR NOT COALESCE((j.request->'options'->>'allow_browser')::boolean,true)
 OR NOT EXISTS(SELECT 1 FROM emailmonitor.source_policies p
 WHERE p.organization_id=NEW.organization_id AND p.source_id=NEW.source_id
 AND p.version=NEW.policy_version AND p.policy->'allowed_operations' ? 'browser')))
 OR (NEW.observation->>'status'='observed' AND jsonb_array_length(NEW.observation->'candidates')=0)
 OR (NEW.observation->>'status' NOT IN ('observed','partial') AND jsonb_array_length(NEW.observation->'candidates')<>0)
 THEN RAISE EXCEPTION 'ARTICLE_OBSERVATION_PROVENANCE'; END IF;
 IF EXISTS(SELECT 1 FROM jsonb_array_elements(NEW.observation->'candidates') candidate
 WHERE COALESCE(candidate->>'association_status','') NOT IN ('unmatched','needs_review')
 OR candidate->>'technical_status' IS DISTINCT FROM 'not_checked'
 OR candidate->>'delivery_status' IS DISTINCT FROM 'unverified'
 OR candidate->>'outreach_eligibility' IS DISTINCT FROM 'not_assessed')
 THEN RAISE EXCEPTION 'ARTICLE_OBSERVATION_NOT_ASSOCIATION'; END IF;


 IF NEW.observation->>'route'='pdf' AND (
 (j.state<>'running' AND NOT reuse_bound) OR NEW.observation->>'content_digest' IS DISTINCT FROM source_hash
 OR NEW.observation->>'retention_profile' IS DISTINCT FROM 'authored-pdf-retention-v1'
 OR NEW.observation->>'input_mode' IS DISTINCT FROM 'authored_local_fixture'
 OR NEW.observation->>'isolation_profile' IS DISTINCT FROM 'network-none-parser-v1'
 OR NEW.observation->'ocr_implemented' IS DISTINCT FROM 'false'::jsonb
 OR NOT COALESCE((j.request->'options'->>'allow_pdf')::boolean,true)
 OR octet_length(NEW.observation::text)>131072
 OR (NOT reuse_bound AND NEW.observation->'binding' IS DISTINCT FROM jsonb_build_object(
 'organization',NEW.organization_id,'job',NEW.job_id,'item',current_setting('emailmonitor.execution_item',true),
 'generation',NEW.generation,'deletion_generation',NEW.deletion_generation,
 'policy_version',NEW.policy_version,'discovery_revision',NEW.discovery_revision))
 OR NEW.observation->'excerpts_retained' IS DISTINCT FROM to_jsonb(jsonb_path_exists(NEW.observation,'$.**.excerpt ? (@ != "")'))
 OR (NEW.observation->>'status' IN ('observed','no_contact') AND
 (NEW.observation->'complete_scan' IS DISTINCT FROM 'true'::jsonb OR NEW.observation->>'reason' IS DISTINCT FROM 'complete'))
 OR (NEW.observation->>'status'='partial' AND
 (NEW.observation->'complete_scan' IS DISTINCT FROM 'false'::jsonb OR NEW.observation->>'reason' IS DISTINCT FROM 'page_cap'))
 OR (NEW.observation->>'status'='unsupported' AND
 (jsonb_array_length(NEW.observation->'authors')<>0 OR jsonb_array_length(NEW.observation->'candidates')<>0
 OR NEW.observation->'complete_scan' IS DISTINCT FROM 'false'::jsonb)))
 THEN RAISE EXCEPTION 'PDF_OBSERVATION_PROVENANCE'; END IF;
 IF NEW.observation->>'route'='article_xml' AND (
 (j.state<>'running' AND NOT reuse_bound) OR NEW.observation->>'content_digest' IS DISTINCT FROM source_hash
 OR NEW.observation->>'acquisition_digest' IS DISTINCT FROM source_hash
 OR NEW.observation->>'canonical_url' IS DISTINCT FROM CASE WHEN registered IS NULL THEN 'https://api.elsevier.com/content/article/doi/10.9999/synthetic.1' ELSE 'https://api.elsevier.com/content/article/'||(registered->'identifier'->>'kind')||'/'||(registered->'identifier'->>'value') END
 OR NEW.observation->'requested_identifier' IS DISTINCT FROM COALESCE(registered->'identifier','{"kind":"doi","value":"10.9999/synthetic.1"}'::jsonb)
 OR NEW.observation->>'source_profile' IS DISTINCT FROM COALESCE(registered->>'source_profile','article_retrieval_response')
 OR NEW.observation->>'isolation_profile' IS DISTINCT FROM 'network-none-parser-v1'
 OR NEW.observation->'preferred_metadata' IS DISTINCT FROM '{"title":null,"journal":null,"publication_date":null,"doi":null}'::jsonb
 OR (NOT reuse_bound AND NEW.observation->'binding' IS DISTINCT FROM jsonb_build_object(
 'organization',NEW.organization_id::text,'job',NEW.job_id::text,
 'item',current_setting('emailmonitor.execution_item',true),
 'generation',NEW.generation,'deletion_generation',NEW.deletion_generation,
 'policy_version',NEW.policy_version,'discovery_revision',NEW.discovery_revision))
 OR NEW.observation->'excerpts_retained' IS DISTINCT FROM to_jsonb(jsonb_path_exists(NEW.observation,'$.**.excerpt ? (@ != "")'))
 OR (NEW.observation->>'status' IN ('partial','unsupported') AND COALESCE(jsonb_array_length(NEW.observation->'reasons'),0)=0)
 OR (NEW.observation->>'status'='unsupported' AND jsonb_array_length(NEW.observation->'authors')<>0)
 OR EXISTS(SELECT 1 FROM jsonb_array_elements(NEW.observation->'candidates') candidate WHERE
 COALESCE(jsonb_typeof(candidate->'association_evidence'),'')<>'array'
 OR (jsonb_array_length(candidate->'author_positions')>0)<>(jsonb_array_length(candidate->'association_evidence')>0))
 ) THEN RAISE EXCEPTION 'XML_OBSERVATION_PROVENANCE'; END IF;
 IF (oa IS NOT NULL)<>(NEW.observation->>'route' IS NOT DISTINCT FROM 'jats_xml')
 THEN RAISE EXCEPTION 'JATS_OBSERVATION_PROVENANCE'; END IF;
 IF oa IS NOT NULL AND (
 j.state<>'running' OR NEW.reused_from_job IS NOT NULL
 OR NEW.observation->>'content_digest' IS DISTINCT FROM source_hash
 OR NEW.observation->>'acquisition_digest' IS DISTINCT FROM source_hash
 OR NEW.observation->>'canonical_url' IS DISTINCT FROM oa->>'canonical_url'
 OR NEW.observation->'requested_identifier' IS DISTINCT FROM jsonb_build_object('kind','pmcid','value',oa->>'pmcid')
 OR NEW.observation->>'full_text_provider' IS DISTINCT FROM 'europe-pmc'
 OR NEW.observation->>'isolation_profile' IS DISTINCT FROM 'network-none-parser-v1'
 OR COALESCE(jsonb_typeof(NEW.observation->'license_category'),'')<>'string'
 OR NEW.observation->>'license_category' NOT IN ('cc0','cc-by','cc-by-sa','cc-by-nd','cc-by-nc','cc-by-nc-sa','cc-by-nc-nd','public-domain','other','unknown')
 OR (SELECT array_agg(k ORDER BY k COLLATE "C") FROM jsonb_object_keys(NEW.observation) k) IS DISTINCT FROM ARRAY['acquisition_digest','article_pmcid','authors','binding','candidates','canonical_url','content_digest','excerpts_retained','full_text_provider','identity_association_implemented','isolation_profile','keywords','license_category','license_url','parser_version','preferred_metadata','reasons','requested_identifier','route','schema_version','status','url']::text[]
 OR jsonb_path_exists(NEW.observation,'$.**.excerpt ? (@.type() != "string")')
 OR COALESCE(jsonb_typeof(NEW.observation->'keywords'),'')<>'array'
 OR EXISTS(SELECT 1 FROM jsonb_array_elements(NEW.observation->'keywords') kw
  WHERE jsonb_typeof(kw)<>'string' OR length(kw#>>'{}')>300)
 OR octet_length(NEW.observation::text)>131072
 OR NEW.observation->'binding' IS DISTINCT FROM jsonb_build_object(
 'organization',NEW.organization_id::text,'job',NEW.job_id::text,
 'item',current_setting('emailmonitor.execution_item',true),
 'generation',NEW.generation,'deletion_generation',NEW.deletion_generation,
 'policy_version',NEW.policy_version,'discovery_revision',NEW.discovery_revision)
 OR NEW.observation->'excerpts_retained' IS DISTINCT FROM to_jsonb(jsonb_path_exists(NEW.observation,'$.**.excerpt ? (@ != "")'))
 OR COALESCE(jsonb_typeof(NEW.observation->'reasons'),'')<>'array'
 OR (jsonb_array_length(NEW.observation->'reasons')>0)<>(NEW.observation->>'status'='partial')
 OR (NEW.observation->>'status'='unsupported' AND jsonb_array_length(NEW.observation->'authors')<>0)
 OR EXISTS(SELECT 1 FROM jsonb_array_elements(NEW.observation->'reasons') r WHERE r IS DISTINCT FROM '"authors_truncated"'::jsonb)
 OR EXISTS(SELECT 1 FROM jsonb_array_elements(NEW.observation->'candidates') c
  WHERE COALESCE(jsonb_typeof(c->'author_positions'),'')<>'array'
  OR EXISTS(SELECT 1 FROM jsonb_array_elements(c->'author_positions') pos
   WHERE NOT EXISTS(SELECT 1 FROM jsonb_array_elements(NEW.observation->'authors') au WHERE au->'position'=pos)))
 ) THEN RAISE EXCEPTION 'JATS_OBSERVATION_PROVENANCE'; END IF;
 IF registered IS NULL THEN
 IF COALESCE(NEW.observation->'provider','null'::jsonb)<>'null'::jsonb THEN RAISE EXCEPTION 'PROVIDER_OBSERVATION_PROVENANCE'; END IF;
 ELSE
 provider_url:='https://api.elsevier.com/content/article/'||(registered->'identifier'->>'kind')||'/'||(registered->'identifier'->>'value')||'?view=FULL';
 provider_fingerprint:=CASE NEW.article_url WHEN 'https://synthetic.publisher.example/provider-doi.xml' THEN 'f41f2ceb619c6ad8d0eb1ca19854261f317825ecd5721a93fa53634de16bc7ea' WHEN 'https://synthetic.publisher.example/provider-pii.xml' THEN '1515cf9338a6f89e02d4ba88150828423f25ed87356e3bd13214b8b332e0ed92' END;
 IF provider_fingerprint IS NULL OR NEW.observation->'provider' IS DISTINCT FROM jsonb_build_object(
 'source_id',NEW.source_id,'acquisition_mode','controlled_fixture','transport_url',provider_url,
 'request_fingerprint',provider_fingerprint,'requested_view','FULL')
 THEN RAISE EXCEPTION 'PROVIDER_OBSERVATION_PROVENANCE'; END IF;
 END IF;
 IF TG_OP='INSERT' THEN
 IF NEW.revision<>1 OR NEW.discovery_revision<>d.revision
 THEN RAISE EXCEPTION 'ARTICLE_OBSERVATION_REVISION'; END IF;
 ELSE
 IF (NEW.organization_id,NEW.job_id,NEW.article_url,NEW.generation,
 NEW.deletion_generation,NEW.policy_version,NEW.discovery_revision,NEW.source_digest)
 IS DISTINCT FROM (OLD.organization_id,OLD.job_id,OLD.article_url,OLD.generation,
 OLD.deletion_generation,OLD.policy_version,OLD.discovery_revision,OLD.source_digest)
 OR NEW.revision<>OLD.revision+1 OR OLD.observation->>'status'<>'requires_browser'
 OR NEW.observation->>'route'<>'browser_dom' OR NEW.observation->>'status'<>'observed'
 THEN RAISE EXCEPTION 'ARTICLE_OBSERVATION_IMMUTABLE'; END IF;
 END IF;
 RETURN NEW;
END $function$;
CREATE OR REPLACE FUNCTION emailmonitor.guard_source_policy()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'emailmonitor'
AS $function$
DECLARE p jsonb; catalog emailmonitor.source_catalog; keys integer;
BEGIN
 IF TG_OP='UPDATE' THEN
   IF (NEW.organization_id,NEW.source_id,NEW.version,NEW.policy,NEW.created_by,NEW.valid_until)
      IS DISTINCT FROM
      (OLD.organization_id,OLD.source_id,OLD.version,OLD.policy,OLD.created_by,OLD.valid_until) THEN
     RAISE EXCEPTION 'POLICY_VERSION_IMMUTABLE';
   END IF;
   IF NEW.state='approved' AND (NEW.valid_until<=now() OR NEW.approved_at IS NULL) THEN
     RAISE EXCEPTION 'APPROVAL_EXPIRY_REQUIRED'; END IF;
   IF NEW.state=OLD.state OR NOT (
      (OLD.state='pending_review' AND NEW.state IN ('approved','revoked')) OR
      (OLD.state='approved' AND NEW.state IN ('suspended','revoked','expired')) OR
      (OLD.state='suspended' AND NEW.state='revoked')) THEN
     RAISE EXCEPTION 'INVALID_POLICY_TRANSITION';
   END IF;
   NEW.row_version=OLD.row_version+1;
 ELSE
   IF NEW.version<>(SELECT current_version+1 FROM emailmonitor.source_policy_heads
      WHERE organization_id=NEW.organization_id AND source_id=NEW.source_id) THEN
     RAISE EXCEPTION 'CURRENT_VERSION_REQUIRED'; END IF;
   IF NEW.state<>'pending_review' OR NEW.reviewed_by IS NOT NULL OR NEW.approved_at IS NOT NULL
      OR NEW.row_version<>1 THEN RAISE EXCEPTION 'REVIEW_REQUIRED'; END IF;
 END IF;
 SELECT * INTO catalog FROM emailmonitor.source_catalog WHERE source_id=NEW.source_id;
 p=NEW.policy;
 IF NEW.state='approved' AND p->>'permission_reference' IS NULL THEN
   RAISE EXCEPTION 'APPROVAL_PERMISSION_REQUIRED'; END IF;
 SELECT count(*) INTO keys FROM jsonb_object_keys(p);
 IF COALESCE(catalog.source_id IS NULL OR keys<>12 OR NOT p ?& ARRAY[
   'execution_mode','purpose','allowed_hosts','allowed_operations','permission_reference',
   'credential_reference','allowed_regions','robots_handling','limits','retention',
   'export_contacts_allowed','valid_until'] OR
   p->>'purpose'<>'academic_contact_research' OR p->'credential_reference'<>'null'::jsonb OR
   catalog.execution_mode NOT IN ('fixture','live') OR
   (catalog.execution_mode='fixture' AND (p->>'execution_mode'<>'fixture' OR
     p->'allowed_hosts'<>'["synthetic.publisher.example"]'::jsonb OR
     p->'allowed_regions'<>'["test-only"]'::jsonb OR p->>'robots_handling'<>'fixture_no_network')) OR
   (catalog.execution_mode='live' AND (p->>'execution_mode'<>'live' OR
     p->'allowed_hosts'<>'["www.ebi.ac.uk"]'::jsonb OR
     p->'allowed_regions'<>'["provider-hosted"]'::jsonb OR p->>'robots_handling'<>'provider_api_terms')) OR
   jsonb_typeof(p->'allowed_operations')<>'array' OR
   jsonb_array_length(p->'allowed_operations') NOT BETWEEN 1 AND 8 OR
   EXISTS(SELECT 1 FROM jsonb_array_elements_text(p->'allowed_operations') AS op
     WHERE NOT op=ANY(catalog.allowed_operations)) OR
   (SELECT count(*) FROM jsonb_array_elements_text(p->'allowed_operations'))<>
   (SELECT count(DISTINCT op) FROM jsonb_array_elements_text(p->'allowed_operations') AS op) OR
   p->'export_contacts_allowed' NOT IN ('true'::jsonb,'false'::jsonb) OR
   (p->>'export_contacts_allowed')::boolean<>(p->'allowed_operations' ? 'export_contacts') OR
   jsonb_typeof(p->'limits')<>'object' OR
   (SELECT count(*) FROM jsonb_object_keys(p->'limits'))<>3 OR
   NOT p->'limits' ?& ARRAY['max_concurrent_requests','min_request_interval_seconds','max_articles_per_job'] OR
   jsonb_typeof(p->'retention')<>'object' OR
   (SELECT count(*) FROM jsonb_object_keys(p->'retention'))<>3 OR
   NOT p->'retention' ?& ARRAY['raw_hours','excerpt_days','contact_days'] OR
   (p->'limits'->>'max_concurrent_requests')::numeric<>1 OR
   (p->'limits'->>'min_request_interval_seconds')::numeric NOT BETWEEN CASE catalog.execution_mode WHEN 'live' THEN 1 ELSE 5 END AND 86400 OR
   (p->'limits'->>'max_articles_per_job')::numeric NOT BETWEEN 1 AND 500 OR
   (p->'retention'->>'raw_hours')::numeric NOT BETWEEN 0 AND 24 OR
   (p->'retention'->>'excerpt_days')::numeric NOT BETWEEN 0 AND 30 OR
   (p->'retention'->>'contact_days')::numeric NOT BETWEEN 0 AND 90 OR
   ((p->'retention'->>'excerpt_days')::numeric>0 AND NOT p->'allowed_operations' ? 'retain_excerpt') OR
   (p->>'permission_reference' IS NOT NULL AND
    NOT p->>'permission_reference' ~ '^[a-zA-Z0-9_-]{1,100}$') OR
   EXISTS(SELECT 1 FROM jsonb_each(p->'limits') e WHERE jsonb_typeof(e.value)<>'number') OR
   EXISTS(SELECT 1 FROM jsonb_each(p->'retention') e WHERE jsonb_typeof(e.value)<>'number'
     OR e.value::text !~ '^[0-9]+$') OR
   (p->'limits'->>'max_articles_per_job') !~ '^[0-9]+$' OR
   (p->>'valid_until')::timestamptz<>NEW.valid_until,true) THEN
   RAISE EXCEPTION 'PLATFORM_POLICY_CEILING';
 END IF;
 RETURN NEW;
END $function$
;
CREATE OR REPLACE FUNCTION emailmonitor.fixture_admission_claim(p_org uuid, p_job uuid, p_url text, p_nonce uuid, p_seconds integer)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'emailmonitor'
AS $function$
DECLARE j emailmonitor.jobs; d emailmonitor.discovery; v_pool text; reference uuid; inherited boolean;
BEGIN
 IF NOT emailmonitor.work_execution_allowed(p_org,p_job)
 OR (p_url NOT IN ('https://synthetic.publisher.example/search-page-1.html','https://synthetic.publisher.example/search-page-2.html',
 'https://synthetic.publisher.example/article-a.html','https://synthetic.publisher.example/article-b.html',
 'https://synthetic.publisher.example/tooltip.html','https://synthetic.publisher.example/no-contact.html','https://synthetic.publisher.example/article-xml.xml','https://synthetic.publisher.example/provider-search-0.json','https://synthetic.publisher.example/provider-doi.xml','https://synthetic.publisher.example/provider-pii.xml','https://synthetic.publisher.example/oa/PMC10293847.xml','https://synthetic.publisher.example/oa/PMC1234567.xml','https://synthetic.publisher.example/oa/PMC887766.xml','https://synthetic.publisher.example/oa/PMC7700001.xml','https://synthetic.publisher.example/ambiguous.pdf','https://synthetic.publisher.example/article-a.pdf','https://synthetic.publisher.example/article-b.pdf','https://synthetic.publisher.example/corrupt.pdf','https://synthetic.publisher.example/encrypted.pdf','https://synthetic.publisher.example/no-contact.pdf','https://synthetic.publisher.example/page-cap.pdf','https://synthetic.publisher.example/scanned.pdf','https://synthetic.publisher.example/wrapped.pdf') AND NOT COALESCE(emailmonitor.live_source_admitted(p_org,'europe-pmc-live',p_url),false)) THEN
 RAISE EXCEPTION 'ADMINISTRATION_SCOPE_DENIED' USING ERRCODE='EM013'; END IF;
 SELECT * INTO j FROM emailmonitor.jobs WHERE organization_id=p_org AND id=p_job FOR UPDATE;
 SELECT * INTO d FROM emailmonitor.discovery WHERE organization_id=p_org AND job_id=p_job;
 IF j.id IS NULL OR d.job_id IS NULL OR j.state NOT IN ('draft','running') THEN
 RAISE EXCEPTION 'ADMINISTRATION_SCOPE_DENIED' USING ERRCODE='EM013'; END IF;
 PERFORM emailmonitor.discovery_source_fence(p_org,p_job,d.policy_version);
 IF NOT (d.checkpoint->'articles' ? p_url) AND NOT (d.checkpoint->'pages' ? p_url)
 AND d.checkpoint->>'next_url' IS DISTINCT FROM p_url THEN
 RAISE EXCEPTION 'ADMINISTRATION_SCOPE_DENIED' USING ERRCODE='EM013'; END IF;
 v_pool:=CASE WHEN d.checkpoint->'articles' ? p_url THEN 'parse' ELSE 'fixture_io' END;
 IF j.state='running' THEN
 inherited:=COALESCE(emailmonitor.execution_write_allowed(p_org,p_job),false) AND EXISTS(
 SELECT 1 FROM emailmonitor.execution_items i WHERE i.organization_id=p_org AND i.job_id=p_job
 AND i.id::text=current_setting('emailmonitor.execution_item',true) AND i.input_url=p_url);
 IF NOT inherited THEN RAISE EXCEPTION 'ADMINISTRATION_SCOPE_DENIED' USING ERRCODE='EM013'; END IF;
 RETURN jsonb_build_object('admitted',true,'inherited',true,'reference',null);
 END IF;
 IF emailmonitor.execution_budget_exhausted(p_org,p_job) THEN
 RETURN jsonb_build_object('admitted',false,'inherited',false,'reference',null); END IF;
 reference:=md5(p_org::text||':'||p_job::text||':fixture:'||p_url)::uuid;
 inherited:=emailmonitor.admission_try(p_org,p_job,reference,v_pool,j.generation,p_nonce,p_seconds);
 RETURN jsonb_build_object('admitted',inherited,'inherited',false,'reference',reference);
END $function$;
CREATE OR REPLACE FUNCTION emailmonitor.association_parent_fence(p_org uuid, p_job uuid, p_url text, p_revision bigint, p_write boolean DEFAULT false)
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'emailmonitor'
AS $function$
DECLARE o emailmonitor.organizations; j emailmonitor.jobs; a emailmonitor.article_observations;
 p emailmonitor.source_policies; h emailmonitor.source_policy_heads; s emailmonitor.source_catalog;
 session_row emailmonitor.sessions; identity_row emailmonitor.identities; v_source text;
BEGIN
 IF NOT COALESCE(emailmonitor.human_work_tenant_allowed(p_org),false) AND
 NOT emailmonitor.service_job_visible(p_org,p_job) THEN
 RAISE EXCEPTION 'ASSOCIATION_DENIED' USING ERRCODE='EM009'; END IF;
 PERFORM emailmonitor.work_authority_fence(p_org);
 -- Non-locking source lookup from the observation row; the locks below keep their order.
 v_source:=(SELECT x.source_id FROM emailmonitor.article_observations x WHERE x.organization_id=p_org AND x.job_id=p_job AND x.article_url=p_url);
 SELECT * INTO o FROM emailmonitor.organizations WHERE id=p_org FOR SHARE;
 SELECT * INTO j FROM emailmonitor.jobs WHERE organization_id=p_org AND id=p_job FOR SHARE;
 SELECT * INTO s FROM emailmonitor.source_catalog WHERE source_id=v_source FOR SHARE;
 SELECT * INTO h FROM emailmonitor.source_policy_heads WHERE organization_id=p_org AND source_id=v_source FOR SHARE;
 SELECT * INTO p FROM emailmonitor.source_policies WHERE organization_id=p_org AND source_id=v_source AND version=h.current_version FOR SHARE;
 SELECT * INTO a FROM emailmonitor.article_observations WHERE organization_id=p_org AND job_id=p_job AND article_url=p_url FOR SHARE;
 IF o.status IS DISTINCT FROM 'active' OR j.id IS NULL OR a.article_url IS NULL
 OR j.kind<>'extraction' OR a.source_id IS DISTINCT FROM v_source
 OR (p_write AND (NOT COALESCE(emailmonitor.execution_write_allowed(p_org,p_job),false)
 OR (j.state='draft' AND j.generation<>a.generation)
 OR (j.state='running' AND NOT EXISTS(SELECT 1 FROM emailmonitor.execution_items i
 WHERE i.organization_id=p_org AND i.job_id=p_job AND i.work_kind='article' AND i.input_url=p_url
 AND i.id::text=current_setting('emailmonitor.execution_item',true)))))
 OR a.deletion_generation<>o.deletion_generation
 OR a.revision<>p_revision OR a.expires_at<=clock_timestamp()
 OR NOT COALESCE(s.enabled,false) OR p.state IS DISTINCT FROM 'approved'
 OR p.valid_until<=clock_timestamp() OR p.version<>a.policy_version
 OR j.request->>'purpose' IS DISTINCT FROM p.policy->>'purpose'
 OR NOT COALESCE(p.policy->'allowed_operations' ? 'extract_contacts',false)
 OR NOT COALESCE('extract_contacts'=ANY(s.allowed_operations),false)
 OR (NOT COALESCE('synthetic.publisher.example'=ANY(s.allowed_hosts),false) AND NOT COALESCE(emailmonitor.live_source_admitted(p_org,s.source_id,p_url),false))
 OR (NOT COALESCE(p.policy->'allowed_hosts' ? 'synthetic.publisher.example',false) AND NOT COALESCE(emailmonitor.live_source_admitted(p_org,s.source_id,p_url),false))
 OR COALESCE((p.policy->'retention'->>'contact_days')::integer,0)<=0
 OR (NOT COALESCE(s.support->'routes_by_operation'->'extract_contacts' ? replace(p_url,'https://synthetic.publisher.example',''),false) AND NOT COALESCE(emailmonitor.live_source_admitted(p_org,s.source_id,p_url),false))
 OR (a.observation->>'route'='pdf' AND (NOT COALESCE(p.policy->'allowed_operations' ? 'parse_fixture_pdf',false) OR NOT COALESCE('parse_fixture_pdf'=ANY(s.allowed_operations),false)))
 OR (a.observation->>'route'='browser_dom' AND (NOT COALESCE(p.policy->'allowed_operations' ? 'browser',false) OR NOT COALESCE('browser'=ANY(s.allowed_operations),false)))
 OR (jsonb_path_exists(a.observation,'$.**.excerpt ? (@ != "")') AND (
 NOT COALESCE(p.policy->'allowed_operations' ? 'retain_excerpt',false) OR NOT COALESCE('retain_excerpt'=ANY(s.allowed_operations),false) OR COALESCE((p.policy->'retention'->>'excerpt_days')::integer,0)<=0))
 THEN RAISE EXCEPTION 'ASSOCIATION_DENIED' USING ERRCODE='EM009'; END IF;
END $function$;
CREATE OR REPLACE FUNCTION emailmonitor.association_visible(p_org uuid, p_batch uuid)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'emailmonitor'
AS $function$
DECLARE b emailmonitor.association_batches;
BEGIN
 IF NOT COALESCE(emailmonitor.human_work_tenant_allowed(p_org),false) AND NOT emailmonitor.service_batch_visible(p_org,p_batch) THEN RETURN false; END IF;
 IF NOT emailmonitor.privacy_job_allowed(p_org,(SELECT job_id FROM emailmonitor.association_batches WHERE organization_id=p_org AND id=p_batch)) THEN RETURN false; END IF;
 IF NOT COALESCE(emailmonitor.work_tenant_allowed(p_org),false) THEN RETURN false; END IF;
 SELECT * INTO b FROM emailmonitor.association_batches WHERE organization_id=p_org AND id=p_batch;
 RETURN b.id IS NOT NULL AND EXISTS(SELECT 1 FROM emailmonitor.article_observations a WHERE a.organization_id=p_org AND a.job_id=b.job_id AND a.article_url=b.article_url AND emailmonitor.privacy_payload_allowed(p_org,a.observation) AND NOT EXISTS(SELECT 1 FROM emailmonitor.lifecycle_configuration c WHERE c.organization_id=p_org AND jsonb_path_exists(a.observation,'$.**.excerpt ? (@ != "")') AND a.observed_at+make_interval(days=>(c.retention->>'excerpt_days')::integer)<=clock_timestamp())) AND b.sealed AND b.expires_at>statement_timestamp() AND emailmonitor.work_authority_current(p_org) AND EXISTS(
 SELECT 1 FROM emailmonitor.article_observations a JOIN emailmonitor.jobs j ON j.organization_id=a.organization_id AND j.id=a.job_id
 JOIN emailmonitor.organizations o ON o.id=a.organization_id
 JOIN emailmonitor.source_policy_heads h ON h.organization_id=a.organization_id AND h.source_id=a.source_id
 JOIN emailmonitor.source_policies p ON p.organization_id=h.organization_id AND p.source_id=h.source_id AND p.version=h.current_version
 JOIN emailmonitor.source_catalog s ON s.source_id=p.source_id
 WHERE a.organization_id=p_org AND a.job_id=b.job_id AND a.article_url=b.article_url
 AND a.revision=b.source_revision AND a.policy_version=b.policy_version
 AND a.generation=b.generation AND j.kind='extraction' AND j.kind='extraction'
 AND a.deletion_generation=b.deletion_generation AND o.deletion_generation=b.deletion_generation AND o.status='active'
 AND a.expires_at>statement_timestamp() AND s.enabled AND p.state='approved' AND p.valid_until>statement_timestamp()
 AND p.version=b.policy_version AND a.policy_version=b.policy_version
 AND j.request->>'purpose'=p.policy->>'purpose' AND p.policy->'allowed_operations' ? 'extract_contacts'
 AND 'extract_contacts'=ANY(s.allowed_operations) AND (('synthetic.publisher.example'=ANY(s.allowed_hosts)
 AND p.policy->'allowed_hosts' ? 'synthetic.publisher.example'
 AND s.support->'routes_by_operation'->'extract_contacts' ? replace(b.article_url,'https://synthetic.publisher.example',''))
 OR COALESCE(emailmonitor.live_source_admitted(p_org,s.source_id,b.article_url),false))
 AND (p.policy->'retention'->>'contact_days')::integer>0
 AND (a.observation->>'route'<>'pdf' OR (p.policy->'allowed_operations' ? 'parse_fixture_pdf' AND 'parse_fixture_pdf'=ANY(s.allowed_operations)))
 AND (a.observation->>'route' NOT IN ('article_xml','jats_xml') OR (p.policy->'allowed_operations' ? 'fetch_xml' AND 'fetch_xml'=ANY(s.allowed_operations)))
 AND (a.observation->>'route'<>'browser_dom' OR (p.policy->'allowed_operations' ? 'browser' AND 'browser'=ANY(s.allowed_operations)))
 AND (NOT jsonb_path_exists(a.observation,'$.**.excerpt ? (@ != "")') OR (
 p.policy->'allowed_operations' ? 'retain_excerpt' AND 'retain_excerpt'=ANY(s.allowed_operations) AND (p.policy->'retention'->>'excerpt_days')::integer>0)));
END $function$;
CREATE OR REPLACE FUNCTION emailmonitor.publication_batch_state(p_org uuid, p_batch uuid)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'emailmonitor'
AS $function$
DECLARE b emailmonitor.association_batches;
BEGIN
 IF NOT emailmonitor.privacy_job_state(p_org,(SELECT job_id FROM emailmonitor.association_batches WHERE organization_id=p_org AND id=p_batch)) THEN RETURN false; END IF;
 SELECT * INTO b FROM emailmonitor.association_batches WHERE organization_id=p_org AND id=p_batch;
 RETURN b.id IS NOT NULL AND EXISTS(SELECT 1 FROM emailmonitor.article_observations a WHERE a.organization_id=p_org AND a.job_id=b.job_id AND a.article_url=b.article_url AND emailmonitor.publication_payload_state(p_org,a.observation) AND NOT EXISTS(SELECT 1 FROM emailmonitor.lifecycle_configuration c WHERE c.organization_id=p_org AND jsonb_path_exists(a.observation,'$.**.excerpt ? (@ != "")') AND a.observed_at+make_interval(days=>(c.retention->>'excerpt_days')::integer)<=clock_timestamp())) AND b.sealed AND b.expires_at>statement_timestamp() AND EXISTS(
 SELECT 1 FROM emailmonitor.article_observations a JOIN emailmonitor.jobs j ON j.organization_id=a.organization_id AND j.id=a.job_id
 JOIN emailmonitor.organizations o ON o.id=a.organization_id
 JOIN emailmonitor.source_policy_heads h ON h.organization_id=a.organization_id AND h.source_id=a.source_id
 JOIN emailmonitor.source_policies p ON p.organization_id=h.organization_id AND p.source_id=h.source_id AND p.version=h.current_version
 JOIN emailmonitor.source_catalog s ON s.source_id=p.source_id
 WHERE a.organization_id=p_org AND a.job_id=b.job_id AND a.article_url=b.article_url
 AND a.revision=b.source_revision AND a.policy_version=b.policy_version
 AND a.generation=b.generation AND j.kind='extraction' AND j.kind='extraction'
 AND a.deletion_generation=b.deletion_generation AND o.deletion_generation=b.deletion_generation AND o.status='active'
 AND a.expires_at>statement_timestamp() AND s.enabled AND p.state='approved' AND p.valid_until>statement_timestamp()
 AND p.version=b.policy_version AND a.policy_version=b.policy_version
 AND j.request->>'purpose'=p.policy->>'purpose' AND p.policy->'allowed_operations' ? 'extract_contacts'
 AND 'extract_contacts'=ANY(s.allowed_operations) AND (('synthetic.publisher.example'=ANY(s.allowed_hosts)
 AND p.policy->'allowed_hosts' ? 'synthetic.publisher.example'
 AND s.support->'routes_by_operation'->'extract_contacts' ? replace(b.article_url,'https://synthetic.publisher.example',''))
 OR COALESCE(emailmonitor.live_source_admitted(p_org,s.source_id,b.article_url),false))
 AND (p.policy->'retention'->>'contact_days')::integer>0
 AND (a.observation->>'route'<>'pdf' OR (p.policy->'allowed_operations' ? 'parse_fixture_pdf' AND 'parse_fixture_pdf'=ANY(s.allowed_operations)))
 AND (a.observation->>'route' NOT IN ('article_xml','jats_xml') OR (p.policy->'allowed_operations' ? 'fetch_xml' AND 'fetch_xml'=ANY(s.allowed_operations)))
 AND (a.observation->>'route'<>'browser_dom' OR (p.policy->'allowed_operations' ? 'browser' AND 'browser'=ANY(s.allowed_operations)))
 AND (NOT jsonb_path_exists(a.observation,'$.**.excerpt ? (@ != "")') OR (
 p.policy->'allowed_operations' ? 'retain_excerpt' AND 'retain_excerpt'=ANY(s.allowed_operations) AND (p.policy->'retention'->>'excerpt_days')::integer>0)));
END $function$;
CREATE OR REPLACE FUNCTION emailmonitor.retained_article_batch_current(p_org uuid, p_batch uuid)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'emailmonitor'
AS $function$
DECLARE b emailmonitor.association_batches;
BEGIN
 IF NOT emailmonitor.privacy_job_allowed(p_org,(SELECT job_id FROM emailmonitor.association_batches WHERE organization_id=p_org AND id=p_batch)) THEN RETURN false; END IF;
 IF NOT COALESCE(emailmonitor.work_tenant_allowed(p_org),false) THEN RETURN false; END IF;
 SELECT * INTO b FROM emailmonitor.association_batches WHERE organization_id=p_org AND id=p_batch;
 RETURN b.id IS NOT NULL AND EXISTS(SELECT 1 FROM emailmonitor.article_observations a WHERE a.organization_id=p_org AND a.job_id=b.job_id AND a.article_url=b.article_url AND emailmonitor.privacy_payload_allowed(p_org,a.observation) AND NOT EXISTS(SELECT 1 FROM emailmonitor.lifecycle_configuration c WHERE c.organization_id=p_org AND jsonb_path_exists(a.observation,'$.**.excerpt ? (@ != "")') AND a.observed_at+make_interval(days=>(c.retention->>'excerpt_days')::integer)<=clock_timestamp())) AND b.sealed AND b.expires_at>statement_timestamp() AND emailmonitor.work_authority_current(p_org) AND EXISTS(
 SELECT 1 FROM emailmonitor.article_observations a JOIN emailmonitor.jobs j ON j.organization_id=a.organization_id AND j.id=a.job_id
 JOIN emailmonitor.organizations o ON o.id=a.organization_id
 JOIN emailmonitor.source_policy_heads h ON h.organization_id=a.organization_id AND h.source_id=a.source_id
 JOIN emailmonitor.source_policies p ON p.organization_id=h.organization_id AND p.source_id=h.source_id AND p.version=h.current_version
 JOIN emailmonitor.source_catalog s ON s.source_id=p.source_id
 WHERE a.organization_id=p_org AND a.job_id=b.job_id AND a.article_url=b.article_url
 AND a.revision=b.source_revision AND a.policy_version=b.policy_version
 AND a.generation=b.generation AND j.kind='extraction' AND j.kind='extraction'
 AND a.deletion_generation=b.deletion_generation AND o.deletion_generation=b.deletion_generation AND o.status='active'
 AND a.expires_at>statement_timestamp() AND s.enabled AND p.state='approved' AND p.valid_until>statement_timestamp()
 AND p.version=b.policy_version AND a.policy_version=b.policy_version
 AND j.request->>'purpose'=p.policy->>'purpose' AND p.policy->'allowed_operations' ? 'extract_contacts'
 AND 'extract_contacts'=ANY(s.allowed_operations) AND (('synthetic.publisher.example'=ANY(s.allowed_hosts)
 AND p.policy->'allowed_hosts' ? 'synthetic.publisher.example'
 AND s.support->'routes_by_operation'->'extract_contacts' ? replace(b.article_url,'https://synthetic.publisher.example',''))
 OR COALESCE(emailmonitor.live_source_admitted(p_org,s.source_id,b.article_url),false))
 AND (p.policy->'retention'->>'contact_days')::integer>0
 AND (a.observation->>'route'<>'pdf' OR (p.policy->'allowed_operations' ? 'parse_fixture_pdf' AND 'parse_fixture_pdf'=ANY(s.allowed_operations)))
 AND (a.observation->>'route' NOT IN ('article_xml','jats_xml') OR (p.policy->'allowed_operations' ? 'fetch_xml' AND 'fetch_xml'=ANY(s.allowed_operations)))
 AND (a.observation->>'route'<>'browser_dom' OR (p.policy->'allowed_operations' ? 'browser' AND 'browser'=ANY(s.allowed_operations)))
 AND (NOT jsonb_path_exists(a.observation,'$.**.excerpt ? (@ != "")') OR (
 p.policy->'allowed_operations' ? 'retain_excerpt' AND 'retain_excerpt'=ANY(s.allowed_operations) AND (p.policy->'retention'->>'excerpt_days')::integer>0)));
END $function$;
CREATE OR REPLACE FUNCTION emailmonitor.execution_read_allowed(p_org uuid,p_job uuid) RETURNS boolean
 LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (COALESCE(emailmonitor.human_work_tenant_allowed(p_org),false) OR emailmonitor.service_job_visible(p_org,p_job)) AND emailmonitor.privacy_job_allowed(p_org,p_job) AND COALESCE(emailmonitor.work_tenant_allowed(p_org),false) AND EXISTS(
 SELECT 1 FROM emailmonitor.jobs j JOIN emailmonitor.discovery d
 ON d.organization_id=j.organization_id AND d.job_id=j.id
 JOIN emailmonitor.organizations o ON o.id=j.organization_id
 JOIN emailmonitor.source_policy_heads h ON h.organization_id=d.organization_id AND h.source_id=d.source_id
 JOIN emailmonitor.source_policies p ON p.organization_id=h.organization_id AND p.source_id=h.source_id AND p.version=h.current_version
 JOIN emailmonitor.source_catalog s ON s.source_id=p.source_id
 LEFT JOIN emailmonitor.execution_runs r ON r.organization_id=j.organization_id AND r.job_id=j.id
 WHERE j.organization_id=p_org AND j.id=p_job AND j.kind='extraction' AND o.status='active'
 AND d.deletion_generation=o.deletion_generation AND p.version=d.policy_version
 AND (r.job_id IS NULL OR (r.policy_version=p.version AND r.deletion_generation=o.deletion_generation AND r.expires_at>statement_timestamp()))
 AND p.state='approved' AND p.valid_until>statement_timestamp() AND s.enabled
 AND j.request->>'purpose'=p.policy->>'purpose'
 AND p.policy->'allowed_operations' ? emailmonitor.fixture_acquisition_operation(d.plan->>'start_url') AND p.policy->'allowed_operations' ? 'extract_contacts'
 AND emailmonitor.fixture_acquisition_operation(d.plan->>'start_url')=ANY(s.allowed_operations) AND 'extract_contacts'=ANY(s.allowed_operations)
 AND (('synthetic.publisher.example'=ANY(s.allowed_hosts) AND p.policy->'allowed_hosts' ? 'synthetic.publisher.example')
 OR COALESCE(emailmonitor.live_source_admitted(p_org,s.source_id,d.plan->>'start_url'),false))
 AND (p.policy->'retention'->>'contact_days')::integer>0) AND emailmonitor.work_authority_current(p_org)
$$;
CREATE OR REPLACE FUNCTION emailmonitor.retained_article_job_current(p_org uuid,p_job uuid) RETURNS boolean
 LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT emailmonitor.privacy_job_allowed(p_org,p_job) AND COALESCE(emailmonitor.work_tenant_allowed(p_org),false) AND EXISTS(
 SELECT 1 FROM emailmonitor.jobs j JOIN emailmonitor.discovery d
 ON d.organization_id=j.organization_id AND d.job_id=j.id
 JOIN emailmonitor.organizations o ON o.id=j.organization_id
 JOIN emailmonitor.source_policy_heads h ON h.organization_id=d.organization_id AND h.source_id=d.source_id
 JOIN emailmonitor.source_policies p ON p.organization_id=h.organization_id AND p.source_id=h.source_id AND p.version=h.current_version
 JOIN emailmonitor.source_catalog s ON s.source_id=p.source_id
 LEFT JOIN emailmonitor.execution_runs r ON r.organization_id=j.organization_id AND r.job_id=j.id
 WHERE j.organization_id=p_org AND j.id=p_job AND j.kind='extraction' AND o.status='active'
 AND d.deletion_generation=o.deletion_generation AND p.version=d.policy_version
 AND (r.job_id IS NULL OR (r.policy_version=p.version AND r.deletion_generation=o.deletion_generation AND r.expires_at>statement_timestamp()))
 AND p.state='approved' AND p.valid_until>statement_timestamp() AND s.enabled
 AND j.request->>'purpose'=p.policy->>'purpose'
 AND p.policy->'allowed_operations' ? emailmonitor.fixture_acquisition_operation(d.plan->>'start_url') AND p.policy->'allowed_operations' ? 'extract_contacts'
 AND emailmonitor.fixture_acquisition_operation(d.plan->>'start_url')=ANY(s.allowed_operations) AND 'extract_contacts'=ANY(s.allowed_operations)
 AND (('synthetic.publisher.example'=ANY(s.allowed_hosts) AND p.policy->'allowed_hosts' ? 'synthetic.publisher.example')
 OR COALESCE(emailmonitor.live_source_admitted(p_org,s.source_id,d.plan->>'start_url'),false))
 AND (p.policy->'retention'->>'contact_days')::integer>0) AND emailmonitor.work_authority_current(p_org)
$$;
CREATE OR REPLACE FUNCTION emailmonitor.publication_job_state(p_org uuid,p_job uuid) RETURNS boolean
 LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT emailmonitor.privacy_job_state(p_org,p_job) AND EXISTS(
 SELECT 1 FROM emailmonitor.jobs j JOIN emailmonitor.discovery d
 ON d.organization_id=j.organization_id AND d.job_id=j.id
 JOIN emailmonitor.organizations o ON o.id=j.organization_id
 JOIN emailmonitor.source_policy_heads h ON h.organization_id=d.organization_id AND h.source_id=d.source_id
 JOIN emailmonitor.source_policies p ON p.organization_id=h.organization_id AND p.source_id=h.source_id AND p.version=h.current_version
 JOIN emailmonitor.source_catalog s ON s.source_id=p.source_id
 LEFT JOIN emailmonitor.execution_runs r ON r.organization_id=j.organization_id AND r.job_id=j.id
 WHERE j.organization_id=p_org AND j.id=p_job AND j.kind='extraction' AND o.status='active'
 AND d.deletion_generation=o.deletion_generation AND p.version=d.policy_version
 AND (r.job_id IS NULL OR (r.policy_version=p.version AND r.deletion_generation=o.deletion_generation AND r.expires_at>statement_timestamp()))
 AND p.state='approved' AND p.valid_until>statement_timestamp() AND s.enabled
 AND j.request->>'purpose'=p.policy->>'purpose'
 AND p.policy->'allowed_operations' ? emailmonitor.fixture_acquisition_operation(d.plan->>'start_url') AND p.policy->'allowed_operations' ? 'extract_contacts'
 AND emailmonitor.fixture_acquisition_operation(d.plan->>'start_url')=ANY(s.allowed_operations) AND 'extract_contacts'=ANY(s.allowed_operations)
 AND (('synthetic.publisher.example'=ANY(s.allowed_hosts) AND p.policy->'allowed_hosts' ? 'synthetic.publisher.example')
 OR COALESCE(emailmonitor.live_source_admitted(p_org,s.source_id,d.plan->>'start_url'),false))
 AND (p.policy->'retention'->>'contact_days')::integer>0)
$$;
CREATE OR REPLACE FUNCTION emailmonitor.results_fence(p_org uuid, p_export boolean, p_requester uuid, p_policy boolean, p_source text)
 RETURNS uuid
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'emailmonitor'
AS $function$
DECLARE actor uuid; p emailmonitor.source_policies; s emailmonitor.source_catalog;
BEGIN
 IF NOT emailmonitor.privacy_source_allowed(p_org) OR NOT emailmonitor.privacy_source_allowed(p_org,p_source) OR (p_export AND EXISTS(SELECT 1 FROM emailmonitor.lifecycle_configuration WHERE organization_id=p_org AND (retention->>'export_hours')::integer=0)) THEN RAISE EXCEPTION 'LIFECYCLE_SCOPE_DENIED' USING ERRCODE='EM014'; END IF;
 IF NOT COALESCE(emailmonitor.work_tenant_allowed(p_org),false) THEN
 RAISE EXCEPTION 'RESULT_SCOPE_DENIED' USING ERRCODE='EM011'; END IF;
 IF emailmonitor.service_selected(p_org) AND (NOT p_export OR NOT EXISTS(
 SELECT 1 FROM emailmonitor.service_delegations d WHERE d.organization_id=p_org
 AND d.id=nullif(current_setting('emailmonitor.service_delegation',true),'')::uuid
 AND d.purpose='export' AND (p_requester IS NULL OR d.initiator_id=p_requester))) THEN
 RAISE EXCEPTION 'RESULT_SCOPE_DENIED' USING ERRCODE='EM011'; END IF;
 PERFORM emailmonitor.work_authority_fence(p_org);
 actor:=emailmonitor.work_actor(p_org);
 -- NOWAIT refuses contention rather than introducing a reverse-lock wait against
 -- existing membership triggers; current authority is rechecked after every lock.
 PERFORM 1 FROM emailmonitor.organizations WHERE id=p_org FOR SHARE NOWAIT;
 PERFORM 1 FROM emailmonitor.memberships WHERE organization_id=p_org
 AND identity_id IN (actor,COALESCE(p_requester,actor)) ORDER BY identity_id FOR SHARE NOWAIT;
 PERFORM 1 FROM emailmonitor.identities WHERE id IN (actor,COALESCE(p_requester,actor))
 ORDER BY id FOR SHARE NOWAIT;
 PERFORM 1 FROM emailmonitor.sessions WHERE token_hash=current_setting('emailmonitor.session_hash',true)
 FOR SHARE NOWAIT;
 IF NOT COALESCE(emailmonitor.work_tenant_allowed(p_org),false) OR NOT EXISTS(
 SELECT 1 FROM emailmonitor.organizations WHERE id=p_org AND status='active') OR NOT emailmonitor.work_authority_current(p_org)
 OR (p_export AND NOT emailmonitor.service_selected(p_org) AND COALESCE(emailmonitor.session_role(p_org),'') NOT IN ('owner','admin','data_steward'))
 OR (p_requester IS NOT NULL AND NOT EXISTS(SELECT 1 FROM emailmonitor.memberships m
 JOIN emailmonitor.identities ii ON ii.id=m.identity_id WHERE m.organization_id=p_org
 AND m.identity_id=p_requester AND m.status='active' AND ii.active
 AND m.role IN ('owner','admin','data_steward')))
 THEN RAISE EXCEPTION 'RESULT_SCOPE_DENIED' USING ERRCODE='EM011'; END IF;
 IF p_policy THEN
 SELECT * INTO s FROM emailmonitor.source_catalog WHERE source_id=p_source FOR SHARE NOWAIT;
 PERFORM 1 FROM emailmonitor.source_policy_heads WHERE organization_id=p_org
 AND source_id=p_source FOR SHARE NOWAIT;
 SELECT pp.* INTO p FROM emailmonitor.source_policies pp JOIN emailmonitor.source_policy_heads h
 USING(organization_id,source_id) WHERE pp.organization_id=p_org AND pp.source_id=p_source
 AND pp.version=h.current_version FOR SHARE OF pp NOWAIT;
 IF NOT COALESCE(s.enabled,false) OR (s.execution_mode IS DISTINCT FROM 'fixture' AND NOT COALESCE(emailmonitor.live_source_enabled(p_org,p_source),false))
 OR p.state IS DISTINCT FROM 'approved' OR p.valid_until<=clock_timestamp()
 OR p.policy->>'purpose' IS DISTINCT FROM 'academic_contact_research'
 OR NOT COALESCE(p.policy->'allowed_operations' ? 'extract_contacts',false)
 OR NOT COALESCE('extract_contacts'=ANY(s.allowed_operations),false)
 OR (NOT COALESCE('synthetic.publisher.example'=ANY(s.allowed_hosts),false) AND NOT COALESCE(emailmonitor.live_source_enabled(p_org,p_source),false))
 OR (NOT COALESCE(p.policy->'allowed_hosts' ? 'synthetic.publisher.example',false) AND NOT COALESCE(emailmonitor.live_source_enabled(p_org,p_source),false))
 OR (p_export AND (NOT COALESCE(p.policy->'allowed_operations' ? 'export_contacts',false)
 OR NOT COALESCE((p.policy->>'export_contacts_allowed')::boolean,false)
 OR NOT COALESCE('export_contacts'=ANY(s.allowed_operations),false)))
 THEN RAISE EXCEPTION 'RESULT_SCOPE_DENIED' USING ERRCODE='EM011'; END IF;
 END IF;
 RETURN actor;
END $function$;
CREATE OR REPLACE FUNCTION emailmonitor.export_valid(p_org uuid, p_export uuid)
 RETURNS boolean
 LANGUAGE sql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'emailmonitor'
AS $function$
 SELECT emailmonitor.retained_export_article_valid(p_org,p_export) AND emailmonitor.privacy_source_allowed(p_org) AND emailmonitor.privacy_source_allowed(p_org,emailmonitor.export_source(p_org,p_export)) AND NOT EXISTS(SELECT 1 FROM emailmonitor.exports ee JOIN emailmonitor.lifecycle_configuration cc ON cc.organization_id=ee.organization_id WHERE ee.organization_id=p_org AND ee.id=p_export AND ee.created_at+make_interval(hours=>(cc.retention->>'export_hours')::integer)<=clock_timestamp()) AND COALESCE(EXISTS(SELECT 1 FROM emailmonitor.exports e JOIN emailmonitor.organizations o
 ON o.id=e.organization_id JOIN emailmonitor.memberships m ON m.organization_id=e.organization_id
 AND m.identity_id=e.requested_by JOIN emailmonitor.identities ii ON ii.id=m.identity_id
 JOIN emailmonitor.source_policy_heads h ON h.organization_id=e.organization_id AND h.source_id=emailmonitor.result_source(e.request)
 JOIN emailmonitor.source_policies p ON p.organization_id=h.organization_id AND p.source_id=h.source_id AND p.version=h.current_version
 JOIN emailmonitor.source_catalog s ON s.source_id=h.source_id
 WHERE e.organization_id=p_org AND e.id=p_export AND emailmonitor.work_export_allowed(p_org,p_export)
 AND o.status='active' AND o.deletion_generation=e.deletion_generation AND m.status='active' AND ii.active
 AND m.role IN ('owner','admin','data_steward') AND e.expires_at>clock_timestamp()
 AND e.state NOT IN ('revoked','expired','failed') AND p.version=e.policy_version
 AND p.state='approved' AND p.valid_until>clock_timestamp() AND s.enabled AND (s.execution_mode='fixture' OR COALESCE(emailmonitor.live_source_enabled(p_org,s.source_id),false))
 AND p.policy->>'purpose'=e.request->>'purpose' AND p.policy->'allowed_operations' ? 'export_contacts'
 AND (p.policy->>'export_contacts_allowed')::boolean AND 'export_contacts'=ANY(s.allowed_operations)
 AND NOT EXISTS(SELECT 1 FROM emailmonitor.export_members em LEFT JOIN emailmonitor.author_email_associations a
 ON a.organization_id=em.organization_id AND a.batch_id=em.batch_id AND a.id=em.association_id
 WHERE em.organization_id=p_org AND em.export_id=p_export AND
 (a.id IS NULL OR a.revision<>em.association_revision OR a.state IN ('rejected','suppressed')
 OR NOT emailmonitor.association_visible(p_org,em.batch_id)))
 AND NOT EXISTS(SELECT 1 FROM emailmonitor.export_outcomes eo JOIN emailmonitor.jobs j
 ON j.organization_id=eo.organization_id AND j.id=eo.job_id
 WHERE eo.organization_id=p_org AND eo.export_id=p_export AND (j.row_version<>eo.job_revision
 OR NOT emailmonitor.execution_read_allowed(p_org,eo.job_id)
 OR emailmonitor.result_outcome_document(p_org,eo.job_id,eo.item_id) IS DISTINCT FROM eo.document))),false)
$function$;
CREATE OR REPLACE FUNCTION emailmonitor.publication_export_state(p_org uuid, p_export uuid)
 RETURNS boolean
 LANGUAGE sql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'emailmonitor'
AS $function$
 SELECT emailmonitor.privacy_source_state(p_org) AND emailmonitor.privacy_source_state(p_org,emailmonitor.export_source(p_org,p_export)) AND NOT EXISTS(SELECT 1 FROM emailmonitor.exports ee JOIN emailmonitor.lifecycle_configuration cc ON cc.organization_id=ee.organization_id WHERE ee.organization_id=p_org AND ee.id=p_export AND ee.created_at+make_interval(hours=>(cc.retention->>'export_hours')::integer)<=clock_timestamp()) AND COALESCE(EXISTS(SELECT 1 FROM emailmonitor.exports e JOIN emailmonitor.organizations o
 ON o.id=e.organization_id JOIN emailmonitor.memberships m ON m.organization_id=e.organization_id
 AND m.identity_id=e.requested_by JOIN emailmonitor.identities ii ON ii.id=m.identity_id
 JOIN emailmonitor.source_policy_heads h ON h.organization_id=e.organization_id AND h.source_id=emailmonitor.result_source(e.request)
 JOIN emailmonitor.source_policies p ON p.organization_id=h.organization_id AND p.source_id=h.source_id AND p.version=h.current_version
 JOIN emailmonitor.source_catalog s ON s.source_id=h.source_id
 WHERE e.organization_id=p_org AND e.id=p_export
 AND o.status='active' AND o.deletion_generation=e.deletion_generation AND m.status='active' AND ii.active
 AND m.role IN ('owner','admin','data_steward') AND e.expires_at>clock_timestamp()
 AND e.state NOT IN ('revoked','expired','failed') AND p.version=e.policy_version
 AND p.state='approved' AND p.valid_until>clock_timestamp() AND s.enabled AND (s.execution_mode='fixture' OR COALESCE(emailmonitor.live_source_enabled(p_org,s.source_id),false))
 AND p.policy->>'purpose'=e.request->>'purpose' AND p.policy->'allowed_operations' ? 'export_contacts'
 AND (p.policy->>'export_contacts_allowed')::boolean AND 'export_contacts'=ANY(s.allowed_operations)
 AND NOT EXISTS(SELECT 1 FROM emailmonitor.export_members em LEFT JOIN emailmonitor.author_email_associations a
 ON a.organization_id=em.organization_id AND a.batch_id=em.batch_id AND a.id=em.association_id
 WHERE em.organization_id=p_org AND em.export_id=p_export AND
 (a.id IS NULL OR a.revision<>em.association_revision OR a.state IN ('rejected','suppressed')
 OR NOT emailmonitor.publication_batch_state(p_org,em.batch_id)))
 AND NOT EXISTS(SELECT 1 FROM emailmonitor.export_outcomes eo JOIN emailmonitor.jobs j
 ON j.organization_id=eo.organization_id AND j.id=eo.job_id
 WHERE eo.organization_id=p_org AND eo.export_id=p_export AND (j.row_version<>eo.job_revision
 OR NOT emailmonitor.publication_job_state(p_org,eo.job_id)
 OR emailmonitor.publication_outcome_state(p_org,eo.job_id,eo.item_id) IS DISTINCT FROM eo.document))),false)
$function$;
CREATE OR REPLACE FUNCTION emailmonitor.result_source(p_filters jsonb) RETURNS text
 LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $$
 SELECT CASE WHEN jsonb_typeof(p_filters)='object' AND p_filters->>'source_id' IN ('synthetic-publisher','europe-pmc','europe-pmc-live')
 THEN p_filters->>'source_id' ELSE 'synthetic-publisher' END
$$;
CREATE OR REPLACE FUNCTION emailmonitor.result_filters_valid(p_filters jsonb)
 RETURNS boolean
 LANGUAGE sql
 IMMUTABLE
 SET search_path TO 'pg_catalog', 'emailmonitor'
AS $function$
 SELECT COALESCE(jsonb_typeof(p_filters)='object'
 AND p_filters-'job_id'-'states'-'author_target'-'query'-'item_id'-'article_outcome_presence'-'paper_doi'-'source_id'='{}'::jsonb
 AND (NOT p_filters ? 'source_id' OR p_filters->'source_id'='null'::jsonb OR p_filters->'source_id' IN ('"synthetic-publisher"'::jsonb,'"europe-pmc"'::jsonb,'"europe-pmc-live"'::jsonb))
 AND (NOT p_filters ? 'paper_doi' OR p_filters->'paper_doi'='null'::jsonb OR (jsonb_typeof(p_filters->'paper_doi')='string' AND emailmonitor.normalized_paper_doi(p_filters->>'paper_doi')=p_filters->>'paper_doi'))
 AND p_filters ?& ARRAY['job_id','states','author_target','query']
 AND (p_filters->'job_id'='null'::jsonb OR (jsonb_typeof(p_filters->'job_id')='string'
 AND p_filters->>'job_id' ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'))
 AND (NOT p_filters ? 'item_id' OR p_filters->'item_id'='null'::jsonb OR (
 jsonb_typeof(p_filters->'item_id')='string' AND p_filters->>'job_id' IS NOT NULL
 AND p_filters->>'item_id' ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'))
 AND (NOT p_filters ? 'article_outcome_presence' OR p_filters->>'article_outcome_presence'
 IN ('all','observed_candidate','completed_without_candidate','unresolved'))
 AND jsonb_typeof(p_filters->'states')='array' AND jsonb_array_length(p_filters->'states') BETWEEN 1 AND 4
 AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements_text(p_filters->'states') x
 WHERE x NOT IN ('accepted','needs_review','unmatched','rejected'))
 AND jsonb_array_length(p_filters->'states')=(SELECT count(DISTINCT x)
 FROM jsonb_array_elements_text(p_filters->'states') x)
 AND p_filters->>'author_target' IN ('all','first','corresponding')
 AND jsonb_typeof(p_filters->'query')='string' AND length(p_filters->>'query')<=100
 AND p_filters->>'query' !~ '[[:cntrl:]]',false)
$function$;
CREATE OR REPLACE FUNCTION emailmonitor.privacy_canonical_allowed(p_kind text, p_value text)
 RETURNS boolean
 LANGUAGE plpgsql
 IMMUTABLE
 SET search_path TO 'pg_catalog', 'emailmonitor'
AS $function$
DECLARE domain_pattern text:='[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+';
 local_pattern text:=$pattern$[a-z0-9!#$%&'*+/=?^_`{|}~-]+(\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*$pattern$;
BEGIN
 IF p_kind IS NULL OR p_value IS NULL OR length(p_value) NOT BETWEEN 1 AND 254 OR octet_length(p_value)<>length(p_value) THEN RETURN false; END IF;
 IF p_kind='source' THEN RETURN lower(p_value) IN ('synthetic-publisher','europe-pmc','europe-pmc-live'); END IF;
 IF p_kind='domain' THEN RETURN lower(p_value) ~ ('^'||domain_pattern||'$'); END IF;
 IF p_kind='contact' THEN RETURN length(split_part(p_value,'@',1))<=64 AND lower(p_value) ~ ('^'||local_pattern||'@'||domain_pattern||'$'); END IF;
 RETURN false;
END $function$;
CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0029_live_europe_pmc' FROM public.alembic_version)
$$;
RESET ROLE;
