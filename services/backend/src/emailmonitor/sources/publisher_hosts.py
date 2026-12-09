"""Per-tenant publisher host approvals, stored in SQL (WP-2.4 follow-up, migration 0032).

A member who may acquire sources requests a host for their own organisation; an
owner or admin of the same organisation approves it with a reference, or revokes it.
SQL enforces the same rules again (row-level security, the ``publisher_host_guard``
trigger), so a route that skipped a check would still be refused.

Approval here never fetches anything and never changes the egress proxy allow list.
A host is fetched only when it is approved for the tenant here and is on the proxy
allow list the owner approved (decision D2); the fetch path checks both.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from emailmonitor.fetching.publisher_policy import HostPolicyError, normalise_host
from emailmonitor.organizations.database import Database, TenantContext
from emailmonitor.organizations.roles import Capability

COLUMNS = (
    "id,organization_id,host,state,requested_by,requested_at,approved_by,approved_at,"
    "approval_reference,revoked_at,row_version"
)


class HostRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host: str = Field(min_length=1, max_length=253)


class HostApprovalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    expected_revision: int = Field(ge=1, le=3, strict=True)


class HostRevocation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1, le=3, strict=True)


class PublisherHost(BaseModel):
    id: UUID
    organization_id: UUID
    host: str
    state: Literal["requested", "approved", "revoked"]
    requested_by: UUID
    requested_at: object
    approved_by: UUID | None
    approved_at: object | None
    approval_reference: str | None
    revoked_at: object | None
    row_version: int


def approved_hosts(c: Connection, organization_id: UUID) -> frozenset[str]:
    """Hosts currently approved for the tenant selected on ``c``."""
    rows: Iterable[object] = c.execute(
        text("""
SELECT host FROM emailmonitor.publisher_host_approvals
WHERE organization_id=:org AND state='approved'
"""),
        {"org": organization_id},
    ).scalars()
    return frozenset(str(host) for host in rows)


def _row(c: Connection, organization_id: UUID, host_id: UUID, lock: bool) -> dict[str, object]:
    row = (
        c.execute(
            text(
                f"SELECT {COLUMNS} FROM emailmonitor.publisher_host_approvals "
                "WHERE organization_id=:org AND id=:id" + (" FOR UPDATE" if lock else "")
            ),
            {"org": organization_id, "id": host_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise HTTPException(404, "Host approval not found")
    return dict(row)


def request_host_row(
    c: Connection,
    ctx: TenantContext,
    organization_id: UUID,
    host: str,
    audit: Callable[[Connection, TenantContext, str, UUID], None],
) -> PublisherHost:
    """Request a normalised ``host`` for the tenant; an open request or approval is reused."""
    existing = (
        c.execute(
            text(
                f"SELECT {COLUMNS} FROM emailmonitor.publisher_host_approvals "
                "WHERE organization_id=:org AND host=:host AND state<>'revoked' FOR UPDATE"
            ),
            {"org": organization_id, "host": host},
        )
        .mappings()
        .first()
    )
    if existing is not None:
        return PublisherHost.model_validate(dict(existing))
    host_id = uuid4()
    c.execute(
        text("""
INSERT INTO emailmonitor.publisher_host_approvals(id,organization_id,host,state,requested_by)
VALUES(:id,:org,:host,'requested',:actor)
"""),
        {"id": host_id, "org": organization_id, "host": host, "actor": ctx.identity_id},
    )
    audit(c, ctx, "publisher_host.requested", host_id)
    return PublisherHost.model_validate(_row(c, organization_id, host_id, False))


def approve_host_row(
    c: Connection,
    ctx: TenantContext,
    organization_id: UUID,
    host_id: UUID,
    body: HostApprovalInput,
    audit: Callable[[Connection, TenantContext, str, UUID], None],
) -> PublisherHost:
    row = _row(c, organization_id, host_id, True)
    if row["row_version"] != body.expected_revision:
        raise HTTPException(409, "Host approval revision conflict")
    if row["state"] != "requested":
        raise HTTPException(409, "Only a pending request can be approved")
    c.execute(
        text("""
UPDATE emailmonitor.publisher_host_approvals
SET state='approved',approved_by=:actor,approved_at=now(),approval_reference=:reference
WHERE organization_id=:org AND id=:id
"""),
        {
            "org": organization_id,
            "id": host_id,
            "actor": ctx.identity_id,
            "reference": body.reference,
        },
    )
    audit(c, ctx, "publisher_host.approved", host_id)
    return PublisherHost.model_validate(_row(c, organization_id, host_id, False))


def publisher_host_router(
    database: Database,
    token: Callable[[Request], str],
    csrf: Callable[[Request], str],
    audit: Callable[[Connection, TenantContext, str, UUID], None],
) -> APIRouter:
    router = APIRouter()
    base = "/organizations/{organization_id}/publisher-hosts"

    @router.get(base)
    def listing(request: Request, organization_id: UUID) -> list[PublisherHost]:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            return [
                PublisherHost.model_validate(dict(row))
                for row in c.execute(
                    text(
                        f"SELECT {COLUMNS} FROM emailmonitor.publisher_host_approvals "
                        "WHERE organization_id=:org ORDER BY host, requested_at DESC LIMIT 500"
                    ),
                    {"org": organization_id},
                ).mappings()
            ]

    @router.post(base, status_code=201)
    def request_host(request: Request, organization_id: UUID, body: HostRequest) -> PublisherHost:
        try:
            host = normalise_host(body.host)
        except HostPolicyError as error:
            raise HTTPException(422, "Exact publisher host name required") from error
        with database.tenant(csrf(request), organization_id, Capability.ACQUIRE_SOURCE) as (
            c,
            ctx,
        ):
            return request_host_row(c, ctx, organization_id, host, audit)

    @router.post(base + "/{host_id}/approve")
    def approve(
        request: Request, organization_id: UUID, host_id: UUID, body: HostApprovalInput
    ) -> PublisherHost:
        with database.tenant(csrf(request), organization_id, Capability.APPROVE_PUBLISHER_HOST) as (
            c,
            ctx,
        ):
            return approve_host_row(c, ctx, organization_id, host_id, body, audit)

    @router.post(base + "/{host_id}/revoke")
    def revoke(
        request: Request, organization_id: UUID, host_id: UUID, body: HostRevocation
    ) -> PublisherHost:
        with database.tenant(csrf(request), organization_id, Capability.APPROVE_PUBLISHER_HOST) as (
            c,
            ctx,
        ):
            row = _row(c, organization_id, host_id, True)
            if row["row_version"] != body.expected_revision:
                raise HTTPException(409, "Host approval revision conflict")
            if row["state"] == "revoked":
                raise HTTPException(409, "Host approval already revoked")
            c.execute(
                text("""
UPDATE emailmonitor.publisher_host_approvals SET state='revoked',revoked_by=:actor,revoked_at=now()
WHERE organization_id=:org AND id=:id
"""),
                {"org": organization_id, "id": host_id, "actor": ctx.identity_id},
            )
            audit(c, ctx, "publisher_host.revoked", host_id)
            return PublisherHost.model_validate(_row(c, organization_id, host_id, False))

    return router
