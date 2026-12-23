"""Manager dashboard per journal and mailbox (WP-6.1, NR-M10). Read-only; no migration.

Numbers for a period [start, end) come from the send log (``campaign_recipients``),
the message store (``inbound_messages``), the latest decision per message and the
attention queue, so they reconcile with each:

* sent: recipients marked sent in the period, by the campaign's mailbox;
* bounced: failed delivery reports received in the period;
* replies: messages received in the period that are not bounces or automatic replies;
  ``matched_replies`` are those linked to a sent campaign message, and
  ``reply_rate`` is matched replies divided by sent (none when nothing was sent);
* buckets: the latest decision of each of those replies (``undecided`` if none);
* answered by a person, waiting (with the oldest waiting age) and the median time
  from queueing to the first human response, for replies received in the period.

* people (document 121): for each member, the emails they sent in the period, and the
  failed deliveries and replies received in the period for emails that member sent, on
  any date. Owners, admins and managers see everyone; others only themselves. Emails
  sent before migration 0069 have no known sender and form one row without a person.

Automatic acknowledgements are not built (WP-5.4), so ``auto_acknowledged`` is 0.
"""

from __future__ import annotations

import statistics
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import Connection, text

from emailmonitor.organizations.database import Database
from emailmonitor.organizations.roles import Capability, Role
from emailmonitor.results.render import xlsx_bytes

Granularity = Literal["day", "hour"]
MAX_DAYS = 366
MAX_HOURLY_DAYS = 14
REPLY_KINDS = ("reply", "other")


class MailboxNumbers(BaseModel):
    journal_id: UUID | None
    journal_name: str | None
    mailbox_id: UUID | None
    address: str | None
    sent: int = 0
    bounced: int = 0
    replies: int = 0
    matched_replies: int = 0
    reply_rate: float | None = None
    buckets: dict[str, int] = {}
    auto_acknowledged: int = 0
    answered_by_person: int = 0
    waiting: int = 0
    oldest_waiting_seconds: int | None = None
    median_first_response_seconds: int | None = None


class PersonNumbers(BaseModel):
    # None: emails sent before the app recorded who sent them.
    identity_id: UUID | None
    name: str | None
    sent: int = 0
    bounced: int = 0
    replies: int = 0
    reply_rate: float | None = None
    buckets: dict[str, int] = {}


class TrendPoint(BaseModel):
    start: datetime
    sent: int
    replies: int


class Dashboard(BaseModel):
    start: datetime
    end: datetime
    granularity: Granularity
    # WP-6.1: the IANA time zone the trend's days and hours are counted in.
    time_zone: str = "UTC"
    mailboxes: list[MailboxNumbers]
    totals: MailboxNumbers
    trend: list[TrendPoint]
    # Document 121. ``own``: the reader may see only their own figures.
    people_shown: Literal["everyone", "own"] = "own"
    people: list[PersonNumbers] = []


# Who may compare colleagues; the same roles that read the usage statement.
SEES_EVERYONE = frozenset({Role.OWNER, Role.ADMIN, Role.MANAGER})
FILTER = (
    " AND (CAST(:journal AS uuid) IS NULL OR b.journal_id=:journal)"
    " AND (CAST(:mailbox AS uuid) IS NULL OR b.id=:mailbox)"
)


def _rows(c: Connection, sql: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
    return [tuple(row) for row in c.execute(text(sql), params)]


def compute(
    c: Connection,
    org: UUID,
    start: datetime,
    end: datetime,
    granularity: Granularity,
    journal: UUID | None = None,
    mailbox: UUID | None = None,
    zone: str = "UTC",
) -> Dashboard:
    p = {"org": org, "start": start, "end": end, "journal": journal, "mailbox": mailbox}
    rows: dict[UUID, MailboxNumbers] = {}
    for box in _rows(
        c,
        (
            "SELECT b.id,b.journal_id,j.name,b.address FROM emailmonitor.mailboxes b "
            "JOIN emailmonitor.journals j ON j.organization_id=b.organization_id "
            "AND j.id=b.journal_id WHERE b.organization_id=:org"
            + FILTER
            + " ORDER BY j.name,b.address"
        ),
        p,
    ):
        rows[box[0]] = MailboxNumbers(
            mailbox_id=box[0], journal_id=box[1], journal_name=box[2], address=box[3]
        )
    for mailbox_id, sent in _rows(
        c,
        (
            "SELECT c.mailbox_id,count(*) FROM emailmonitor.campaign_recipients r "
            "JOIN emailmonitor.campaigns c ON c.organization_id=r.organization_id "
            "AND c.id=r.campaign_id JOIN emailmonitor.mailboxes b "
            "ON b.organization_id=c.organization_id AND b.id=c.mailbox_id "
            "WHERE r.organization_id=:org AND r.state='sent' AND r.sent_at>=:start "
            "AND r.sent_at<:end" + FILTER + " GROUP BY c.mailbox_id"
        ),
        p,
    ):
        rows[mailbox_id].sent = int(sent)
    for mailbox_id, bounced, replies, matched in _rows(
        c,
        (
            "SELECT m.mailbox_id,"
            " count(*) FILTER (WHERE m.kind='bounce' AND m.bounce_action='failed'),"
            " count(*) FILTER (WHERE m.kind IN ('reply','other')),"
            " count(*) FILTER (WHERE m.kind IN ('reply','other') AND m.campaign_id IS NOT NULL)"
            " FROM emailmonitor.inbound_messages m JOIN emailmonitor.mailboxes b"
            " ON b.organization_id=m.organization_id AND b.id=m.mailbox_id"
            " WHERE m.organization_id=:org AND m.received_at>=:start AND m.received_at<:end"
            + FILTER
            + " GROUP BY m.mailbox_id"
        ),
        p,
    ):
        row = rows[mailbox_id]
        row.bounced, row.replies, row.matched_replies = int(bounced), int(replies), int(matched)
    for mailbox_id, bucket, count in _rows(
        c,
        (
            "SELECT m.mailbox_id,coalesce(d.bucket,'undecided'),count(*)"
            " FROM emailmonitor.inbound_messages m JOIN emailmonitor.mailboxes b"
            " ON b.organization_id=m.organization_id AND b.id=m.mailbox_id"
            " LEFT JOIN LATERAL (SELECT bucket FROM emailmonitor.reply_decisions r"
            "  WHERE r.organization_id=m.organization_id AND r.inbound_message_id=m.id"
            "  ORDER BY attempt DESC LIMIT 1) d ON true"
            " WHERE m.organization_id=:org AND m.kind IN ('reply','other')"
            " AND m.received_at>=:start AND m.received_at<:end" + FILTER + " GROUP BY 1,2"
        ),
        p,
    ):
        rows[mailbox_id].buckets[str(bucket)] = int(count)
    responses: dict[UUID, list[float]] = {}
    for mailbox_id, status, waited, responded in _rows(
        c,
        (
            "SELECT m.mailbox_id,a.status,"
            " CAST(extract(epoch FROM (now()-a.opened_at)) AS bigint),"
            " extract(epoch FROM (a.first_response_at-a.opened_at))"
            " FROM emailmonitor.attention_items a JOIN emailmonitor.inbound_messages m"
            " ON m.organization_id=a.organization_id AND m.id=a.inbound_message_id"
            " JOIN emailmonitor.mailboxes b ON b.organization_id=m.organization_id"
            " AND b.id=m.mailbox_id"
            " WHERE a.organization_id=:org AND m.received_at>=:start AND m.received_at<:end"
            + FILTER
        ),
        p,
    ):
        row = rows[mailbox_id]
        if status == "replied":
            row.answered_by_person += 1
        if status == "open":
            row.waiting += 1
            row.oldest_waiting_seconds = max(row.oldest_waiting_seconds or 0, int(waited))
        if responded is not None:
            responses.setdefault(mailbox_id, []).append(float(responded))
    totals = MailboxNumbers(journal_id=None, journal_name=None, mailbox_id=None, address=None)
    for mailbox_id, row in rows.items():
        if row.sent:
            row.reply_rate = round(row.matched_replies / row.sent, 4)
        if responses.get(mailbox_id):
            row.median_first_response_seconds = int(statistics.median(responses[mailbox_id]))
        totals.sent += row.sent
        totals.bounced += row.bounced
        totals.replies += row.replies
        totals.matched_replies += row.matched_replies
        totals.answered_by_person += row.answered_by_person
        totals.waiting += row.waiting
        if row.oldest_waiting_seconds is not None:
            totals.oldest_waiting_seconds = max(
                totals.oldest_waiting_seconds or 0, row.oldest_waiting_seconds
            )
        for bucket, count in row.buckets.items():
            totals.buckets[bucket] = totals.buckets.get(bucket, 0) + count
    if totals.sent:
        totals.reply_rate = round(totals.matched_replies / totals.sent, 4)
    every = [value for values in responses.values() for value in values]
    if every:
        totals.median_first_response_seconds = int(statistics.median(every))
    trend = [
        TrendPoint(start=point, sent=int(sent), replies=int(replies))
        for point, sent, replies in _rows(
            c,
            (
                "SELECT t.point,count(*) FILTER (WHERE t.what='sent'),"
                " count(*) FILTER (WHERE t.what='reply') FROM ("
                " SELECT date_trunc(:unit, r.sent_at, :zone) AS point,'sent' AS what"
                " FROM emailmonitor.campaign_recipients r JOIN emailmonitor.campaigns c"
                " ON c.organization_id=r.organization_id AND c.id=r.campaign_id"
                " JOIN emailmonitor.mailboxes b ON b.organization_id=c.organization_id"
                " AND b.id=c.mailbox_id WHERE r.organization_id=:org AND r.state='sent'"
                " AND r.sent_at>=:start AND r.sent_at<:end" + FILTER + " UNION ALL"
                " SELECT date_trunc(:unit, m.received_at, :zone),'reply'"
                " FROM emailmonitor.inbound_messages m JOIN emailmonitor.mailboxes b"
                " ON b.organization_id=m.organization_id AND b.id=m.mailbox_id"
                " WHERE m.organization_id=:org AND m.kind IN ('reply','other')"
                " AND m.received_at>=:start AND m.received_at<:end" + FILTER + ") t"
                " GROUP BY t.point ORDER BY t.point"
            ),
            {**p, "unit": granularity, "zone": zone},
        )
    ]
    return Dashboard(
        start=start,
        end=end,
        granularity=granularity,
        time_zone=zone,
        mailboxes=list(rows.values()),
        totals=totals,
        trend=trend,
    )


def people(
    c: Connection,
    org: UUID,
    start: datetime,
    end: datetime,
    journal: UUID | None = None,
    mailbox: UUID | None = None,
    only: UUID | None = None,
) -> list[PersonNumbers]:
    """Figures per sender; ``only`` limits them to one member."""
    p = {
        **{"org": org, "start": start, "end": end, "journal": journal, "mailbox": mailbox},
        "only": only,
    }
    mine = " AND (CAST(:only AS uuid) IS NULL OR r.sent_by=:only)"
    found: dict[UUID | None, PersonNumbers] = {}

    def person(identity: UUID | None) -> PersonNumbers:
        return found.setdefault(identity, PersonNumbers(identity_id=identity, name=None))

    for sender, sent in _rows(
        c,
        (
            "SELECT r.sent_by,count(*) FROM emailmonitor.campaign_recipients r "
            "JOIN emailmonitor.campaigns c ON c.organization_id=r.organization_id "
            "AND c.id=r.campaign_id JOIN emailmonitor.mailboxes b "
            "ON b.organization_id=c.organization_id AND b.id=c.mailbox_id "
            "WHERE r.organization_id=:org AND r.state='sent' AND r.sent_at>=:start "
            "AND r.sent_at<:end" + FILTER + mine + " GROUP BY r.sent_by"
        ),
        p,
    ):
        person(sender).sent = int(sent)
    for sender, what, bucket, count in _rows(
        c,
        (
            "SELECT r.sent_by,CASE m.kind WHEN 'bounce' THEN 'bounce' ELSE 'reply' END,"
            " coalesce(d.bucket,'undecided'),count(*)"
            " FROM emailmonitor.inbound_messages m"
            " JOIN emailmonitor.campaign_recipients r ON r.organization_id=m.organization_id"
            "  AND r.campaign_id=m.campaign_id AND r.association_id=m.association_id"
            " JOIN emailmonitor.mailboxes b ON b.organization_id=m.organization_id"
            "  AND b.id=m.mailbox_id"
            " LEFT JOIN LATERAL (SELECT bucket FROM emailmonitor.reply_decisions x"
            "  WHERE x.organization_id=m.organization_id AND x.inbound_message_id=m.id"
            "  ORDER BY attempt DESC LIMIT 1) d ON true"
            " WHERE m.organization_id=:org AND m.received_at>=:start AND m.received_at<:end"
            " AND (m.kind IN ('reply','other') OR (m.kind='bounce' AND m.bounce_action='failed'))"
            + FILTER
            + mine
            + " GROUP BY 1,2,3"
        ),
        p,
    ):
        row = person(sender)
        if what == "bounce":
            row.bounced += int(count)
        else:
            row.replies += int(count)
            row.buckets[str(bucket)] = int(count)
    for identity, name in _rows(
        c,
        "SELECT identity_id,name FROM emailmonitor.member_names WHERE organization_id=:org",
        {"org": org},
    ):
        if identity in found:
            found[identity].name = name
    for row in found.values():
        if row.sent:
            row.reply_rate = round(row.replies / row.sent, 4)
    # The most emails first; the row without a person last.
    return sorted(
        found.values(),
        key=lambda r: (r.identity_id is None, -r.sent, r.name or "", str(r.identity_id)),
    )


def workbook(board: Dashboard) -> bytes:
    buckets = sorted(board.totals.buckets)
    header = [
        "Journal",
        "Mailbox",
        "Sent",
        "Bounced",
        "Replies",
        "Matched replies",
        "Reply rate",
        "Auto-acknowledged",
        "Answered by a person",
        "Waiting",
        "Oldest waiting (s)",
        "Median first response (s)",
    ] + [f"Bucket: {b}" for b in buckets]

    def line(row: MailboxNumbers, journal: str, address: str) -> list[str]:
        return [
            journal,
            address,
            str(row.sent),
            str(row.bounced),
            str(row.replies),
            str(row.matched_replies),
            "" if row.reply_rate is None else f"{row.reply_rate:.4f}",
            str(row.auto_acknowledged),
            str(row.answered_by_person),
            str(row.waiting),
            "" if row.oldest_waiting_seconds is None else str(row.oldest_waiting_seconds),
            ""
            if row.median_first_response_seconds is None
            else str(row.median_first_response_seconds),
        ] + [str(row.buckets.get(b, 0)) for b in buckets]

    summary = [header] + [
        line(row, row.journal_name or "", row.address or "") for row in board.mailboxes
    ]
    summary.append(line(board.totals, "All", ""))
    trend = [[f"Start ({board.granularity}, {board.time_zone})", "Sent", "Replies"]] + [
        [p.start.isoformat(), str(p.sent), str(p.replies)] for p in board.trend
    ]
    period = [
        ["Period start (UTC)", board.start.isoformat()],
        ["Period end (UTC, exclusive)", board.end.isoformat()],
    ]
    said = sorted({bucket for row in board.people for bucket in row.buckets})
    staff = [
        ["Person", "Sent", "Bounced", "Replies to their emails", "Reply rate"]
        + [f"Bucket: {b}" for b in said]
    ] + [
        [
            row.name or ("(no name)" if row.identity_id else "(sender not recorded)"),
            *(str(row.sent), str(row.bounced), str(row.replies)),
            "" if row.reply_rate is None else f"{row.reply_rate:.4f}",
            *(str(row.buckets.get(b, 0)) for b in said),
        ]
        for row in board.people
    ]
    return xlsx_bytes(
        [("Summary", summary), ("People", staff), ("Trend", trend), ("Period", period)]
    )


def dashboard_router(
    database: Database,
    token: Callable[[Request], str],
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> APIRouter:
    router = APIRouter()
    base = "/organizations/{organization_id}"

    def period(
        start: datetime | None, end: datetime | None, granularity: Granularity
    ) -> tuple[datetime, datetime]:
        finish = end or clock()
        begin = start or finish - timedelta(days=7)
        if begin.tzinfo is None or finish.tzinfo is None:
            raise HTTPException(422, "Give times with a time zone")
        span = finish - begin
        limit = MAX_HOURLY_DAYS if granularity == "hour" else MAX_DAYS
        if span <= timedelta(0) or span > timedelta(days=limit):
            raise HTTPException(422, f"The period must be positive and at most {limit} days")
        return begin, finish

    def board(
        request: Request,
        organization_id: UUID,
        start: datetime | None,
        end: datetime | None,
        granularity: Granularity,
        journal_id: UUID | None,
        mailbox_id: UUID | None,
        zone: str,
    ) -> Dashboard:
        begin, finish = period(start, end, granularity)
        try:
            # Only a known IANA name reaches SQL; anything else is refused here.
            ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise HTTPException(422, "Unknown time zone") from error
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            context,
        ):
            numbers = compute(
                c, organization_id, begin, finish, granularity, journal_id, mailbox_id, zone
            )
            everyone = context.role in SEES_EVERYONE
            numbers.people_shown = "everyone" if everyone else "own"
            numbers.people = people(
                c,
                organization_id,
                begin,
                finish,
                journal_id,
                mailbox_id,
                None if everyone else context.identity_id,
            )
            return numbers

    @router.get(base + "/reply-dashboard")
    def read(
        request: Request,
        organization_id: UUID,
        start: datetime | None = None,
        end: datetime | None = None,
        granularity: Granularity = "day",
        journal_id: UUID | None = None,
        mailbox_id: UUID | None = None,
        zone: str = Query(default="UTC", min_length=1, max_length=64),
    ) -> Dashboard:
        return board(
            request, organization_id, start, end, granularity, journal_id, mailbox_id, zone
        )

    @router.get(base + "/reply-dashboard.xlsx")
    def export(
        request: Request,
        organization_id: UUID,
        start: datetime | None = None,
        end: datetime | None = None,
        granularity: Granularity = "day",
        journal_id: UUID | None = None,
        mailbox_id: UUID | None = None,
        zone: str = Query(default="UTC", min_length=1, max_length=64),
    ) -> Response:
        numbers = board(
            request, organization_id, start, end, granularity, journal_id, mailbox_id, zone
        )
        return Response(
            workbook(numbers),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": 'attachment; filename="reply-dashboard.xlsx"',
                "Cache-Control": "no-store",
            },
        )

    return router
