"""Faster article saves (migration 0067, document 113): one authority check before and one
after an article's matches are stored, the same rows as before, and no message flood for
articles that are only waiting. All data is synthetic; two tenants are used.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID, uuid4

import pytest
from emailmonitor.associations.service import RECORDS, Associations
from emailmonitor.organizations.database import AuthorizationDenied
from emailmonitor.organizations.roles import Capability
from emailmonitor.progress.execution import ExecutionDispatcher
from emailmonitor.progress.service import Progress
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_association_tenant import URL, prepared
from test_durable_jobs import SETTINGS
from test_html_extraction_tenant import ready
from test_live_durable_execution_tenant import SyntheticGateway
from test_live_source_fences_tenant import admin as admin
from test_live_source_fences_tenant import caller
from test_oa_persistence_tenant import host_parser
from test_pmc_cloud_jobs_tenant import BOTH, CLOUD_URL, Cloud, started
from test_progress_tenant import claim
from test_tenant_foundation import Scenario
from test_tenant_foundation import scenario as scenario

LINKS = {
    "authors": ("association_author_evidence", "author_id"),
    "candidates": ("association_candidate_evidence", "candidate_id"),
    "associations": ("association_evidence_links", "association_id"),
}
LISTS = {
    ("authors", "affiliations"): ("association_affiliations", "author_id", "institution_name"),
    ("candidates", "raw_variants"): ("association_raw_variants", "candidate_id", "raw_address"),
}
GUARDED = {*RECORDS.values(), *(v[0] for v in LINKS.values()), *(v[0] for v in LISTS.values())}
FILL = text("SELECT emailmonitor.fill_association_batch(:org,:batch)")


# ------------------------------------------------------------------ saving


def test_stored_rows_are_exactly_the_checked_snapshot(scenario: Scenario, admin: Engine) -> None:
    _, _, batch = prepared(scenario)
    with admin.connect() as c:
        values = {"batch": batch}
        snapshot: Any
        snapshot, sealed = c.execute(
            text("SELECT snapshot,sealed FROM emailmonitor.association_batches WHERE id=:batch"),
            values,
        ).one()
        assert sealed and snapshot["authors"] and snapshot["candidates"]

        def rows(table: str, columns: str) -> list[tuple[Any, ...]]:
            found = c.execute(
                text(f"SELECT {columns} FROM emailmonitor.{table} WHERE batch_id=:batch"), values
            )
            return sorted((tuple(row) for row in found), key=str)

        for field, table in RECORDS.items():
            assert rows(table, "record") == sorted(((x,) for x in snapshot[field]), key=str)
        for field, (table, column) in LINKS.items():
            expected = [(x["id"], e) for x in snapshot[field] for e in x["evidence_ids"]]
            assert rows(table, f"{column}::text,evidence_id::text") == sorted(expected, key=str)
        for (field, part), (table, column, value) in LISTS.items():
            listed = [
                (x["id"], place, entry)
                for x in snapshot[field]
                for place, entry in enumerate(x[part], 1)
            ]
            assert rows(table, f"{column}::text,ordinal,{value}") == sorted(listed, key=str)


def interrupted(service: Associations, org: UUID, job: UUID, statement: str, **values: Any) -> str:
    """Derive, but run one statement as the caller just before the rows are copied."""
    engine = service.database.engine
    reached = False

    def before(conn: Any, cursor: Any, sent: str, sent_values: Any, *_: Any) -> None:
        nonlocal reached
        if not reached and "fill_association_batch" in sent:
            reached = True
            conn.execute(text(statement), {"org": org, "batch": sent_values[1], **values})

    event.listen(engine, "before_cursor_execute", before)
    try:
        with pytest.raises((AuthorizationDenied, DBAPIError)) as refused:
            service.derive(org, job, URL, 1)
    finally:
        event.remove(engine, "before_cursor_execute", before)
    assert reached
    return str(refused.value)


def extracted(scenario: Scenario) -> tuple[Associations, UUID, UUID]:
    extraction, job = ready(scenario)
    org = scenario.organizations[0]
    extraction.fixture(org, job, URL, 3)
    return Associations(extraction.database, extraction.token, SETTINGS), org, job


def test_authority_lost_before_the_copy_stores_nothing(scenario: Scenario) -> None:
    service, org, job = extracted(scenario)
    interrupted(
        service,
        org,
        job,
        "SELECT set_config('emailmonitor.organization_id',:other,true)",
        other=str(scenario.organizations[1]),
    )
    assert service.batches(org, job) == []
    assert service.derive(org, job, URL, 1)


def test_a_row_outside_the_snapshot_is_still_refused(scenario: Scenario) -> None:
    service, org, job = extracted(scenario)
    message = interrupted(
        service,
        org,
        job,
        "INSERT INTO emailmonitor.association_authors(organization_id,batch_id,record) "
        "VALUES(:org,:batch,CAST(:record AS jsonb))",
        record=json.dumps({"id": str(uuid4()), "position": 1, "display_name": "Not In Snapshot"}),
    )
    assert "ASSOCIATION_RECEIPT" in message
    assert service.batches(org, job) == []


def test_copy_refuses_sealed_foreign_and_unknown_batches(scenario: Scenario) -> None:
    service, _, batch = prepared(scenario)
    org = scenario.organizations[0]
    book_b, _ = caller(scenario, 1)
    for database, token, tenant, target in (
        (service.database, service.token, org, batch),
        (service.database, service.token, org, uuid4()),
        (book_b.database, book_b.token, scenario.organizations[1], batch),
    ):
        with (
            pytest.raises(DBAPIError),
            database.tenant(token, tenant, Capability.READ_ORGANIZATION) as (c, _),
        ):
            c.execute(FILL, {"org": org, "batch": target})


def test_only_the_database_owner_gets_the_single_check(admin: Engine) -> None:
    with admin.connect() as c:
        triggers: Any = c.execute(
            text("""
SELECT c.relname, pg_get_triggerdef(t.oid) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
WHERE NOT t.tgisinternal AND t.tgenabled='O'
AND t.tgfoid IN ('emailmonitor.guard_association_record()'::regprocedure,
 'emailmonitor.guard_association_relation()'::regprocedure)""")
        ).all()
        for table in GUARDED:
            inserts = [d for name, d in triggers if name == table and "BEFORE INSERT" in d]
            assert len(inserts) == 2
            single = [d for d in inserts if "'filled'" in d]
            assert len(single) == 1 and "(CURRENT_USER = 'emailmonitor_owner'" in single[0]
            assert all(
                "(CURRENT_USER <> 'emailmonitor_owner'" in d for d in inserts if d != single[0]
            )
        updates = [d for _, d in triggers if "BEFORE UPDATE" in d]
        assert len(updates) == 1 and "'filled'" not in updates[0] and "WHEN" not in updates[0]
        for role in ("emailmonitor_runtime", "emailmonitor_worker", "emailmonitor_authenticator"):
            member, fill = c.execute(
                text(
                    "SELECT pg_has_role(:role,'emailmonitor_owner','MEMBER'),"
                    "has_function_privilege(:role,"
                    "'emailmonitor.fill_association_batch(uuid,uuid)','EXECUTE')"
                ),
                {"role": role},
            ).one()
            assert not member and fill is (role != "emailmonitor_authenticator")


# ------------------------------------------------------------------ waiting articles


def age(admin: Engine, job: UUID, seconds: int) -> None:
    with admin.begin() as c:
        c.execute(
            text(
                "UPDATE emailmonitor.execution_outbox "
                "SET published_at=clock_timestamp()-make_interval(secs=>:seconds) WHERE job_id=:job"
            ),
            {"job": job, "seconds": seconds},
        )


def waiting_job(
    admin: Engine, scenario: Scenario, extra: int, *, reading: bool = True
) -> tuple[Progress, UUID, UUID, UUID | None]:
    """A live-shaped synthetic job: search page read, one article claimed, more waiting."""
    progress, org, job = started(admin, scenario, BOTH)
    dispatcher = ExecutionDispatcher(
        progress, live=SyntheticGateway(), live_parser=host_parser, cloud=Cloud()
    )
    dispatcher.process(claim(progress, org, job))
    item = claim(progress, org, job).lease.item if reading else None
    with admin.begin() as c:
        for number in range(extra):
            values = {"job": job, "item": uuid4(), "old": CLOUD_URL}
            values["url"] = CLOUD_URL.replace("PMC", f"PMC{number + 10}")
            c.execute(
                text("""
INSERT INTO emailmonitor.execution_items SELECT (jsonb_populate_record(i,
 jsonb_build_object('id',CAST(:item AS text),'input_url',CAST(:url AS text),'state','pending',
 'reason','scheduled','attempts',0,'lease_token',NULL,'lease_until',NULL,
 'lease_generation',NULL,'lease_deletion_generation',NULL))).* FROM emailmonitor.execution_items i
WHERE i.job_id=:job AND i.input_url=:old"""),
                values,
            )
    progress.reconcile(org, job)  # gives each new article its message
    return progress, org, job, item


def test_waiting_articles_are_not_sent_again_while_work_goes_on(
    scenario: Scenario, admin: Engine
) -> None:
    progress, org, job, reading = waiting_job(admin, scenario, 30)
    assert len(progress.pending(org)) == 30
    age(admin, job, 5)
    progress.reconcile(org, job)
    assert progress.pending(org) == []  # sent moments ago, and an article is being read
    age(admin, job, 31)
    progress.reconcile(org, job)
    first = {row["event_id"] for row in progress.pending(org)}
    assert len(first) == 20  # a lost message is still replaced, in bounded steps
    for row in progress.pending(org):
        progress.confirmed(org, job, UUID(str(row["event_id"])))
    progress.reconcile(org, job)
    assert progress.pending(org) == []

    # An article whose worker disappeared is sent again at once, with everything waiting.
    age(admin, job, 5)
    with admin.begin() as c:
        c.execute(
            text(
                "UPDATE emailmonitor.execution_items SET lease_until=clock_timestamp()"
                "-interval '1 second' WHERE job_id=:job AND state='running'"
            ),
            {"job": job},
        )
        c.execute(
            text(
                "UPDATE emailmonitor.execution_items SET completed_at=clock_timestamp()"
                "-interval '1 minute' WHERE job_id=:job AND completed_at IS NOT NULL"
            ),
            {"job": job},
        )
    progress.reconcile(org, job)
    again = progress.pending(org)
    assert len(again) == 31 and reading in {row["item_id"] for row in again}


def test_an_expired_article_is_sent_again_while_others_are_busy(
    scenario: Scenario, admin: Engine
) -> None:
    progress, org, job, lost = waiting_job(admin, scenario, 3)
    with admin.begin() as c:  # the search page finished seconds ago: work is going on
        c.execute(
            text(
                "UPDATE emailmonitor.execution_items SET lease_until=clock_timestamp()"
                "-interval '1 second' WHERE job_id=:job AND state='running'"
            ),
            {"job": job},
        )
    age(admin, job, 5)
    progress.reconcile(org, job)
    assert [row["item_id"] for row in progress.pending(org)] == [lost]


def test_another_company_being_busy_changes_nothing(scenario: Scenario, admin: Engine) -> None:
    progress, org, job, _ = waiting_job(admin, scenario, 3, reading=False)
    with admin.begin() as c:
        c.execute(
            text(
                "UPDATE emailmonitor.execution_items SET completed_at=clock_timestamp()"
                "-interval '1 minute' WHERE job_id=:job AND completed_at IS NOT NULL"
            ),
            {"job": job},
        )
    age(admin, job, 5)
    progress.reconcile(org, job)
    assert len(progress.pending(org)) == 4  # nothing of this company is being worked on
