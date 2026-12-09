"""Message templates (WP-4.2, NR-R05; migration 0040) against PostgreSQL with two tenants."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from api_client import APIClient
from emailmonitor.api import create_app
from emailmonitor.reach.templates import TemplateError, fill, merge_fields
from emailmonitor.results.models import Filters
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_durable_jobs import SETTINGS
from test_results_tenant import prepared
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario


def _client(s: Scenario) -> APIClient:
    return APIClient(
        create_app(SETTINGS.model_copy(update={"identity_stub": True}), s.foundation),
        base_url=ORIGIN,
    )


def _path(organization: UUID, suffix: str = "") -> str:
    return f"/api/v1/organizations/{organization}/templates{suffix}"


BODY = {
    "name": " Invitation ",
    "subject": "Your article {{ article_title }}",
    "body": "Dear {{first_name}} {{last_name}},\n\nWe read {{article_title}} ({{affiliation}}).",
}


def test_merge_fields_are_allowlisted_and_values_stay_literal() -> None:
    assert merge_fields("Hi {{ name }}", "{{affiliation}} {{name}}") == ("affiliation", "name")
    with pytest.raises(TemplateError, match="email"):
        merge_fields("Hi {{email}}", "body")
    with pytest.raises(TemplateError, match="Unclosed"):
        merge_fields("Hi {{name", "body")
    with pytest.raises(TemplateError):
        merge_fields("ok", "{{name}} }}")
    # A value that looks like a placeholder is inserted as text, not expanded again.
    values = {"name": "{{affiliation}}", "affiliation": "Lab"}
    assert fill("{{name}} / {{affiliation}}", values, single_line=False) == "{{affiliation}} / Lab"
    # The subject never gets a line break from a value.
    assert fill("Re: {{name}}", {"name": "A\r\nBcc: x"}, single_line=True) == "Re: A Bcc: x"
    assert fill("{{last_name}}", {}, single_line=True) == ""


def test_templates_versions_preview_and_archive_per_tenant(scenario: Scenario) -> None:
    results, job = prepared(scenario)
    a, b = scenario.organizations
    contact = results.contacts(a, Filters(job_id=job), limit=1).items[0]
    with _client(scenario) as operator, _client(scenario) as viewer, _client(scenario) as owner_b:
        op = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(operator, "operator")}
        vw = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(viewer, "viewer")}
        ob = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner_b, "owner_b")}

        created = operator.post(_path(a), json=BODY, headers=op)
        assert created.status_code == 201, created.text
        row = created.json()
        assert (row["name"], row["current_version"], row["row_version"]) == ("Invitation", 1, 1)
        assert row["current"]["merge_fields"] == [
            "affiliation",
            "article_title",
            "first_name",
            "last_name",
        ]
        assert operator.post(_path(a), json=BODY, headers=op).status_code == 409
        unknown = operator.post(
            _path(a), json={**BODY, "name": "Other", "body": "Hi {{email}}"}, headers=op
        )
        assert unknown.status_code == 422 and "email" in unknown.text
        two_lines = operator.post(
            _path(a), json={**BODY, "name": "Other", "subject": "a\nb"}, headers=op
        )
        assert two_lines.status_code == 422
        # A viewer reads templates but cannot write them.
        assert viewer.post(_path(a), json={**BODY, "name": "V"}, headers=vw).status_code == 404
        assert [t["id"] for t in viewer.get(_path(a)).json()] == [row["id"]]

        # Tenant B sees nothing of A's and cannot change or preview A's template.
        assert owner_b.get(_path(a)).status_code == 404
        assert owner_b.get(_path(b)).json() == []
        for suffix, payload in (
            ("/versions", {"subject": "x", "body": "y", "expected_revision": 1}),
            ("/archive", {"expected_revision": 1}),
            (
                "/preview",
                {"batch_id": str(contact.batch_id), "association_id": str(contact.association_id)},
            ),
        ):
            hidden = owner_b.post(_path(b, f"/{row['id']}{suffix}"), json=payload, headers=ob)
            assert hidden.status_code == 404, suffix

        second = operator.post(
            _path(a, f"/{row['id']}/versions"),
            json={"subject": "Hello {{name}}", "body": "Short note.", "expected_revision": 1},
            headers=op,
        )
        assert second.status_code == 201, second.text
        assert (second.json()["current_version"], second.json()["row_version"]) == (2, 2)
        stale = operator.post(
            _path(a, f"/{row['id']}/versions"),
            json={"subject": "x", "body": "y", "expected_revision": 1},
            headers=op,
        )
        assert stale.status_code == 409
        first = viewer.get(_path(a, f"/{row['id']}/versions/1"))
        assert first.status_code == 200 and first.json()["subject"] == BODY["subject"]

        target = {"batch_id": str(contact.batch_id), "association_id": str(contact.association_id)}
        preview = viewer.post(
            _path(a, f"/{row['id']}/preview"), json={**target, "version": 1}, headers=vw
        )
        assert preview.status_code == 200, preview.text
        shown = preview.json()
        assert shown["sends_nothing"] is True and shown["version"] == 1
        assert shown["recipient"] == (contact.normalized_address or contact.raw_address)
        assert "{{" not in shown["subject"] + shown["body"]
        if contact.title:
            assert " ".join(contact.title.split()) in shown["subject"]
        latest = operator.post(_path(a, f"/{row['id']}/preview"), json=target, headers=op)
        assert latest.status_code == 200 and latest.json()["version"] == 2
        missing = {**target, "association_id": str(uuid4())}
        assert operator.post(
            _path(a, f"/{row['id']}/preview"), json=missing, headers=op
        ).status_code in (404, 409)

        archived = operator.post(
            _path(a, f"/{row['id']}/archive"), json={"expected_revision": 2}, headers=op
        )
        assert archived.status_code == 200 and archived.json()["state"] == "archived"
        assert operator.get(_path(a)).json() == []
        again = operator.post(
            _path(a, f"/{row['id']}/versions"),
            json={"subject": "x", "body": "y", "expected_revision": 3},
            headers=op,
        )
        assert again.status_code == 409
        # The name is free again once the earlier template is archived.
        assert operator.post(_path(a), json=BODY, headers=op).status_code == 201

    engine = create_engine(scenario.admin_url)
    # Without a tenant session the runtime role sees and changes nothing.
    with engine.begin() as c:
        c.execute(text("SET LOCAL ROLE emailmonitor_runtime"))
        changed = c.execute(
            text("UPDATE emailmonitor.message_templates SET name='x' WHERE id=:id"),
            {"id": row["id"]},
        )
        assert changed.rowcount == 0
    # Versions are immutable and an unknown merge field is refused by SQL as well.
    with pytest.raises(DBAPIError, match="TEMPLATE_VERSION_IMMUTABLE"), engine.begin() as c:
        c.execute(text("SET LOCAL ROLE emailmonitor_owner"))
        c.execute(
            text(
                "UPDATE emailmonitor.message_template_versions SET body='x' WHERE template_id=:id"
            ),
            {"id": row["id"]},
        )
    # A write without a tenant session is refused, whatever the role.
    with pytest.raises(DBAPIError, match="TENANT_SESSION_REQUIRED"), engine.begin() as c:
        c.execute(text("SET LOCAL ROLE emailmonitor_owner"))
        c.execute(
            text("""INSERT INTO emailmonitor.message_template_versions
(organization_id,template_id,version,subject,body,merge_fields,created_by)
SELECT organization_id,template_id,9,'{{email}}','b','{email}',created_by
FROM emailmonitor.message_template_versions WHERE template_id=:id AND version=1"""),
            {"id": row["id"]},
        )
    with engine.begin() as c:
        assert c.execute(
            text("SELECT emailmonitor.template_fields('{{ name }} {{email}} {{name}}')")
        ).scalar_one() == ["email", "name"]
    engine.dispose()
