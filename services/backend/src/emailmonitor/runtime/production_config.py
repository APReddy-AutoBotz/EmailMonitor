"""Closed production service configuration (document 96 section 3.1, WP-1.5b).

A separate model, not a relaxation of the test one: ``ServiceRuntimeConfig`` and its
validators stay as they are. Database and broker hosts come from a closed allowlist
of Compose service names on the internal network, never from a request or the
process environment. Validation is pure parsing: no socket, database, broker or
execution module is imported or opened here.
"""

from __future__ import annotations

import re
from typing import Literal
from urllib.parse import unquote, urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from emailmonitor.config import LiveSource, Settings
from emailmonitor.runtime.authority import ServiceProcess

# Compose service names on ``em-internal`` (deploy/compose/compose.yaml).
DATABASE_HOSTS = frozenset({"postgres"})
BROKER_HOSTS = frozenset({"rabbitmq"})
_NAME = re.compile(r"[a-z_][a-z0-9_]{0,62}")
_SECRET = re.compile(r"[\x21-\x7e]{1,256}")
_CONTACT = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}")
_HOST = re.compile(
    r"(?=.{4,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+"
)


def production_queue(organization: UUID) -> str:
    """One tenant per queue; distinct from the test ``em-fixture-`` namespace."""
    return "em-" + organization.hex


def _credentials(username: str | None, password: str | None) -> None:
    if not username or not password:
        raise ValueError
    if not _NAME.fullmatch(unquote(username)) or not _SECRET.fullmatch(unquote(password)):
        raise ValueError


def compose_database_login(value: str) -> tuple[str, str]:
    """Validate a Compose PostgreSQL URL; return (login, database) for comparisons."""
    _database(value)
    parsed = urlsplit(value)
    return unquote(parsed.username or ""), parsed.path.removeprefix("/")


def _database(value: str) -> None:
    try:
        if type(value) is not str or any(c.isspace() for c in value) or len(value) > 1024:
            raise ValueError
        if any(c in value for c in "?#;"):
            raise ValueError
        parsed = urlsplit(value)
        database = parsed.path.removeprefix("/")
        if (
            parsed.scheme != "postgresql+pg8000"
            or parsed.netloc.count("@") != 1
            or parsed.hostname not in DATABASE_HOSTS
            or parsed.port != 5432
            or not _NAME.fullmatch(database)
        ):
            raise ValueError
        _credentials(parsed.username, parsed.password)
    except Exception:
        raise ValueError("Compose PostgreSQL service URL required") from None


def _broker(value: str) -> None:
    try:
        if type(value) is not str or any(c.isspace() for c in value) or len(value) > 1024:
            raise ValueError
        if any(c in value for c in "?#;"):
            raise ValueError
        parsed = urlsplit(value)
        vhost = parsed.path.removeprefix("/")
        if (
            parsed.scheme != "pyamqp"
            or parsed.netloc.count("@") != 1
            or parsed.hostname not in BROKER_HOSTS
            or parsed.port != 5672
            # The Compose broker's default vhost ("/", written "//") or a named one.
            or not (vhost == "/" or _NAME.fullmatch(vhost))
        ):
            raise ValueError
        _credentials(parsed.username, parsed.password)
    except Exception:
        raise ValueError("Compose RabbitMQ service URL required") from None


class ProductionServiceConfig(BaseModel):
    """Worker, publisher and reconciler configuration for the Compose deployment."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    environment: Literal["production"]
    profile: Literal["production-service"]
    database_url: str = Field(repr=False)
    broker_url: str = Field(repr=False)
    # PostgreSQL and RabbitMQ are reached unencrypted on the internal Compose network
    # only. Stated explicitly so that the choice is visible in the secret file.
    internal_network_plaintext: Literal[True]
    queue: str
    organization: UUID
    process: ServiceProcess
    lease_seconds: int = Field(default=30, ge=1, le=120)
    live_sources: frozenset[LiveSource] = frozenset()
    live_approval_reference: str | None = None
    # Live work only (WP-1.5d-3): the Compose egress proxy and the parser spool
    # volume. Fixed values, so a configuration file cannot point either elsewhere.
    egress_proxy: Literal["http://egress-proxy:3128"] | None = None
    parser_spool: Literal["/run/em-parse-spool"] | None = None
    # Document 113: the owner's approval for reading full text from the PMC Cloud
    # Service. Without it the worker reads articles from Europe PMC only.
    pmc_cloud_approval_reference: str | None = Field(
        default=None, pattern=r"^[a-zA-Z0-9_-]{1,100}$"
    )
    # Document 98 WP3 (decision L1): the operator's contact address, sent to Crossref
    # and in the publisher User-Agent. It comes from the secret configuration file,
    # never from the repository, and is never shown in a repr or a log line.
    operator_contact: str | None = Field(default=None, repr=False)
    # The publisher hosts on the owner-approved egress proxy allow list (D2). The
    # proxy still refuses anything else; a tenant's approval is read from SQL.
    publisher_hosts: frozenset[str] = frozenset()

    @model_validator(mode="after")
    def isolated(self) -> ProductionServiceConfig:
        if self.organization.int == 0:
            raise ValueError("Explicit tenant required")
        # Only a live worker fetches and parses; the publisher never gets either.
        live_worker = bool(self.live_sources) and self.process.kind == "worker"
        if (self.egress_proxy is not None) != live_worker or (
            self.parser_spool is not None
        ) != live_worker:
            raise ValueError("A live worker needs exactly the egress proxy and parser spool")
        if self.pmc_cloud_approval_reference is not None and not live_worker:
            raise ValueError("The PMC Cloud Service needs a live worker")
        if self.operator_contact is not None and (
            not live_worker or not _CONTACT.fullmatch(self.operator_contact)
        ):
            raise ValueError("Operator contact needs a live worker and a plain address")
        if self.publisher_hosts and (
            self.operator_contact is None
            or len(self.publisher_hosts) > 64
            or not all(_HOST.fullmatch(h) for h in self.publisher_hosts)
        ):
            raise ValueError("Publisher hosts need the operator contact and exact host names")
        if self.queue != production_queue(self.organization):
            raise ValueError("Tenant-isolated production queue namespace required")
        _database(self.database_url)
        _broker(self.broker_url)
        self.settings()
        return self

    def settings(self) -> Settings:
        return Settings(
            environment="production",
            live_sources=self.live_sources,
            live_approval_reference=self.live_approval_reference,
        )
