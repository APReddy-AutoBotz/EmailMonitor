"""WP-1.5d-8: the operator API plans and starts a live Europe PMC job.

Against disposable PostgreSQL (the CI service-authority targets) with two tenants.
The job, plan and start routes run with production settings that name the owner-
approved live source, the way ``ProductionAPI`` builds them. Tenant A is enabled
for ``europe-pmc-live`` and has an approved live policy; its job is planned to the
exact Europe PMC search URL and started, which delegates it to A's worker and
publisher. Tenant B (never enabled) cannot plan, start or read A's job, and its own
keyword job for the live source is refused at planning. Without an approved live
source in the API settings the same routes refuse. No network is used.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from emailmonitor.config import Settings
from emailmonitor.jobs.api import job_router
from emailmonitor.organizations.database import AuthenticationDatabase, AuthorizationDenied, digest
from emailmonitor.progress.api import progress_router
from emailmonitor.runtime import live_acceptance
from emailmonitor.runtime.delegation import ServiceBinding, ServiceBindings
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from test_live_acceptance_tenant import REFERENCE, service_login
from test_service_authority_tenant import require_service_sql_ci
from test_tenant_foundation import Scenario
from test_tenant_foundation import scenario as scenario

LIVE = Settings(
    environment="production",
    live_sources=frozenset({"europe-pmc"}),
    live_approval_reference=REFERENCE,
)
NOT_LIVE = Settings(environment="production")


@pytest.fixture(autouse=True)
def _service_ci_guard() -> None:
    require_service_sql_ci(dict(os.environ))


@pytest.fixture
def admin(scenario: Scenario) -> Iterator[Engine]:
    engine = create_engine(scenario.admin_url)
    try:
        yield engine
    finally:
        engine.dispose()


def owner_session(admin: Engine, authentication: AuthenticationDatabase, org: UUID) -> str:
    _, issuer, subject = live_acceptance.owner_identity(admin, org)
    token = secrets.token_urlsafe(32)
    with authentication.transaction() as c:
        c.execute(
            text("SELECT emailmonitor.establish_session(:issuer,:subject,:token,:csrf)"),
            {
                "issuer": issuer,
                "subject": subject,
                "token": digest(token),
                "csrf": digest(secrets.token_urlsafe(32)),
            },
        )
    return token


def revoke(scenario: Scenario, token: str) -> None:
    with scenario.foundation.database.transaction() as c:
        c.execute(text("SELECT emailmonitor.revoke_session(:token)"), {"token": digest(token)})


def client(scenario: Scenario, settings: Settings, bindings: ServiceBindings) -> TestClient:
    def session(request: Request) -> str:
        return request.headers["X-Test-Session"]

    app = FastAPI()
    database = scenario.foundation.database
    app.include_router(progress_router(database, session, session, settings, bindings))
    app.include_router(job_router(database, session, session, settings))

    @app.exception_handler(AuthorizationDenied)
    def denied(request: Request, error: AuthorizationDenied) -> JSONResponse:
        return JSONResponse({"detail": "Not found"}, status_code=404)

    return TestClient(app, raise_server_exceptions=False)


def create(api: TestClient, token: str, org: UUID) -> tuple[str, dict[str, object]]:
    response = api.post(
        f"/organizations/{org}/jobs",
        json=live_acceptance.job_request("myocardial infarction", 5),
        headers={"X-Test-Session": token, "Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return str(body["id"]), body


def test_operator_api_plans_and_starts_a_live_job_for_an_enabled_tenant(
    scenario: Scenario, admin: Engine
) -> None:
    org, other = scenario.organizations
    worker, _ = service_login(admin, scenario, org, "worker")
    publisher, _ = service_login(admin, scenario, org, "publisher")
    bindings = ServiceBindings(
        tenants=(ServiceBinding(organization=org, worker=worker, publisher=publisher),)
    )
    authentication = AuthenticationDatabase(os.environ["EM_TEST_AUTH_DATABASE_URL"])
    token = owner_session(admin, authentication, org)
    other_token = owner_session(admin, authentication, other)
    try:
        assert live_acceptance.enable_tenant(admin, org, REFERENCE) in {
            "enabled",
            "already_enabled",
        }
        live_acceptance.approve_policy(
            scenario.foundation.database,
            token,
            org,
            live_acceptance.live_policy(REFERENCE, 5, datetime.now(UTC)),
        )
        api = client(scenario, LIVE, bindings)
        job, created = create(api, token, org)
        assert created["planning_available"] is True

        # Tenant B cannot plan or start A's job.
        for path in ("plan", "start"):
            denied = api.post(
                f"/organizations/{org}/jobs/{job}/{path}",
                json={"expected_revision": 1},
                headers={"X-Test-Session": other_token},
            )
            assert denied.status_code in {403, 404}, denied.text

        planned = api.post(
            f"/organizations/{org}/jobs/{job}/plan",
            json={"expected_revision": 1},
            headers={"X-Test-Session": token},
        )
        assert planned.status_code == 200, planned.text
        plan = planned.json()
        assert plan["source_id"] == "europe-pmc-live"
        assert str(plan["plan"]["start_url"]).startswith(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search?"
        )
        discovery = api.get(
            f"/organizations/{org}/jobs/{job}/discovery", headers={"X-Test-Session": token}
        )
        assert discovery.status_code == 200, discovery.text

        progress = api.get(
            f"/organizations/{org}/jobs/{job}/progress", headers={"X-Test-Session": token}
        )
        assert progress.status_code == 200, progress.text
        started = api.post(
            f"/organizations/{org}/jobs/{job}/start",
            json={"expected_revision": progress.json()["revision"]},
            headers={"X-Test-Session": token},
        )
        assert started.status_code == 200, started.text
        assert started.json()["state"] in {"queued", "running"}
        with admin.connect() as c:
            kinds: list[str] = sorted(
                c.execute(
                    text(
                        "SELECT sp.kind FROM emailmonitor.service_delegations d "
                        "JOIN emailmonitor.service_principals sp "
                        "ON sp.organization_id=d.organization_id AND sp.id=d.principal_id "
                        "WHERE d.organization_id=:org AND d.resource_id=:job"
                    ),
                    {"org": org, "job": UUID(job)},
                )
                .scalars()
                .all()
            )
        assert kinds == ["publisher", "worker"]

        # B cannot read A's progress either.
        hidden = api.get(
            f"/organizations/{org}/jobs/{job}/progress", headers={"X-Test-Session": other_token}
        )
        assert hidden.status_code in {403, 404}

        # B's own keyword job for the live source is refused: B is not enabled.
        other_job, _ = create(api, other_token, other)
        refused = api.post(
            f"/organizations/{other}/jobs/{other_job}/plan",
            json={"expected_revision": 1},
            headers={"X-Test-Session": other_token},
        )
        assert refused.status_code in {403, 404, 409}, refused.text

        # Without an approved live source in the API settings the routes refuse.
        plain = client(scenario, NOT_LIVE, bindings)
        third, body = create(plain, token, org)
        assert body["planning_available"] is False
        assert (
            plain.post(
                f"/organizations/{org}/jobs/{third}/plan",
                json={"expected_revision": 1},
                headers={"X-Test-Session": token},
            ).status_code
            == 409
        )
        assert (
            plain.get(
                f"/organizations/{org}/jobs/{job}/progress", headers={"X-Test-Session": token}
            ).status_code
            == 404
        )
    finally:
        revoke(scenario, token)
        revoke(scenario, other_token)
        authentication.engine.dispose()
