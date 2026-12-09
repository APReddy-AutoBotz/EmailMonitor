"""Message templates for Reach (WP-4.2, NR-R05; migration 0040).

A template has a name and immutable numbered versions; each version holds a subject
and a plain-text body that may use only the allowlisted merge fields, written
``{{field}}``. Owner, admin and operator write templates; every member reads them.
SQL repeats the role, tenant, merge-field and version rules (``guard_message_template``
trigger, check constraints, row-level security).

Preview fills one version from one accepted contact in the caller's own tenant. Values
come from the published record and are inserted literally: a value is never read as a
template, and line breaks are removed from the subject. Nothing here sends email;
campaigns (WP-4.3) do that behind approval and the seed allowlist.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Connection, text

from emailmonitor.config import Settings
from emailmonitor.fetching.safety import FetchDenied
from emailmonitor.organizations.database import Database, TenantContext
from emailmonitor.organizations.roles import Capability
from emailmonitor.results.models import Contact
from emailmonitor.results.render import split_name
from emailmonitor.results.service import Results
from emailmonitor.runtime.delegation import ServiceBindings

MERGE_FIELDS = ("name", "first_name", "last_name", "article_title", "affiliation")
PLACEHOLDER = re.compile(r"\{\{\s*([^{}]*?)\s*\}\}")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
COLUMNS = "id,organization_id,name,state,current_version,created_by,created_at,row_version"


class TemplateError(ValueError):
    """A subject or body that does not meet the template rules."""


def merge_fields(subject: str, body: str) -> tuple[str, ...]:
    """Sorted distinct merge fields; any other placeholder or stray brace pair is refused."""
    found = set(PLACEHOLDER.findall(subject + " " + body))
    unknown = sorted(found - set(MERGE_FIELDS))
    if unknown:
        raise TemplateError("Unknown merge field: " + ", ".join(unknown)[:200])
    for part in (subject, body):
        rest = PLACEHOLDER.sub("", part)
        if "{{" in rest or "}}" in rest:
            raise TemplateError("Unclosed merge field")
    return tuple(sorted(found))


def fill(template: str, values: dict[str, str], *, single_line: bool) -> str:
    """One pass over the template; a value is inserted as it is, never expanded again."""

    def value(match: re.Match[str]) -> str:
        found = values.get(match.group(1), "")
        return " ".join(found.split()) if single_line else found

    return PLACEHOLDER.sub(value, template)


def contact_values(contact: Contact) -> dict[str, str]:
    name = " ".join((contact.author_name or "").split())
    first, last = split_name(name) if name else ("", "")
    return {
        "name": name,
        "first_name": first,
        "last_name": last,
        "article_title": " ".join((contact.title or "").split()),
        "affiliation": " ".join(contact.affiliations[0].split()) if contact.affiliations else "",
    }


class VersionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=20000)

    @field_validator("subject")
    @classmethod
    def one_line(cls, value: str) -> str:
        if re.search(r"[\x00-\x1f\x7f]", value):
            raise ValueError("The subject must be one line of text")
        return value

    @field_validator("body")
    @classmethod
    def printable(cls, value: str) -> str:
        if CONTROL.search(value):
            raise ValueError("The body has control characters")
        return value


class TemplateInput(VersionInput):
    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def trimmed(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("A name is required")
        return value


class NewVersion(VersionInput):
    expected_revision: int = Field(ge=1, strict=True)


class Archive(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1, strict=True)


class PreviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch_id: UUID
    association_id: UUID
    version: int | None = Field(default=None, ge=1)


class TemplateVersion(BaseModel):
    version: int
    subject: str
    body: str
    merge_fields: list[str]
    created_by: UUID
    created_at: datetime


class Template(BaseModel):
    id: UUID
    organization_id: UUID
    name: str
    state: Literal["active", "archived"]
    current_version: int
    created_by: UUID
    created_at: datetime
    row_version: int
    current: TemplateVersion


class Preview(BaseModel):
    template_id: UUID
    version: int
    association_id: UUID
    recipient: str
    subject: str
    body: str
    missing_fields: list[str]
    sends_nothing: Literal[True] = True


def _version(c: Connection, org: UUID, template_id: UUID, version: int) -> TemplateVersion:
    row = (
        c.execute(
            text("""
SELECT version,subject,body,merge_fields,created_by,created_at
FROM emailmonitor.message_template_versions
WHERE organization_id=:org AND template_id=:id AND version=:version
"""),
            {"org": org, "id": template_id, "version": version},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise HTTPException(404, "Template version not found")
    return TemplateVersion.model_validate(dict(row))


def _template(c: Connection, org: UUID, template_id: UUID, lock: bool) -> Template:
    row = (
        c.execute(
            text(
                f"SELECT {COLUMNS} FROM emailmonitor.message_templates "
                "WHERE organization_id=:org AND id=:id" + (" FOR UPDATE" if lock else "")
            ),
            {"org": org, "id": template_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise HTTPException(404, "Template not found")
    found = dict(row)
    current = _version(c, org, template_id, int(found["current_version"]))
    return Template.model_validate({**found, "current": current})


def _fields(subject: str, body: str) -> list[str]:
    try:
        return list(merge_fields(subject, body))
    except TemplateError as error:
        raise HTTPException(422, str(error)) from error


def _insert_version(
    c: Connection, org: UUID, template_id: UUID, version: int, body: VersionInput, actor: UUID
) -> None:
    c.execute(
        text("""
INSERT INTO emailmonitor.message_template_versions
(organization_id,template_id,version,subject,body,merge_fields,created_by)
VALUES(:org,:id,:version,:subject,:body,:fields,:actor)
"""),
        {
            "org": org,
            "id": template_id,
            "version": version,
            "subject": body.subject,
            "body": body.body,
            "fields": _fields(body.subject, body.body),
            "actor": actor,
        },
    )


def template_router(
    database: Database,
    token: Callable[[Request], str],
    csrf: Callable[[Request], str],
    settings: Settings,
    audit: Callable[[Connection, TenantContext, str, UUID], None],
    bindings: ServiceBindings | None = None,
) -> APIRouter:
    router = APIRouter()
    base = "/organizations/{organization_id}/templates"

    @router.get(base)
    def listing(request: Request, organization_id: UUID) -> list[Template]:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            ids: list[UUID] = list(
                c.execute(
                    text("""SELECT id FROM emailmonitor.message_templates
WHERE organization_id=:org AND state='active' ORDER BY lower(name) LIMIT 200"""),
                    {"org": organization_id},
                ).scalars()
            )
            return [_template(c, organization_id, i, False) for i in ids]

    @router.get(base + "/{template_id}/versions/{version}")
    def version(
        request: Request, organization_id: UUID, template_id: UUID, version: int
    ) -> TemplateVersion:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            return _version(c, organization_id, template_id, version)

    @router.post(base, status_code=201)
    def create(request: Request, organization_id: UUID, body: TemplateInput) -> Template:
        _fields(body.subject, body.body)
        template_id = uuid4()
        with database.tenant(csrf(request), organization_id, Capability.MANAGE_TEMPLATES) as (
            c,
            ctx,
        ):
            if c.execute(
                text("""SELECT EXISTS(SELECT 1 FROM emailmonitor.message_templates
WHERE organization_id=:org AND state='active' AND lower(name)=lower(:name))"""),
                {"org": organization_id, "name": body.name},
            ).scalar_one():
                raise HTTPException(409, "A template with this name already exists")
            c.execute(
                text("""
INSERT INTO emailmonitor.message_templates(id,organization_id,name,state,current_version,created_by)
VALUES(:id,:org,:name,'active',1,:actor)
"""),
                {
                    "id": template_id,
                    "org": organization_id,
                    "name": body.name,
                    "actor": ctx.identity_id,
                },
            )
            _insert_version(c, organization_id, template_id, 1, body, ctx.identity_id)
            audit(c, ctx, "template.created", template_id)
            return _template(c, organization_id, template_id, False)

    @router.post(base + "/{template_id}/versions", status_code=201)
    def new_version(
        request: Request, organization_id: UUID, template_id: UUID, body: NewVersion
    ) -> Template:
        _fields(body.subject, body.body)
        with database.tenant(csrf(request), organization_id, Capability.MANAGE_TEMPLATES) as (
            c,
            ctx,
        ):
            current = _template(c, organization_id, template_id, True)
            if current.row_version != body.expected_revision:
                raise HTTPException(409, "Template revision conflict")
            if current.state != "active":
                raise HTTPException(409, "Template archived")
            following = current.current_version + 1
            _insert_version(c, organization_id, template_id, following, body, ctx.identity_id)
            c.execute(
                text("""UPDATE emailmonitor.message_templates SET current_version=:version
WHERE organization_id=:org AND id=:id"""),
                {"org": organization_id, "id": template_id, "version": following},
            )
            audit(c, ctx, "template.versioned", template_id)
            return _template(c, organization_id, template_id, False)

    @router.post(base + "/{template_id}/archive")
    def archive(
        request: Request, organization_id: UUID, template_id: UUID, body: Archive
    ) -> Template:
        with database.tenant(csrf(request), organization_id, Capability.MANAGE_TEMPLATES) as (
            c,
            ctx,
        ):
            current = _template(c, organization_id, template_id, True)
            if current.row_version != body.expected_revision:
                raise HTTPException(409, "Template revision conflict")
            if current.state != "active":
                raise HTTPException(409, "Template archived")
            c.execute(
                text("""UPDATE emailmonitor.message_templates SET state='archived'
WHERE organization_id=:org AND id=:id"""),
                {"org": organization_id, "id": template_id},
            )
            audit(c, ctx, "template.archived", template_id)
            return _template(c, organization_id, template_id, False)

    @router.post(base + "/{template_id}/preview")
    def preview(
        request: Request, organization_id: UUID, template_id: UUID, body: PreviewInput
    ) -> Preview:
        session = csrf(request)
        with database.tenant(session, organization_id, Capability.READ_ORGANIZATION) as (c, _):
            template = _template(c, organization_id, template_id, False)
            chosen = (
                template.current
                if body.version is None
                else _version(c, organization_id, template_id, body.version)
            )
        try:
            contact = Results(database, session, settings, bindings=bindings).contact(
                organization_id, body.batch_id, body.association_id
            )
        except FetchDenied as error:
            raise HTTPException(404, "Contact not found") from error
        if contact.state != "accepted":
            raise HTTPException(409, "Only an accepted contact can be previewed")
        values = contact_values(contact)
        return Preview(
            template_id=template_id,
            version=chosen.version,
            association_id=contact.association_id,
            recipient=contact.normalized_address or contact.raw_address,
            subject=fill(chosen.subject, values, single_line=True)[:998],
            body=fill(chosen.body, values, single_line=False),
            missing_fields=[f for f in chosen.merge_fields if not values.get(f)],
        )

    return router
