"""Clones one processed synthetic contact many times in the disposable test database.

Processing thousands of articles through the pipeline would take hours, so tests that
need thousands of contacts copy the rows of one real (synthetic) result. Each copy has
its own job, article record, batch and address, so every per-contact permission check
still runs. Only the test superuser may do this; guards are off for these inserts alone.
"""

import os
from datetime import datetime
from uuid import UUID

from sqlalchemy import create_engine, text

COPIES = """
CREATE TEMP TABLE bulk_copies ON COMMIT DROP AS
 SELECT n,gen_random_uuid() job,
  (lpad(to_hex(:first+n),8,'0')||substr(gen_random_uuid()::text,9))::uuid batch
 FROM generate_series(1,:count) n
"""
CLONE = (
    """
INSERT INTO emailmonitor.jobs SELECT r.* FROM emailmonitor.association_batches b
 JOIN emailmonitor.jobs j ON j.organization_id=b.organization_id AND j.id=b.job_id
 CROSS JOIN bulk_copies x CROSS JOIN LATERAL jsonb_populate_record(j,
  jsonb_build_object('id',x.job)) r
 WHERE b.organization_id=:org AND b.id=:batch
""",
    """
INSERT INTO emailmonitor.article_observations SELECT r.* FROM emailmonitor.association_batches b
 JOIN emailmonitor.article_observations o ON o.organization_id=b.organization_id
  AND o.job_id=b.job_id AND o.article_url=b.article_url
 CROSS JOIN bulk_copies x CROSS JOIN LATERAL jsonb_populate_record(o,jsonb_build_object(
  'job_id',x.job,'observed_at',COALESCE(CAST(:found AS timestamptz),o.observed_at))) r
 WHERE b.organization_id=:org AND b.id=:batch
""",
    """
INSERT INTO emailmonitor.association_batches SELECT r.* FROM emailmonitor.association_batches b
 CROSS JOIN bulk_copies x CROSS JOIN LATERAL jsonb_populate_record(b,
  jsonb_build_object('id',x.batch,'job_id',x.job)) r
 WHERE b.organization_id=:org AND b.id=:batch
""",
    """
INSERT INTO emailmonitor.association_authors(organization_id,batch_id,record)
 SELECT a.organization_id,x.batch,a.record FROM emailmonitor.association_authors a
 CROSS JOIN bulk_copies x WHERE a.organization_id=:org AND a.batch_id=:batch
""",
    """
INSERT INTO emailmonitor.association_evidence(organization_id,batch_id,record)
 SELECT e.organization_id,x.batch,e.record FROM emailmonitor.association_evidence e
 CROSS JOIN bulk_copies x WHERE e.organization_id=:org AND e.batch_id=:batch
""",
    """
INSERT INTO emailmonitor.association_candidates(organization_id,batch_id,record)
 SELECT c.organization_id,x.batch,jsonb_set(c.record,'{address}',c.record->'address'||
  jsonb_build_object('raw_address',address,'normalized_address',address,'comparison_key',address))
 FROM emailmonitor.author_email_associations a
 JOIN emailmonitor.association_candidates c ON c.organization_id=a.organization_id
  AND c.batch_id=a.batch_id AND c.id=a.candidate_id
 CROSS JOIN bulk_copies x
 CROSS JOIN LATERAL (SELECT 'author'||(:first+x.n)||'@bulk.example' address) made
 WHERE a.organization_id=:org AND a.batch_id=:batch AND a.id=:association
""",
    """
INSERT INTO emailmonitor.author_email_associations(organization_id,batch_id,record)
 SELECT a.organization_id,x.batch,a.record FROM emailmonitor.author_email_associations a
 CROSS JOIN bulk_copies x WHERE a.organization_id=:org AND a.batch_id=:batch AND a.id=:association
""",
)


def add_contacts(
    org: UUID,
    batch: UUID,
    association: UUID,
    count: int,
    *,
    first: int = 0,
    found: datetime | None = None,
) -> None:
    """Adds ``count`` contacts; a lower ``first`` sorts them earlier in batch order."""
    values = {
        "org": org,
        "batch": batch,
        "association": association,
        "count": count,
        "first": first,
        "found": found,
    }
    engine = create_engine(os.environ["EM_TEST_ADMIN_DATABASE_URL"])
    with engine.begin() as connection:
        connection.execute(text("SET LOCAL session_replication_role=replica"))
        connection.execute(text(COPIES), {"count": count, "first": first})
        for statement in CLONE:
            connection.execute(text(statement), values)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text("ANALYZE"))
    engine.dispose()
