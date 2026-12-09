"""Monthly usage statement (WP-7.2; migration 0047).

The counting basis for hosted monthly pricing (document 15): per tenant and calendar
month (UTC), how much Find, Reach and Monitor work was done. Owner or admin only;
counts only, no content. Prices, invoices and payment are not implemented.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Callable
from datetime import UTC, date, datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import text

from emailmonitor.organizations.database import Database
from emailmonitor.organizations.roles import Capability

MONTH = re.compile(r"^(20[2-9]\d)-(0[1-9]|1[0-2])$")


class UsageStatement(BaseModel):
    organization_id: UUID
    month: str
    find_jobs_created: int
    resolution_units_settled: int
    emails_sent: int
    digests_sent: int
    inbound_messages: int
    external_decisions: int
    decision_input_tokens: int
    decision_provider_cost: float
    active_mailboxes: int
    active_members: int
    billing_implemented: bool = False


LABELS = {
    "find_jobs_created": "Find jobs created",
    "resolution_units_settled": "Article resolution units settled",
    "emails_sent": "Emails sent (campaigns)",
    "digests_sent": "Manager digests sent",
    "inbound_messages": "Inbound messages stored",
    "external_decisions": "External reply decisions",
    "decision_input_tokens": "Decision provider input tokens",
    "decision_provider_cost": "Decision provider cost (provider credits)",
    "active_mailboxes": "Active mailboxes (now)",
    "active_members": "Active members (now)",
}


def statement_csv(statement: UsageStatement) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(["Month", statement.month])
    writer.writerow(["Measure", "Value"])
    for key, label in LABELS.items():
        writer.writerow([label, getattr(statement, key)])
    return out.getvalue().encode("utf-8")


def statement_router(
    database: Database,
    token: Callable[[Request], str],
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> APIRouter:
    router = APIRouter()
    base = "/organizations/{organization_id}"

    def read(request: Request, organization_id: UUID, month: str | None) -> UsageStatement:
        chosen = month or clock().strftime("%Y-%m")
        found = MONTH.fullmatch(chosen)
        if found is None:
            raise HTTPException(422, "Give the month as YYYY-MM")
        first = date(int(found.group(1)), int(found.group(2)), 1)
        with database.tenant(token(request), organization_id, Capability.READ_BILLING) as (c, _):
            value: object = c.execute(
                text("SELECT emailmonitor.usage_statement(:org, :month)"),
                {"org": organization_id, "month": first},
            ).scalar_one()
        return UsageStatement.model_validate_json(json.dumps(value))

    @router.get(base + "/usage-statement")
    def statement(
        request: Request, organization_id: UUID, month: str | None = None
    ) -> UsageStatement:
        return read(request, organization_id, month)

    @router.get(base + "/usage-statement.csv")
    def statement_file(
        request: Request, organization_id: UUID, month: str | None = None
    ) -> Response:
        value = read(request, organization_id, month)
        return Response(
            statement_csv(value),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="usage-{value.month}.csv"',
                "Cache-Control": "no-store",
            },
        )

    return router
