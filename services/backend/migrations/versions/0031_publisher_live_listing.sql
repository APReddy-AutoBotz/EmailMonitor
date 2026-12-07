-- WP-1.5d-5: the publisher lists live Europe PMC work.
-- service_pending (0014) asks publication_job_state() for every delegated job. Since
-- 0029 its live branch goes through live_source_admitted(), which answers only inside
-- the caller's own selected tenant context (live_caller_tenant: the organization
-- setting and a selected worker/publisher delegation). service_pending runs before
-- any tenant is selected, so every live job was filtered out and its discovery item
-- was never published: the owner's first live run stayed queued (2026-12-07).
--
-- The caller check of the live helpers stays as it is. service_pending already
-- authenticates the caller itself (an active publisher principal whose login is
-- session_user) and admits only that principal's delegations that are current
-- (service_caller_allowed). For that listing only, two private helpers answer the
-- same question without the tenant-context check:
--   live_source_listed     = live_source_admitted minus live_caller_tenant
--   publication_job_listed = publication_job_state (0029 text) with live_source_listed
-- Neither is granted to any login: only the owner's SECURITY DEFINER functions call
-- them. publication_job_state itself and every claim, fence and execution path are
-- unchanged, so service_publish_event and the worker still require the selected
-- tenant context, and a listed live job is still refused there if anything changed.
-- service_pending changes in one condition only. service_schema_ready moves here.

SET ROLE emailmonitor_owner;

CREATE FUNCTION emailmonitor.live_source_listed(p_org uuid,p_source text,p_url text) RETURNS boolean
 LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT COALESCE(p_url ~ '^https://www\.ebi\.ac\.uk/europepmc/webservices/rest/PMC[0-9]{1,10}/fullTextXML$' OR p_url ~ '^https://www\.ebi\.ac\.uk/europepmc/webservices/rest/search\?(?:[A-Za-z0-9%._~*+/=&-]{1,190}){1,10}$',false)
 AND p_source='europe-pmc-live'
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

CREATE FUNCTION emailmonitor.publication_job_listed(p_org uuid,p_job uuid) RETURNS boolean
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
 OR COALESCE(emailmonitor.live_source_listed(p_org,s.source_id,d.plan->>'start_url'),false))
 AND (p.policy->'retention'->>'contact_days')::integer>0)
$$;

REVOKE ALL ON FUNCTION emailmonitor.live_source_listed(uuid,text,text),
 emailmonitor.publication_job_listed(uuid,uuid) FROM PUBLIC,emailmonitor_authenticator;

CREATE OR REPLACE FUNCTION emailmonitor.service_pending(p_principal uuid,p_limit integer)
 RETURNS TABLE(organization_id uuid,resource_id uuid,purpose text,generation bigint,
 event_id uuid,item_id uuid,phase text)
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
BEGIN
 IF p_limit IS NULL OR p_limit<1 OR p_limit>100 THEN
 RAISE EXCEPTION 'SERVICE_AUTHORITY_DENIED' USING ERRCODE='EM017'; END IF;
 IF NOT EXISTS(SELECT 1 FROM emailmonitor.service_principals sp
 WHERE sp.id=p_principal AND sp.kind='publisher' AND sp.active
 AND sp.login_name=session_user AND sp.login_oid=(SELECT oid FROM pg_roles WHERE rolname=session_user))
 THEN RAISE EXCEPTION 'SERVICE_AUTHORITY_DENIED' USING ERRCODE='EM017'; END IF;
 RETURN QUERY SELECT d.organization_id,d.resource_id,d.purpose,d.generation,
 o.event_id,o.item_id,CASE i.work_kind WHEN 'discover' THEN 'fixture_io' ELSE 'parse' END
 FROM emailmonitor.service_delegations d JOIN emailmonitor.execution_outbox o
 ON o.organization_id=d.organization_id AND o.job_id=d.resource_id AND o.generation=d.generation
 JOIN emailmonitor.execution_items i ON i.organization_id=o.organization_id
 AND i.job_id=o.job_id AND i.id=o.item_id
 JOIN emailmonitor.jobs j ON j.organization_id=o.organization_id AND j.id=o.job_id
 WHERE d.principal_id=p_principal AND d.purpose='extraction'
 AND emailmonitor.service_caller_allowed(d.organization_id,d.id,'publisher')
 AND emailmonitor.publication_job_listed(d.organization_id,d.resource_id)
 AND EXISTS(SELECT 1 FROM emailmonitor.tenant_configuration c JOIN emailmonitor.job_entitlements saved
 ON saved.organization_id=c.organization_id WHERE c.organization_id=d.organization_id
 AND saved.job_id=d.resource_id AND least(
 (c.configuration->'entitlements'->>'max_parallel_parse')::integer,
 (saved.entitlements->>'max_parallel_parse')::integer)>0)
 AND j.state IN ('queued','running') AND i.state IN ('pending','retry_wait')
 AND i.attempts<3 AND i.work_kind IN ('discover','article') AND o.published_at IS NULL
 UNION ALL SELECT d.organization_id,d.resource_id,d.purpose,d.generation,
 o.event_id,NULL::uuid,'export'::text FROM emailmonitor.service_delegations d
 JOIN emailmonitor.export_outbox o ON o.organization_id=d.organization_id
 AND o.export_id=d.resource_id AND o.generation=d.generation
 JOIN emailmonitor.exports e ON e.organization_id=o.organization_id AND e.id=o.export_id
 WHERE d.principal_id=p_principal AND d.purpose='export'
 AND emailmonitor.service_caller_allowed(d.organization_id,d.id,'publisher')
 AND emailmonitor.publication_export_state(d.organization_id,d.resource_id)
 AND emailmonitor.publication_export_entitlement(d.organization_id,d.resource_id)
 AND e.state='queued' AND o.published_at IS NULL
 ORDER BY 1,2,5 LIMIT p_limit;
END $$;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0031_publisher_live_listing' FROM public.alembic_version)
$$;

RESET ROLE;
