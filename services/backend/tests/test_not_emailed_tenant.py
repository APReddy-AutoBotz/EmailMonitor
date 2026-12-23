"""Contacts nobody in the company has emailed yet (migration 0070, document 122).

Two tenants, a fake sender and a fake clock. Nothing is sent.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from api_client import APIClient
from emailmonitor.results.models import ExportInput, Filters
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from test_campaigns_tenant import _p, _second_job
from test_recent_contact_tenant import ready_company
from test_tenant_foundation import Scenario
from test_tenant_foundation import scenario as scenario

ALL = "state=accepted&state=needs_review&state=unmatched"


def test_the_filter_is_left_out_unless_it_is_on() -> None:
    # Older cursors and export requests keep their identity.
    assert "not_emailed" not in Filters().model_dump(mode="json")
    assert Filters(not_emailed=True).model_dump(mode="json")["not_emailed"] is True
    request: dict[str, Any] = {"format": "csv", "purpose": "academic_contact_research"}
    assert "not_emailed" not in ExportInput(**request).model_dump(mode="json")
    assert ExportInput(**request, not_emailed=True).filters().not_emailed
    with pytest.raises(ValidationError):
        ExportInput(**{**request, "not_emailed": "yes"})


def test_list_and_download_leave_out_emailed_addresses(scenario: Scenario) -> None:
    company, owner, ow, alpha, beta, template = ready_company(scenario)
    org, other = scenario.organizations
    # A second author, from another article.
    _second_job(company.results, org)

    def listed(client: APIClient, extra: str = "") -> list[str]:
        found: list[str] = []
        cursor = ""
        while True:
            page = client.get(_p(org, f"/contacts?{ALL}&limit=1{extra}{cursor}"))
            assert page.status_code == 200, page.text
            found += [
                (item["normalized_address"] or item["raw_address"]).lower()
                for item in page.json()["items"]
            ]
            if page.json()["next_cursor"] is None:
                return found
            cursor = "&cursor=" + page.json()["next_cursor"]

    def counted(**extra: object) -> int:
        body = {
            "format": "csv",
            "purpose": "academic_contact_research",
            "include_unresolved": True,
            **extra,
        }
        answer = owner.post(_p(org, "/exports/preview"), json=body, headers=ow)
        assert answer.status_code == 200, answer.text
        return int(answer.json()["contacts"])

    # The other company emailed the same author: that is no business of ours.
    admin = create_engine(scenario.admin_url)
    with admin.begin() as c:
        c.execute(text("SET LOCAL session_replication_role=replica"))
        c.execute(
            text(
                "INSERT INTO emailmonitor.campaign_recipients(organization_id,campaign_id,"
                "association_id,batch_id,address,state,outcome,message_id,sent_at) VALUES(:org,"
                ":id,:id,:id,:address,'sent','sent','<synthetic@journal.example>',now())"
            ),
            {"org": other, "id": uuid4(), "address": company.address},
        )
    admin.dispose()

    with owner:
        everyone = listed(owner)
        assert company.address in everyone and len(everyone) > 1
        assert listed(owner, "&not_emailed=true") == everyone
        one = company.campaign(owner, ow, "One", alpha, template)
        # Only a sent email counts, not a planned one.
        assert listed(owner, "&not_emailed=true") == everyone
        assert owner.post(one + "/send-next", headers=ow).json()["outcome"] == "sent"

        rest = [address for address in everyone if address != company.address]
        assert listed(owner, "&not_emailed=true") == rest
        assert listed(owner, "&not_emailed=false") == listed(owner) == everyone
        assert counted() == len(everyone) and counted(not_emailed=True) == len(rest)
        # A cursor belongs to the filter it was made with.
        cursor = owner.get(_p(org, f"/contacts?{ALL}&limit=1")).json()["next_cursor"]
        assert cursor is not None
        wrong = _p(org, f"/contacts?{ALL}&limit=1&not_emailed=true&cursor={cursor}")
        assert owner.get(wrong).status_code == 422
