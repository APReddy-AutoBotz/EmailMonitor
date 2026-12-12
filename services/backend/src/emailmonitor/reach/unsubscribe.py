"""One-click unsubscribe from an emailed link (decision D6, RFC 8058).

The link carries a random token; the database keeps only its SHA-256. Opening the link
(GET) shows a confirmation page and changes nothing, because mail scanners open links.
Confirming it, or a mail provider's one-click POST (``List-Unsubscribe=One-Click``),
adds a suppression for that tenant and address. No sign-in: the token is the authority,
and it can do one thing only. The pages name the sender and nothing about the reader.
"""

from __future__ import annotations

import hashlib
import re
from html import escape

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import text

from emailmonitor.organizations.database import Database

TOKEN = re.compile(r"^[A-Za-z0-9_-]{43}$")
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex",
}


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{escape(title)}</title></head><body><main><h1>{escape(title)}</h1>"
        f"{body}</main></body></html>",
        status_code=status,
        headers=HEADERS,
    )


def _unknown() -> HTMLResponse:
    return _page(
        "Link not recognised",
        "<p>This unsubscribe link is not valid. Reply to the message with the word "
        '"unsubscribe" instead.</p>',
        404,
    )


def _hash(token: str) -> str | None:
    if not TOKEN.match(token):
        return None
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def unsubscribe_router(database: Database) -> APIRouter:
    router = APIRouter()
    path = "/unsubscribe/{token}"

    @router.get(path, include_in_schema=False)
    def confirm(token: str) -> HTMLResponse:
        digest = _hash(token)
        if digest is None:
            return _unknown()
        with database.transaction() as c:
            sender = c.execute(
                text("SELECT emailmonitor.unsubscribe_link_sender(:hash)"), {"hash": digest}
            ).scalar()
        if sender is None:
            return _unknown()
        return _page(
            "Unsubscribe",
            f"<p>Stop all messages from {escape(str(sender))} to this address?</p>"
            '<form method="post"><input type="hidden" name="List-Unsubscribe" '
            'value="One-Click"><button type="submit">Unsubscribe</button></form>',
        )

    @router.post(path, include_in_schema=False)
    async def unsubscribe(token: str, request: Request) -> HTMLResponse:
        digest = _hash(token)
        # RFC 8058 sends "List-Unsubscribe=One-Click"; the body is not needed to act.
        body = await request.body()
        if digest is None or len(body) > 4096:
            return _unknown()
        with database.transaction() as c:
            done: bool = c.execute(
                text("SELECT emailmonitor.unsubscribe_by_link(:hash)"), {"hash": digest}
            ).scalar_one()
        if not done:
            return _unknown()
        return _page(
            "You are unsubscribed",
            "<p>You will receive no more messages from this sender at this address.</p>",
        )

    return router
