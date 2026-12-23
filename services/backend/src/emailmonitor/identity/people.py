"""Names for the people of an organization (document 117).

Accounts hold only an id, so nobody could see who did what. A company names its own
people here: owners and admins anyone, everyone else themselves. The database applies the
same rule (migration 0069), and another company never sees the names.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Connection, text

from emailmonitor.organizations.database import AuthorizationDenied, Database, TenantContext
from emailmonitor.organizations.roles import Capability, Role

JOINERS = "\u200c\u200d"
PEOPLE = """
SELECT m.identity_id,m.role,m.status,n.name,COALESCE(n.row_version,0) AS name_revision
FROM emailmonitor.memberships m LEFT JOIN emailmonitor.member_names n
ON n.organization_id=m.organization_id AND n.identity_id=m.identity_id
WHERE m.organization_id=:org AND m.role<>'scheduler'"""


class Person(BaseModel):
    identity_id: UUID
    role: str
    # People who left stay listed, so that their earlier work keeps a name.
    status: str
    name: str | None
    name_revision: int


class NameChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0, strict=True)
    # null takes the name away again.
    name: str | None = Field(min_length=1, max_length=80)

    @field_validator("name", mode="before")
    @classmethod
    def tidy(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("name")
    @classmethod
    def printable(cls, value: str | None) -> str | None:
        # Invisible characters could make one name look like another. The two joiners stay:
        # names in Indian and Persian scripts need them.
        if any(
            unicodedata.category(letter) in {"Cc", "Cf", "Zl", "Zp"} and letter not in JOINERS
            for letter in value or ""
        ):
            raise ValueError("The name has characters that cannot be shown")
        return value


def people_router(
    database: Database,
    token: Callable[[Request], str],
    csrf: Callable[[Request], str],
    audit: Callable[[Connection, TenantContext, str, UUID], None],
) -> APIRouter:
    router = APIRouter()
    path = "/organizations/{organization_id}/people"

    @router.get(path)
    def people(request: Request, organization_id: UUID) -> list[Person]:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            rows = c.execute(
                text(PEOPLE + " ORDER BY n.name NULLS LAST,m.identity_id"),
                {"org": organization_id},
            ).mappings()
            return [Person.model_validate(dict(row)) for row in rows]

    @router.post(path + "/{identity_id}/name")
    def name(
        request: Request, organization_id: UUID, identity_id: UUID, change: NameChange
    ) -> Person:
        with database.tenant(csrf(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            ctx,
        ):
            if identity_id != ctx.identity_id and ctx.role not in {Role.OWNER, Role.ADMIN}:
                raise AuthorizationDenied()
            one = text(PEOPLE + " AND m.identity_id=:identity")
            values = {
                "org": organization_id,
                "identity": identity_id,
                "name": change.name,
                "actor": ctx.identity_id,
                "version": change.expected_revision,
            }
            current = c.execute(one, values).mappings().first()
            if current is None:
                raise AuthorizationDenied()
            if change.expected_revision == 0:
                written = c.execute(
                    text("""INSERT INTO emailmonitor.member_names
(organization_id,identity_id,name,updated_by) VALUES(:org,:identity,:name,:actor)
ON CONFLICT DO NOTHING"""),
                    values,
                )
            else:
                written = c.execute(
                    text("""UPDATE emailmonitor.member_names SET name=:name,updated_by=:actor,
updated_at=now(),row_version=row_version+1
WHERE organization_id=:org AND identity_id=:identity AND row_version=:version"""),
                    values,
                )
            if written.rowcount != 1:
                raise HTTPException(409, "The name changed; reload it")
            audit(c, ctx, "member_name.changed", identity_id)
            return Person.model_validate(dict(c.execute(one, values).mappings().one()))

    return router
