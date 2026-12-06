"""Register the owner's identity and organisation, once, with the owner role (WP-1.5c).

Document 96 section 3.2: there are no local accounts and no self-sign-up. An
administrator runs this once per organisation with the owner (migration) login::

    python -m emailmonitor.runtime.identity_bootstrap \\
        --owner-database-url-file /run/secrets/owner_database_url \\
        --issuer https://accounts.google.com --subject <subject> \\
        --organization-name "<name>" --region <region>

The subject is the one the production API shows after a verified sign-in of an
unregistered account. In one transaction this creates (or reuses) the
``identities`` row, a new ``organizations`` row, the ``owner`` membership and an
``identity_bootstrap`` audit event. It refuses if an organisation of that name
already exists; running it again for the same owner and name changes nothing.

The database URL is read from a file (a secret), never from an argument or the
environment, and is never printed. Output is one JSON line with identifiers only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from emailmonitor.runtime.production_config import compose_database_login

_SUBJECT = re.compile(r"^[\x21-\x7e]{1,255}$")
_REGION = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


class BootstrapRefused(Exception):
    """Fixed refusal reason, safe to print."""


def read_database_url(path: Path) -> str:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024:
        raise BootstrapRefused("owner_database_url_file_invalid")
    value = path.read_text(encoding="ascii", errors="strict").strip()
    try:
        compose_database_login(value)
    except ValueError:
        raise BootstrapRefused("owner_database_url_invalid") from None
    return value


def validate(issuer: str, subject: str, name: str, region: str) -> None:
    parsed = urlsplit(issuer)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.netloc != parsed.hostname
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or len(issuer) > 2048
    ):
        raise BootstrapRefused("issuer_invalid")
    if not _SUBJECT.fullmatch(subject):
        raise BootstrapRefused("subject_invalid")
    if not 1 <= len(name) <= 200 or name != name.strip() or not name.isprintable():
        raise BootstrapRefused("organization_name_invalid")
    if not _REGION.fullmatch(region):
        raise BootstrapRefused("region_invalid")


def bootstrap_owner(
    database_url: str, *, issuer: str, subject: str, name: str, region: str
) -> dict[str, object]:
    """One transaction with the owner login. Returns identifiers only."""
    from sqlalchemy import create_engine, text

    validate(issuer, subject, name, region)
    engine = create_engine(database_url, hide_parameters=True, pool_size=1, max_overflow=0)
    try:
        with engine.begin() as connection:
            identity: UUID | None = connection.execute(
                text(
                    "SELECT id FROM emailmonitor.identities WHERE issuer=:issuer "
                    "AND subject=:subject FOR UPDATE"
                ),
                {"issuer": issuer, "subject": subject},
            ).scalar_one_or_none()
            existing = connection.execute(
                text(
                    "SELECT id FROM emailmonitor.organizations WHERE display_name=:name FOR UPDATE"
                ),
                {"name": name},
            ).all()
            if existing:
                if identity is not None and len(existing) == 1:
                    owner = connection.execute(
                        text(
                            "SELECT 1 FROM emailmonitor.memberships WHERE organization_id=:org "
                            "AND identity_id=:identity AND role='owner' AND status='active'"
                        ),
                        {"org": existing[0][0], "identity": identity},
                    ).first()
                    if owner is not None:
                        return {
                            "status": "already_registered",
                            "organization": str(existing[0][0]),
                            "identity": str(identity),
                        }
                raise BootstrapRefused("organization_exists")
            created_identity = identity is None
            if identity is None:
                identity = uuid4()
                connection.execute(
                    text(
                        "INSERT INTO emailmonitor.identities(id,issuer,subject) "
                        "VALUES(:id,:issuer,:subject)"
                    ),
                    {"id": identity, "issuer": issuer, "subject": subject},
                )
            organization = uuid4()
            connection.execute(
                text(
                    "INSERT INTO emailmonitor.organizations(id,display_name,status,region) "
                    "VALUES(:id,:name,'active',:region)"
                ),
                {"id": organization, "name": name, "region": region},
            )
            connection.execute(
                text(
                    "INSERT INTO emailmonitor.memberships VALUES(:org,:identity,'owner','active',1)"
                ),
                {"org": organization, "identity": identity},
            )
            connection.execute(
                text(
                    "INSERT INTO emailmonitor.audit_events"
                    "(organization_id,id,actor_id,action,resource_id) "
                    "VALUES(:org,:id,:actor,'identity_bootstrap',:resource)"
                ),
                {"org": organization, "id": uuid4(), "actor": identity, "resource": identity},
            )
        return {
            "status": "registered",
            "organization": str(organization),
            "identity": str(identity),
            "identity_created": created_identity,
        }
    finally:
        engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Register the owner identity (run once)")
    parser.add_argument("--owner-database-url-file", type=Path, required=True)
    parser.add_argument("--issuer", required=True)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--organization-name", required=True)
    parser.add_argument("--region", required=True)
    options = parser.parse_args(argv)
    try:
        validate(options.issuer, options.subject, options.organization_name, options.region)
        url = read_database_url(options.owner_database_url_file)
        result = bootstrap_owner(
            url,
            issuer=options.issuer,
            subject=options.subject,
            name=options.organization_name,
            region=options.region,
        )
    except BootstrapRefused as refusal:
        print(json.dumps({"refused": str(refusal)}))
        return 2
    except Exception:
        # Never the URL, the driver message or a SQL statement.
        print(json.dumps({"refused": "bootstrap_failed"}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
