-- WP-2.3, document 98 work package 1 (owner approval 2026-12-09).
-- A live Europe PMC article whose JATS gave no corresponding-author address may get
-- one landing-page record: the publisher page found through Crossref, fetched only for
-- a host approved for the tenant (publisher_host_approvals, 0032). The record
-- supplements the article's JATS observation (same key, foreign key with ON DELETE
-- CASCADE, so lifecycle purges of the article remove it) and never replaces it.
-- A record is written for refusals too (outcome refused:/stopped:/http_/unparsed:), so
-- the report can say why the step gave nothing; only an "ok" record has a digest and
-- page evidence. Records are insert-only. Raw page bytes are never stored.
--
-- The guard repeats, inside the database:
--  * the parent JATS observation exists, under the live source, in the caller's tenant
--    (it already passed every article fence: discovery, generation, policy, privacy);
--  * the live source is still enabled for the tenant (live_source_enabled, 0029);
--  * the page host is approved for the tenant now;
--  * while the job runs, the write belongs to the current execution item;
--  * privacy suppressions and the excerpt rules of the parent's policy;
--  * every candidate address appears in its own evidence excerpt.

SET ROLE emailmonitor_owner;

CREATE TABLE emailmonitor.article_page_observations (
 organization_id uuid NOT NULL, job_id uuid NOT NULL, article_url text NOT NULL,
 page_url text NOT NULL CHECK(length(page_url)<=2048
   AND page_url ~ '^https://[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?/[!-~]*$' AND page_url !~ '#'),
 crossref_doi text NOT NULL CHECK(crossref_doi ~ '^10\.[0-9]{4,9}/[!-~]{1,200}$'),
 page_digest text CHECK(page_digest ~ '^[0-9a-f]{64}$'),
 outcome text NOT NULL CHECK(outcome ~ '^(ok|(refused|stopped|unparsed):[a-z0-9_]{1,64}|http_[0-9]{3})$'),
 observation jsonb NOT NULL CHECK(jsonb_typeof(observation)='object'
   AND octet_length(observation::text)<=131072),
 observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(organization_id,job_id,article_url),
 FOREIGN KEY(organization_id,job_id,article_url)
   REFERENCES emailmonitor.article_observations(organization_id,job_id,article_url) ON DELETE CASCADE,
 CHECK((outcome='ok') = (page_digest IS NOT NULL)),
 CHECK(outcome='ok' OR observation='{}'::jsonb)
);

CREATE FUNCTION emailmonitor.guard_article_page_observation() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE parent emailmonitor.article_observations; j emailmonitor.jobs; p jsonb; v_host text;
 days integer; excerpts boolean;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'PAGE_OBSERVATION_IMMUTABLE'; END IF;
 SELECT * INTO parent FROM emailmonitor.article_observations
  WHERE organization_id=NEW.organization_id AND job_id=NEW.job_id AND article_url=NEW.article_url
  FOR SHARE;
 IF parent.article_url IS NULL OR parent.source_id<>'europe-pmc-live'
    OR parent.expires_at<=clock_timestamp()
    OR NOT COALESCE(emailmonitor.live_source_enabled(NEW.organization_id,'europe-pmc-live'),false)
 THEN RAISE EXCEPTION 'PAGE_OBSERVATION_FENCE'; END IF;
 v_host := substring(NEW.page_url from '^https://([^/]+)/');
 IF NOT EXISTS(SELECT 1 FROM emailmonitor.publisher_host_approvals a
    WHERE a.organization_id=NEW.organization_id AND a.host=v_host AND a.state='approved')
 THEN RAISE EXCEPTION 'PAGE_HOST_NOT_APPROVED'; END IF;
 SELECT * INTO j FROM emailmonitor.jobs WHERE organization_id=NEW.organization_id
  AND id=NEW.job_id FOR SHARE;
 -- A page is only ever recorded by the article's own lease in a running job.
 IF j.state IS DISTINCT FROM 'running' OR NOT EXISTS(SELECT 1 FROM emailmonitor.execution_items i
    WHERE i.organization_id=NEW.organization_id AND i.job_id=NEW.job_id AND i.work_kind='article'
    AND i.input_url=NEW.article_url AND i.id::text=current_setting('emailmonitor.execution_item',true))
 THEN RAISE EXCEPTION 'EXECUTION_WORK_FENCE' USING ERRCODE='EM010'; END IF;
 IF NOT emailmonitor.privacy_payload_allowed(NEW.organization_id,NEW.observation)
    OR NOT emailmonitor.privacy_excerpt_allowed(NEW.organization_id,clock_timestamp(),NEW.observation)
 THEN RAISE EXCEPTION 'PRIVACY_SUPPRESSED' USING ERRCODE='EM014'; END IF;
 IF NEW.outcome='ok' AND (
    NEW.observation->>'parser_version' IS DISTINCT FROM 'citation-meta-v1'
    OR NEW.observation->>'page_url' IS DISTINCT FROM NEW.page_url
    OR NEW.observation->>'content_digest' IS DISTINCT FROM NEW.page_digest
    OR NEW.observation->>'status' NOT IN ('observed','no_contact','unsupported')
    OR COALESCE(jsonb_typeof(NEW.observation->'candidates'),'')<>'array'
    OR jsonb_array_length(NEW.observation->'candidates')>100
    OR EXISTS(SELECT 1 FROM jsonb_array_elements(NEW.observation->'candidates') c
       WHERE COALESCE(c->>'raw_address','')=''
       OR strpos(lower(COALESCE(c->'evidence'->>'excerpt','')),lower(c->>'raw_address'))=0))
 THEN RAISE EXCEPTION 'PAGE_OBSERVATION_FENCE'; END IF;
 SELECT policy INTO p FROM emailmonitor.source_policies WHERE organization_id=NEW.organization_id
  AND source_id=parent.source_id AND version=parent.policy_version;
 days := (p->'retention'->>'contact_days')::integer;
 excerpts := jsonb_path_exists(NEW.observation,'$.**.excerpt ? (@ != "")');
 IF excerpts THEN
   IF NOT (p->'allowed_operations' ? 'retain_excerpt')
      OR (p->'retention'->>'excerpt_days')::integer<=0
   THEN RAISE EXCEPTION 'ARTICLE_OBSERVATION_EXCERPT'; END IF;
   days := LEAST(days,(p->'retention'->>'excerpt_days')::integer);
 END IF;
 NEW.observed_at := clock_timestamp();
 NEW.expires_at := LEAST(parent.expires_at, NEW.observed_at+make_interval(days=>days));
 RETURN NEW;
END $$;
CREATE TRIGGER article_page_observation_guard
 BEFORE INSERT OR UPDATE ON emailmonitor.article_page_observations
 FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_article_page_observation();

ALTER TABLE emailmonitor.article_page_observations ENABLE ROW LEVEL SECURITY;
ALTER TABLE emailmonitor.article_page_observations FORCE ROW LEVEL SECURITY;
CREATE POLICY page_owner ON emailmonitor.article_page_observations TO emailmonitor_owner
 USING(true) WITH CHECK(true);
-- Visible only while the parent article observation is visible to the same caller
-- (its RLS carries tenant, policy, privacy and retention rules) and not expired.
CREATE POLICY page_read ON emailmonitor.article_page_observations FOR SELECT TO emailmonitor_runtime
 USING(emailmonitor.tenant_allowed(organization_id) AND expires_at>clock_timestamp()
  AND EXISTS(SELECT 1 FROM emailmonitor.article_observations o
   WHERE o.organization_id=article_page_observations.organization_id
   AND o.job_id=article_page_observations.job_id
   AND o.article_url=article_page_observations.article_url));
CREATE POLICY page_privacy ON emailmonitor.article_page_observations AS RESTRICTIVE FOR SELECT
 TO emailmonitor_runtime,emailmonitor_worker
 USING(emailmonitor.privacy_payload_allowed(organization_id,observation)
  AND emailmonitor.privacy_excerpt_allowed(organization_id,observed_at,observation));
CREATE POLICY page_insert ON emailmonitor.article_page_observations FOR INSERT TO emailmonitor_runtime
 WITH CHECK(emailmonitor.job_write_allowed(organization_id,job_id));
CREATE POLICY page_service_read ON emailmonitor.article_page_observations FOR SELECT
 TO emailmonitor_worker
 USING(emailmonitor.service_read_job(organization_id,job_id) AND expires_at>clock_timestamp()
  AND EXISTS(SELECT 1 FROM emailmonitor.article_observations o
   WHERE o.organization_id=article_page_observations.organization_id
   AND o.job_id=article_page_observations.job_id
   AND o.article_url=article_page_observations.article_url));
CREATE POLICY page_service_insert ON emailmonitor.article_page_observations FOR INSERT
 TO emailmonitor_worker WITH CHECK(emailmonitor.service_read_job(organization_id,job_id));
REVOKE ALL ON emailmonitor.article_page_observations FROM PUBLIC,emailmonitor_authenticator;
REVOKE ALL ON FUNCTION emailmonitor.guard_article_page_observation()
 FROM PUBLIC,emailmonitor_runtime,emailmonitor_authenticator;
GRANT SELECT,INSERT ON emailmonitor.article_page_observations TO emailmonitor_runtime,emailmonitor_worker;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0033_article_page_observations' FROM public.alembic_version)
$$;

RESET ROLE;
