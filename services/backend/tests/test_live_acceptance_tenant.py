"""WP-1.5d-4: the owner-run live acceptance command through the service worker path.

Against disposable PostgreSQL (the CI service-authority targets) with two tenants:
the command enables tenant A, opens and later revokes an owner session through the
authenticator login, approves a live policy that keeps excerpts, and plans and
starts one live job delegated to A's worker principal. The "worker" here is the
real publisher pass (``publish_service_once``) onto a disposable broker, then the
real ``progress.broker.process`` under a service login and service delegation,
with a synthetic gateway in place of the egress proxy (no network). Tenant B is
never enabled and cannot see A's job.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from emailmonitor.jobs.queues import owned_queues
from emailmonitor.organizations.database import AuthenticationDatabase, AuthorizationDenied
from emailmonitor.progress.broker import ExecutionEvent
from emailmonitor.progress.broker import process as execute
from emailmonitor.progress.execution import ExecutionDispatcher
from emailmonitor.progress.service import Progress
from emailmonitor.runtime import live_acceptance
from emailmonitor.runtime.authority import ServiceProcess, ServiceWork
from emailmonitor.runtime.database import ServiceDatabase
from emailmonitor.runtime.provision import Refused
from emailmonitor.runtime.service_publisher import publish_service_once
from emailmonitor.runtime.worker import ServiceRuntimeConfig, broker_application
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from test_admission_broker import close_owned
from test_live_durable_execution_tenant import LIVE_URL, SyntheticGateway
from test_live_durable_planning import LIVE_SETTINGS
from test_live_source_fences_tenant import caller
from test_oa_persistence_tenant import host_parser
from test_runtime_publisher_broker import declare_owned
from test_service_authority_tenant import require_service_sql_ci
from test_tenant_foundation import Scenario
from test_tenant_foundation import scenario as scenario

REFERENCE = "owner-decision-2026-11-19"


@pytest.fixture(autouse=True)
def _service_ci_guard() -> None:
    require_service_sql_ci(dict(os.environ))


def service_login(admin: Engine, s: Scenario, org: UUID, kind: str) -> tuple[UUID, str]:
    name = f"em_live_accept_{kind}_" + uuid4().hex[:12]
    principal = uuid4()
    with admin.begin() as c:
        c.exec_driver_sql(
            f"CREATE ROLE {name} LOGIN NOSUPERUSER NOBYPASSRLS "
            "PASSWORD 'authored-disposable-service-only'"
        )
        c.exec_driver_sql(f"GRANT emailmonitor_{kind} TO {name}")
        c.execute(
            text(
                "INSERT INTO emailmonitor.service_principals"
                "(id,organization_id,login_oid,login_name,kind,active) "
                "SELECT :id,:org,oid,rolname,:kind,true FROM pg_roles WHERE rolname=:name"
            ),
            {"id": principal, "org": org, "name": name, "kind": kind},
        )
    url = (
        make_url(s.admin_url)
        .set(username=name, password="authored-disposable-service-only")
        .render_as_string(hide_password=False)
    )
    return principal, url


def config(org: UUID, kind: str, principal: UUID) -> Any:
    # Compose hosts cannot be reached here, so the validated production model is
    # built without its URL checks; only these fields are read by the command.
    from emailmonitor.runtime.production_config import ProductionServiceConfig

    return ProductionServiceConfig.model_construct(
        organization=org,
        process=SimpleNamespace(kind=kind, principal=principal),
        live_sources=frozenset({"europe-pmc"}) if kind == "worker" else frozenset(),
        live_approval_reference=REFERENCE,
        environment="production",
    )


@pytest.fixture
def admin(scenario: Scenario) -> Iterator[Engine]:
    engine = create_engine(scenario.admin_url)
    try:
        yield engine
    finally:
        engine.dispose()


class Worker:
    """The production service path for one job, minus the egress proxy.

    Each tick runs one real publisher pass (``publish_service_once`` under the
    tenant's publisher login: ``service_pending`` then ``service_publish_event``)
    onto a disposable broker, then takes the published messages off the phase
    queues and runs them the way ``ServiceWorker.execute`` does, under the
    tenant's worker login with a synthetic gateway.
    """

    def __init__(
        self, org: UUID, url: str, principal: UUID, publisher: ServiceRuntimeConfig
    ) -> None:
        self.org, self.publisher = org, publisher
        self.database = ServiceDatabase(url, ServiceProcess(kind="worker", principal=principal))
        self.gateway = SyntheticGateway()
        self.application = broker_application(publisher)
        declare_owned(self.application, publisher.queue)
        self.published = self.processed = 0

    def __call__(self, seconds: float) -> None:
        self.published += publish_service_once(self.publisher)
        with self.application.connection_for_write() as connection:
            channel = connection.channel()
            try:
                for name in owned_queues(self.publisher.queue):
                    while (
                        message := self.application.amqp.queues[name](channel).get(no_ack=True)
                    ) is not None:
                        assert message.headers["task"] == "emailmonitor.service.execute"
                        (body,), _, _ = message.payload
                        event = ExecutionEvent.model_validate(body)
                        scope = ServiceWork(
                            organization=self.org,
                            resource=UUID(event.job_id),
                            generation=event.generation,
                            purpose="extraction",
                        )
                        if execute(
                            Progress(self.database, scope, LIVE_SETTINGS),
                            self.org,
                            body,
                            executor_factory=lambda p: ExecutionDispatcher(
                                p, live=self.gateway, live_parser=host_parser
                            ),
                        ):
                            self.processed += 1
            finally:
                channel.close()

    def close(self) -> None:
        close_owned(self.application, self.publisher.queue)
        self.database.engine.dispose()


def active_owner_sessions(admin: Engine, org: UUID) -> int:
    with admin.connect() as c:
        return int(
            c.execute(
                text(
                    "SELECT count(*) FROM emailmonitor.sessions s "
                    "JOIN emailmonitor.memberships m ON m.identity_id=s.identity_id "
                    "WHERE m.organization_id=:org AND m.role='owner' "
                    "AND s.revoked_at IS NULL AND s.expires_at>now()"
                ),
                {"org": org},
            ).scalar_one()
        )


@pytest.fixture
def broker() -> str:
    url = os.environ.get("EM_TEST_BROKER_URL")
    if not url:
        if os.environ.get("EM_REQUIRE_REAL_BROKER") == "true":
            pytest.fail("Required service broker acceptance unavailable")
        pytest.skip("Disposable service broker unavailable")
    if os.environ.get("EM_TEST_DISPOSABLE_BROKER") != "true":
        pytest.fail("Explicit disposable broker marker required")
    return url


def test_owner_command_runs_one_live_job_through_the_service_worker(
    scenario: Scenario, admin: Engine, broker: str
) -> None:
    org, other = scenario.organizations
    worker_principal, worker_url = service_login(admin, scenario, org, "worker")
    publisher_principal, publisher_url = service_login(admin, scenario, org, "publisher")
    authentication = AuthenticationDatabase(os.environ["EM_TEST_AUTH_DATABASE_URL"])
    publisher = ServiceRuntimeConfig(
        environment="test",
        database_url=publisher_url,
        broker_url=broker,
        organization=org,
        queue="em-fixture-" + org.hex,
        process=ServiceProcess(kind="publisher", principal=publisher_principal),
        lease_seconds=5,
    )
    worker = Worker(org, worker_url, worker_principal, publisher)
    before = active_owner_sessions(admin, org)
    reports: list[dict[str, object]] = []
    try:
        result = live_acceptance.run(
            admin=admin,
            database=scenario.foundation.database,
            authentication=authentication,
            worker=config(org, "worker", worker_principal),
            publisher=config(org, "publisher", publisher_principal),
            query="myocardial infarction",
            max_articles=5,
            timeout_seconds=600,
            poll_seconds=1,
            sleep=worker,
            report=reports.append,
        )
    finally:
        worker.close()
        authentication.engine.dispose()
    assert result["finished"] is True and result["tenant_live_source"] == "enabled"
    assert result["state"] in {"completed", "completed_partial"}
    assert result["unique_articles"] == 1 and int(str(result["review_needed_associations"])) >= 1
    assert worker.gateway.fetches == [LIVE_URL] and len(worker.gateway.searches) == 1
    # Every event the worker ran came through the publisher and the broker.
    assert worker.processed >= 2 and worker.published >= worker.processed
    assert all(set(r) >= {"state", "items"} for r in reports)
    # Counts only: no address, URL or query in what the command reports.
    rendered = repr(result) + repr(reports)
    assert "@" not in rendered and "http" not in rendered and "myocardial" not in rendered

    with admin.connect() as c:
        enabled: list[UUID] = list(
            c.execute(
                text(
                    "SELECT organization_id FROM emailmonitor.tenant_live_sources "
                    "WHERE revoked_at IS NULL"
                )
            )
            .scalars()
            .all()
        )
        policy = c.execute(
            text(
                "SELECT state, policy->'retention'->>'excerpt_days' FROM "
                "emailmonitor.source_policies WHERE organization_id=:org "
                "AND source_id='europe-pmc-live'"
            ),
            {"org": org},
        ).one()
    assert active_owner_sessions(admin, org) == before
    # Other tests share the disposable database: check only this scenario's tenants.
    assert org in enabled and other not in enabled
    assert tuple(policy) == ("approved", "30")

    # Tenant B: never enabled, cannot read A's job.
    book_b, _ = caller(scenario, 1)
    with pytest.raises(AuthorizationDenied):
        Progress(book_b.database, book_b.token, LIVE_SETTINGS).snapshot(
            org, UUID(str(result["job"]))
        )

    # A second run reuses the enabled row; a revoked row is never re-enabled.
    with admin.begin() as c:
        c.execute(
            text(
                "UPDATE emailmonitor.tenant_live_sources SET revoked_at=now() "
                "WHERE organization_id=:org"
            ),
            {"org": org},
        )
    with pytest.raises(Refused, match="tenant_live_source_revoked"):
        live_acceptance.enable_tenant(admin, org, REFERENCE)

    # The listing helpers of migration 0031 answer without a tenant context, so no
    # login may call them directly: only service_pending (owner, SECURITY DEFINER).
    for login in (worker_url, publisher_url, os.environ["EM_TEST_DATABASE_URL"]):
        engine = create_engine(login)
        try:
            for call in (
                "SELECT emailmonitor.live_source_listed(:org,'europe-pmc-live','x')",
                "SELECT emailmonitor.publication_job_listed(:org,:job)",
            ):
                with engine.connect() as c, pytest.raises(DBAPIError, match="permission denied"):
                    c.execute(text(call), {"org": org, "job": UUID(str(result["job"]))})
        finally:
            engine.dispose()
