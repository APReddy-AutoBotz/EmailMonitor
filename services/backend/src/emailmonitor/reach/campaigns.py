"""Campaigns with approval, pacing, suppression and the send log (WP-4.3; migration 0042).

A campaign joins the current version of one template, one ready mailbox and accepted
contacts of the same tenant. It is dispatched only after an owner or admin approves
it, which fixes all of that. Each send happens in one transaction that holds the
campaign and mailbox rows, so two workers never pass the cap or the gap together:

1. the campaign is approved and the time is inside its sending window;
2. the mailbox has sent fewer than the daily cap today and nothing within the gap
   (both counted from the send log, so they hold across restarts);
3. the recipient is re-checked against suppression and, until go-live, against the
   owner's seed allowlist (NR-R10), and skipped if either fails, or if anyone in the
   company emailed the address recently (document 116, ``reach.recent_contact``);
4. only then is the message handed to the sender, and the Message-ID recorded.

The message carries a visible opt-out line and a ``List-Unsubscribe`` header with a
``mailto:`` to the sending mailbox (an HTTPS one-click link needs a public URL and
is not offered yet). The sender is passed in; tests use a fake, and the deployment
has none until the owner switches sending on, so dispatch is refused there.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime, formataddr, getaddresses, make_msgid
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import Connection, RowMapping, text

from emailmonitor.config import Settings
from emailmonitor.fetching.safety import FetchDenied
from emailmonitor.organizations.database import AuthorizationDenied, Database, TenantContext
from emailmonitor.organizations.roles import Capability
from emailmonitor.reach.mailboxes import ADDRESS as PLAIN_ADDRESS
from emailmonitor.reach.recent_contact import RecentContact, recent_contact, recent_contacts
from emailmonitor.reach.templates import contact_values, fill
from emailmonitor.results.service import Results
from emailmonitor.runtime.delegation import ServiceBindings

ADDRESS = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
OPT_OUT = (
    "You received this message because you are a published author. "
    'To receive no more messages from us, reply with "unsubscribe".'
)
CAMPAIGN_COLUMNS = (
    "id,organization_id,name,template_id,template_version,mailbox_id,state,daily_cap,"
    "min_gap_seconds,window_start,window_end,time_zone,created_by,created_at,approved_by,"
    "approved_at,row_version,warm_up"
)
# NR-R07: optional warm-up ramp. On the n-th local day since the mailbox's first sent
# message it may send WARM_UP_START * 2**n messages, never more than the daily cap.
WARM_UP_START = 20


class SendRefused(Exception):
    """The provider refused the message; ``args[0]`` is a short code, never its text."""


# Hands one finished message to the mailbox's provider; raises SendRefused.
Sender = Callable[[UUID, EmailMessage], None]


def deliver(
    sender: object, c: Connection, organization_id: UUID, mailbox_id: UUID, message: EmailMessage
) -> None:
    """Hand one checked message to the deployment's sender, in the caller's session.

    The production dispatcher (``reach.dispatcher.MailboxSender``) reads the mailbox's
    sealed credentials in this tenant session; a plain ``Sender`` is called directly.
    """
    tenant_aware = getattr(sender, "deliver", None)
    if callable(tenant_aware):
        tenant_aware(c, organization_id, mailbox_id, message)
    elif callable(sender):
        sender(mailbox_id, message)
    else:
        raise SendRefused("sending_off")


def pacing_refusal(
    now: datetime,
    zone: ZoneInfo,
    window: tuple[int, int],
    sent_today: int,
    daily_cap: int,
    last_sent: datetime | None,
    min_gap_seconds: int,
) -> str | None:
    """Why the mailbox may not send now, or None. ``now`` is timezone-aware."""
    local = now.astimezone(zone)
    if not window[0] <= local.hour < window[1]:
        return "outside_sending_window"
    if sent_today >= daily_cap:
        return "daily_cap_reached"
    if last_sent is not None and now - last_sent < timedelta(seconds=min_gap_seconds):
        return "minimum_gap"
    return None


def warm_up_cap(daily_cap: int, first_sent: datetime | None, now: datetime, zone: ZoneInfo) -> int:
    """Today's allowance under the warm-up ramp (the first sending day is day 0)."""
    if first_sent is None:
        return min(daily_cap, WARM_UP_START)
    days = (now.astimezone(zone).date() - first_sent.astimezone(zone).date()).days
    if days >= 16:  # 20 * 2**16 is far above any allowed cap
        return daily_cap
    allowance: int = WARM_UP_START * 2 ** max(0, days)
    return min(daily_cap, allowance)


def local_day_start(now: datetime, zone: ZoneInfo) -> datetime:
    local = now.astimezone(zone)
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def single_address(address: str) -> bool:
    """True only for one plain address that the mailbox address rules also accept."""
    return re.fullmatch(PLAIN_ADDRESS, address) is not None and [
        a for _, a in getaddresses([address])
    ] == [address]


def build_message(
    sender_address: str,
    display_name: str | None,
    recipient: str,
    subject: str,
    body: str,
    now: datetime,
    footer: str | None = None,
    source: str | None = None,
    unsubscribe_url: str | None = None,
) -> EmailMessage:
    """A plain-text message with the opt-out line and List-Unsubscribe header.

    A campaign message also carries the tenant's sender details (D6): its legal name and
    postal address, then where the address was found (GDPR article 14), above the
    opt-out line. With an HTTPS unsubscribe link it also offers one-click unsubscribe
    (RFC 8058): the link first in List-Unsubscribe, and List-Unsubscribe-Post.
    """
    message = EmailMessage()
    message["From"] = formataddr((display_name or "", sender_address))
    message["To"] = recipient
    message["Subject"] = " ".join(subject.split())
    message["Date"] = format_datetime(now)
    message["Message-ID"] = make_msgid(domain=sender_address.rpartition("@")[2])
    mailto = f"<mailto:{sender_address}?subject=unsubscribe>"
    if unsubscribe_url is None:
        message["List-Unsubscribe"] = mailto
    else:
        message["List-Unsubscribe"] = f"<{unsubscribe_url}>, {mailto}"
        message["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    lines = [footer.strip()] if footer else []
    if source:
        lines.append(source)
    lines.append(OPT_OUT)
    if unsubscribe_url is not None:
        lines.append(f"Or unsubscribe at once: {unsubscribe_url}")
    message.set_content(body.rstrip() + "\n\n--\n" + "\n".join(lines) + "\n")
    return message


def source_line(title: str | None, source_url: str | None) -> str | None:
    """Where the address was found (GDPR article 14), from the contact's evidence."""
    title = " ".join((title or "").split())[:300]
    url = (source_url or "").strip()
    if not url.startswith(("https://", "http://")) or any(c.isspace() for c in url):
        url = ""
    if title and url:
        return f'We found your address in your published article "{title}" ({url}).'
    if title:
        return f'We found your address in your published article "{title}".'
    if url:
        return f"We found your address at {url}."
    return None


def unsubscribe_token() -> tuple[str, str]:
    """A random link token and the SHA-256 of it, which is all the database keeps."""
    token = secrets.token_urlsafe(32)
    return token, hashlib.sha256(token.encode("ascii")).hexdigest()


class RecipientInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch_id: UUID
    association_id: UUID


class CampaignInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    template_id: UUID
    mailbox_id: UUID
    recipients: list[RecipientInput] = Field(min_length=1, max_length=500)
    daily_cap: int = Field(default=100, ge=1, le=1000)
    min_gap_seconds: int = Field(default=45, ge=10, le=86400)
    window_start: int = Field(default=9, ge=0, le=23)
    window_end: int = Field(default=17, ge=1, le=24)
    time_zone: str = Field(default="UTC", min_length=1, max_length=64)
    warm_up: bool = False

    @field_validator("name")
    @classmethod
    def trimmed(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("A name is required")
        return value

    @field_validator("time_zone")
    @classmethod
    def known_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Unknown time zone") from None
        return value

    @model_validator(mode="after")
    def window(self) -> CampaignInput:
        if self.window_end <= self.window_start:
            raise ValueError("The sending window must end after it starts")
        if len({r.association_id for r in self.recipients}) != len(self.recipients):
            raise ValueError("Each contact may be chosen once")
        return self


class AddressInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    address: str = Field(min_length=3, max_length=320, pattern=ADDRESS)

    @field_validator("address", mode="before")
    @classmethod
    def lower(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1, strict=True)


class Campaign(BaseModel):
    id: UUID
    organization_id: UUID
    name: str
    template_id: UUID
    template_version: int
    mailbox_id: UUID
    state: Literal["draft", "approved", "paused", "completed", "cancelled"]
    daily_cap: int
    min_gap_seconds: int
    window_start: int
    window_end: int
    time_zone: str
    created_by: UUID
    created_at: datetime
    approved_by: UUID | None
    approved_at: datetime | None
    row_version: int
    warm_up: bool
    counts: dict[str, int]


class Recipient(BaseModel):
    association_id: UUID
    batch_id: UUID
    address: str
    state: Literal[
        "pending", "sent", "skipped_suppressed", "skipped_not_seed", "skipped_recent", "failed"
    ]
    message_id: str | None
    outcome: str | None
    sent_at: datetime | None
    # Who pressed send; null for emails sent before this was recorded (document 117).
    sent_by: UUID | None = None
    # Set while waiting, when sending now would be skipped (document 116).
    recent_contact: RecentContact | None = None


class SendResult(BaseModel):
    outcome: str
    association_id: UUID | None = None
    message_id: str | None = None


def _skip_unavailable(
    database: Database,
    session: str,
    organization_id: UUID,
    campaign_id: UUID,
    peek: RowMapping,
    audit: Callable[[Connection, TenantContext, str, UUID], None],
) -> SendResult:
    association: UUID = peek["association_id"]
    with database.tenant(session, organization_id, Capability.RUN_CAMPAIGNS) as (c, ctx):
        if _campaign(c, organization_id, campaign_id, True).state != "approved":
            raise HTTPException(409, "The campaign is not approved")
        changed = c.execute(
            text("""UPDATE emailmonitor.campaign_recipients
SET state='skipped_suppressed',outcome='contact_unavailable'
WHERE organization_id=:org AND campaign_id=:id AND association_id=:association
AND state='pending'"""),
            {"org": organization_id, "id": campaign_id, "association": association},
        ).rowcount
        if not changed:
            return SendResult(outcome="recipient_taken")
        audit(c, ctx, "campaign.skipped_unavailable", campaign_id)
    return SendResult(outcome="skipped_unavailable", association_id=association)


def _campaign(c: Connection, org: UUID, campaign_id: UUID, lock: bool) -> Campaign:
    row = (
        c.execute(
            text(
                f"SELECT {CAMPAIGN_COLUMNS} FROM emailmonitor.campaigns "
                "WHERE organization_id=:org AND id=:id" + (" FOR UPDATE" if lock else "")
            ),
            {"org": org, "id": campaign_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise HTTPException(404, "Campaign not found")
    counts: dict[str, int] = {
        str(state): int(str(n))
        for state, n in c.execute(
            text("""SELECT state,count(*) FROM emailmonitor.campaign_recipients
WHERE organization_id=:org AND campaign_id=:id GROUP BY state"""),
            {"org": org, "id": campaign_id},
        ).all()
    }
    return Campaign.model_validate({**dict(row), "counts": counts})


def _transition(
    c: Connection, org: UUID, campaign_id: UUID, body: Revision, allowed: set[str], target: str
) -> None:
    current = _campaign(c, org, campaign_id, True)
    if current.row_version != body.expected_revision:
        raise HTTPException(409, "Campaign revision conflict")
    if current.state not in allowed:
        raise HTTPException(409, f"A {current.state} campaign cannot be {target}")
    c.execute(
        text(
            "UPDATE emailmonitor.campaigns SET state=:state WHERE organization_id=:org AND id=:id"
        ),
        {"org": org, "id": campaign_id, "state": target},
    )


def campaign_router(
    database: Database,
    token: Callable[[Request], str],
    csrf: Callable[[Request], str],
    settings: Settings,
    audit: Callable[[Connection, TenantContext, str, UUID], None],
    bindings: ServiceBindings | None = None,
    sender: Sender | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    unsubscribe_origin: str | None = None,
) -> APIRouter:
    router = APIRouter()
    org_path = "/organizations/{organization_id}"
    base = org_path + "/campaigns"

    @router.get(org_path + "/seed-addresses")
    def seeds(request: Request, organization_id: UUID) -> list[str]:
        with database.tenant(token(request), organization_id, Capability.RUN_CAMPAIGNS) as (c, _):
            found: list[str] = list(
                c.execute(
                    text("""SELECT address FROM emailmonitor.seed_addresses
WHERE organization_id=:org ORDER BY address LIMIT 100"""),
                    {"org": organization_id},
                ).scalars()
            )
            return found

    @router.post(org_path + "/seed-addresses", status_code=201)
    def add_seed(request: Request, organization_id: UUID, body: AddressInput) -> dict[str, str]:
        with database.tenant(csrf(request), organization_id, Capability.MANAGE_SEED_ADDRESSES) as (
            c,
            ctx,
        ):
            c.execute(
                text("""INSERT INTO emailmonitor.seed_addresses(organization_id,address,added_by)
VALUES(:org,:address,:actor) ON CONFLICT DO NOTHING"""),
                {"org": organization_id, "address": body.address, "actor": ctx.identity_id},
            )
            audit(c, ctx, "seed_address.added", organization_id)
        return {"address": body.address}

    @router.post(org_path + "/seed-addresses/remove")
    def remove_seed(request: Request, organization_id: UUID, body: AddressInput) -> dict[str, str]:
        with database.tenant(csrf(request), organization_id, Capability.MANAGE_SEED_ADDRESSES) as (
            c,
            ctx,
        ):
            c.execute(
                text("""DELETE FROM emailmonitor.seed_addresses
WHERE organization_id=:org AND address=:address"""),
                {"org": organization_id, "address": body.address},
            )
            audit(c, ctx, "seed_address.removed", organization_id)
        return {"address": body.address}

    @router.post(org_path + "/suppressions", status_code=201)
    def suppress(request: Request, organization_id: UUID, body: AddressInput) -> dict[str, str]:
        with database.tenant(csrf(request), organization_id, Capability.RUN_CAMPAIGNS) as (
            c,
            ctx,
        ):
            c.execute(
                text("""
INSERT INTO emailmonitor.suppressions(organization_id,address,reason,added_by)
VALUES(:org,:address,'manual',:actor) ON CONFLICT DO NOTHING"""),
                {"org": organization_id, "address": body.address, "actor": ctx.identity_id},
            )
            audit(c, ctx, "suppression.added", organization_id)
        return {"address": body.address}

    @router.get(base)
    def listing(request: Request, organization_id: UUID) -> list[Campaign]:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            ids: list[UUID] = list(
                c.execute(
                    text("""SELECT id FROM emailmonitor.campaigns WHERE organization_id=:org
ORDER BY created_at DESC LIMIT 100"""),
                    {"org": organization_id},
                ).scalars()
            )
            return [_campaign(c, organization_id, i, False) for i in ids]

    @router.get(base + "/{campaign_id}/recipients")
    def recipients(request: Request, organization_id: UUID, campaign_id: UUID) -> list[Recipient]:
        with database.tenant(token(request), organization_id, Capability.READ_ORGANIZATION) as (
            c,
            _,
        ):
            _campaign(c, organization_id, campaign_id, False)
            recent = recent_contacts(c, organization_id, campaign_id, clock())
            return [
                Recipient.model_validate(
                    {**dict(row), "recent_contact": recent.get(row["association_id"])}
                )
                for row in c.execute(
                    text("""SELECT association_id,batch_id,address,state,message_id,outcome,sent_at,
sent_by FROM emailmonitor.campaign_recipients WHERE organization_id=:org AND campaign_id=:id
ORDER BY address LIMIT 500"""),
                    {"org": organization_id, "id": campaign_id},
                ).mappings()
            ]

    @router.post(base, status_code=201)
    def create(request: Request, organization_id: UUID, body: CampaignInput) -> Campaign:
        session = csrf(request)
        results = Results(database, session, settings, bindings=bindings)
        chosen: list[tuple[RecipientInput, str]] = []
        for item in body.recipients:
            try:
                contact = results.contact(organization_id, item.batch_id, item.association_id)
            except FetchDenied as error:
                raise HTTPException(404, "Contact not found") from error
            if contact.state != "accepted":
                raise HTTPException(409, "Only accepted contacts can be chosen")
            address = (contact.normalized_address or contact.raw_address).lower()
            if contact.syntax_status != "valid" or not single_address(address):
                # An address found on a page is data: anything that is not exactly one
                # plain address (a comma list, a display name, a header break) is refused.
                raise HTTPException(409, "Only valid single addresses can be chosen")
            chosen.append((item, address))
        if len({address for _, address in chosen}) != len(chosen):
            raise HTTPException(409, "The same address was chosen twice")
        campaign_id = uuid4()
        with database.tenant(session, organization_id, Capability.RUN_CAMPAIGNS) as (c, ctx):
            template = (
                c.execute(
                    text("""SELECT current_version,state FROM emailmonitor.message_templates
WHERE organization_id=:org AND id=:id"""),
                    {"org": organization_id, "id": body.template_id},
                )
                .mappings()
                .first()
            )
            if template is None:
                raise HTTPException(404, "Template not found")
            if template["state"] != "active":
                raise HTTPException(409, "Template archived")
            mailbox_state = c.execute(
                text("""SELECT state FROM emailmonitor.mailboxes
WHERE organization_id=:org AND id=:id"""),
                {"org": organization_id, "id": body.mailbox_id},
            ).scalar()
            if mailbox_state is None:
                raise HTTPException(404, "Mailbox not found")
            if mailbox_state != "ready":
                raise HTTPException(409, "The mailbox has not passed its check")
            c.execute(
                text("""
INSERT INTO emailmonitor.campaigns(id,organization_id,name,template_id,template_version,mailbox_id,
state,daily_cap,min_gap_seconds,window_start,window_end,time_zone,created_by,warm_up)
VALUES(:id,:org,:name,:template,:version,:mailbox,'draft',:cap,:gap,:start,:end,:zone,:actor,:warm_up)
"""),
                {
                    "id": campaign_id,
                    "org": organization_id,
                    "name": body.name,
                    "template": body.template_id,
                    "version": template["current_version"],
                    "mailbox": body.mailbox_id,
                    "cap": body.daily_cap,
                    "gap": body.min_gap_seconds,
                    "start": body.window_start,
                    "end": body.window_end,
                    "zone": body.time_zone,
                    "actor": ctx.identity_id,
                    "warm_up": body.warm_up,
                },
            )
            for item, address in chosen:
                c.execute(
                    text("""
INSERT INTO emailmonitor.campaign_recipients(organization_id,campaign_id,association_id,batch_id,
address,state) VALUES(:org,:campaign,:association,:batch,:address,'pending')
"""),
                    {
                        "org": organization_id,
                        "campaign": campaign_id,
                        "association": item.association_id,
                        "batch": item.batch_id,
                        "address": address,
                    },
                )
            audit(c, ctx, "campaign.created", campaign_id)
            return _campaign(c, organization_id, campaign_id, False)

    @router.post(base + "/{campaign_id}/approve")
    def approve(
        request: Request, organization_id: UUID, campaign_id: UUID, body: Revision
    ) -> Campaign:
        with database.tenant(csrf(request), organization_id, Capability.APPROVE_CAMPAIGNS) as (
            c,
            ctx,
        ):
            current = _campaign(c, organization_id, campaign_id, True)
            if current.row_version != body.expected_revision:
                raise HTTPException(409, "Campaign revision conflict")
            if current.state != "draft":
                raise HTTPException(409, "Only a draft campaign can be approved")
            if not c.execute(
                text("""SELECT EXISTS(SELECT 1 FROM emailmonitor.sending_profiles
WHERE organization_id=:org)"""),
                {"org": organization_id},
            ).scalar_one():
                raise HTTPException(409, "Enter the sender details before approving a campaign")
            c.execute(
                text("""UPDATE emailmonitor.campaigns SET state='approved',approved_by=:actor,
approved_at=now() WHERE organization_id=:org AND id=:id"""),
                {"org": organization_id, "id": campaign_id, "actor": ctx.identity_id},
            )
            audit(c, ctx, "campaign.approved", campaign_id)
            return _campaign(c, organization_id, campaign_id, False)

    def transition_route(action: str, allowed: set[str], target: str) -> None:
        def change(
            request: Request, organization_id: UUID, campaign_id: UUID, body: Revision
        ) -> Campaign:
            with database.tenant(csrf(request), organization_id, Capability.RUN_CAMPAIGNS) as (
                c,
                ctx,
            ):
                _transition(c, organization_id, campaign_id, body, allowed, target)
                audit(c, ctx, f"campaign.{action}", campaign_id)
                return _campaign(c, organization_id, campaign_id, False)

        router.add_api_route(base + "/{campaign_id}/" + action, change, methods=["POST"])

    transition_route("pause", {"approved"}, "paused")
    transition_route("resume", {"paused"}, "approved")
    transition_route("cancel", {"draft", "approved", "paused"}, "cancelled")

    @router.post(base + "/{campaign_id}/send-next")
    def send_next(request: Request, organization_id: UUID, campaign_id: UUID) -> SendResult:
        if sender is None:
            raise HTTPException(503, "Sending is not switched on for this deployment")
        session = csrf(request)
        # Peek at the next recipient, then read its published values for the template.
        with database.tenant(session, organization_id, Capability.RUN_CAMPAIGNS) as (c, _):
            peek = (
                c.execute(
                    text("""SELECT association_id,batch_id FROM emailmonitor.campaign_recipients
WHERE organization_id=:org AND campaign_id=:id AND state='pending'
ORDER BY address LIMIT 1"""),
                    {"org": organization_id, "id": campaign_id},
                )
                .mappings()
                .first()
            )
            current = _campaign(c, organization_id, campaign_id, False)
        if current.state != "approved":
            raise HTTPException(409, "The campaign is not approved")
        if peek is None:
            return SendResult(outcome="nothing_pending")
        try:
            contact = Results(database, session, settings, bindings=bindings).contact(
                organization_id, peek["batch_id"], peek["association_id"]
            )
        except FetchDenied as error:
            raise HTTPException(404, "Contact not found") from error
        except AuthorizationDenied:
            # The caller holds RUN_CAMPAIGNS, so a refused contact read means the contact
            # itself is gone: fenced by a privacy request, retention or a deletion. Skip
            # that recipient so it cannot be sent to and the campaign can move on.
            return _skip_unavailable(database, session, organization_id, campaign_id, peek, audit)
        values = contact_values(contact)
        with database.tenant(session, organization_id, Capability.RUN_CAMPAIGNS) as (c, ctx):
            campaign = _campaign(c, organization_id, campaign_id, True)
            if campaign.state != "approved":
                raise HTTPException(409, "The campaign is not approved")
            mailbox = (
                c.execute(
                    text("""SELECT address,display_name,state FROM emailmonitor.mailboxes
WHERE organization_id=:org AND id=:id FOR UPDATE"""),
                    {"org": organization_id, "id": campaign.mailbox_id},
                )
                .mappings()
                .one()
            )
            if mailbox["state"] != "ready":
                return SendResult(outcome="mailbox_not_ready")
            profile = (
                c.execute(
                    text("""SELECT legal_name,postal_address FROM emailmonitor.sending_profiles
WHERE organization_id=:org"""),
                    {"org": organization_id},
                )
                .mappings()
                .first()
            )
            if profile is None:
                # Approval needs sender details; one approved before they existed waits.
                return SendResult(outcome="sending_profile_missing")
            now = clock()
            zone = ZoneInfo(campaign.time_zone)
            pacing = c.execute(
                text("""SELECT count(*) FILTER (WHERE r.sent_at>=:day),max(r.sent_at),min(r.sent_at)
FROM emailmonitor.campaign_recipients r JOIN emailmonitor.campaigns k
ON k.organization_id=r.organization_id AND k.id=r.campaign_id
WHERE r.organization_id=:org AND k.mailbox_id=:mailbox AND r.state='sent'"""),
                {
                    "org": organization_id,
                    "mailbox": campaign.mailbox_id,
                    "day": local_day_start(now, zone),
                },
            ).one()
            sent_today: int = pacing[0]
            last_sent: datetime | None = pacing[1]
            refusal = pacing_refusal(
                now,
                zone,
                (campaign.window_start, campaign.window_end),
                sent_today,
                campaign.daily_cap,
                last_sent,
                campaign.min_gap_seconds,
            )
            if (
                refusal is None
                and campaign.warm_up
                and sent_today >= warm_up_cap(campaign.daily_cap, pacing[2], now, zone)
            ):
                refusal = "warm_up_cap_reached"
            if refusal is not None:
                return SendResult(outcome=refusal)
            recipient = (
                c.execute(
                    text("""SELECT address,state FROM emailmonitor.campaign_recipients
WHERE organization_id=:org AND campaign_id=:id AND association_id=:association FOR UPDATE"""),
                    {
                        "org": organization_id,
                        "id": campaign_id,
                        "association": peek["association_id"],
                    },
                )
                .mappings()
                .one()
            )
            if recipient["state"] != "pending":
                return SendResult(outcome="recipient_taken")
            address = str(recipient["address"])
            key = {"org": organization_id, "id": campaign_id, "association": peek["association_id"]}
            # Suppression and the seed allowlist are read again here, just before sending.
            skip = None
            if c.execute(
                text("""SELECT EXISTS(SELECT 1 FROM emailmonitor.suppressions
WHERE organization_id=:org AND address=:address)"""),
                {"org": organization_id, "address": address},
            ).scalar_one():
                skip = "skipped_suppressed"
            elif not c.execute(
                # Seed addresses only, until the owner has switched this tenant live.
                text("SELECT emailmonitor.may_receive(:org, :address)"),
                {"org": organization_id, "address": address},
            ).scalar_one():
                skip = "skipped_not_seed"
            elif recent_contact(c, organization_id, address, now):
                skip = "skipped_recent"
            if skip is not None:
                c.execute(
                    text("""UPDATE emailmonitor.campaign_recipients SET state=:state,outcome=:state
WHERE organization_id=:org AND campaign_id=:id AND association_id=:association"""),
                    {**key, "state": skip},
                )
                audit(c, ctx, "campaign." + skip, campaign_id)
                return SendResult(outcome=skip, association_id=peek["association_id"])
            link = None
            if unsubscribe_origin is not None:
                link_token, link_hash = unsubscribe_token()
                c.execute(
                    text("""INSERT INTO emailmonitor.unsubscribe_links
(token_hash,organization_id,campaign_id,address) VALUES(:hash,:org,:id,:address)"""),
                    {
                        "hash": link_hash,
                        "org": organization_id,
                        "id": campaign_id,
                        "address": address,
                    },
                )
                link = f"{unsubscribe_origin}/api/v1/unsubscribe/{link_token}"
            version = (
                c.execute(
                    text("""SELECT subject,body FROM emailmonitor.message_template_versions
WHERE organization_id=:org AND template_id=:template AND version=:version"""),
                    {
                        "org": organization_id,
                        "template": campaign.template_id,
                        "version": campaign.template_version,
                    },
                )
                .mappings()
                .one()
            )
            message = build_message(
                str(mailbox["address"]),
                mailbox["display_name"],
                address,
                fill(str(version["subject"]), values, single_line=True),
                fill(str(version["body"]), values, single_line=False),
                now,
                footer=f"{profile['legal_name']}\n{profile['postal_address']}",
                source=source_line(contact.title, contact.source_url),
                unsubscribe_url=link,
            )
            message_id = str(message["Message-ID"])
            if not single_address(address) or [
                a.lower() for _, a in getaddresses(message.get_all("To", []))
            ] != [address]:
                # A recipient stored before creation checked the address is not sent.
                c.execute(
                    text("""UPDATE emailmonitor.campaign_recipients
SET state='failed',outcome='invalid_recipient'
WHERE organization_id=:org AND campaign_id=:id AND association_id=:association"""),
                    key,
                )
                audit(c, ctx, "campaign.send_failed", campaign_id)
                return SendResult(outcome="failed", association_id=peek["association_id"])
            try:
                deliver(sender, c, organization_id, campaign.mailbox_id, message)
            except SendRefused as error:
                code = str(error.args[0]) if error.args else "send_refused"
                code = code if code.replace("_", "").isalnum() and len(code) <= 64 else "other"
                c.execute(
                    text("""UPDATE emailmonitor.campaign_recipients SET state='failed',outcome=:code
WHERE organization_id=:org AND campaign_id=:id AND association_id=:association"""),
                    {**key, "code": code},
                )
                audit(c, ctx, "campaign.send_failed", campaign_id)
                return SendResult(outcome="failed", association_id=peek["association_id"])
            c.execute(
                text("""UPDATE emailmonitor.campaign_recipients SET state='sent',outcome='sent',
message_id=:message_id,sent_at=:now
WHERE organization_id=:org AND campaign_id=:id AND association_id=:association"""),
                {**key, "message_id": message_id, "now": now},
            )
            audit(c, ctx, "campaign.sent", campaign_id)
            return SendResult(
                outcome="sent", association_id=peek["association_id"], message_id=message_id
            )

    return router
