"""Production API profile: closed configuration, composition and listener (WP-1.5c).

Document 96 sections 3.2-3.3. A separate model beside the loopback
``ReferenceAPI``, which is unchanged. Sign-in uses the owner's own OIDC client
(decision D8) through :mod:`emailmonitor.identity.issuer`; there are no local
accounts and no self-sign-up (identities are registered with
:mod:`emailmonitor.runtime.identity_bootstrap`). The API listens on HTTPS inside
the Compose network; publishing it (``127.0.0.1:8443`` on the owner's PC) is the
deployment's job. Validation imports no execution module and opens no socket.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from emailmonitor.config import LiveSource, Settings
from emailmonitor.runtime.delegation import ServiceBindings
from emailmonitor.runtime.production_config import compose_database_login

if TYPE_CHECKING:
    from fastapi import FastAPI

    from emailmonitor.identity.foundation import Foundation
    from emailmonitor.identity.oidc import OIDCProvider
    from emailmonitor.jobs.schedules import SchedulerLoop

EGRESS_PROXY = "http://egress-proxy:3128"
_DNS = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$"
)
_PRINTABLE = re.compile(r"^[\x21-\x7e]+$")


def _dns_name(value: str) -> bool:
    """A DNS name, never an IP literal (the origin must match a certificate name)."""
    try:
        ipaddress.ip_address(value)
        return False
    except ValueError:
        pass
    return len(value) <= 253 and _DNS.fullmatch(value) is not None


class ProductionIdentity(BaseModel):
    """The owner's OIDC client (D8). The secret comes from the API secret file only."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    issuer: str = Field(max_length=2048)
    client_id: str = Field(min_length=1, max_length=200)
    client_secret: str = Field(min_length=1, max_length=512, repr=False)
    identity_hosts: frozenset[str] = Field(min_length=1, max_length=4)

    @field_validator("client_id", "client_secret")
    @classmethod
    def printable(cls, value: str) -> str:
        if not _PRINTABLE.fullmatch(value):
            raise ValueError("Printable OIDC client value required")
        return value

    @model_validator(mode="after")
    def pinned(self) -> ProductionIdentity:
        if not all("." in host and _dns_name(host) for host in self.identity_hosts):
            raise ValueError("Identity hosts must be exact DNS names")
        parsed = urlsplit(self.issuer)
        if (
            parsed.scheme != "https"
            or parsed.hostname not in self.identity_hosts
            or parsed.netloc != parsed.hostname
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("HTTPS issuer on an identity host required")
        return self


def _https_origin(value: str) -> bool:
    """``https://host[:port]`` exactly: no credentials, path, query or fragment."""
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError:
        return False
    return bool(
        parsed.scheme == "https"
        and parsed.hostname
        and _dns_name(parsed.hostname)
        and not (parsed.username or parsed.password or parsed.path)
        and not (parsed.query or parsed.fragment)
        and value == f"https://{parsed.hostname}" + (f":{port}" if port else "")
    )


class ProductionAPI(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    environment: Literal["production"]
    profile: Literal["production-service"]
    runtime_database_url: str = Field(repr=False)
    authentication_database_url: str = Field(repr=False)
    internal_network_plaintext: Literal[True]
    bindings: ServiceBindings
    identity: ProductionIdentity
    public_origin: str = Field(max_length=300)
    listen_port: int = Field(default=8443, ge=1024, le=65535)
    certificate: Path
    private_key: Path = Field(repr=False)
    egress_proxy: Literal["http://egress-proxy:3128"]
    live_sources: frozenset[LiveSource] = frozenset()
    live_approval_reference: str | None = None
    # Document 107: run due schedules once a minute inside this API process. Off by
    # default; each schedule is also off until an owner or admin enables it (S3).
    scheduler: bool = False
    # Document 108 (owner decisions M1 to M4, 2026-12-11): the mailbox key file and
    # whether this API reads mail. The key alone lets owners store mailbox logins;
    # reading also needs mail_reading, and only reaches hosts on the proxy's mail
    # allowlist. Off by default.
    mailbox_master_key: Literal["/run/secrets/mailbox_master_key"] | None = None
    mail_reading: bool = False
    # Document 106 (owner approval 2026-12-12): sign in Microsoft 365 mailboxes and use
    # Graph, through the egress proxy to the two Microsoft hosts only. Needs the
    # mailbox key, which seals each tenant's OAuth app secret and refresh tokens.
    microsoft_mail: bool = False
    # Decision D5, option A (2026-12-12): sign in Gmail mailboxes with each tenant's
    # own Google app, through the proxy to Google's token, user-info and Gmail hosts.
    # Sending only (gmail.send); Gmail is never read. Needs the mailbox key.
    google_mail: bool = False
    # Document 106 "Sender wiring" (owner go-live approval 2026-12-12): campaigns, the
    # digest and acknowledgements send from ready Microsoft 365 or Gmail mailboxes. Every send
    # still goes only to seed addresses until the tenant is live (decision D6).
    sending: bool = False
    # WP-7.1: health metrics at /metrics, only with this bearer token (document 99).
    # Off by default; the route does not exist without the token file.
    metrics_token: Literal["/run/secrets/metrics_token"] | None = None
    # WP-5.2b (document 103; owner approved the data flow on 2026-12-12): the
    # OpenRouter key file. Without it no tenant can switch the external decision
    # provider on; with it, each tenant still has to switch it on and acknowledge
    # the notice. The daily cap is per tenant, in the provider's currency.
    decision_provider_key: Literal["/run/secrets/openrouter_api_key"] | None = None
    decision_daily_cost_cap: float = Field(default=1.0, gt=0, le=100)
    # Decision D6 (RFC 8058): a publicly reachable HTTPS origin that forwards to this
    # API. With it, campaign messages carry a one-click unsubscribe link; without it,
    # only the mailto opt-out. Off by default: the PC install is not reachable.
    unsubscribe_origin: str | None = Field(default=None, max_length=300)
    # Document 118: a new installation without an organisation. The process then serves
    # only the page that shows a signed-in account its own id; nobody gets a session.
    registration_only: bool = False

    @model_validator(mode="after")
    def boundary(self) -> ProductionAPI:
        try:
            runtime = compose_database_login(self.runtime_database_url)
            authentication = compose_database_login(self.authentication_database_url)
        except ValueError:
            raise ValueError("Compose PostgreSQL service URLs required") from None
        if runtime[1] != authentication[1] or runtime[0] == authentication[0]:
            raise ValueError("Separate logins for the same database required")
        if not _https_origin(self.public_origin):
            raise ValueError("HTTPS public origin required")
        if self.unsubscribe_origin is not None and not _https_origin(self.unsubscribe_origin):
            raise ValueError("HTTPS unsubscribe origin required")
        if self.registration_only:
            if self.bindings.tenants or self.live_sources or self.scheduler:
                raise ValueError("Registration serves no tenant, source or schedule")
            if self.mail_reading or self.microsoft_mail or self.google_mail or self.sending:
                raise ValueError("Registration uses no mail")
        elif not self.bindings.tenants:
            raise ValueError("Explicit service bindings required")
        if self.mail_reading and self.mailbox_master_key is None:
            raise ValueError("Mail reading requires the mailbox key")
        if self.microsoft_mail and self.mailbox_master_key is None:
            raise ValueError("Microsoft 365 mail requires the mailbox key")
        if self.google_mail and self.mailbox_master_key is None:
            raise ValueError("Gmail requires the mailbox key")
        if self.sending and not (self.microsoft_mail or self.google_mail):
            raise ValueError("Sending requires Microsoft 365 mail or Gmail")
        self.settings()
        return self

    @property
    def redirect_uri(self) -> str:
        return self.public_origin + "/auth/complete"

    def settings(self) -> Settings:
        return Settings(
            environment="production",
            live_sources=self.live_sources,
            live_approval_reference=self.live_approval_reference,
        )


@contextmanager
def production_service_api(config: ProductionAPI, provider: OIDCProvider) -> Iterator[FastAPI]:
    """Caller owns the listener; the API owns exactly its two SQL pools.

    The production counterpart of ``service_api.service_api``: same readiness checks
    and routers, production settings, and a provider that must use the reviewed
    confidential exchange (``Foundation.router`` checks it again).
    """
    from fastapi.responses import JSONResponse
    from sqlalchemy import text

    from emailmonitor.api import create_app
    from emailmonitor.identity.foundation import Foundation
    from emailmonitor.identity.issuer import ConfidentialExchange
    from emailmonitor.organizations.database import AuthenticationDatabase, Database
    from emailmonitor.runtime.assembly import _Admission, _AdmissionMiddleware

    validated = ProductionAPI.model_validate(config.model_dump())
    if validated.registration_only:
        raise ValueError("Tenant configuration required")
    if provider.test_only or type(provider.exchange_adapter) is not ConfidentialExchange:
        raise ValueError("Reviewed production identity provider required")
    if provider.redirect_uri != validated.redirect_uri:
        raise ValueError("Same-origin API callback required")
    bindings = validated.bindings
    database = authentication = None
    loop: SchedulerLoop | None = None
    admission = _Admission()
    try:
        database = Database(validated.runtime_database_url)
        authentication = AuthenticationDatabase(validated.authentication_database_url)

        def ready() -> bool:
            assert database is not None and authentication is not None
            try:
                with authentication.transaction() as connection:
                    if not connection.execute(
                        text(
                            "SELECT has_function_privilege(current_user,"
                            "'emailmonitor.establish_session(text,text,text,text)','EXECUTE')"
                        )
                    ).scalar_one():
                        return False
                with database.transaction() as connection:
                    return all(
                        bool(
                            connection.execute(
                                text(
                                    "SELECT emailmonitor.service_api_binding_ready("
                                    ":org,:worker,:publisher)"
                                ),
                                {
                                    "org": entry.organization,
                                    "worker": entry.worker,
                                    "publisher": entry.publisher,
                                },
                            ).scalar_one()
                        )
                        for entry in bindings.tenants
                    )
            except Exception:
                return False

        if not ready():
            raise ValueError("Exact service schema and registered bindings required")
        foundation = decision_parts(
            mail_parts(
                Foundation(
                    database,
                    provider,
                    authentication,
                    bindings,
                    unsubscribe_origin=validated.unsubscribe_origin,
                ),
                validated,
            ),
            validated,
        )
        application = create_app(validated.settings(), foundation)
        if validated.metrics_token is not None:
            from emailmonitor.runtime.metrics import install_metrics, load_metrics_token

            install_metrics(application, load_metrics_token(Path(validated.metrics_token)), ready)
        application.add_middleware(_AdmissionMiddleware, admission=admission)

        @application.get("/api/v1/runtime-profile", include_in_schema=False)
        def profile() -> dict[str, object]:
            return {
                "profile": "production-service",
                "production_ready": True,
                "xml_available": False,
                "pdf_available": False,
                "dynamic_browser_available": False,
                # WP-1.5d-8: an owner-approved live source in this API's
                # configuration. Informational; SQL decides per tenant and job.
                "live_sources_available": bool(validated.live_sources)
                and validated.live_approval_reference is not None,
            }

        @application.get("/readyz", include_in_schema=False)
        def readiness() -> JSONResponse:
            available = ready()
            return JSONResponse(
                {"api_dependencies_ready": available},
                status_code=200 if available else 503,
                headers={"Cache-Control": "no-store"},
            )

        if validated.scheduler:
            from emailmonitor.jobs.schedules import SchedulerLoop

            loop = SchedulerLoop(authentication, foundation.scheduler_runner(validated.settings()))
            loop.start()
        yield application
    finally:
        admission.active = False
        if loop is not None:
            loop.stop()
        try:
            if authentication is not None:
                authentication.engine.dispose()
        finally:
            if database is not None:
                database.engine.dispose()


def load_mailbox_key(path: Path) -> bytes:
    """The 32-byte mailbox master key: 64 hex characters in one file (document 108)."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 128:
        raise ValueError("Mailbox key file required")
    try:
        key = bytes.fromhex(path.read_text(encoding="ascii").strip())
    except (UnicodeDecodeError, ValueError):
        raise ValueError("Mailbox key file invalid") from None
    if len(key) != 32:
        raise ValueError("Mailbox key file invalid")
    return key


def mail_parts(foundation: Foundation, config: ProductionAPI) -> Foundation:
    """Mailbox secrets, and the IMAP-only check and reader when mail reading is on."""
    import dataclasses

    from emailmonitor.fetching.egress import EgressProxy
    from emailmonitor.monitor.imap_reader import IMAPReader, imap_login, proxied_imap
    from emailmonitor.reach.secrets import SecretBox

    if config.mailbox_master_key is None:
        return foundation
    box = SecretBox(load_mailbox_key(Path(config.mailbox_master_key)))
    if config.microsoft_mail or config.google_mail:
        from emailmonitor.reach.oauth_transport import EgressOAuthHTTP

        # The OAuth app's redirect URI is this callback (document 106, owner step 2).
        foundation = dataclasses.replace(
            foundation,
            oauth_http=EgressOAuthHTTP.providers(
                config.egress_proxy, microsoft=config.microsoft_mail, google=config.google_mail
            ),
            oauth_redirect_uri=config.public_origin + "/api/v1/oauth/callback",
        )
        if config.sending:
            from emailmonitor.reach.dispatcher import MailboxSender

            assert foundation.oauth_http is not None
            foundation = dataclasses.replace(
                foundation, mail_sender=MailboxSender(box, foundation.oauth_http)
            )
    if not config.mail_reading:
        return dataclasses.replace(foundation, mailbox_secrets=box)
    # The proxy resolves names and refuses private addresses (squid.conf R5).
    connect = proxied_imap(EgressProxy.from_url(config.egress_proxy))
    foundation = dataclasses.replace(
        foundation,
        mailbox_secrets=box,
        mailbox_login=imap_login(connect, resolve=None),
        mail_reader=IMAPReader(box, connect, resolve=None),
    )
    if config.microsoft_mail:
        # Microsoft 365 inboxes through Graph, over the same proxy and approved hosts.
        from emailmonitor.monitor.graph_reader import GraphReader
        from emailmonitor.reach.oauth_transport import EgressOAuthHTTP

        assert isinstance(foundation.oauth_http, EgressOAuthHTTP)
        foundation = dataclasses.replace(
            foundation, graph_reader=GraphReader(box, foundation.oauth_http)
        )
    return foundation


def decision_parts(
    foundation: Foundation, config: ProductionAPI, load_key: Callable[[Path], Any] | None = None
) -> Foundation:
    """The external decision provider (Jev) when the key file is configured, and the
    daily cost cap for every tenant either way (document 103)."""
    import dataclasses

    capped = dataclasses.replace(foundation, decision_daily_cost_cap=config.decision_daily_cost_cap)
    if config.decision_provider_key is None:
        return capped
    from emailmonitor.fetching.egress import EgressProxy, EgressProxyTransport
    from emailmonitor.monitor.jev_transport import JEV_HOST, JevSetup, load_jev_key

    setup = JevSetup(
        key=(load_key or load_jev_key)(Path(config.decision_provider_key)),
        daily_cost_cap=config.decision_daily_cost_cap,
    )
    transport = EgressProxyTransport(
        EgressProxy.from_url(config.egress_proxy), frozenset({JEV_HOST})
    )
    jev = setup.provider(transport)
    return dataclasses.replace(capped, decision_providers=lambda organization: jev)


def production_provider(config: ProductionAPI) -> OIDCProvider:
    """Discover the issuer, load its keys and build the confidential provider."""
    from emailmonitor.identity.egress_http import identity_transport
    from emailmonitor.identity.issuer import ConfidentialExchange, JwksKeys, discover
    from emailmonitor.identity.oidc import OIDCProvider

    identity = config.identity
    http = identity_transport(config.egress_proxy, identity.identity_hosts)
    endpoints = discover(http, identity.issuer, identity.identity_hosts)
    keys = JwksKeys(http, endpoints.jwks_uri)
    keys.refresh()
    return OIDCProvider(
        issuer=endpoints.issuer,
        client_id=identity.client_id,
        authorization_endpoint=endpoints.authorization_endpoint,
        redirect_uri=config.redirect_uri,
        verification_keys=keys,
        exchange_adapter=ConfidentialExchange(
            http,
            endpoints.token_endpoint,
            identity.client_id,
            identity.client_secret,
            config.redirect_uri,
        ),
        test_only=False,
    )


def run_production_api(config: ProductionAPI) -> None:
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    provider = production_provider(config)
    if config.registration_only:
        from emailmonitor.runtime.registration_api import registration_api

        with registration_api(config, provider) as setup:
            _serve(setup, config)
        return
    root = Path(__file__).resolve().parents[5]
    web = root / "static-web"
    if (
        not web.is_dir()
        or web.is_symlink()
        or not (web / "index.html").is_file()
        or (web / "index.html").is_symlink()
    ):
        raise ValueError("Installed static web artifact required")
    with production_service_api(config, provider) as application:

        @application.get("/auth/complete", include_in_schema=False)
        def complete() -> FileResponse:
            return FileResponse(web / "index.html", headers={"Cache-Control": "no-store"})

        application.mount("/", StaticFiles(directory=web, html=True), name="operator")
        _serve(application, config)


def _serve(application: FastAPI, config: ProductionAPI) -> None:
    import uvicorn

    uvicorn.run(
        application,
        host="0.0.0.0",  # noqa: S104 - inside the Compose network; published by Compose
        port=config.listen_port,
        ssl_certfile=str(config.certificate),
        ssl_keyfile=str(config.private_key),
        access_log=False,
        log_level="critical",
    )
