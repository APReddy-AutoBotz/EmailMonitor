"""Provision database logins and service configuration for the production profile (WP-1.5e).

Runs once per deployment (``logins``) and once per organisation (``tenant``) in a
one-off Compose container on ``em-internal``
(``python -m emailmonitor.runtime.provision``), with the PostgreSQL administrator URL
read from a secret file. It never prints a password or URL.

* ``logins`` creates the API logins: ``em_api`` (member of ``emailmonitor_runtime``)
  and ``em_auth`` (member of ``emailmonitor_authenticator``), both NOSUPERUSER and
  NOBYPASSRLS. Generated passwords go only into the secrets directory.
* ``tenant --organization <id>`` creates the tenant's worker and publisher logins
  (``em_worker_<8 hex>``, ``em_publisher_<8 hex>``), registers them as active service
  principals of that organisation, and writes ``worker.json`` and ``publisher.json``
  (``ProductionServiceConfig``). With ``--identity-file`` (the owner's OIDC client
  block, written by the owner) it also writes ``api.json`` (``ProductionAPI``);
  without it, ``api.json`` is not written.
* ``api`` writes ``api.json`` again, with a binding for every active tenant read from
  the database, and creates no login. It keeps the current identity block and public
  origin unless new ones are given; the switches come from this run only. The file
  it replaces is kept as ``api.json.previous``.
* ``live-source`` lets one organisation use the live Europe PMC source (document 126).
  It changes only the live fields of ``worker.json``, ``publisher.json`` and
  ``api.json``. It runs no search and approves no source policy.

An existing login is never altered and its password is never rotated here; an
existing configuration file is never overwritten, except ``api.json`` by ``api`` and
the live fields by ``live-source``.
Every file is written with mode 0600 into ``--secrets``, which must be outside the
repository.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import UUID, uuid4

# The repository root locally, /opt/emailmonitor in the image: never a secrets location.
REPOSITORY = Path(__file__).resolve().parents[5]
_LOGIN = re.compile(r"^em_(api|auth|worker_[0-9a-f]{8}|publisher_[0-9a-f]{8})$")


class Refused(Exception):
    """Fixed refusal reason, safe to print."""


def secrets_dir(value: Path) -> Path:
    path = value.resolve()
    if path == REPOSITORY or REPOSITORY in path.parents:
        raise Refused("secrets_inside_repository")
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_secret(path: Path, data: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
    except FileExistsError:
        raise Refused(f"exists_{path.name}") from None
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(data)


def read_url(path: Path) -> str:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024:
        raise Refused("admin_url_file_invalid")
    return path.read_text(encoding="ascii").strip()


def database_name(admin_url: str) -> str:
    from urllib.parse import urlsplit

    parsed = urlsplit(admin_url)
    name = parsed.path.removeprefix("/")
    if (
        parsed.scheme != "postgresql+pg8000"
        or parsed.hostname != "postgres"
        or parsed.port != 5432
        or not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", name)
        or parsed.query
        or parsed.fragment
    ):
        raise Refused("admin_url_invalid")
    return name


def database_url(login: str, password: str, database: str) -> str:
    return f"postgresql+pg8000://{login}:{quote(password, safe='')}@postgres:5432/{database}"


def ensure_login(connection: Any, login: str, group: str) -> str | None:
    """Create ``login`` in ``group``; return its new password, or None if it exists."""
    from sqlalchemy import text

    if not _LOGIN.fullmatch(login) or group not in {
        "emailmonitor_runtime",
        "emailmonitor_authenticator",
        "emailmonitor_worker",
        "emailmonitor_publisher",
    }:
        raise Refused("login_name_invalid")
    exists = connection.execute(
        text("SELECT 1 FROM pg_roles WHERE rolname=:name"), {"name": login}
    ).first()
    if exists is not None:
        return None
    password = secrets.token_urlsafe(32)
    # Utility statements take no bind parameters, so PostgreSQL quotes the values
    # itself (format %I/%L); the login and group are also from closed sets above.
    statement = connection.execute(
        text(
            "SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE "
            "NOCREATEDB NOREPLICATION PASSWORD %L IN ROLE %I', "
            "CAST(:login AS text), CAST(:password AS text), CAST(:grp AS text))"
        ),
        {"login": login, "password": password, "grp": group},
    ).scalar_one()
    connection.exec_driver_sql(statement)
    return password


def provision_logins(engine: Any, out: Path, database: str) -> dict[str, object]:
    created: list[str] = []
    with engine.begin() as connection:
        for login, group, name in (
            ("em_api", "emailmonitor_runtime", "api_runtime_database_url"),
            ("em_auth", "emailmonitor_authenticator", "api_authentication_database_url"),
        ):
            password = ensure_login(connection, login, group)
            if password is not None:
                write_secret(out / name, database_url(login, password, database))
                created.append(login)
    return {"created_logins": created}


def provision_tenant(
    engine: Any,
    out: Path,
    organization: UUID,
    *,
    database: str,
    broker_url: str,
    live_sources: list[str],
    approval: str | None,
    identity: dict[str, object] | None,
    public_origin: str,
    scheduler: bool = False,
    mail_reading: bool = False,
    pmc_cloud_approval: str | None = None,
) -> dict[str, object]:
    from sqlalchemy import text

    from emailmonitor.runtime.production_config import ProductionServiceConfig, production_queue

    if pmc_cloud_approval is not None and not live_sources:
        raise Refused("pmc_cloud_needs_live_source")
    suffix = organization.hex[:8]
    principals: dict[str, UUID] = {}
    urls: dict[str, str] = {}
    with engine.begin() as connection:
        found = connection.execute(
            text("SELECT status FROM emailmonitor.organizations WHERE id=:id"),
            {"id": organization},
        ).first()
        if found is None or found[0] != "active":
            raise Refused("organization_not_active")
        # The tenant's scheduler identity (document 107, S1). Idempotent; it can only
        # run schedules an owner or admin enables, and never sends campaign mail (S2).
        scheduler_identity = connection.execute(
            text("SELECT emailmonitor.provision_scheduler(:org)"), {"org": organization}
        ).scalar_one()
        for kind in ("worker", "publisher"):
            login = f"em_{kind}_{suffix}"
            password = ensure_login(connection, login, f"emailmonitor_{kind}")
            if password is None:
                raise Refused(f"login_exists_{kind}")
            principals[kind] = uuid4()
            urls[kind] = database_url(login, password, database)
            connection.execute(
                text(
                    "INSERT INTO emailmonitor.service_principals "
                    "(id,organization_id,login_oid,login_name,kind,active) "
                    "SELECT :id,:org,oid,rolname,:kind,true FROM pg_roles WHERE rolname=:name"
                ),
                {"id": principals[kind], "org": organization, "kind": kind, "name": login},
            )
    live: dict[str, object] = (
        # A frozenset: the strict models refuse a list in Python mode, so a live
        # provision run failed here before WP-1.5d-3 tested it.
        {"live_sources": frozenset(live_sources), "live_approval_reference": approval}
        if live_sources
        else {}
    )
    for kind in ("worker", "publisher"):
        config = ProductionServiceConfig.model_validate(
            {
                "environment": "production",
                "profile": "production-service",
                "database_url": urls[kind],
                "broker_url": broker_url,
                "internal_network_plaintext": True,
                "queue": production_queue(organization),
                "organization": organization,
                "process": {"kind": kind, "principal": principals[kind]},
                "lease_seconds": 30 if kind == "worker" else 5,
                **live,
                # The live worker's fixed proxy and parser spool (WP-1.5d-3).
                **(
                    {
                        "egress_proxy": "http://egress-proxy:3128",
                        "parser_spool": "/run/em-parse-spool",
                        # Document 113: full text from the PMC Cloud Service.
                        "pmc_cloud_approval_reference": pmc_cloud_approval,
                    }
                    if live and kind == "worker"
                    else {}
                ),
            }
        )
        write_secret(out / f"{kind}.json", config.model_dump_json())
    written = ["worker.json", "publisher.json"]
    if identity is not None:
        api = api_document(
            out,
            [
                {
                    "organization": organization,
                    "worker": principals["worker"],
                    "publisher": principals["publisher"],
                }
            ],
            identity=identity,
            public_origin=public_origin,
            scheduler=scheduler,
            mail_reading=mail_reading,
            live=live,
        )
        write_secret(out / "api.json", api.model_dump_json())
        written.append("api.json")
    return {
        "organization": str(organization),
        "worker_principal": str(principals["worker"]),
        "publisher_principal": str(principals["publisher"]),
        "scheduler_identity": str(scheduler_identity),
        "written": written,
    }


def api_document(
    out: Path,
    tenants: list[dict[str, UUID]],
    *,
    identity: object,
    public_origin: str,
    scheduler: bool,
    mail_reading: bool,
    live: dict[str, object],
    microsoft_mail: bool = False,
    google_mail: bool = False,
    sending: bool = False,
    decision_provider: bool = False,
    decision_cost_cap: float | None = None,
    unsubscribe_origin: str | None = None,
    registration_only: bool = False,
) -> Any:
    """The API configuration (``ProductionAPI``) for these tenant bindings."""
    from emailmonitor.runtime.production_api import ProductionAPI

    if (microsoft_mail or google_mail) and not (out / "mailbox_master_key").is_file():
        raise Refused("mailbox_key_required")
    if sending and not (microsoft_mail or google_mail):
        raise Refused("oauth_mail_required")

    runtime = (out / "api_runtime_database_url").read_text(encoding="ascii").strip()
    authentication = (out / "api_authentication_database_url").read_text(encoding="ascii").strip()
    document = {
        "environment": "production",
        "profile": "production-service",
        "runtime_database_url": runtime,
        "authentication_database_url": authentication,
        "internal_network_plaintext": True,
        "bindings": {"tenants": tenants},
        "identity": identity,
        "public_origin": public_origin,
        "certificate": Path("/run/secrets/api_certificate"),
        "private_key": Path("/run/secrets/api_private_key"),
        "egress_proxy": "http://egress-proxy:3128",
        "scheduler": scheduler,
        # Document 108: the key file exists once `mail-key` has run; the
        # API reads mail only with --mail-reading.
        **(
            {"mailbox_master_key": "/run/secrets/mailbox_master_key"}
            if (out / "mailbox_master_key").is_file()
            else {}
        ),
        "mail_reading": mail_reading,
        "microsoft_mail": microsoft_mail,
        "google_mail": google_mail,
        "sending": sending,
        # WP-7.1: /metrics exists once `metrics-token` has run.
        **(
            {"metrics_token": "/run/secrets/metrics_token"}
            if (out / "metrics_token").is_file()
            else {}
        ),
        **live,
        # Decision D6: the one-click unsubscribe link, only with a public origin.
        **({"unsubscribe_origin": unsubscribe_origin} if unsubscribe_origin else {}),
        **({"registration_only": True} if registration_only else {}),
    }
    # Document 103: the decision provider needs its key file and this run's switch.
    if decision_provider:
        if not (out / "openrouter_api_key").is_file():
            raise Refused("decision_key_missing")
        document["decision_provider_key"] = "/run/secrets/openrouter_api_key"
    if decision_cost_cap is not None:
        document["decision_daily_cost_cap"] = decision_cost_cap
    # Validated as JSON: the strict model takes lists and strings there, as in the
    # file itself, but refuses them in Python mode (an identity file is JSON).
    return ProductionAPI.model_validate_json(json.dumps(document, default=_jsonable))


def _jsonable(value: object) -> object:
    if isinstance(value, frozenset | set):
        return sorted(value)
    if isinstance(value, UUID | Path):
        return str(value)
    raise TypeError(type(value).__name__)


ACTIVE_PRINCIPALS = (
    "SELECT p.organization_id, p.kind, p.id FROM emailmonitor.service_principals p "
    "JOIN emailmonitor.organizations o ON o.id = p.organization_id "
    "WHERE p.active AND o.status = 'active' ORDER BY p.organization_id, p.kind"
)


def active_bindings(connection: Any) -> list[dict[str, UUID]]:
    """One worker and one publisher principal for each active organization that has
    both, read from the database: offboarded tenants and revoked principals drop out."""
    from sqlalchemy import text

    rows = connection.execute(text(ACTIVE_PRINCIPALS)).all()
    found: dict[UUID, dict[str, UUID]] = {}
    for organization, kind, principal in rows:
        entry = found.setdefault(organization, {"organization": organization})
        if kind in entry:
            raise Refused("principals_ambiguous")
        entry[kind] = principal
    return [entry for entry in found.values() if {"worker", "publisher"} <= entry.keys()]


def replace_config(out: Path, name: str, data: str) -> None:
    """Write a configuration file atomically; the replaced one is kept as ``.previous``."""
    target, staged = out / name, out / f"{name}.new"
    invalid = Refused(f"{name.replace('.', '_')}_invalid")
    if target.is_symlink() or staged.is_symlink():
        raise invalid
    staged.unlink(missing_ok=True)
    write_secret(staged, data)
    if target.is_file():
        previous = out / f"{name}.previous"
        if previous.is_symlink():
            raise invalid
        previous.unlink(missing_ok=True)
        write_secret(previous, target.read_text(encoding="utf-8"))
    os.replace(staged, target)


def provision_registration(
    engine: Any, out: Path, *, identity: object | None, public_origin: str | None
) -> dict[str, object]:
    """Write ``api.json`` for a new installation without any organization (document 118).

    The API then only shows a signed-in account its own id. After ``bootstrap`` and
    ``tenant``, ``provision api`` replaces the file and keeps the identity and origin.
    """
    from sqlalchemy import text

    if identity is None:
        raise Refused("identity_required")
    if (out / "api.json").exists() or (out / "api.json").is_symlink():
        raise Refused("exists_api.json")
    with engine.begin() as connection:
        if connection.execute(
            text("SELECT EXISTS(SELECT 1 FROM emailmonitor.organizations)")
        ).scalar_one():
            raise Refused("organization_exists")
    api = api_document(
        out,
        [],
        identity=identity,
        public_origin=public_origin or "https://localhost:8443",
        scheduler=False,
        mail_reading=False,
        live={},
        registration_only=True,
    )
    write_secret(out / "api.json", api.model_dump_json())
    return {"registration_only": True, "written": ["api.json"]}


def provision_api(
    engine: Any,
    out: Path,
    *,
    identity: object | None,
    public_origin: str | None,
    live_sources: list[str],
    approval: str | None,
    scheduler: bool,
    mail_reading: bool,
    decision_provider: bool = False,
    decision_cost_cap: float | None = None,
    unsubscribe_origin: str | None = None,
    microsoft_mail: bool = False,
    google_mail: bool = False,
    sending: bool = False,
) -> dict[str, object]:
    """Write ``api.json`` again for every active tenant, without creating any login.

    Keeps the identity block and public origin of the current ``api.json`` unless new
    ones are given. Switches (scheduler, mail reading, live sources, the unsubscribe
    origin) are taken from
    this run only, so a switch left out is off. The metrics token and mailbox key are
    named when their files exist.
    """
    from emailmonitor.runtime.production_api import ProductionAPI

    current = None
    if (out / "api.json").is_file() and not (out / "api.json").is_symlink():
        current = ProductionAPI.model_validate_json((out / "api.json").read_text(encoding="utf-8"))
    if identity is None:
        if current is None:
            raise Refused("identity_required")
        identity = current.identity.model_dump(mode="json")
    origin = public_origin or (current.public_origin if current else "https://localhost:8443")
    with engine.begin() as connection:
        tenants = active_bindings(connection)
    if not tenants:
        raise Refused("no_active_tenants")
    live: dict[str, object] = (
        {"live_sources": frozenset(live_sources), "live_approval_reference": approval}
        if live_sources
        else {}
    )
    api = api_document(
        out,
        tenants,
        identity=identity,
        public_origin=origin,
        scheduler=scheduler,
        mail_reading=mail_reading,
        live=live,
        decision_provider=decision_provider,
        decision_cost_cap=decision_cost_cap,
        unsubscribe_origin=unsubscribe_origin,
        microsoft_mail=microsoft_mail,
        google_mail=google_mail,
        sending=sending,
    )
    replace_config(out, "api.json", api.model_dump_json())
    return {
        "tenants": sorted(str(entry["organization"]) for entry in tenants),
        "scheduler": api.scheduler,
        "mail_reading": api.mail_reading,
        "metrics": api.metrics_token is not None,
        "decision_provider": api.decision_provider_key is not None,
        "unsubscribe_origin": api.unsubscribe_origin,
        "microsoft_mail": api.microsoft_mail,
        "google_mail": api.google_mail,
        "sending": api.sending,
        "written": ["api.json"],
    }


def provision_go_live(engine: Any, organization: UUID, reference: str | None) -> dict[str, object]:
    """Decision D6: let one tenant write to people outside its seed list.

    Run only on the owner's go-ahead for that tenant; the reference records it (a ticket,
    a date, the owner's message). It cannot be undone here: a tenant is taken off live by
    closing it. The database refuses a tenant that is not active.
    """
    from sqlalchemy import text

    reference = (reference or "").strip()
    if not 3 <= len(reference) <= 200:
        raise Refused("go_live_reference_required")
    with engine.begin() as connection:
        found = connection.execute(
            text("SELECT status FROM emailmonitor.organizations WHERE id=:id"),
            {"id": organization},
        ).first()
        if found is None or found[0] != "active":
            raise Refused("organization_not_active")
        if connection.execute(
            text("SELECT emailmonitor.sending_live(:org)"), {"org": organization}
        ).scalar_one():
            raise Refused("already_live")
        if not connection.execute(
            text("""SELECT EXISTS(SELECT 1 FROM emailmonitor.sending_profiles
WHERE organization_id=:org)"""),
            {"org": organization},
        ).scalar_one():
            raise Refused("sending_profile_required")
        live_at = connection.execute(
            text("""INSERT INTO emailmonitor.tenant_go_live(organization_id,reference)
VALUES(:org,:reference) RETURNING live_at"""),
            {"org": organization, "reference": reference},
        ).scalar_one()
    return {"organization": str(organization), "live": True, "live_at": live_at.isoformat()}


def provision_live_source(
    engine: Any,
    out: Path,
    organization: UUID | None,
    reference: str | None,
    cloud_reference: str | None = None,
) -> dict[str, object]:
    """Let the installation's organisation use the live Europe PMC source (document 126).

    Run only on the owner's go-ahead; the reference records it. Reading starts only once
    an owner or data steward also approves a live source policy in the app. A repeated
    run changes nothing, and a source that was revoked stays revoked.
    """
    from sqlalchemy import text

    from emailmonitor.runtime.live_acceptance import enable_tenant
    from emailmonitor.runtime.production_api import ProductionAPI
    from emailmonitor.runtime.production_config import ProductionServiceConfig

    for value in (reference, cloud_reference):
        if value is not None and not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", value):
            raise Refused("approval_reference_invalid")
    if reference is None:
        raise Refused("live_approval_reference_required")
    kinds: dict[str, Any] = {
        "worker.json": ProductionServiceConfig,
        "publisher.json": ProductionServiceConfig,
        "api.json": ProductionAPI,
    }
    current: dict[str, Any] = {}
    for name, model in kinds.items():
        path = out / name
        if path.is_symlink() or not path.is_file():
            raise Refused(f"{name.replace('.', '_')}_missing")
        current[name] = model.model_validate_json(path.read_text(encoding="utf-8"))
    worker, publisher = current["worker.json"], current["publisher.json"]
    if publisher.organization != worker.organization or (
        organization is not None and organization != worker.organization
    ):
        raise Refused("organization_mismatch")
    organization = worker.organization
    # What is on already keeps the approval it was switched on with.
    reference = worker.live_approval_reference or reference
    changed: dict[str, str] = {}
    for name, model in kinds.items():
        before = current[name].model_dump(mode="json")
        after = {**before, "live_sources": ["europe-pmc"], "live_approval_reference": reference}
        if name == "worker.json":
            after["egress_proxy"] = "http://egress-proxy:3128"
            after["parser_spool"] = "/run/em-parse-spool"
            after["pmc_cloud_approval_reference"] = (
                worker.pmc_cloud_approval_reference or cloud_reference
            )
        if after != before:
            changed[name] = model.model_validate_json(json.dumps(after)).model_dump_json()
    with engine.connect() as connection:
        found = connection.execute(
            text("SELECT status FROM emailmonitor.organizations WHERE id=:id"),
            {"id": organization},
        ).first()
    if found is None or found[0] != "active":
        raise Refused("organization_not_active")
    state = enable_tenant(engine, organization, reference)
    for name, data in changed.items():
        replace_config(out, name, data)
    return {
        "organization": str(organization),
        "live_source": state,
        "pmc_cloud": (worker.pmc_cloud_approval_reference or cloud_reference) is not None,
        "written": sorted(changed),
    }


def provision_mail_key(out: Path) -> dict[str, object]:
    """Create the 32-byte mailbox master key once (document 108). Never overwrites:
    stored mailbox logins can only be opened with the key that sealed them."""
    write_secret(out / "mailbox_master_key", os.urandom(32).hex() + "\n")
    return {"written": ["mailbox_master_key"]}


def provision_metrics_token(out: Path) -> dict[str, object]:
    """Create the bearer token for ``/metrics`` once (WP-7.1, document 99). Never
    overwrites; to rotate it, delete the file, run this again, restart the API and
    update the scraper."""
    write_secret(out / "metrics_token", secrets.token_urlsafe(48) + "\n")
    return {"written": ["metrics_token"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Provision production logins and configuration")
    parser.add_argument(
        "command",
        choices=(
            *("logins", "registration", "tenant", "api", "mail-key", "metrics-token"),
            *("go-live", "live-source"),
        ),
    )
    parser.add_argument("--admin-url-file", type=Path)
    parser.add_argument("--secrets", type=Path, required=True)
    parser.add_argument("--organization", type=UUID)
    parser.add_argument("--broker-url-file", type=Path)
    parser.add_argument("--identity-file", type=Path)
    parser.add_argument("--public-origin")
    parser.add_argument("--live-source", action="append", default=[], choices=["europe-pmc"])
    parser.add_argument("--live-approval-reference")
    # Document 113: `tenant` and `live-source`; article reading from the PMC Cloud Service.
    parser.add_argument("--pmc-cloud-approval-reference")
    # Decision D6: the owner's go-ahead for `go-live`, recorded with the tenant.
    parser.add_argument("--reference")
    # Document 107: run enabled schedules inside the API. Off unless given.
    parser.add_argument("--scheduler", action="store_true")
    # Document 108: read mailboxes through the proxy's mail allowlist. Off unless given.
    parser.add_argument("--mail-reading", action="store_true")
    # Document 103: offer the external decision provider (Jev). Needs the key file.
    parser.add_argument("--decision-provider", action="store_true")
    parser.add_argument("--decision-cost-cap", type=float)
    # Decision D6: a public HTTPS origin that forwards to this API (`api` only).
    parser.add_argument("--unsubscribe-origin")
    # Document 106: Microsoft 365 sign-in and Graph mail. Needs the mailbox key.
    parser.add_argument("--microsoft-mail", action="store_true")
    # Decision D5: Gmail sign-in with each tenant's own Google app (sending only).
    parser.add_argument("--google-mail", action="store_true")
    # Document 106: send campaign mail, digests and acknowledgements from Microsoft 365
    # or Gmail mailboxes (seed addresses only until a tenant is live). Needs
    # --microsoft-mail or --google-mail.
    parser.add_argument("--sending", action="store_true")
    options = parser.parse_args(argv)
    try:
        from sqlalchemy import create_engine

        out = secrets_dir(options.secrets)
        if options.command == "mail-key":
            print(json.dumps(provision_mail_key(out)))
            return 0
        if options.command == "metrics-token":
            print(json.dumps(provision_metrics_token(out)))
            return 0
        if options.admin_url_file is None:
            raise Refused("admin_url_file_required")
        admin_url = read_url(options.admin_url_file)
        database = database_name(admin_url)
        engine = create_engine(admin_url, hide_parameters=True)
        try:
            identity = None
            if options.identity_file is not None:
                if options.identity_file.stat().st_size > 16_384:
                    raise Refused("identity_file_invalid")
                identity = json.loads(options.identity_file.read_text(encoding="utf-8"))
            if options.command == "logins":
                result = provision_logins(engine, out, database)
            elif options.command == "go-live":
                if options.organization is None:
                    raise Refused("organization_required")
                result = provision_go_live(engine, options.organization, options.reference)
            elif options.command == "live-source":
                result = provision_live_source(
                    engine,
                    out,
                    options.organization,
                    options.live_approval_reference,
                    options.pmc_cloud_approval_reference,
                )
            elif options.command == "registration":
                result = provision_registration(
                    engine, out, identity=identity, public_origin=options.public_origin
                )
            elif options.command == "api":
                result = provision_api(
                    engine,
                    out,
                    identity=identity,
                    public_origin=options.public_origin,
                    live_sources=options.live_source,
                    approval=options.live_approval_reference,
                    scheduler=options.scheduler,
                    mail_reading=options.mail_reading,
                    decision_provider=options.decision_provider,
                    decision_cost_cap=options.decision_cost_cap,
                    unsubscribe_origin=options.unsubscribe_origin,
                    microsoft_mail=options.microsoft_mail,
                    google_mail=options.google_mail,
                    sending=options.sending,
                )
            else:
                if options.organization is None or options.broker_url_file is None:
                    raise Refused("organization_and_broker_required")
                result = provision_tenant(
                    engine,
                    out,
                    options.organization,
                    database=database,
                    broker_url=read_url(options.broker_url_file),
                    live_sources=options.live_source,
                    approval=options.live_approval_reference,
                    identity=identity,
                    public_origin=options.public_origin or "https://localhost:8443",
                    scheduler=options.scheduler,
                    mail_reading=options.mail_reading,
                    pmc_cloud_approval=options.pmc_cloud_approval_reference,
                )
        finally:
            engine.dispose()
    except Refused as refusal:
        print(json.dumps({"refused": str(refusal)}))
        return 2
    except Exception as error:
        # Type only: never a URL, password or SQL text.
        print(json.dumps({"refused": "provision_failed", "error": type(error).__name__}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
