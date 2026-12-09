-- Document 98 work package 4: a contact whose address was found on the article's
-- landing page names that source. The contact document gains `evidence_source`
-- ('landing_page') and `evidence_url` (the page URL) only when one of the
-- candidate's evidence records carries the landing-page locator prefix and the
-- article's page record is still retained; every other contact document is
-- unchanged. The rest of the function is the 0028 definition.
SET ROLE emailmonitor_owner;

-- The batch guard (0018 definition) also accepts candidates and evidence that come
-- from the article's kept landing-page observation; every other check is unchanged.
CREATE OR REPLACE FUNCTION emailmonitor.guard_association_batch()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'emailmonitor'
AS $function$
DECLARE a emailmonitor.article_observations; pg jsonb;
BEGIN
 PERFORM emailmonitor.association_parent_fence(NEW.organization_id,NEW.job_id,NEW.article_url,NEW.source_revision,true);
 IF TG_OP='UPDATE' THEN
 IF (to_jsonb(NEW)-'sealed') IS DISTINCT FROM (to_jsonb(OLD)-'sealed') OR OLD.sealed OR NOT NEW.sealed
 THEN RAISE EXCEPTION 'ASSOCIATION_IMMUTABLE'; END IF;
 ELSE
 IF NEW.sealed OR NOT COALESCE(emailmonitor.job_write_allowed(NEW.organization_id,NEW.job_id),false)
 THEN RAISE EXCEPTION 'ASSOCIATION_DENIED' USING ERRCODE='EM009'; END IF;
 END IF;
 SELECT * INTO a FROM emailmonitor.article_observations WHERE organization_id=NEW.organization_id AND job_id=NEW.job_id AND article_url=NEW.article_url;
 -- Document 98 WP4: a live JATS article's kept landing-page observation is a second
 -- provenance source for candidates and evidence (its own guard checked it).
 SELECT p.observation INTO pg FROM emailmonitor.article_page_observations p
 WHERE p.organization_id=NEW.organization_id AND p.job_id=NEW.job_id AND p.article_url=NEW.article_url
 AND p.outcome='ok' AND p.expires_at>clock_timestamp()
 AND a.source_id='europe-pmc-live' AND a.observation->>'route'='jats_xml';
 pg:=COALESCE(pg,'{"candidates":[]}'::jsonb);
 IF NEW.snapshot->>'organization_id' IS DISTINCT FROM NEW.organization_id::text
 OR NEW.snapshot->>'source_url' IS DISTINCT FROM NEW.article_url
 OR NEW.snapshot->>'content_digest' IS DISTINCT FROM a.observation->>'content_digest'
 OR NEW.snapshot->>'parser_version' IS DISTINCT FROM a.observation->>'parser_version'
 OR NEW.snapshot->>'observation_route' IS DISTINCT FROM a.observation->>'route'
 OR NEW.snapshot->>'observation_status' IS DISTINCT FROM a.observation->>'status'
 OR NEW.snapshot->'technical_network_checks' IS DISTINCT FROM 'false'::jsonb
 OR NEW.snapshot->'exports_available' IS DISTINCT FROM 'false'::jsonb
 OR NEW.snapshot->>'schema_version' IS DISTINCT FROM '1.0'
 OR COALESCE(jsonb_typeof(NEW.snapshot->'authors'),'')<>'array'
 OR COALESCE(jsonb_typeof(NEW.snapshot->'candidates'),'')<>'array'
 OR COALESCE(jsonb_typeof(NEW.snapshot->'evidence'),'')<>'array'
 OR COALESCE(jsonb_typeof(NEW.snapshot->'associations'),'')<>'array'
 OR jsonb_array_length(NEW.snapshot->'authors')>100 OR jsonb_array_length(NEW.snapshot->'candidates')>100
 OR jsonb_array_length(NEW.snapshot->'evidence')>2400 OR jsonb_array_length(NEW.snapshot->'associations')>10000
 THEN RAISE EXCEPTION 'ASSOCIATION_SNAPSHOT'; END IF;
 IF NEW.snapshot->'preferred_metadata' IS DISTINCT FROM a.observation->'preferred_metadata'
 OR jsonb_array_length(NEW.snapshot->'authors')<>jsonb_array_length(a.observation->'authors')
 OR EXISTS(SELECT 1 FROM jsonb_array_elements(NEW.snapshot->'authors') x WHERE NOT EXISTS(
 SELECT 1 FROM jsonb_array_elements(a.observation->'authors') y
 WHERE x->'position'=y->'position' AND x->'display_name'=y->'display_name'
 AND x->'first'=y->'first' AND x->'corresponding'=y->'corresponding'
 AND x->'affiliations'=y->'affiliations' AND ((a.observation->>'route'='pdf' AND x->'orcid'='null'::jsonb AND x->>'kind'='unknown') OR (a.observation->>'route'<>'pdf' AND x->'orcid'=y->'orcid' AND x->'kind'=y->'author_kind'))))
 OR EXISTS(SELECT 1 FROM jsonb_array_elements(NEW.snapshot->'candidates') x,
 jsonb_array_elements_text(x->'raw_variants') raw(value) WHERE NOT EXISTS(
 SELECT 1 FROM jsonb_array_elements(a.observation->'candidates') y WHERE y->>'raw_address'=raw.value)
 AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(pg->'candidates') y WHERE y->>'raw_address'=raw.value))
 OR EXISTS(SELECT 1 FROM jsonb_array_elements(NEW.snapshot->'evidence') x WHERE NOT EXISTS(
 SELECT 1 FROM jsonb_path_query(a.observation,'$.** ? (@.locator != null && @.excerpt != null)') y
 WHERE x->'locator'=y->'locator' AND x->'excerpt'=y->'excerpt' AND (
 (a.observation->>'route'='pdf' AND x->>'method'='pdf_text'
 AND x->'page'=y->'page' AND x->'anchor'=y->'anchor' AND x->'region'=y->'region'
 AND x->'coordinate_units'=y->'coordinate_units' AND x->'coordinate_origin'=y->'coordinate_origin'
 AND x->'region_precision'=y->'region_precision') OR
 (a.observation->>'route'<>'pdf' AND x->'method'=y->'kind'
 AND x->'page'='null'::jsonb AND x->'anchor'='null'::jsonb AND x->'region'='null'::jsonb
 AND x->'coordinate_units'='null'::jsonb AND x->'coordinate_origin'='null'::jsonb AND x->'region_precision'='null'::jsonb)))
 AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(pg->'candidates') c
 WHERE x->>'locator'='landing_page:'||(c->'evidence'->>'locator') AND x->'excerpt'=c->'evidence'->'excerpt'
 AND x->>'method'=CASE c->'evidence'->>'kind' WHEN 'citation_meta' THEN 'structured_metadata'
 WHEN 'correspondence_mailto' THEN 'mailto' END
 AND x->'page'='null'::jsonb AND x->'anchor'='null'::jsonb AND x->'region'='null'::jsonb
 AND x->'coordinate_units'='null'::jsonb AND x->'coordinate_origin'='null'::jsonb AND x->'region_precision'='null'::jsonb))
 THEN RAISE EXCEPTION 'ASSOCIATION_SOURCE_PROVENANCE'; END IF;
 NEW.policy_version:=a.policy_version; NEW.generation:=a.generation; NEW.deletion_generation:=a.deletion_generation; NEW.expires_at:=a.expires_at;
 RETURN NEW;
END $function$;

CREATE OR REPLACE FUNCTION emailmonitor.result_contact_document(p_org uuid, p_batch uuid, p_association uuid)
 RETURNS jsonb
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'emailmonitor'
AS $function$
 SELECT jsonb_build_object('organization_id',a.organization_id,'job_id',b.job_id,'batch_id',a.batch_id,
 'association_id',a.id,'revision',a.revision,'candidate_id',a.candidate_id,'author_id',a.author_id,
 'author_name',au.display_name,'first_author',au.first_role,'corresponding_author',au.correspondence_role,
 'affiliations',COALESCE(au.record->'affiliations','[]'::jsonb),'raw_address',ca.raw_address,
 'normalized_address',ca.normalized_address,'state',a.state,'evidence_strength',a.record->'evidence_strength',
 'association_reason',a.record->'reason','evidence_ids',a.record->'evidence_ids','source_id',obs.source_id,
 'source_url',b.article_url,'policy_version',b.policy_version,'title',b.snapshot->'preferred_metadata'->'title',
 'observed_at',obs.observed_at,'syntax_status',ca.syntax_status,'identity_state','article_local_unresolved',
 'technical_status','not_checked','delivery_status','unverified','outreach_eligibility','not_assessed') || CASE WHEN obs.reused_from_job IS NOT NULL THEN jsonb_build_object('observation_origin','reused') ELSE '{}'::jsonb END
 || CASE WHEN obs.observation->>'route'='jats_xml' THEN jsonb_build_object('license_category',obs.observation->'license_category') ELSE '{}'::jsonb END
 || COALESCE((SELECT jsonb_build_object('evidence_source','landing_page','evidence_url',pg.page_url)
 FROM emailmonitor.article_page_observations pg
 WHERE pg.organization_id=b.organization_id AND pg.job_id=b.job_id AND pg.article_url=b.article_url
 AND pg.outcome='ok' AND pg.expires_at>clock_timestamp()
 AND EXISTS(SELECT 1 FROM jsonb_array_elements_text(ca.record->'evidence_ids') eid
  JOIN emailmonitor.association_evidence e ON e.organization_id=ca.organization_id
  AND e.batch_id=ca.batch_id AND e.id=eid::uuid WHERE e.locator LIKE 'landing\_page:%')),'{}'::jsonb)
 FROM emailmonitor.author_email_associations a JOIN emailmonitor.association_batches b
 ON b.organization_id=a.organization_id AND b.id=a.batch_id JOIN emailmonitor.association_candidates ca
 ON ca.organization_id=a.organization_id AND ca.batch_id=a.batch_id AND ca.id=a.candidate_id
 LEFT JOIN emailmonitor.association_authors au ON au.organization_id=a.organization_id
 AND au.batch_id=a.batch_id AND au.id=a.author_id JOIN emailmonitor.article_observations obs
 ON obs.organization_id=b.organization_id AND obs.job_id=b.job_id AND obs.article_url=b.article_url
 WHERE a.organization_id=p_org AND a.batch_id=p_batch AND a.id=p_association
 AND a.state<>'suppressed' AND emailmonitor.association_visible(p_org,p_batch)
$function$;

-- An article whose JATS has no address but whose landing page gave candidates is
-- not "no_contact": it goes to review like any article with candidates. The
-- function is re-created from its current definition with that one condition
-- added, and refused unless the condition it changes occurs exactly once.
DO $$
DECLARE f regprocedure:='emailmonitor.execution_finish(uuid,uuid,uuid,uuid,uuid,text,uuid)'::regprocedure;
 def text; old text:='ELSIF a.observation->>''status''=''no_contact'' THEN';
BEGIN
 def:=pg_get_functiondef(f);
 IF (length(def)-length(replace(def,old,'')))/length(old)<>1 THEN
   RAISE EXCEPTION 'EXACT_FINISH_CONDITION_REQUIRED';
 END IF;
 EXECUTE replace(def,old,'ELSIF a.observation->>''status''=''no_contact'' AND NOT EXISTS(SELECT 1 FROM emailmonitor.association_candidates nc WHERE nc.organization_id=p_org AND nc.batch_id=p_batch) THEN');
END $$;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0035_page_evidence_results' FROM public.alembic_version)
$$;

RESET ROLE;
