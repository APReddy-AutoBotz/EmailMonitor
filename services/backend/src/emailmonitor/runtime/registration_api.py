"""First sign-in on a new installation: show an account its own id, nothing else (document 118).

The normal API needs an organisation before it starts, and the organisation needs the
owner's account id, which only a completed sign-in shows. This separate small app closes
that gap. It creates no session, holds no tenant pool and has no route to any data, so it
lets nobody in. The administrator then registers the shown id with the ``bootstrap``
command and switches to the normal configuration.
"""

from __future__ import annotations

import html
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from hmac import compare_digest
from typing import TYPE_CHECKING

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import text

from emailmonitor.identity.foundation import FLOW_COOKIE
from emailmonitor.identity.issuer import ConfidentialExchange
from emailmonitor.identity.oidc import AuthenticationDenied
from emailmonitor.organizations.database import AuthenticationDatabase, digest

if TYPE_CHECKING:
    from emailmonitor.identity.oidc import OIDCProvider
    from emailmonitor.runtime.production_api import ProductionAPI

HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}
START = (
    "<p>EmailMonitor is installed but has no owner yet. Sign in with the account that will "
    "own it. You will see that account's ID. Signing in here gives nobody access.</p>"
    '<p><a href="/api/v1/auth/start">Sign in to see your account ID</a></p>'
)
FAILED = '<p>The sign-in did not complete.</p><p><a href="/">Start again</a></p>'


def _page(body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(
        '<!doctype html><html lang="en"><meta charset="utf-8"><title>EmailMonitor setup</title>'
        f"<h1>EmailMonitor setup</h1>{body}</html>",
        status_code=status,
        headers=HEADERS,
    )


@contextmanager
def registration_api(config: ProductionAPI, provider: OIDCProvider) -> Iterator[FastAPI]:
    """Caller owns the listener; the app owns only the sign-in pool."""
    if not config.registration_only:
        raise ValueError("Registration configuration required")
    if provider.test_only or type(provider.exchange_adapter) is not ConfidentialExchange:
        raise ValueError("Reviewed production identity provider required")
    if provider.redirect_uri != config.redirect_uri:
        raise ValueError("Same-origin callback required")
    authentication = AuthenticationDatabase(config.authentication_database_url)
    try:
        yield _application(authentication, provider)
    finally:
        authentication.engine.dispose()


def _application(authentication: AuthenticationDatabase, provider: OIDCProvider) -> FastAPI:
    application = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @application.get("/healthz")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @application.get("/")
    def home() -> Response:
        return _page(START)

    @application.get("/api/v1/auth/start")
    def start() -> Response:
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        with authentication.transaction() as connection:
            connection.execute(
                text("SELECT emailmonitor.put_login_flow(:state,:nonce,:verifier)"),
                {"state": digest(state), "nonce": nonce, "verifier": verifier},
            )
        response = RedirectResponse(
            provider.authorization_url(state, nonce, verifier), 303, headers=HEADERS
        )
        response.set_cookie(
            FLOW_COOKIE, state, secure=True, httponly=True, samesite="lax", max_age=300, path="/"
        )
        return response

    @application.get("/auth/complete")
    def complete(request: Request, state: str = "", code: str = "") -> Response:
        supplied = request.cookies.get(FLOW_COOKIE, "")
        if (
            not state
            or not code
            or len(state) > 256
            or len(code) > 4096
            or not compare_digest(state.encode(), supplied.encode())
        ):
            return _page(FAILED, 401)
        with authentication.transaction() as connection:
            flow = (
                connection.execute(
                    text("SELECT * FROM emailmonitor.consume_login_flow(:state)"),
                    {"state": digest(state)},
                )
                .mappings()
                .first()
            )
        if flow is None:
            return _page(FAILED, 401)
        try:
            issuer, subject = provider.verify_code(code, flow["verifier"], flow["nonce"])
        except AuthenticationDenied:
            return _page(FAILED, 401)
        # Only to the person who just proved this account; never logged or stored.
        page = _page(
            "<p>This account is verified. It has no access yet. Give both values to the setup "
            "command (step 4 in document 95).</p>"
            f"<p>Account ID (subject): <code>{html.escape(subject)}</code></p>"
            f"<p>Issuer: <code>{html.escape(issuer)}</code></p>"
        )
        page.delete_cookie(FLOW_COOKIE, secure=True, httponly=True, samesite="lax", path="/")
        return page

    return application
