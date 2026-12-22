-- The live search address rule, written so that it is cheap to check (document 113).
-- "(?:[class]{1,190}){1,10}" accepts exactly 1 to 1,900 characters of the class, but
-- PostgreSQL needs several milliseconds for it, and one article checks it many times.
-- "[class]+" with a length limit accepts the same addresses: the fixed start is 56
-- characters, so 56 + 1,900 = 1,956. Nothing else about any check changes.
SET ROLE emailmonitor_owner;

-- Edits the installed text in place, so ownership, grants and every other condition stay.
-- The count check stops the migration if the installed text is not the expected one.
DO $do$
DECLARE
 edit record; definition text; found integer; kept text; slow_refusal text;
 slow constant text := $q$ ~ '^https://www\.ebi\.ac\.uk/europepmc/webservices/rest/search\?(?:[A-Za-z0-9%._~*+/=&-]{1,190}){1,10}$'$q$;
 fast constant text := $q$ ~ '^https://www\.ebi\.ac\.uk/europepmc/webservices/rest/search\?[A-Za-z0-9%._~*+/=&-]+$'$q$;
BEGIN
 FOR edit IN SELECT * FROM (VALUES
  ('fixture_acquisition_operation(text)'),
  ('live_source_listed(uuid,text,text)'),
  ('live_source_admitted(uuid,text,text)')
 ) AS edits(signature) LOOP
  definition:=pg_get_functiondef(('emailmonitor.'||edit.signature)::regprocedure);
  found:=(length(definition)-length(replace(definition,'p_url'||slow,'')))/length('p_url'||slow);
  IF found<>1 THEN
   RAISE EXCEPTION 'MIGRATION_SOURCE_MISMATCH % found %',edit.signature,found; END IF;
  EXECUTE replace(definition,'p_url'||slow,'(p_url'||fast||' AND length(p_url)<=1956)');
 END LOOP;

 -- The two checks on the work list: the same address rule, once each as "is" and "is not".
 FOR edit IN SELECT * FROM (VALUES
  ('execution_items_input_url_check',1,0),
  ('execution_item_route_kind',1,1)
 ) AS edits(name,accepts,refuses) LOOP
  SELECT pg_get_constraintdef(oid) INTO STRICT definition FROM pg_constraint
   WHERE conname=edit.name AND conrelid='emailmonitor.execution_items'::regclass;
  kept:=replace(definition,'input_url'||slow||'::text','(input_url'||fast||'::text AND length(input_url)<=1956)');
  IF (length(definition)-length(replace(definition,'input_url'||slow||'::text','')))/length('input_url'||slow||'::text')<>edit.accepts
  THEN RAISE EXCEPTION 'MIGRATION_SOURCE_MISMATCH %',edit.name; END IF;
  slow_refusal:=replace(slow,' ~ ',' !~ ');
  IF (length(kept)-length(replace(kept,'input_url'||slow_refusal||'::text','')))/length('input_url'||slow_refusal||'::text')<>edit.refuses
  THEN RAISE EXCEPTION 'MIGRATION_SOURCE_MISMATCH %',edit.name; END IF;
  kept:=replace(kept,'input_url'||slow_refusal||'::text',
   '(input_url'||replace(fast,' ~ ',' !~ ')||'::text OR length(input_url)>1956)');
  EXECUTE format('ALTER TABLE emailmonitor.execution_items DROP CONSTRAINT %I',edit.name);
  EXECUTE format('ALTER TABLE emailmonitor.execution_items ADD CONSTRAINT %I %s',edit.name,kept);
 END LOOP;
END $do$;

-- One authority check per article instead of one per row. The batch row already holds the
-- complete list, compared with the retained observation when it was stored. This function
-- copies that list into its tables: the full check runs before the first row and again in
-- the seal, in one transaction that keeps the parent rows locked. Each row is still
-- compared with the list. Rows inserted by anyone else keep the check for every row.
CREATE FUNCTION emailmonitor.fill_association_batch(p_org uuid,p_batch uuid) RETURNS void
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
DECLARE b emailmonitor.association_batches;
BEGIN
 SELECT * INTO b FROM emailmonitor.association_batches
  WHERE organization_id=p_org AND id=p_batch FOR UPDATE;
 PERFORM emailmonitor.association_parent_fence(b.organization_id,b.job_id,b.article_url,b.source_revision,true);
 IF b.id IS NULL OR b.sealed OR NOT COALESCE(emailmonitor.association_insert_allowed(p_org,p_batch),false)
 THEN RAISE EXCEPTION 'ASSOCIATION_DENIED' USING ERRCODE='EM009'; END IF;
 INSERT INTO emailmonitor.association_evidence(organization_id,batch_id,record)
  SELECT p_org,p_batch,x FROM jsonb_array_elements(b.snapshot->'evidence') x;
 INSERT INTO emailmonitor.association_authors(organization_id,batch_id,record)
  SELECT p_org,p_batch,x FROM jsonb_array_elements(b.snapshot->'authors') x;
 INSERT INTO emailmonitor.association_candidates(organization_id,batch_id,record)
  SELECT p_org,p_batch,x FROM jsonb_array_elements(b.snapshot->'candidates') x;
 INSERT INTO emailmonitor.author_email_associations(organization_id,batch_id,record)
  SELECT p_org,p_batch,x FROM jsonb_array_elements(b.snapshot->'associations') x;
 INSERT INTO emailmonitor.association_author_evidence(organization_id,batch_id,author_id,evidence_id)
  SELECT p_org,p_batch,(x->>'id')::uuid,e::uuid
  FROM jsonb_array_elements(b.snapshot->'authors') x,jsonb_array_elements_text(x->'evidence_ids') e;
 INSERT INTO emailmonitor.association_candidate_evidence(organization_id,batch_id,candidate_id,evidence_id)
  SELECT p_org,p_batch,(x->>'id')::uuid,e::uuid
  FROM jsonb_array_elements(b.snapshot->'candidates') x,jsonb_array_elements_text(x->'evidence_ids') e;
 INSERT INTO emailmonitor.association_evidence_links(organization_id,batch_id,association_id,evidence_id)
  SELECT p_org,p_batch,(x->>'id')::uuid,e::uuid
  FROM jsonb_array_elements(b.snapshot->'associations') x,jsonb_array_elements_text(x->'evidence_ids') e;
 INSERT INTO emailmonitor.association_affiliations(organization_id,batch_id,author_id,ordinal,institution_name)
  SELECT p_org,p_batch,(x->>'id')::uuid,a.ordinal::integer,a.name FROM jsonb_array_elements(b.snapshot->'authors') x,
  jsonb_array_elements_text(x->'affiliations') WITH ORDINALITY a(name,ordinal);
 INSERT INTO emailmonitor.association_raw_variants(organization_id,batch_id,candidate_id,ordinal,raw_address)
  SELECT p_org,p_batch,(x->>'id')::uuid,r.ordinal::integer,r.raw FROM jsonb_array_elements(b.snapshot->'candidates') x,
  jsonb_array_elements_text(x->'raw_variants') WITH ORDINALITY r(raw,ordinal);
 PERFORM emailmonitor.seal_association_batch(p_org,p_batch);
END $$;
REVOKE ALL ON FUNCTION emailmonitor.fill_association_batch(uuid,uuid) FROM PUBLIC,emailmonitor_authenticator;
GRANT EXECUTE ON FUNCTION emailmonitor.fill_association_batch(uuid,uuid) TO emailmonitor_runtime,emailmonitor_worker;

-- The row guards learn one extra argument, 'filled'. Only a trigger that fires for rows
-- inserted by emailmonitor_owner passes it; no service or person can act as that role, and
-- this function is the only owner code that inserts into a batch that is not sealed yet.
DO $do$
DECLARE
 edit record; definition text; found integer; guarded record;
 write_check constant text := $q$NOT COALESCE(emailmonitor.job_write_allowed(b.organization_id,b.job_id),false)$q$;
BEGIN
 FOR edit IN SELECT * FROM (VALUES
  (1,'guard_association_record()',$q$PERFORM emailmonitor.association_parent_fence(b.organization_id,b.job_id,b.article_url,b.source_revision,TG_OP='INSERT');$q$,
   $q$IF TG_ARGV[1] IS DISTINCT FROM 'filled' OR COALESCE(b.sealed,true) THEN
 PERFORM emailmonitor.association_parent_fence(b.organization_id,b.job_id,b.article_url,b.source_revision,TG_OP='INSERT'); END IF;$q$),
  (2,'guard_association_record()',write_check,$q$(TG_ARGV[1] IS DISTINCT FROM 'filled' AND $q$||write_check||')'),
  (3,'guard_association_relation()',$q$PERFORM emailmonitor.association_parent_fence(b.organization_id,b.job_id,b.article_url,b.source_revision,NOT COALESCE(b.sealed,false));$q$,
   $q$IF TG_ARGV[2] IS DISTINCT FROM 'filled' OR COALESCE(b.sealed,true) THEN
 PERFORM emailmonitor.association_parent_fence(b.organization_id,b.job_id,b.article_url,b.source_revision,NOT COALESCE(b.sealed,false)); END IF;$q$),
  (4,'guard_association_relation()',write_check,$q$(TG_ARGV[2] IS DISTINCT FROM 'filled' AND $q$||write_check||')')
 ) AS edits(position,signature,old,new) ORDER BY position LOOP
  definition:=pg_get_functiondef(('emailmonitor.'||edit.signature)::regprocedure);
  found:=(length(definition)-length(replace(definition,edit.old,'')))/length(edit.old);
  IF found<>1 THEN
   RAISE EXCEPTION 'MIGRATION_SOURCE_MISMATCH % edit % found %',edit.signature,edit.position,found; END IF;
  EXECUTE replace(definition,edit.old,edit.new);
 END LOOP;

 FOR guarded IN SELECT * FROM (VALUES
  ('association_authors','association_author_guard','guard_association_record',$q$'authors'$q$),
  ('association_candidates','association_candidate_guard','guard_association_record',$q$'candidates'$q$),
  ('association_evidence','association_evidence_guard','guard_association_record',$q$'evidence'$q$),
  ('author_email_associations','author_email_association_guard','guard_association_record',$q$'associations'$q$),
  ('association_affiliations','association_affiliation_guard','guard_association_relation',$q$'authors','author_id'$q$),
  ('association_raw_variants','association_variant_guard','guard_association_relation',$q$'candidates','candidate_id'$q$),
  ('association_author_evidence','association_author_link_guard','guard_association_relation',$q$'authors','author_id'$q$),
  ('association_candidate_evidence','association_candidate_link_guard','guard_association_relation',$q$'candidates','candidate_id'$q$),
  ('association_evidence_links','association_link_guard','guard_association_relation',$q$'associations','association_id'$q$)
 ) AS guards(relation,name,routine,arguments) LOOP
  SELECT pg_get_triggerdef(oid) INTO STRICT definition FROM pg_trigger
   WHERE tgname=guarded.name AND tgrelid=('emailmonitor.'||guarded.relation)::regclass;
  IF definition<>format('CREATE TRIGGER %I BEFORE INSERT%s ON emailmonitor.%I FOR EACH ROW EXECUTE FUNCTION emailmonitor.%I(%s)',
   guarded.name,CASE guarded.relation WHEN 'author_email_associations' THEN ' OR UPDATE' ELSE '' END,
   guarded.relation,guarded.routine,replace(guarded.arguments,',',', '))
  THEN RAISE EXCEPTION 'MIGRATION_SOURCE_MISMATCH % %',guarded.name,definition; END IF;
  EXECUTE format('DROP TRIGGER %I ON emailmonitor.%I',guarded.name,guarded.relation);
  EXECUTE format('CREATE TRIGGER %I BEFORE INSERT ON emailmonitor.%I FOR EACH ROW WHEN (current_user<>%L) EXECUTE FUNCTION emailmonitor.%I(%s)',
   guarded.name,guarded.relation,'emailmonitor_owner',guarded.routine,guarded.arguments);
  EXECUTE format('CREATE TRIGGER %I BEFORE INSERT ON emailmonitor.%I FOR EACH ROW WHEN (current_user=%L) EXECUTE FUNCTION emailmonitor.%I(%s,%L)',
   guarded.name||'_filled',guarded.relation,'emailmonitor_owner',guarded.routine,guarded.arguments,'filled');
 END LOOP;
 -- Reviews change an association: always the full check, whoever runs it.
 CREATE TRIGGER author_email_association_review_guard BEFORE UPDATE ON emailmonitor.author_email_associations
  FOR EACH ROW EXECUTE FUNCTION emailmonitor.guard_association_record('associations');
END $do$;

-- A waiting article was sent to the queue again every five seconds, so a job of N articles
-- made about N repeated messages a pass. A message can still be lost (queue emptied, claim
-- refused while every slot is taken), so recovery stays: an expired article is sent again
-- at once, and so is everything waiting when none of the company's articles is being worked
-- on. While work is going on, a job repeats at most 20 messages, the oldest, in 30 seconds.
DO $do$
DECLARE edit record; definition text; found integer;
BEGIN
 definition:=pg_get_functiondef('emailmonitor.execution_reconcile_pre_admission(uuid,uuid,uuid)'::regprocedure);
 FOR edit IN SELECT * FROM (VALUES
  (1,$q$AS $function$
BEGIN$q$,$q$AS $function$
DECLARE expired uuid[]; busy boolean; waiting uuid[];
BEGIN$q$),
  (2,$q$ UPDATE emailmonitor.execution_items SET state=CASE WHEN attempts>=3 THEN$q$,
   $q$ WITH changed AS (UPDATE emailmonitor.execution_items SET state=CASE WHEN attempts>=3 THEN$q$),
  (3,$q$AND state='running' AND lease_until<=clock_timestamp();
$q$,$q$AND state='running' AND lease_until<=clock_timestamp()
 RETURNING id) SELECT array_agg(id) INTO expired FROM changed;
 busy:=EXISTS(SELECT 1 FROM emailmonitor.jobs j JOIN emailmonitor.execution_items i
 ON i.organization_id=j.organization_id AND i.job_id=j.id
 WHERE j.organization_id=p_org AND j.state='running' AND ((i.state='running' AND i.lease_until>clock_timestamp())
 OR i.completed_at>clock_timestamp()-interval '15 seconds'));
 IF busy AND NOT EXISTS(SELECT 1 FROM emailmonitor.execution_outbox o WHERE o.organization_id=p_org AND o.job_id=p_job
 AND o.published_at>clock_timestamp()-interval '30 seconds') THEN
 SELECT array_agg(oldest.event_id) INTO waiting FROM (SELECT o.event_id FROM emailmonitor.execution_outbox o
 JOIN emailmonitor.execution_items i ON i.organization_id=o.organization_id AND i.job_id=o.job_id AND i.id=o.item_id
 JOIN emailmonitor.jobs j ON j.organization_id=o.organization_id AND j.id=o.job_id AND j.generation=o.generation
 WHERE o.organization_id=p_org AND o.job_id=p_job AND o.published_at IS NOT NULL
 AND i.state IN ('pending','retry_wait') AND i.attempts<3 ORDER BY o.published_at,o.event_id LIMIT 20) oldest;
 END IF;
$q$),
  (4,$q$SET published_at=NULL WHERE o.organization_id=p_org AND o.job_id=p_job
$q$,$q$SET published_at=NULL WHERE o.organization_id=p_org AND o.job_id=p_job
 AND o.published_at IS NOT NULL
 AND (NOT busy OR o.item_id=ANY(expired) OR o.event_id=ANY(waiting))
$q$)
 ) AS edits(position,old,new) ORDER BY position LOOP
  found:=(length(definition)-length(replace(definition,edit.old,'')))/length(edit.old);
  IF found<>1 THEN RAISE EXCEPTION 'MIGRATION_SOURCE_MISMATCH reconcile edit % found %',edit.position,found; END IF;
  definition:=replace(definition,edit.old,edit.new);
 END LOOP;
 EXECUTE definition;
END $do$;

CREATE OR REPLACE FUNCTION emailmonitor.service_schema_ready() RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,emailmonitor AS $$
 SELECT (SELECT count(*)=1 AND min(version_num)='0067_faster_article_saves' FROM public.alembic_version)
$$;

RESET ROLE;
