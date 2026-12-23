"""OIDC/session and tenant API assembly: the test profile, or the production profile
with the reviewed confidential issuer adapter (document 96, WP-1.5c)."""

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from hmac import compare_digest
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from emailmonitor.administration.api import administration_router
from emailmonitor.associations.api import association_router
from emailmonitor.config import Settings
from emailmonitor.hosted.statement import statement_router
from emailmonitor.identity.oidc import AuthenticationDenied, OIDCProvider
from emailmonitor.identity.people import people_router
from emailmonitor.jobs.api import job_router
from emailmonitor.jobs.saved_searches import saved_search_router, saved_search_runner
from emailmonitor.jobs.schedules import SchedulerRunner, schedule_router
from emailmonitor.jobs.schedules import audit as schedule_audit
from emailmonitor.lifecycle.api import lifecycle_router
from emailmonitor.monitor.actions import acknowledgement_router, acknowledgement_runner
from emailmonitor.monitor.dashboard import dashboard_router
from emailmonitor.monitor.decision_routes import ProviderFor, decision_router, decision_runner
from emailmonitor.monitor.digest import digest_router, digest_sender
from emailmonitor.monitor.graph_reader import GraphReader
from emailmonitor.monitor.imap_reader import IMAPReader
from emailmonitor.monitor.inbox import MailSource, inbox_router, mailbox_checker
from emailmonitor.monitor.queue import attention_router
from emailmonitor.operator.api import operator_router
from emailmonitor.organizations.database import (
    AuthenticationDatabase,
    AuthorizationDenied,
    Database,
    TenantContext,
    digest,
)
from emailmonitor.organizations.roles import (
    HUMAN_ROLES,
    LIFECYCLE_TRANSITIONS,
    ROLE_CAPABILITIES,
    Capability,
    Role,
)
from emailmonitor.progress.api import progress_router
from emailmonitor.reach.campaigns import Sender, campaign_router
from emailmonitor.reach.checks import LoginProbe, TxtLookup
from emailmonitor.reach.mailboxes import mailbox_router
from emailmonitor.reach.oauth import OAuthHTTP, oauth_router
from emailmonitor.reach.recent_contact import recontact_rule_router
from emailmonitor.reach.secrets import SecretBox
from emailmonitor.reach.sending_profile import sending_profile_router
from emailmonitor.reach.templates import template_router
from emailmonitor.reach.unsubscribe import unsubscribe_router
from emailmonitor.results.api import result_router
from emailmonitor.runtime.delegation import ServiceBindings
from emailmonitor.sources.api import source_router
from emailmonitor.sources.publisher_hosts import publisher_host_router

COOKIE = "__Host-emailmonitor_session"
FLOW_COOKIE = "__Host-emailmonitor_login"
CSRF_COOKIE = "__Host-emailmonitor_csrf"


def identity_unavailable(error: SQLAlchemyError) -> bool:
    """True only for establish_session's IDENTITY_UNAVAILABLE (no matching identity)."""
    if not isinstance(error, DBAPIError):
        return False
    args = getattr(error.orig, "args", ())
    detail = args[0] if args else None
    return isinstance(detail, dict) and (detail.get("C"), detail.get("M")) == (
        "P0001",
        "IDENTITY_UNAVAILABLE",
    )


def _human_role(role: Role) -> Role:
    if role not in HUMAN_ROLES:
        raise ValueError("The scheduler role is provisioned by the deployment only")
    return role


class MembershipUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Role
    status: Literal["active", "revoked"]
    expected_revision: int = Field(ge=1)

    _human = field_validator("role")(_human_role)


class MembershipCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    identity_id: UUID
    role: Role

    _human = field_validator("role")(_human_role)


class OwnerTransfer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_identity_id: UUID
    expected_revision: int = Field(ge=1)


class LifecycleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["active", "suspended", "offboarding", "deleted"]
    expected_revision: int = Field(ge=1)


@dataclass(frozen=True)
class Foundation:
    database: Database
    provider: OIDCProvider
    authentication: AuthenticationDatabase
    service_bindings: ServiceBindings | None = None
    # WP-4.1: mailbox secret encryption, login test and DNS lookup; unset refuses.
    mailbox_secrets: SecretBox | None = None
    mailbox_login: LoginProbe | None = None
    mailbox_dns: TxtLookup | None = None
    # WP-4.3: the message sender (none until the owner switches sending on) and a
    # clock for pacing, replaced in tests.
    mail_sender: Sender | None = None
    reach_clock: Callable[[], datetime] | None = None
    # WP-5.1: where "check now" reads new mail from; none until the owner approves it.
    mail_source: MailSource | None = None
    # WP-5.1: the real IMAP reader; none until the owner approves outbound
    # connections to mail servers (document 108). Takes precedence over mail_source.
    mail_reader: IMAPReader | None = None
    # WP-5.1: the Microsoft 365 reader (Graph), set only with Microsoft mail and reading on.
    graph_reader: GraphReader | None = None
    # WP-5.2: the external decision provider per tenant; none until the owner approves.
    decision_providers: ProviderFor | None = None
    # WP-5.2b: a tenant's daily spend on external decisions; reaching it sends replies
    # to a person. None means no cap, which only tests use.
    decision_daily_cost_cap: float | None = None
    # WP-5.4b: automatic acknowledgements; off until the owner switches them on.
    auto_acknowledgements: bool = False
    # WP-4.1 part 2: OAuth provider calls and the registered callback address; none
    # until the owner approves the provider hosts (document 106).
    oauth_http: OAuthHTTP | None = None
    oauth_redirect_uri: str | None = None
    # Decision D6 (RFC 8058): the public HTTPS origin of the one-click unsubscribe
    # link; none on a deployment that the internet cannot reach.
    unsubscribe_origin: str | None = None

    def scheduler_runner(self, settings: Settings | None = None) -> SchedulerRunner:
        """The scheduler's runner over this deployment's own switches (document 107)."""
        clock = self.reach_clock or (lambda: datetime.now(UTC))
        return SchedulerRunner(
            self.authentication,
            self.database,
            mailbox_checker(
                self.database,
                schedule_audit,
                self.mail_source,
                clock,
                self.mail_reader,
                self.graph_reader,
            ),
            decision_runner(
                self.database,
                schedule_audit,
                self.decision_providers or (lambda organization: None),
                self.decision_daily_cost_cap,
            ),
            acknowledgement_runner(
                self.database, schedule_audit, self.mail_sender, self.auto_acknowledgements, clock
            )
            if self.auto_acknowledgements and self.mail_sender is not None
            else None,
            clock,
            digest_sender(self.database, schedule_audit, self.mail_sender, clock),
            saved_search_runner(self.database, settings, schedule_audit)
            if settings is not None
            else None,
        )

    def router(self, settings: Settings) -> APIRouter:
        from emailmonitor.identity.issuer import ConfidentialExchange

        test_profile = (
            settings.environment == "test" and settings.identity_stub and self.provider.test_only
        )
        production_profile = (
            settings.environment == "production"
            and not settings.identity_stub
            and not settings.fixture_mode
            and self.provider.test_only is False
            and type(self.provider.exchange_adapter) is ConfidentialExchange
        )
        if not (test_profile or production_profile):
            raise ValueError(
                "Provider assembly needs the test profile or the reviewed production adapter"
            )
        router = APIRouter(prefix="/api/v1")

        def token(request: Request) -> str:
            value = request.cookies.get(COOKIE)
            if not value or len(value) > 256:
                raise HTTPException(401, "Authentication required")
            return value

        def csrf(request: Request) -> str:
            value = token(request)
            if request.headers.get("origin") != self.provider.origin:
                raise HTTPException(403, "Request not permitted")
            supplied = request.headers.get("x-csrf-token", "")
            with self.database.transaction() as connection:
                row = (
                    connection.execute(
                        text("SELECT * FROM emailmonitor.resolve_session(:token)"),
                        {"token": digest(value)},
                    )
                    .mappings()
                    .first()
                )
            if row is None or not compare_digest(row["csrf_hash"], digest(supplied)):
                raise HTTPException(403, "Request not permitted")
            return value

        def audit(
            connection: Connection, context: TenantContext, action: str, resource: UUID
        ) -> None:
            connection.execute(
                text("""
INSERT INTO emailmonitor.audit_events
(organization_id,id,actor_id,action,resource_id)
VALUES(:org,:id,:actor,:action,:resource)
"""),
                {
                    "org": context.organization_id,
                    "id": uuid4(),
                    "actor": context.identity_id,
                    "action": action,
                    "resource": resource,
                },
            )

        @router.get("/auth/start")
        def start() -> RedirectResponse:
            state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
            with self.authentication.transaction() as connection:
                connection.execute(
                    text("SELECT emailmonitor.put_login_flow(:state,:nonce,:verifier)"),
                    {"state": digest(state), "nonce": nonce, "verifier": verifier},
                )
            response = RedirectResponse(
                self.provider.authorization_url(state, nonce, verifier), 303
            )
            response.set_cookie(
                FLOW_COOKIE,
                state,
                secure=True,
                httponly=True,
                samesite="lax",
                max_age=300,
                path="/",
            )
            response.headers["Cache-Control"] = "no-store"
            return response

        @router.get("/auth/callback")
        def callback(request: Request, state: str, code: str) -> Response:
            supplied = request.cookies.get(FLOW_COOKIE, "")
            if len(state) > 256 or len(code) > 4096 or not compare_digest(state, supplied):
                raise HTTPException(401, "Authentication failed")
            with self.authentication.transaction() as connection:
                flow = (
                    connection.execute(
                        text("SELECT * FROM emailmonitor.consume_login_flow(:state)"),
                        {"state": digest(state)},
                    )
                    .mappings()
                    .first()
                )
            if flow is None:
                raise HTTPException(401, "Authentication failed")
            try:
                issuer, subject = self.provider.verify_code(code, flow["verifier"], flow["nonce"])
                session_token, csrf_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
                with self.authentication.transaction() as connection:
                    connection.execute(
                        text(
                            "SELECT emailmonitor.establish_session(:issuer,:subject,:token,:csrf)"
                        ),
                        {
                            "issuer": issuer,
                            "subject": subject,
                            "token": digest(session_token),
                            "csrf": digest(csrf_token),
                        },
                    )
            except AuthenticationDenied as error:
                raise HTTPException(401, "Authentication failed") from error
            except SQLAlchemyError as error:
                if production_profile and not identity_unavailable(error):
                    # Any other database failure: a server error that names nobody.
                    return JSONResponse(
                        {"detail": "Sign-in is temporarily unavailable"},
                        status_code=503,
                        headers={"Cache-Control": "no-store"},
                    )
                if production_profile:
                    # The issuer verified this person, but no registered identity
                    # matches (establish_session raised IDENTITY_UNAVAILABLE). They see
                    # only their own issuer and subject, which an administrator needs to
                    # register them (identity_bootstrap).
                    # No session is created and nothing else is disclosed.
                    return JSONResponse(
                        {
                            "detail": "Sign-in verified, but this account is not registered",
                            "issuer": issuer,
                            "subject": subject,
                        },
                        status_code=403,
                        headers={"Cache-Control": "no-store"},
                    )
                raise HTTPException(401, "Authentication failed") from error
            response = JSONResponse({"authenticated": True, "csrf_token": csrf_token})
            response.set_cookie(
                COOKIE,
                session_token,
                secure=True,
                httponly=True,
                samesite="lax",
                max_age=3600,
                path="/",
            )
            response.set_cookie(
                CSRF_COOKIE,
                csrf_token,
                secure=True,
                httponly=True,
                samesite="strict",
                max_age=3600,
                path="/",
            )
            response.delete_cookie(
                FLOW_COOKIE, secure=True, httponly=True, samesite="lax", path="/"
            )
            response.headers["Cache-Control"] = "no-store"
            return response

        @router.post("/auth/logout")
        def logout(request: Request) -> Response:
            session_token = csrf(request)
            with self.database.transaction() as connection:
                connection.execute(
                    text("SELECT emailmonitor.revoke_session(:token)"),
                    {"token": digest(session_token)},
                )
            response = Response(status_code=204)
            response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="lax", path="/")
            response.delete_cookie(
                CSRF_COOKIE, secure=True, httponly=True, samesite="strict", path="/"
            )
            return response

        @router.get("/me")
        def me(request: Request) -> dict[str, object]:
            session_token = token(request)
            with self.database.transaction() as connection:
                identity = connection.execute(
                    text("SELECT identity_id FROM emailmonitor.resolve_session(:token)"),
                    {"token": digest(session_token)},
                ).scalar()
                if identity is None:
                    raise HTTPException(401, "Authentication required")
                memberships = (
                    connection.execute(
                        text("SELECT * FROM emailmonitor.list_memberships(:token)"),
                        {"token": digest(session_token)},
                    )
                    .mappings()
                    .all()
                )
                return {
                    "identity_id": str(identity),
                    "memberships": [dict(row) for row in memberships],
                }

        @router.get("/auth/session")
        def current_session(request: Request) -> dict[str, object]:
            if request.headers.get("x-emailmonitor-ui") != "session" or request.headers.get(
                "origin"
            ) not in (None, self.provider.origin):
                raise HTTPException(403, "Request not permitted")
            nonce = request.cookies.get(CSRF_COOKIE, "")
            if not nonce or len(nonce) > 256:
                raise HTTPException(401, "Sign in again")
            with self.database.transaction() as connection:
                stored = connection.execute(
                    text("SELECT csrf_hash FROM emailmonitor.resolve_session(:token)"),
                    {"token": digest(token(request))},
                ).scalar()
            if stored is None or not compare_digest(str(stored), digest(nonce)):
                raise HTTPException(401, "Authentication required")
            result = me(request)
            result["csrf_token"] = nonce
            result["synthetic_only"] = True
            result["production_enabled"] = False
            memberships = result["memberships"]
            assert isinstance(memberships, list)
            for membership in memberships:
                assert isinstance(membership, dict)
                membership["capabilities"] = sorted(ROLE_CAPABILITIES[Role(membership["role"])])
            return result

        @router.get("/organizations/{organization_id}")
        def organization(request: Request, organization_id: UUID) -> dict[str, object]:
            with self.database.tenant(
                token(request), organization_id, Capability.READ_ORGANIZATION
            ) as (connection, _):
                row = (
                    connection.execute(
                        text(
                            """
SELECT id,display_name,status,region,timezone,row_version FROM
emailmonitor.organizations WHERE id=:org
"""
                        ),
                        {"org": organization_id},
                    )
                    .mappings()
                    .one()
                )
                return dict(row)

        @router.get("/organizations/{organization_id}/members")
        def members(request: Request, organization_id: UUID) -> list[dict[str, object]]:
            with self.database.tenant(
                token(request), organization_id, Capability.MANAGE_MEMBERS
            ) as (connection, _):
                return [
                    dict(row)
                    for row in connection.execute(
                        text(
                            """
SELECT identity_id,role,status,row_version FROM emailmonitor.memberships WHERE
organization_id=:org AND role<>'scheduler' ORDER BY identity_id
"""
                        ),
                        {"org": organization_id},
                    ).mappings()
                ]

        @router.post("/organizations/{organization_id}/members", status_code=201)
        def create_member(
            request: Request, organization_id: UUID, body: MembershipCreate
        ) -> dict[str, object]:
            with self.database.tenant(
                csrf(request), organization_id, Capability.MANAGE_MEMBERS
            ) as (connection, context):
                if body.role == Role.OWNER and context.role != Role.OWNER:
                    raise AuthorizationDenied()
                allowed: bool = connection.execute(
                    text("SELECT emailmonitor.member_identity_allowed(:identity,:issuer)"),
                    {"identity": body.identity_id, "issuer": self.provider.issuer},
                ).scalar_one()
                if not allowed:
                    raise AuthorizationDenied()
                audit(connection, context, "membership.created", body.identity_id)
                connection.execute(
                    text(
                        "INSERT INTO emailmonitor.memberships "
                        "VALUES(:org,:identity,:role,'active',1)"
                    ),
                    {"org": organization_id, "identity": body.identity_id, "role": body.role.value},
                )
                return {"identity_id": body.identity_id, "role": body.role.value, "row_version": 1}

        @router.patch("/organizations/{organization_id}/members/{identity_id}")
        def update_member(
            request: Request, organization_id: UUID, identity_id: UUID, body: MembershipUpdate
        ) -> dict[str, object]:
            with self.database.tenant(
                csrf(request), organization_id, Capability.MANAGE_MEMBERS
            ) as (connection, context):
                connection.execute(
                    text("SELECT id FROM emailmonitor.organizations WHERE id=:org FOR UPDATE"),
                    {"org": organization_id},
                )
                member = (
                    connection.execute(
                        text(
                            """
SELECT role,row_version FROM emailmonitor.memberships WHERE
organization_id=:org AND identity_id=:identity FOR UPDATE
"""
                        ),
                        {"org": organization_id, "identity": identity_id},
                    )
                    .mappings()
                    .first()
                )
                if member is None or member["role"] not in HUMAN_ROLES:
                    raise AuthorizationDenied()
                if (
                    body.role == Role.OWNER or member["role"] == "owner"
                ) and context.role != Role.OWNER:
                    raise AuthorizationDenied()
                if member["row_version"] != body.expected_revision:
                    raise HTTPException(409, "Revision conflict")
                audit(connection, context, "membership.updated", identity_id)
                connection.execute(
                    text(
                        """
UPDATE emailmonitor.memberships SET role=:role,status=:status WHERE
organization_id=:org AND identity_id=:identity
"""
                    ),
                    {
                        "org": organization_id,
                        "identity": identity_id,
                        "role": body.role.value,
                        "status": body.status,
                    },
                )
                return {"row_version": body.expected_revision + 1}

        @router.post("/organizations/{organization_id}/owner-transfer")
        def transfer_owner(
            request: Request, organization_id: UUID, body: OwnerTransfer
        ) -> dict[str, object]:
            with self.database.tenant(
                csrf(request), organization_id, Capability.TRANSFER_OWNER
            ) as (connection, context):
                if body.target_identity_id == context.identity_id:
                    raise HTTPException(409, "Transfer requires another active member")
                connection.execute(
                    text("SELECT id FROM emailmonitor.organizations WHERE id=:org FOR UPDATE"),
                    {"org": organization_id},
                )
                target = (
                    connection.execute(
                        text(
                            """
SELECT row_version,status FROM emailmonitor.memberships WHERE
organization_id=:org AND identity_id=:target FOR UPDATE
"""
                        ),
                        {"org": organization_id, "target": body.target_identity_id},
                    )
                    .mappings()
                    .first()
                )
                if target is None or target["status"] != "active":
                    raise AuthorizationDenied()
                if target["row_version"] != body.expected_revision:
                    raise HTTPException(409, "Revision conflict")
                audit(connection, context, "owner.transferred", body.target_identity_id)
                connection.execute(
                    text(
                        """
UPDATE emailmonitor.memberships SET role='owner' WHERE organization_id=:org
AND identity_id=:target
"""
                    ),
                    {"org": organization_id, "target": body.target_identity_id},
                )
                connection.execute(
                    text(
                        """
UPDATE emailmonitor.memberships SET role='admin' WHERE organization_id=:org
AND identity_id=:actor
"""
                    ),
                    {"org": organization_id, "actor": context.identity_id},
                )
                return {"transferred": True}

        @router.post("/organizations/{organization_id}/lifecycle")
        def lifecycle(
            request: Request, organization_id: UUID, body: LifecycleUpdate
        ) -> dict[str, object]:
            with self.database.tenant(
                csrf(request), organization_id, Capability.MANAGE_LIFECYCLE, allow_inactive=True
            ) as (connection, context):
                row = (
                    connection.execute(
                        text(
                            "SELECT status,row_version FROM emailmonitor.organizations "
                            "WHERE id=:org FOR UPDATE"
                        ),
                        {"org": organization_id},
                    )
                    .mappings()
                    .one()
                )
                if (
                    row["row_version"] != body.expected_revision
                    or body.status not in LIFECYCLE_TRANSITIONS[row["status"]]
                ):
                    raise HTTPException(409, "Revision or lifecycle conflict")
                audit(connection, context, "organization.lifecycle", organization_id)
                connection.execute(
                    text("UPDATE emailmonitor.organizations SET status=:status WHERE id=:org"),
                    {"org": organization_id, "status": body.status},
                )
                return {"status": body.status, "row_version": body.expected_revision + 1}

        router.include_router(lifecycle_router(self.database, token, csrf, settings))
        router.include_router(administration_router(self.database, token, csrf, settings))
        router.include_router(operator_router(self.database, token, csrf, audit))
        router.include_router(source_router(self.database, token, csrf, audit))
        router.include_router(publisher_host_router(self.database, token, csrf, audit))
        router.include_router(
            progress_router(self.database, token, csrf, settings, self.service_bindings)
        )
        router.include_router(job_router(self.database, token, csrf, settings))
        router.include_router(saved_search_router(self.database, token, csrf, settings, audit))
        router.include_router(association_router(self.database, token, csrf, settings))
        router.include_router(
            mailbox_router(
                self.database,
                token,
                csrf,
                audit,
                self.mailbox_secrets,
                self.mailbox_login,
                self.mailbox_dns,
                self.oauth_http,
            )
        )
        router.include_router(
            oauth_router(
                self.database,
                token,
                csrf,
                audit,
                self.mailbox_secrets,
                self.oauth_http,
                self.oauth_redirect_uri,
            )
        )
        router.include_router(
            campaign_router(
                self.database,
                token,
                csrf,
                settings,
                audit,
                self.service_bindings,
                self.mail_sender,
                self.reach_clock or (lambda: datetime.now(UTC)),
                self.unsubscribe_origin,
            )
        )
        router.include_router(
            inbox_router(
                self.database,
                token,
                csrf,
                audit,
                self.mail_source,
                self.reach_clock or (lambda: datetime.now(UTC)),
                self.mail_reader,
                self.graph_reader,
            )
        )
        router.include_router(
            decision_router(
                self.database,
                token,
                csrf,
                audit,
                self.decision_providers or (lambda organization: None),
                self.decision_daily_cost_cap,
            )
        )
        router.include_router(
            acknowledgement_router(
                self.database,
                token,
                csrf,
                audit,
                self.mail_sender,
                self.auto_acknowledgements,
                self.reach_clock or (lambda: datetime.now(UTC)),
            )
        )
        router.include_router(attention_router(self.database, token, csrf, audit))
        router.include_router(sending_profile_router(self.database, token, csrf, audit))
        router.include_router(recontact_rule_router(self.database, token, csrf, audit))
        router.include_router(people_router(self.database, token, csrf, audit))
        router.include_router(unsubscribe_router(self.database))
        router.include_router(
            schedule_router(
                self.database, token, csrf, self.reach_clock or (lambda: datetime.now(UTC))
            )
        )
        router.include_router(
            dashboard_router(self.database, token, self.reach_clock or (lambda: datetime.now(UTC)))
        )
        router.include_router(
            statement_router(self.database, token, self.reach_clock or (lambda: datetime.now(UTC)))
        )
        router.include_router(
            digest_router(
                self.database,
                token,
                csrf,
                audit,
                self.mail_sender,
                self.reach_clock or (lambda: datetime.now(UTC)),
            )
        )
        router.include_router(
            template_router(self.database, token, csrf, settings, audit, self.service_bindings)
        )
        router.include_router(
            result_router(self.database, token, csrf, settings, self.service_bindings)
        )
        return router
