"""One owner-run live Europe PMC acceptance job through the durable path (WP-1.5d-4).

Owner decision 2026-12-07: until Google sign-in is set up, the owner runs this one-off
command with the PostgreSQL administrator login, in a Compose container on
``em-internal`` (profile ``production-provision``, service ``live-acceptance``). It:

1. reads the tenant's ``worker.json`` and ``publisher.json`` (the worker must be a live
   worker) and the API's runtime and authenticator database URLs from ``--secrets``;
2. enables the tenant for ``europe-pmc-live`` (``tenant_live_sources``, owner-written)
   unless it already is; a revoked row is never re-enabled;
3. opens a session for the organisation's owner through the authenticator login's
   ``establish_session``, the same call the sign-in callback makes once the identity
   provider has verified the person. The administrator login can already change any
   row, so this adds no power; the session lasts one hour at most and is revoked on
   exit, success or failure;
4. as the owner: proposes and approves a live policy that keeps evidence excerpts
   (30 days), creates one keyword job of at most ``--max-articles`` articles and one
   search page, plans it and starts it. ``worker-service`` and ``publisher`` then do
   the work through the egress proxy and the ``parse-spool`` parser;
5. waits until the job ends or ``--timeout-seconds`` pass and prints counts only.

With ``--publisher-host`` (document 98, landing pages) the owner session also requests
that exact host for the organisation and approves it with
``--host-approval-reference``, through the same calls the Sources screen's routes make
(``request_host_row``, ``approve_host_row``), before the job is created. An approved
host is reused; a revoked one is never re-approved. The worker still fetches a page
only from a host that is also in its ``publisher_hosts`` and on the proxy allow list.
The result then adds the landing-page outcome codes and page hosts, counted.

Standard output never carries a URL, password, address, name or query. Contacts stay
``review_needed``: accepting them is the owner's review, not this command's.
"""

from __future__ import annotations

import argparse
import json
import secrets
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from emailmonitor.runtime.production_config import ProductionServiceConfig
from emailmonitor.runtime.provision import Refused, read_url, secrets_dir
from emailmonitor.sources.policy import LIVE_HOSTS

LIVE_SOURCE = "europe-pmc-live"
TERMINAL = frozenset({"completed", "completed_partial", "failed", "cancelled"})
APPROVAL_PATTERN = r"^[a-zA-Z0-9_-]{1,100}$"


def live_policy(
    reference: str, max_articles: int, now: datetime, *, cloud: bool = False
) -> dict[str, object]:
    return {
        "execution_mode": "live",
        "purpose": "academic_contact_research",
        # Document 113: with the PMC Cloud Service only when this worker is set up for it.
        "allowed_hosts": LIVE_HOSTS[1 if cloud else 0],
        # Accepting a contact needs retained evidence excerpts (WP-1.5d-2 finding).
        "allowed_operations": [
            "search",
            "fetch_xml",
            "extract_contacts",
            "retain_excerpt",
            "export_contacts",
        ],
        "permission_reference": reference,
        "credential_reference": None,
        "allowed_regions": ["provider-hosted"],
        "robots_handling": "provider_api_terms",
        "limits": {
            "max_concurrent_requests": 1,
            "min_request_interval_seconds": 1,
            "max_articles_per_job": max_articles,
        },
        "retention": {"raw_hours": 0, "excerpt_days": 30, "contact_days": 90},
        "export_contacts_allowed": True,
        "valid_until": (now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def job_request(query: str, max_articles: int) -> dict[str, object]:
    return {
        "schema_version": "1.0",
        "input": {"type": "keyword", "source_id": LIVE_SOURCE, "original_query": query},
        "purpose": "academic_contact_research",
        "options": {"max_articles": max_articles, "max_search_pages": 1, "author_target": "both"},
    }


def load_configs(folder: Path) -> tuple[ProductionServiceConfig, ProductionServiceConfig]:
    configs = []
    for name in ("worker.json", "publisher.json"):
        path = folder / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 16_384:
            raise Refused(f"{name}_invalid")
        configs.append(ProductionServiceConfig.model_validate_json(path.read_text("utf-8")))
    worker, publisher = configs
    if worker.process.kind != "worker" or publisher.process.kind != "publisher":
        raise Refused("service_configs_invalid")
    if worker.organization != publisher.organization:
        raise Refused("service_configs_tenant_mismatch")
    if "europe-pmc" not in worker.live_sources or worker.live_approval_reference is None:
        raise Refused("worker_not_live")
    return worker, publisher


def owner_identity(admin: Any, organization: UUID) -> tuple[UUID, str, str]:
    from sqlalchemy import text

    with admin.connect() as c:
        rows = (
            c.execute(
                text("""
SELECT i.id,i.issuer,i.subject FROM emailmonitor.memberships m
JOIN emailmonitor.identities i ON i.id=m.identity_id
WHERE m.organization_id=:org AND m.role='owner' AND m.status='active' AND i.active
"""),
                {"org": organization},
            )
            .mappings()
            .all()
        )
    if len(rows) != 1:
        raise Refused("owner_identity_unavailable")
    return rows[0]["id"], rows[0]["issuer"], rows[0]["subject"]


def enable_tenant(admin: Any, organization: UUID, reference: str) -> str:
    from sqlalchemy import text

    with admin.begin() as c:
        row = (
            c.execute(
                text(
                    "SELECT revoked_at FROM emailmonitor.tenant_live_sources "
                    "WHERE organization_id=:org AND source_id=:source FOR UPDATE"
                ),
                {"org": organization, "source": LIVE_SOURCE},
            )
            .mappings()
            .first()
        )
        if row is not None:
            if row["revoked_at"] is not None:
                raise Refused("tenant_live_source_revoked")
            return "already_enabled"
        c.execute(
            text(
                "INSERT INTO emailmonitor.tenant_live_sources"
                "(organization_id,source_id,approval_reference) VALUES(:org,:source,:ref)"
            ),
            {"org": organization, "source": LIVE_SOURCE, "ref": reference},
        )
    return "enabled"


def _audit(c: Any, ctx: Any, action: str, resource: UUID) -> None:
    from sqlalchemy import text

    c.execute(
        text(
            "INSERT INTO emailmonitor.audit_events"
            "(organization_id,id,actor_id,action,resource_id) "
            "VALUES(:org,:id,:actor,:action,:resource)"
        ),
        {
            "org": ctx.organization_id,
            "id": uuid4(),
            "actor": ctx.identity_id,
            "action": action,
            "resource": resource,
        },
    )


def approve_host(database: Any, token: str, organization: UUID, host: str, reference: str) -> str:
    """Request and approve one publisher host as the owner; returns a fixed state code."""
    from emailmonitor.organizations.roles import Capability
    from emailmonitor.sources.publisher_hosts import (
        HostApprovalInput,
        approve_host_row,
        request_host_row,
    )

    with database.tenant(token, organization, Capability.ACQUIRE_SOURCE) as (c, ctx):
        row = request_host_row(c, ctx, organization, host, _audit)
    if row.state == "approved":
        return "already_approved"
    with database.tenant(token, organization, Capability.APPROVE_PUBLISHER_HOST) as (c, ctx):
        body = HostApprovalInput(reference=reference, expected_revision=row.row_version)
        approve_host_row(c, ctx, organization, row.id, body, _audit)
    return "approved"


def landing_counts(admin: Any, organization: UUID, job: UUID) -> dict[str, object]:
    """Outcome codes and page hosts of the job's landing-page records; never a URL path."""
    from sqlalchemy import text

    with admin.connect() as c:
        rows = c.execute(
            text("""
SELECT outcome, substring(page_url from '^https://([^/]+)/') AS host, count(*) AS n
FROM emailmonitor.article_page_observations
WHERE organization_id=:org AND job_id=:job GROUP BY 1,2 ORDER BY 1,2
"""),
            {"org": organization, "job": job},
        ).all()
    outcomes: dict[str, int] = {}
    hosts: dict[str, int] = {}
    for outcome, host, n in rows:
        outcomes[str(outcome)] = outcomes.get(str(outcome), 0) + int(n)
        hosts[str(host)] = hosts.get(str(host), 0) + int(n)
    # Only pages the worker fetched (or was refused on an approved host) are recorded.
    # Links to hosts that are not approved are logged by the worker as
    # ``landing_link`` lines with the host name; they are not counted here.
    return {
        "landing_pages_recorded": sum(outcomes.values()),
        "landing_outcomes": outcomes,
        "landing_hosts": hosts,
    }


def approve_policy(database: Any, token: str, organization: UUID, policy: dict[str, object]) -> int:
    from emailmonitor.organizations.roles import Capability
    from emailmonitor.sources.access import current_policy
    from emailmonitor.sources.api import lock, propose_policy, transition_policy
    from emailmonitor.sources.policy import PolicyProposal, Revision, Transition

    def audit(c: Any, ctx: Any, action: str) -> None:
        from uuid import uuid5

        _audit(c, ctx, action, uuid5(organization, LIVE_SOURCE))

    proposal = PolicyProposal.model_validate(policy)
    with database.tenant(token, organization, Capability.MANAGE_SOURCE_POLICY) as (c, ctx):
        version = lock(c, organization, LIVE_SOURCE)
        propose_policy(
            c, ctx, organization, LIVE_SOURCE, Revision(expected_version=version, policy=proposal)
        )
        audit(c, ctx, "source.policy.proposed")
    with database.tenant(token, organization, Capability.MANAGE_SOURCE_POLICY) as (c, ctx):
        row = current_policy(c, organization, LIVE_SOURCE)
        transition = Transition(
            expected_version=int(str(row["version"])),
            expected_revision=int(str(row["row_version"])),
            state="approved",
        )
        transition_policy(c, ctx, organization, LIVE_SOURCE, transition)
        audit(c, ctx, "source.policy.approved")
    return transition.expected_version


def run(
    *,
    admin: Any,
    database: Any,
    authentication: Any,
    worker: ProductionServiceConfig,
    publisher: ProductionServiceConfig,
    query: str,
    max_articles: int,
    timeout_seconds: float,
    poll_seconds: float = 5.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    report: Callable[[dict[str, object]], None] = lambda _: None,
    publisher_host: str | None = None,
    host_reference: str | None = None,
) -> dict[str, object]:
    from sqlalchemy import text

    from emailmonitor.discovery.service import Discovery
    from emailmonitor.jobs.ledger import Ledger
    from emailmonitor.jobs.models import JobRequest
    from emailmonitor.organizations.database import digest
    from emailmonitor.progress.service import Progress
    from emailmonitor.runtime.delegation import ServiceBinding, ServiceBindings

    organization = worker.organization
    reference = worker.live_approval_reference
    cloud = worker.pmc_cloud_approval_reference is not None
    assert reference is not None
    settings = worker.settings()
    bindings = ServiceBindings(
        tenants=(
            ServiceBinding(
                organization=organization,
                worker=worker.process.principal,
                publisher=publisher.process.principal,
            ),
        )
    )
    _, issuer, subject = owner_identity(admin, organization)
    enablement = enable_tenant(admin, organization, reference)
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    with authentication.transaction() as c:
        c.execute(
            text("SELECT emailmonitor.establish_session(:issuer,:subject,:token,:csrf)"),
            {"issuer": issuer, "subject": subject, "token": digest(token), "csrf": digest(csrf)},
        )
    try:
        host_state = None
        if publisher_host is not None:
            if host_reference is None or publisher_host not in worker.publisher_hosts:
                raise Refused("publisher_host_not_configured")
            host_state = approve_host(database, token, organization, publisher_host, host_reference)
        version = approve_policy(
            database,
            token,
            organization,
            live_policy(reference, max_articles, datetime.now(UTC), cloud=cloud),
        )
        job = Ledger(database, token, settings).create(
            organization, JobRequest.model_validate(job_request(query, max_articles)), str(uuid4())
        )
        Discovery(database, token, settings).plan(organization, job, 1)
        progress = Progress(database, token, settings, bindings=bindings)
        snapshot = progress.start(organization, job, progress.snapshot(organization, job).revision)
        deadline = clock() + timeout_seconds
        last: dict[str, object] = {}
        while True:
            snapshot = progress.snapshot(organization, job)
            counts: dict[str, object] = {
                "state": snapshot.state,
                "discovery_pages": snapshot.discovery_pages,
                "unique_articles": snapshot.unique_articles,
                "items": snapshot.counts.model_dump(mode="json"),
                "review_needed_associations": snapshot.review_needed_associations,
            }
            if counts != last:
                report(counts)
                last = counts
            if snapshot.state in TERMINAL or clock() >= deadline:
                break
            sleep(poll_seconds)
        return {
            "organization": str(organization),
            "job": str(job),
            "tenant_live_source": enablement,
            "policy_version": version,
            "finished": snapshot.state in TERMINAL,
            "discovery_stop_reason": snapshot.discovery_stop_reason,
            "completeness": snapshot.completeness,
            **last,
            **(
                {}
                if host_state is None
                else {"publisher_host": host_state, **landing_counts(admin, organization, job)}
            ),
        }
    finally:
        with database.transaction() as c:
            c.execute(text("SELECT emailmonitor.revoke_session(:token)"), {"token": digest(token)})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Owner-run live Europe PMC acceptance job")
    parser.add_argument("--admin-url-file", type=Path, required=True)
    parser.add_argument("--secrets", type=Path, required=True)
    parser.add_argument("--query", required=True)
    parser.add_argument("--max-articles", type=int, default=5)
    parser.add_argument("--timeout-seconds", type=float, default=1800.0)
    parser.add_argument("--publisher-host")
    parser.add_argument("--host-approval-reference")
    options = parser.parse_args(argv)
    try:
        if not 1 <= options.max_articles <= 25:
            raise Refused("max_articles_out_of_bounds")
        if not 60 <= options.timeout_seconds <= 3000:
            raise Refused("timeout_out_of_bounds")
        query = options.query.strip()
        if not 1 <= len(query) <= 200 or any(c in query for c in "()[]:"):
            raise Refused("query_invalid")
        host = options.publisher_host
        if host is not None:
            import re

            from emailmonitor.fetching.publisher_policy import HostPolicyError, normalise_host

            try:
                host = normalise_host(host)
            except HostPolicyError:
                raise Refused("publisher_host_invalid") from None
            reference = options.host_approval_reference or ""
            if not re.fullmatch(APPROVAL_PATTERN, reference):
                raise Refused("host_approval_reference_invalid")
        elif options.host_approval_reference is not None:
            raise Refused("host_approval_reference_without_host")
        from sqlalchemy import create_engine

        from emailmonitor.organizations.database import AuthenticationDatabase, Database

        folder = secrets_dir(options.secrets)
        worker, publisher = load_configs(folder)
        admin = create_engine(read_url(options.admin_url_file), hide_parameters=True)
        database = Database(read_url(folder / "api_runtime_database_url"))
        authentication = AuthenticationDatabase(
            read_url(folder / "api_authentication_database_url")
        )
        try:
            result = run(
                admin=admin,
                database=database,
                authentication=authentication,
                worker=worker,
                publisher=publisher,
                query=query,
                max_articles=options.max_articles,
                timeout_seconds=options.timeout_seconds,
                report=lambda counts: print(json.dumps({"progress": counts}), flush=True),
                publisher_host=host,
                host_reference=options.host_approval_reference,
            )
        finally:
            admin.dispose()
            database.engine.dispose()
            authentication.engine.dispose()
    except Refused as refusal:
        print(json.dumps({"refused": str(refusal)}))
        return 2
    except Exception as error:
        # Type only, plus the fixed reason codes our own refusals carry (HTTP status
        # and detail, FetchDenied codes); never a URL, password, address or SQL text.
        from fastapi import HTTPException

        from emailmonitor.fetching.safety import FetchDenied

        detail: dict[str, object] = {"refused": "live_acceptance_failed"}
        detail["error"] = type(error).__name__
        if isinstance(error, HTTPException):
            detail["status"], detail["detail"] = error.status_code, str(error.detail)
        elif isinstance(error, FetchDenied):
            detail["reason"] = str(error)
        print(json.dumps(detail))
        return 1
    print(json.dumps(result))
    return 0 if result["finished"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
