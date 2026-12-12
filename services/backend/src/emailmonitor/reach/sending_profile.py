"""Sender details for the legal footer, and whether the tenant is live (decision D6).

Every campaign message carries the organisation's legal name and postal address, which
its owner or admin enters here. A campaign cannot be approved before they exist (the
database refuses it). Whether a tenant may write to people outside its seed list is read
only: the deployment operator switches a tenant live with ``provision go-live``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Connection, text

from emailmonitor.organizations.database import Database, TenantContext
from emailmonitor.organizations.roles import Capability

NAME_FORBIDDEN = re.compile(r"[\x00-\x1f\x7f]")
ADDRESS_FORBIDDEN = re.compile(r"[\x00-\x09\x0b-\x1f\x7f]")


class SendingProfile(BaseModel):
    legal_name: str | None
    postal_address: str | None
    revision: int
    live: bool
    live_at: datetime | None


class SendingProfileChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0, strict=True)
    legal_name: str = Field(min_length=2, max_length=200)
    postal_address: str = Field(min_length=10, max_length=500)

    @field_validator("legal_name")
    @classmethod
    def one_line(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 2 or NAME_FORBIDDEN.search(value):
            raise ValueError("Enter the legal name on one line")
        return value

    @field_validator("postal_address")
    @classmethod
    def lines(cls, value: str) -> str:
        value = "\n".join(line.strip() for line in value.replace("\r\n", "\n").split("\n"))
        value = re.sub(r"\n{2,}", "\n", value).strip()
        if len(value) < 10 or ADDRESS_FORBIDDEN.search(value):
            raise ValueError("Enter a full postal address")
        return value


def read_profile(c: Connection, org: UUID) -> SendingProfile:
    row = (
        c.execute(
            text("""SELECT p.legal_name,p.postal_address,p.row_version,g.live_at
FROM (SELECT CAST(:org AS uuid) AS organization_id) o
LEFT JOIN emailmonitor.sending_profiles p ON p.organization_id=o.organization_id
LEFT JOIN emailmonitor.tenant_go_live g ON g.organization_id=o.organization_id"""),
            {"org": org},
        )
        .mappings()
        .one()
    )
    return SendingProfile(
        legal_name=row["legal_name"],
        postal_address=row["postal_address"],
        revision=0 if row["row_version"] is None else int(row["row_version"]),
        live=row["live_at"] is not None,
        live_at=row["live_at"],
    )


def sending_profile_router(
    database: Database,
    token: Callable[[Request], str],
    csrf: Callable[[Request], str],
    audit: Callable[[Connection, TenantContext, str, UUID], None],
) -> APIRouter:
    router = APIRouter()
    path = "/organizations/{organization_id}/sending-profile"

    @router.get(path)
    def read(request: Request, organization_id: UUID) -> SendingProfile:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            return read_profile(c, organization_id)

    @router.post(path)
    def change(
        request: Request, organization_id: UUID, update: SendingProfileChange
    ) -> SendingProfile:
        with database.tenant(csrf(request), organization_id, Capability.MANAGE_MAILBOXES) as (
            c,
            ctx,
        ):
            current = read_profile(c, organization_id)
            if current.revision != update.expected_revision:
                raise HTTPException(409, "The sender details changed; reload them")
            values = {
                "org": organization_id,
                "name": update.legal_name,
                "address": update.postal_address,
                "actor": ctx.identity_id,
                "version": current.revision + 1,
            }
            if current.revision == 0:
                c.execute(
                    text("""INSERT INTO emailmonitor.sending_profiles
(organization_id,legal_name,postal_address,updated_by) VALUES(:org,:name,:address,:actor)"""),
                    values,
                )
            else:
                c.execute(
                    text("""UPDATE emailmonitor.sending_profiles SET legal_name=:name,
postal_address=:address,updated_by=:actor,updated_at=now(),row_version=:version
WHERE organization_id=:org"""),
                    values,
                )
            audit(c, ctx, "sending_profile.changed", organization_id)
            return read_profile(c, organization_id)

    return router
