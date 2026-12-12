"""OAuth sign-in for Microsoft 365 (Graph) and Gmail mailboxes (WP-4.1 part 2).

Microsoft 365 came with migration 0050. Gmail follows owner decision D5, option A
(document 101, 2026-12-12): each publisher registers its own Google app. Gmail asks
for the sensitive ``gmail.send`` scope plus ``openid email`` only, never a restricted
Gmail scope (``tests/test_owner_decision_defaults.py``), so a Gmail mailbox can send
but is not read.

Each tenant registers its own OAuth app per provider (D5, document 101) and stores
the client ID and secret here. The secret is sealed with the tenant's key and is
never returned. An owner or admin starts a sign-in for one mailbox. The provider
sends the browser back to the callback with a one-time state, checked with PKCE
(S256), that is valid for 10 minutes, usable once and only by the member who started
it. The signed-in account must be the mailbox's own address, or nothing is stored.
The refresh token is then sealed into ``mailbox_secrets``, like a password.

No network here: every provider call goes through ``OAuthHTTP``, which a deployment
supplies after the owner approves the provider hosts (document 106). Only the fixed
provider hosts below can be called, and only over HTTPS. Provider replies are data:
only typed fields are read, and errors become short codes, never provider text.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import re
import secrets as random
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from email.message import EmailMessage
from typing import Literal, Protocol
from urllib.parse import urlencode, urlsplit
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import Connection, text

from emailmonitor.organizations.database import Database, TenantContext
from emailmonitor.organizations.roles import Capability
from emailmonitor.reach.provider_hosts import GOOGLE_HOSTS, GOOGLE_SIGN_IN_HOST, MICROSOFT_HOSTS
from emailmonitor.reach.secrets import Sealed, SecretBox, SecretUnavailable

Provider = Literal["microsoft_graph", "gmail"]
STATE_TTL_MINUTES = 10
MAX_REPLY_BYTES = 64 * 1024
_CODE = re.compile(r"[a-z0-9_]{1,64}")
_DIRECTORY = re.compile(r"[a-z0-9][a-z0-9.-]{0,63}")
_CLIENT_ID = re.compile(r"[A-Za-z0-9._-]{8,200}")
_STATE = re.compile(r"([0-9a-f-]{36})\.([A-Za-z0-9_-]{43})")


@dataclass(frozen=True)
class Spec:
    authorize: str
    token: str
    profile: str
    send: str
    scopes: tuple[str, ...]
    required: frozenset[str]
    extra: Mapping[str, str]
    hosts: frozenset[str]
    # Where the profile reply names the account's address, in order of preference.
    profile_keys: tuple[str, ...] = ("mail", "userPrincipalName")
    # "mime_base64": Graph sendMail (text/plain body, 202). "gmail_raw": Gmail
    # messages.send (JSON {"raw": base64url}, 200).
    send_format: Literal["mime_base64", "gmail_raw"] = "mime_base64"
    # The host the browser is sent to for sign-in (never called by the server).
    sign_in_host: str = "login.microsoftonline.com"


SPECS: dict[str, Spec] = {
    "microsoft_graph": Spec(
        authorize="https://login.microsoftonline.com/{directory}/oauth2/v2.0/authorize",
        token="https://login.microsoftonline.com/{directory}/oauth2/v2.0/token",
        profile="https://graph.microsoft.com/v1.0/me?$select=mail,userPrincipalName",
        send="https://graph.microsoft.com/v1.0/me/sendMail",
        scopes=(
            "offline_access",
            "https://graph.microsoft.com/Mail.Send",
            "https://graph.microsoft.com/Mail.Read",
        ),
        required=frozenset({"mail.send", "mail.read"}),
        extra={"response_mode": "query"},
        hosts=MICROSOFT_HOSTS,
    ),
    "gmail": Spec(
        authorize=f"https://{GOOGLE_SIGN_IN_HOST}/o/oauth2/v2/auth",
        token="https://oauth2.googleapis.com/token",
        profile="https://openidconnect.googleapis.com/v1/userinfo",
        send="https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
        scopes=("openid", "email", "https://www.googleapis.com/auth/gmail.send"),
        required=frozenset({"gmail.send"}),
        # A refresh token only comes with offline access, and again only on consent.
        extra={"access_type": "offline", "prompt": "consent"},
        hosts=GOOGLE_HOSTS,
        profile_keys=("email",),
        send_format="gmail_raw",
        sign_in_host=GOOGLE_SIGN_IN_HOST,
    ),
}


class OAuthRefused(Exception):
    """A provider refusal or failure, named by a short code (never the provider text)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code if _CODE.fullmatch(code) else "oauth_failed"


class OAuthHTTP(Protocol):
    """One HTTPS request; returns status and body. Raises ``OAuthRefused`` on failure."""

    def request(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> tuple[int, bytes]: ...


@dataclass(frozen=True)
class Client:
    provider: str
    client_id: str
    directory: str
    secret: str = field(repr=False)


@dataclass(frozen=True)
class Tokens:
    access_token: str = field(repr=False)
    refresh_token: str | None = field(repr=False)
    scopes: frozenset[str]


def client_slot(provider: str) -> UUID:
    """The associated-data slot for a provider's client secret in ``SecretBox``."""
    return uuid5(NAMESPACE_URL, "emailmonitor:oauth-client:" + provider)


def pkce() -> tuple[str, str]:
    verifier = random.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def new_state(organization: UUID) -> str:
    return f"{organization}.{random.token_urlsafe(32)}"


def state_hash(state: str) -> bytes:
    return hashlib.sha256(state.encode("ascii")).digest()


def state_organization(state: str) -> UUID | None:
    match = _STATE.fullmatch(state)
    if match is None:
        return None
    try:
        return UUID(match.group(1))
    except ValueError:
        return None


def _url(template: str, client: Client) -> str:
    return template.format(directory=client.directory)


def authorize_url(
    client: Client, redirect_uri: str, state: str, challenge: str, login_hint: str
) -> str:
    spec = SPECS[client.provider]
    query = {
        "client_id": client.client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": " ".join(spec.scopes),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "login_hint": login_hint,
        **spec.extra,
    }
    return _url(spec.authorize, client) + "?" + urlencode(query)


def _call(
    http: OAuthHTTP,
    spec: Spec,
    method: str,
    url: str,
    headers: Mapping[str, str],
    body: bytes | None,
) -> tuple[int, bytes]:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in spec.hosts or parts.port is not None:
        raise OAuthRefused("host_not_allowed")
    status, reply = http.request(method, url, headers, body)
    if len(reply) > MAX_REPLY_BYTES:
        raise OAuthRefused("reply_too_large")
    return status, reply


def _json(reply: bytes) -> dict[str, object]:
    try:
        parsed = json.loads(reply)
    except (ValueError, UnicodeDecodeError):
        raise OAuthRefused("invalid_reply") from None
    if not isinstance(parsed, dict):
        raise OAuthRefused("invalid_reply")
    return parsed


def _scope_names(value: object) -> frozenset[str]:
    if not isinstance(value, str):
        return frozenset()
    return frozenset(part.rsplit("/", 1)[-1].lower() for part in value.split())


def _token_request(http: OAuthHTTP, client: Client, fields: dict[str, str]) -> Tokens:
    spec = SPECS[client.provider]
    form = urlencode(
        {"client_id": client.client_id, "client_secret": client.secret, **fields}
    ).encode("ascii")
    status, reply = _call(
        http,
        spec,
        "POST",
        _url(spec.token, client),
        {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        form,
    )
    body = _json(reply)
    if status != 200:
        error = body.get("error")
        known = {"invalid_grant", "invalid_client", "unauthorized_client", "consent_required"}
        raise OAuthRefused(str(error) if error in known else "token_refused")
    access = body.get("access_token")
    refresh = body.get("refresh_token")
    if not isinstance(access, str) or not 1 <= len(access) <= 8192:
        raise OAuthRefused("invalid_reply")
    if refresh is not None and (not isinstance(refresh, str) or not 1 <= len(refresh) <= 4096):
        raise OAuthRefused("invalid_reply")
    return Tokens(access, refresh, _scope_names(body.get("scope")))


def exchange_code(
    http: OAuthHTTP, client: Client, code: str, verifier: str, redirect_uri: str
) -> Tokens:
    tokens = _token_request(
        http,
        client,
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
        },
    )
    if tokens.refresh_token is None:
        raise OAuthRefused("no_refresh_token")
    if not SPECS[client.provider].required <= tokens.scopes:
        raise OAuthRefused("scope_missing")
    return tokens


def refresh(http: OAuthHTTP, client: Client, refresh_token: str) -> Tokens:
    return _token_request(
        http, client, {"grant_type": "refresh_token", "refresh_token": refresh_token}
    )


def account_address(http: OAuthHTTP, provider: str, access_token: str) -> str:
    spec = SPECS[provider]
    status, reply = _call(
        http,
        spec,
        "GET",
        spec.profile,
        {"Authorization": "Bearer " + access_token, "Accept": "application/json"},
        None,
    )
    if status != 200:
        raise OAuthRefused("profile_refused")
    body = _json(reply)
    if provider == "gmail" and body.get("email_verified") is not True:
        raise OAuthRefused("profile_refused")
    for key in spec.profile_keys:
        value = body.get(key)
        if isinstance(value, str) and "@" in value and len(value) <= 320:
            return value.strip().lower()
    raise OAuthRefused("profile_refused")


def send_message(http: OAuthHTTP, provider: str, access_token: str, message: EmailMessage) -> None:
    """Sends one prepared MIME message through the provider's own API."""
    spec = SPECS[provider]
    raw = message.as_bytes()
    if spec.send_format == "gmail_raw":
        encoded = base64.urlsafe_b64encode(raw).decode("ascii")
        headers = {"Authorization": "Bearer " + access_token, "Content-Type": "application/json"}
        body = json.dumps({"raw": encoded}).encode("ascii")
        accepted = 200
    else:
        headers = {"Authorization": "Bearer " + access_token, "Content-Type": "text/plain"}
        body = base64.b64encode(raw)
        accepted = 202
    status, _ = _call(http, spec, "POST", spec.send, headers, body)
    if status == accepted:
        return
    codes = {401: "auth_failed", 403: "send_forbidden", 429: "rate_limited"}
    raise OAuthRefused(
        codes.get(status, "provider_unavailable" if status >= 500 else "send_refused")
    )


def check(http: OAuthHTTP, client: Client, refresh_token: str, address: str) -> str:
    """The setup check for an OAuth mailbox: ``ok`` or a short code."""
    return check_rotating(http, client, refresh_token, address)[0]


def check_rotating(
    http: OAuthHTTP, client: Client, refresh_token: str, address: str
) -> tuple[str, str | None]:
    """The setup check, plus the refresh token the provider returned, if any."""
    try:
        tokens = refresh(http, client, refresh_token)
    except OAuthRefused as error:
        return error.code, None
    try:
        if address.lower() != account_address(http, client.provider, tokens.access_token):
            return "account_mismatch", tokens.refresh_token
    except OAuthRefused as error:
        return error.code, tokens.refresh_token
    return "ok", tokens.refresh_token


def load_client(
    c: Connection, secrets: SecretBox, organization: UUID, provider: str
) -> Client | None:
    row = (
        c.execute(
            text("""SELECT client_id,directory,key_version,nonce,ciphertext
FROM emailmonitor.oauth_clients WHERE organization_id=:org AND provider=:provider"""),
            {"org": organization, "provider": provider},
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    secret = secrets.open(
        organization,
        client_slot(provider),
        Sealed(int(row["key_version"]), bytes(row["nonce"]), bytes(row["ciphertext"])),
    )
    return Client(provider, str(row["client_id"]), str(row["directory"]), secret)


def sealed_refresh_token(token: str) -> str:
    return json.dumps({"kind": "oauth", "refresh_token": token}, separators=(",", ":"))


def refresh_token_of(secret: str) -> str | None:
    try:
        value = json.loads(secret)
    except ValueError:
        return None
    if isinstance(value, dict) and value.get("kind") == "oauth":
        token = value.get("refresh_token")
        return token if isinstance(token, str) else None
    return None


def store_rotation(
    c: Connection,
    secrets: SecretBox,
    organization_id: UUID,
    mailbox_id: UUID,
    base_row_version: int,
    used: str,
    returned: str | None,
) -> bool:
    """Seal and store a refresh token the provider rotated; ``False`` when not stored.

    Nothing is stored when the provider returned no new token or the same one, or when
    the mailbox was signed in again since the token was read (the database compares the
    secret row version).
    """
    if returned is None or returned == used:
        return False
    sealed = secrets.seal(organization_id, mailbox_id, sealed_refresh_token(returned))
    return bool(
        c.execute(
            text(
                "SELECT emailmonitor.store_rotated_refresh_token("
                ":org,:id,:base,:version,:nonce,:ciphertext)"
            ),
            {
                "org": organization_id,
                "id": mailbox_id,
                "base": base_row_version,
                "version": sealed.key_version,
                "nonce": sealed.nonce,
                "ciphertext": sealed.ciphertext,
            },
        ).scalar_one()
    )


# --- Routes ---------------------------------------------------------------------------


class ClientInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Provider
    client_id: str = Field(pattern=_CLIENT_ID.pattern)
    client_secret: str = Field(min_length=8, max_length=1000)
    directory: str = Field(default="organizations", pattern=_DIRECTORY.pattern)
    expected_revision: int = Field(ge=0)


class ClientView(BaseModel):
    provider: str
    client_id: str
    directory: str
    secret_stored: bool
    revision: int
    updated_at: datetime


class Started(BaseModel):
    authorize_url: str
    expires_in_seconds: int


class Connected(BaseModel):
    mailbox_id: UUID
    outcome: Literal["connected"]


_REASONS = {
    "connected": "The mailbox is connected. Go back to EmailMonitor and run its setup check.",
    "signed_out": "Sign in to EmailMonitor in this browser, then start the sign-in again.",
    "account_mismatch": "You signed in with a different account from the mailbox's address.",
    "oauth_denied": "The sign-in was cancelled or refused.",
    "oauth_state_invalid": "This sign-in link has expired or was already used. Start again.",
    "scope_missing": "Mail access was not granted. Start again and accept the permissions.",
}


def _result_page(ok: bool, reason: str, status: int) -> HTMLResponse:
    """The page a browser lands on after the provider: a short code, never provider text."""
    title = "Mailbox connected" if ok else "Mailbox not connected"
    message = _REASONS.get(reason, f"The sign-in did not complete ({reason}). Start again.")
    return HTMLResponse(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f"<title>{title}</title></head><body><main><h1>{title}</h1>"
        f'<p>{html.escape(message)}</p><p><a href="/">Back to EmailMonitor</a></p>'
        "</main></body></html>",
        status_code=status,
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": (
                "default-src 'none'; base-uri 'none'; frame-ancestors 'none'"
            ),
        },
    )


def oauth_router(
    database: Database,
    token: Callable[[Request], str],
    csrf: Callable[[Request], str],
    audit: Callable[[Connection, TenantContext, str, UUID], None],
    secrets: SecretBox | None = None,
    http: OAuthHTTP | None = None,
    redirect_uri: str | None = None,
) -> APIRouter:
    router = APIRouter()
    base = "/organizations/{organization_id}"

    def configured() -> tuple[SecretBox, OAuthHTTP, str]:
        if secrets is None or http is None or redirect_uri is None:
            raise HTTPException(503, "OAuth sign-in is not configured for this deployment")
        return secrets, http, redirect_uri

    def views(c: Connection, org: UUID) -> list[ClientView]:
        return [
            ClientView(**dict(row), secret_stored=True)
            for row in c.execute(
                text("""SELECT provider,client_id,directory,revision,updated_at
FROM emailmonitor.oauth_clients WHERE organization_id=:org ORDER BY provider"""),
                {"org": org},
            ).mappings()
        ]

    @router.get(base + "/oauth-clients")
    def read_clients(request: Request, organization_id: UUID) -> list[ClientView]:
        with database.tenant(token(request), organization_id, Capability.MANAGE_MAILBOXES) as (
            c,
            _,
        ):
            return views(c, organization_id)

    @router.post(base + "/oauth-clients")
    async def set_client(request: Request, organization_id: UUID) -> list[ClientView]:
        # Parsed by hand: a FastAPI validation error would echo the submitted secret.
        try:
            body = ClientInput.model_validate(json.loads(await request.body()))
        except (ValueError, ValidationError):
            raise HTTPException(
                422,
                "Send provider, client_id, client_secret (8 to 1000 characters), "
                "directory and expected_revision",
            ) from None
        box = secrets
        if box is None:
            raise HTTPException(503, "Mailbox secret storage is not configured")
        sealed = box.seal(organization_id, client_slot(body.provider), body.client_secret)
        values = {
            "org": organization_id,
            "provider": body.provider,
            "client_id": body.client_id,
            "directory": body.directory,
            "version": sealed.key_version,
            "nonce": sealed.nonce,
            "ciphertext": sealed.ciphertext,
        }
        revision = body.expected_revision
        del body
        with database.tenant(csrf(request), organization_id, Capability.MANAGE_MAILBOXES) as (
            c,
            ctx,
        ):
            current = c.execute(
                text("""SELECT revision FROM emailmonitor.oauth_clients
WHERE organization_id=:org AND provider=:provider FOR UPDATE"""),
                values,
            ).scalar_one_or_none()
            if (current or 0) != revision:
                raise HTTPException(409, "The OAuth app changed; reload it")
            if current is None:
                c.execute(
                    text("""INSERT INTO emailmonitor.oauth_clients(organization_id,provider,
client_id,directory,key_version,nonce,ciphertext,updated_by)
VALUES(:org,:provider,:client_id,:directory,:version,:nonce,:ciphertext,:actor)"""),
                    {**values, "actor": ctx.identity_id},
                )
            else:
                c.execute(
                    text("""UPDATE emailmonitor.oauth_clients SET client_id=:client_id,
directory=:directory,key_version=:version,nonce=:nonce,ciphertext=:ciphertext,
revision=revision+1,updated_by=:actor,updated_at=now()
WHERE organization_id=:org AND provider=:provider"""),
                    {**values, "actor": ctx.identity_id},
                )
            audit(c, ctx, "oauth_client.changed", organization_id)
            return views(c, organization_id)

    @router.post(base + "/mailboxes/{mailbox_id}/oauth/start")
    def start(request: Request, organization_id: UUID, mailbox_id: UUID) -> Started:
        box, _, redirect = configured()
        session = csrf(request)
        with database.tenant(session, organization_id, Capability.MANAGE_MAILBOXES) as (c, ctx):
            mailbox = (
                c.execute(
                    text("""SELECT address,connector,state FROM emailmonitor.mailboxes
WHERE organization_id=:org AND id=:id"""),
                    {"org": organization_id, "id": mailbox_id},
                )
                .mappings()
                .first()
            )
            if mailbox is None:
                raise HTTPException(404, "Mailbox not found")
            if mailbox["connector"] not in SPECS or mailbox["state"] == "disabled":
                raise HTTPException(409, "This mailbox does not use OAuth sign-in")
            try:
                client = load_client(c, box, organization_id, str(mailbox["connector"]))
            except SecretUnavailable:
                raise HTTPException(
                    409, "The OAuth app secret cannot be read; store it again"
                ) from None
            if client is None:
                raise HTTPException(409, "Register this provider's OAuth app first")
            state = new_state(organization_id)
            verifier, challenge = pkce()
            sealed = box.seal(organization_id, mailbox_id, verifier)
            c.execute(
                text("""INSERT INTO emailmonitor.oauth_states(organization_id,state_hash,
mailbox_id,key_version,nonce,ciphertext,created_by,expires_at)
VALUES(:org,:hash,:mailbox,:version,:nonce,:ciphertext,:actor,
now()+make_interval(mins=>:ttl))"""),
                {
                    "org": organization_id,
                    "hash": state_hash(state),
                    "mailbox": mailbox_id,
                    "version": sealed.key_version,
                    "nonce": sealed.nonce,
                    "ciphertext": sealed.ciphertext,
                    "actor": ctx.identity_id,
                    "ttl": STATE_TTL_MINUTES,
                },
            )
            audit(c, ctx, "mailbox.oauth_started", mailbox_id)
            return Started(
                authorize_url=authorize_url(
                    client, redirect, state, challenge, str(mailbox["address"])
                ),
                expires_in_seconds=STATE_TTL_MINUTES * 60,
            )

    @router.get("/oauth/callback", response_model=None)
    def callback(
        request: Request,
        state: str = "",
        code: str = "",
        error: str = "",
    ) -> Connected | HTMLResponse:
        # The provider sends the browser here: a browser gets a page, an API client JSON.
        page = "text/html" in request.headers.get("accept", "")
        try:
            connected = finish(request, state, code, error)
        except HTTPException as refused:
            if not page:
                raise
            detail = str(refused.detail)
            reason = detail if _CODE.fullmatch(detail) else "oauth_failed"
            if refused.status_code == 401:
                reason = "signed_out"
            return _result_page(False, reason, refused.status_code)
        return _result_page(True, "connected", 200) if page else connected

    def finish(request: Request, state: str, code: str, error: str) -> Connected:
        box, transport, redirect = configured()
        organization = state_organization(state)
        if organization is None:
            raise HTTPException(400, "oauth_state_invalid")
        session = token(request)
        # The state is bound to the member who started the sign-in and used once, before
        # any provider call, so a replayed or forged callback changes nothing.
        with database.tenant(session, organization, Capability.MANAGE_MAILBOXES) as (c, ctx):
            row = (
                c.execute(
                    text("""SELECT s.mailbox_id,s.key_version,s.nonce,s.ciphertext,m.connector,
m.address FROM emailmonitor.oauth_states s JOIN emailmonitor.mailboxes m
ON m.organization_id=s.organization_id AND m.id=s.mailbox_id
WHERE s.organization_id=:org AND s.state_hash=:hash AND s.used_at IS NULL
AND s.expires_at>now() AND s.created_by=:actor AND m.state<>'disabled' FOR UPDATE OF s"""),
                    {"org": organization, "hash": state_hash(state), "actor": ctx.identity_id},
                )
                .mappings()
                .first()
            )
            if row is None:
                raise HTTPException(400, "oauth_state_invalid")
            c.execute(
                text("""UPDATE emailmonitor.oauth_states SET used_at=now()
WHERE organization_id=:org AND state_hash=:hash"""),
                {"org": organization, "hash": state_hash(state)},
            )
            mailbox_id = UUID(str(row["mailbox_id"]))
            try:
                verifier = box.open(
                    organization,
                    mailbox_id,
                    Sealed(int(row["key_version"]), bytes(row["nonce"]), bytes(row["ciphertext"])),
                )
                client = load_client(c, box, organization, str(row["connector"]))
            except SecretUnavailable:
                client = None
            audit(c, ctx, "mailbox.oauth_returned", mailbox_id)
        if error or not code:
            raise HTTPException(400, "oauth_denied")
        if client is None or len(code) > 4096:
            raise HTTPException(400, "oauth_client_unavailable")
        try:
            tokens = exchange_code(transport, client, code, verifier, redirect)
            account = account_address(transport, client.provider, tokens.access_token)
        except OAuthRefused as refused:
            raise HTTPException(400, refused.code) from None
        if account != str(row["address"]).lower():
            raise HTTPException(400, "account_mismatch")
        if tokens.refresh_token is None:
            raise HTTPException(400, "no_refresh_token")
        sealed = box.seal(organization, mailbox_id, sealed_refresh_token(tokens.refresh_token))
        del tokens
        with database.tenant(session, organization, Capability.MANAGE_MAILBOXES) as (c, ctx):
            c.execute(
                text("""
INSERT INTO emailmonitor.mailbox_secrets
(organization_id,mailbox_id,key_version,nonce,ciphertext,created_by)
VALUES(:org,:id,:version,:nonce,:ciphertext,:actor)
ON CONFLICT(organization_id,mailbox_id) DO UPDATE
SET key_version=EXCLUDED.key_version,nonce=EXCLUDED.nonce,ciphertext=EXCLUDED.ciphertext
"""),
                {
                    "org": organization,
                    "id": mailbox_id,
                    "version": sealed.key_version,
                    "nonce": sealed.nonce,
                    "ciphertext": sealed.ciphertext,
                    "actor": ctx.identity_id,
                },
            )
            c.execute(
                text("""UPDATE emailmonitor.mailboxes SET state='needs_check',last_check=NULL,
last_check_at=NULL WHERE organization_id=:org AND id=:id"""),
                {"org": organization, "id": mailbox_id},
            )
            audit(c, ctx, "mailbox.oauth_connected", mailbox_id)
        return Connected(mailbox_id=mailbox_id, outcome="connected")

    return router
