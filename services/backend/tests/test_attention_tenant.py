"""Automatic actions and the attention queue (WP-5.4; migration 0045), two tenants.

All messages and provider answers are synthetic; nothing is sent and nothing calls Jev.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from emailmonitor.monitor.decisions import ProviderAnswer
from emailmonitor.reach.secrets import SecretBox
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_decisions_tenant import _client, _p, _ready_mailbox, answer
from test_inbox_tenant import NOON, mail
from test_tenant_foundation import ORIGIN, Scenario
from test_tenant_foundation import scenario as scenario


@dataclasses.dataclass
class BySubject:
    answers: dict[str, ProviderAnswer]
    name: Any = "jev"

    def decide(self, subject: str, text: str) -> ProviderAnswer:
        return self.answers[subject]


def test_actions_and_queue(scenario: Scenario) -> None:
    a, b = scenario.organizations
    feed: list[bytes] = []
    provider = BySubject(
        {
            "Question": answer("question", 0.95),
            "Stop": answer("unsubscribe", 0.97),
            "Angry": answer("complaint", 0.95),
            "Offer": answer("spam", 0.95),
            "Maybe": answer("interested", 0.5),
            "Both": answer("question", 0.95, unsubscribe=0.95),
        }
    )
    parts = {
        "mailbox_secrets": SecretBox(bytes(32)),
        "mailbox_login": lambda target, secret: "ok",
        "reach_clock": lambda: NOON,
        "mail_source": lambda mailbox: list(feed),
        "decision_providers": lambda organization: provider if organization == a else None,
    }
    with (
        _client(scenario, **parts) as owner,
        _client(scenario, **parts) as operator,
        _client(scenario, **parts) as viewer,
        _client(scenario, **parts) as owner_b,
    ):
        ow = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner, "owner")}
        op = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(operator, "operator")}
        vw = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(viewer, "viewer")}
        ob = {"Origin": ORIGIN, "X-CSRF-Token": scenario.login(owner_b, "owner_b")}
        mailbox = _ready_mailbox(owner, ow, a)
        owner.post(
            _p(a, "/decision-settings"),
            json={"expected_revision": 0, "provider": "jev", "acknowledge_notice": True},
            headers=ow,
        )
        feed[:] = [
            bytes(mail(f"{s[0].lower()}@x.example", s, "Text", Message_ID=f"<{s}@x>"))
            for s in ("Question", "Stop", "Angry", "Offer", "Maybe", "Both")
        ] + [bytes(mail("o@x.example", "Away", "Away", Message_ID="<Away@x>", X_Autoreply="yes"))]
        assert (
            owner.post(_p(a, f"/mailboxes/{mailbox}/check-now"), headers=ow).json()["stored"] == 7
        )
        result = operator.post(_p(a, "/inbox/decide-pending"), headers=op).json()
        assert result == {"considered": 7, "decided": 6, "needs_person": 1, "provider_errors": 0}
        assert operator.post(_p(a, "/inbox/decide-pending"), headers=op).json()["considered"] == 0

        queue = viewer.get(_p(a, "/attention")).json()
        assert sorted((i["subject"], i["bucket"]) for i in queue) == [
            ("Angry", "complaint"),
            ("Both", "question"),
            ("Maybe", "needs_person"),
            ("Question", "question"),
        ]
        assert all(i["status"] == "open" and i["age_seconds"] >= 0 for i in queue)
        item = next(i for i in queue if i["subject"] == "Question")

        operator_id = str(scenario.identities["operator"])
        viewer_id = str(scenario.identities["viewer"])
        path = _p(a, f"/attention/{item['id']}")
        assign = {"expected_revision": 1, "status": "open", "assignee_id": operator_id}
        assert viewer.post(path, json=assign, headers=vw).status_code == 404
        assert (
            owner_b.post(_p(b, f"/attention/{item['id']}"), json=assign, headers=ob).status_code
            == 404
        )
        wrong = dict(assign, assignee_id=viewer_id)
        assert operator.post(path, json=wrong, headers=op).status_code == 422
        assigned = operator.post(path, json=assign, headers=op)
        assert assigned.status_code == 200, assigned.text
        assert (assigned.json()["revision"], assigned.json()["first_response_at"]) == (2, None)
        assert operator.post(path, json=assign, headers=op).status_code == 409
        mine = viewer.get(_p(a, f"/attention?assignee_id={operator_id}")).json()
        assert [i["id"] for i in mine] == [item["id"]]
        replied = operator.post(
            path, json=dict(assign, expected_revision=2, status="replied"), headers=op
        ).json()
        assert replied["first_response_at"] is not None
        reopened = operator.post(
            path, json=dict(assign, expected_revision=3, status="open"), headers=op
        ).json()
        assert reopened["first_response_at"] == replied["first_response_at"]
        assert len(viewer.get(_p(a, "/attention?status=replied")).json()) == 0
        assert owner_b.get(_p(b, "/attention")).json() == []
        assert owner_b.get(_p(a, "/attention")).status_code == 404

    engine = create_engine(scenario.admin_url)
    with engine.begin() as c:
        rows = c.execute(
            text(
                "SELECT address,reason FROM emailmonitor.suppressions"
                " WHERE organization_id=:o ORDER BY address"
            ),
            {"o": a},
        ).all()
        assert [tuple(r) for r in rows] == [
            ("a@x.example", "complaint"),
            ("b@x.example", "opt_out"),
            ("s@x.example", "opt_out"),
        ]
        actions = c.execute(
            text(
                "SELECT action,count(*) FROM emailmonitor.audit_events WHERE organization_id=:o"
                " AND action IN ('reply.sender_suppressed','attention.opened') GROUP BY action"
            ),
            {"o": a},
        ).all()
        assert {str(k): int(str(v)) for k, v in actions} == {
            "reply.sender_suppressed": 3,
            "attention.opened": 4,
        }
    with pytest.raises(DBAPIError, match="ATTENTION_ITEM_IMMUTABLE"), engine.begin() as c:
        c.execute(text("SET LOCAL ROLE emailmonitor_owner"))
        c.execute(text("DELETE FROM emailmonitor.attention_items"))
    engine.dispose()
