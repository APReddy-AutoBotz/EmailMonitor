"""Deterministic checks on one inbound message (WP-5.1, NR-M02, NR-M03).

Parses a raw RFC 5322 message with the standard library and decides by rules only:

* bounce: a delivery status notification (``multipart/report;
  report-type=delivery-status``); its ``Action`` and ``Final-Recipient`` and the
  original Message-ID are read from the report, never from prose;
* automatic reply: ``Auto-Submitted`` other than ``no``, ``X-Autoreply``,
  ``X-Autorespond`` or ``Precedence: auto_reply|bulk|junk|list``;
* attachments: MIME parts marked as attachments or carrying a file name, not text
  that merely mentions one.

The text is kept as data for later steps and is never read as an instruction.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email import message_from_bytes, policy
from email.message import EmailMessage, Message
from email.utils import getaddresses, parsedate_to_datetime

MAX_BODY = 20000
MESSAGE_ID = re.compile(r"<[^<>\s]{1,994}>")
AUTO_PRECEDENCE = {"auto_reply", "bulk", "junk", "list"}
DSN_ACTIONS = {"failed", "delayed", "delivered", "relayed", "expanded"}


@dataclass(frozen=True)
class Checked:
    message_id: str
    received_at: datetime
    from_address: str | None
    subject: str
    kind: str  # reply, bounce, auto_reply or other
    has_attachments: bool
    references: tuple[str, ...]
    bounce_action: str | None
    bounced_address: str | None
    body_text: str


def _ids(value: object) -> list[str]:
    return MESSAGE_ID.findall(str(value or ""))


def _address(value: object) -> str | None:
    found = [a for _, a in getaddresses([str(value or "")]) if "@" in a]
    if not found:
        return None
    address = found[0].strip().lower()
    return address if 3 <= len(address) <= 320 else None


def _text(message: Message) -> str:
    plain = html = None
    for part in message.walk():
        if part.is_multipart() or _is_attachment(part):
            continue
        kind = part.get_content_type()
        if kind not in ("text/plain", "text/html"):
            continue
        try:
            payload = part.get_payload(decode=True)
            charset = part.get_content_charset() or "utf-8"
            content = (
                payload.decode(charset, errors="replace") if isinstance(payload, bytes) else ""
            )
        except LookupError:
            content = ""
        if kind == "text/plain" and plain is None:
            plain = content
        elif kind == "text/html" and html is None:
            html = re.sub(r"<[^>]*>", " ", content)
    text = plain if plain is not None else html or ""
    text = text.replace("\x00", "").replace("\r\n", "\n")
    return text[:MAX_BODY]


def _is_attachment(part: Message) -> bool:
    disposition = (part.get_content_disposition() or "").lower()
    return disposition == "attachment" or (
        part.get_filename() is not None and not part.get_content_type().startswith("text/")
    )


def _dsn(message: Message) -> tuple[str | None, str | None, list[str]]:
    action = recipient = None
    originals: list[str] = []
    for part in message.walk():
        kind = part.get_content_type()
        if kind == "message/delivery-status":
            for block in part.get_payload() if part.is_multipart() else []:
                if not isinstance(block, Message):
                    continue
                if action is None and block.get("Action"):
                    found = str(block.get("Action")).strip().lower()
                    action = found if found in DSN_ACTIONS else None
                if recipient is None and block.get("Final-Recipient"):
                    _, _, value = str(block.get("Final-Recipient")).partition(";")
                    recipient = _address(value.strip())
        elif kind in ("message/rfc822", "text/rfc822-headers"):
            inner = part.get_payload()
            if isinstance(inner, list) and inner and isinstance(inner[0], Message):
                originals += _ids(inner[0].get("Message-ID"))
            else:
                raw = part.get_payload(decode=True)
                if isinstance(raw, bytes):
                    headers = message_from_bytes(raw, policy=policy.default)
                    originals += _ids(headers.get("Message-ID"))
    return action, recipient, originals


def check(raw: bytes, now: datetime) -> Checked:
    message = message_from_bytes(raw, policy=policy.default)
    assert isinstance(message, EmailMessage)
    ids = _ids(message.get("Message-ID"))
    message_id = ids[0] if ids else "<sha256." + hashlib.sha256(raw).hexdigest() + "@local>"
    try:
        received = parsedate_to_datetime(str(message.get("Date")))
        received = received if received.tzinfo else received.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        received = now
    if received > now + timedelta(days=1):
        # A sender sets Date freely; a date in the future would sit outside every
        # dashboard period, so the time it was read is kept instead.
        received = now
    references = tuple(
        dict.fromkeys(_ids(message.get("In-Reply-To")) + _ids(message.get("References")))
    )
    report = (
        message.get_content_type() == "multipart/report"
        and str(message.get_param("report-type", "")).lower() == "delivery-status"
    )
    action = bounced = None
    if report:
        action, bounced, originals = _dsn(message)
        references = tuple(dict.fromkeys(originals + list(references)))
        kind = "bounce"
    else:
        submitted = str(message.get("Auto-Submitted", "")).strip().lower()
        precedence = str(message.get("Precedence", "")).strip().lower()
        automatic = (
            (submitted and submitted != "no")
            or message.get("X-Autoreply") is not None
            or message.get("X-Autorespond") is not None
            or precedence in AUTO_PRECEDENCE
        )
        kind = "auto_reply" if automatic else ("reply" if references else "other")
    attachments = any(
        _is_attachment(part)
        for part in message.walk()
        if not part.is_multipart()
        and part.get_content_type()
        not in ("message/delivery-status", "message/rfc822", "text/rfc822-headers")
    )
    subject = " ".join(str(message.get("Subject", "")).split())[:998]
    return Checked(
        message_id=message_id,
        received_at=received,
        from_address=_address(message.get("From")),
        subject=subject,
        kind=kind,
        has_attachments=attachments,
        references=references,
        bounce_action=action,
        bounced_address=bounced,
        body_text=_text(message),
    )
