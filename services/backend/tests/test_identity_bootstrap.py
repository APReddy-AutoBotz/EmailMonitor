"""WP-1.5c: owner identity bootstrap (document 96 section 3.2).

Validation runs everywhere. The SQL cases need the disposable PostgreSQL that CI
provisions (``EM_TEST_ADMIN_DATABASE_URL``) and are skipped without it. Two
organisations and two owners check that a bootstrap never reaches another tenant.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from emailmonitor.runtime.identity_bootstrap import (
    BootstrapRefused,
    bootstrap_owner,
    main,
    read_database_url,
    validate,
)

ISSUER = "https://accounts.google.com"
URL = "postgresql+pg8000://emailmonitor_owner_login:synthetic-pass@postgres:5432/emailmonitor"


@pytest.mark.parametrize(
    ("issuer", "subject", "name", "region", "reason"),
    [
        ("http://accounts.google.com", "1", "Org", "eu", "issuer_invalid"),
        ("https://accounts.google.com/x", "1", "Org", "eu", "issuer_invalid"),
        ("https://accounts.google.com:444", "1", "Org", "eu", "issuer_invalid"),
        (ISSUER, "", "Org", "eu", "subject_invalid"),
        (ISSUER, "has space", "Org", "eu", "subject_invalid"),
        (ISSUER, "x" * 256, "Org", "eu", "subject_invalid"),
        (ISSUER, "1", "", "eu", "organization_name_invalid"),
        (ISSUER, "1", " Org", "eu", "organization_name_invalid"),
        (ISSUER, "1", "Org\n", "eu", "organization_name_invalid"),
        (ISSUER, "1", "Org", "EU", "region_invalid"),
    ],
)
def test_arguments_are_validated(
    issuer: str, subject: str, name: str, region: str, reason: str
) -> None:
    with pytest.raises(BootstrapRefused, match=reason):
        validate(issuer, subject, name, region)


def test_database_url_comes_from_a_bounded_file_on_the_compose_host(tmp_path: Path) -> None:
    path = tmp_path / "owner_database_url"
    path.write_text(URL + "\n", encoding="ascii")
    assert read_database_url(path) == URL
    for bad in (
        URL.replace("@postgres:", "@127.0.0.1:"),
        "postgresql+pg8000://x@postgres:5432/emailmonitor",
        "x" * 2000,
    ):
        path.write_text(bad, encoding="ascii")
        with pytest.raises(BootstrapRefused):
            read_database_url(path)
    with pytest.raises(BootstrapRefused):
        read_database_url(tmp_path / "missing")


def test_cli_never_prints_the_database_url(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "owner_database_url"
    path.write_text(URL.replace("@postgres:", "@127.0.0.1:"), encoding="ascii")
    args = [
        "--owner-database-url-file",
        str(path),
        "--issuer",
        ISSUER,
        "--subject",
        "109876543210",
        "--organization-name",
        "Owner research",
        "--region",
        "eu",
    ]
    assert main(args) == 2
    output = capsys.readouterr()
    assert json.loads(output.out) == {"refused": "owner_database_url_invalid"}
    assert "synthetic-pass" not in output.out + output.err


# ---------------------------------------------------------- SQL (CI only)


@pytest.fixture
def admin_url() -> str:
    value = os.environ.get("EM_TEST_ADMIN_DATABASE_URL")
    if not value:
        pytest.skip("Disposable PostgreSQL (EM_TEST_ADMIN_DATABASE_URL) required")
    return value


def rows(url: str, sql: str, **params: object) -> list[tuple[object, ...]]:
    from sqlalchemy import create_engine, text

    engine = create_engine(url)
    try:
        with engine.begin() as connection:
            return [tuple(row) for row in connection.execute(text(sql), params)]
    finally:
        engine.dispose()


def test_two_owners_two_organisations_and_no_cross_tenant_membership(admin_url: str) -> None:
    run = uuid4().hex[:8]
    a = bootstrap_owner(
        admin_url, issuer=ISSUER, subject=f"a-{run}", name=f"Tenant A {run}", region="eu"
    )
    b = bootstrap_owner(
        admin_url, issuer=ISSUER, subject=f"b-{run}", name=f"Tenant B {run}", region="eu"
    )
    assert a["status"] == b["status"] == "registered"
    assert a["identity_created"] is True and a["organization"] != b["organization"]
    memberships = rows(
        admin_url,
        "SELECT organization_id, identity_id, role, status FROM emailmonitor.memberships "
        "WHERE identity_id IN (:a, :b) ORDER BY role",
        a=UUID(str(a["identity"])),
        b=UUID(str(b["identity"])),
    )
    assert sorted((str(o), str(i), r, s) for o, i, r, s in memberships) == sorted(
        [
            (a["organization"], a["identity"], "owner", "active"),
            (b["organization"], b["identity"], "owner", "active"),
        ]
    )
    audit = rows(
        admin_url,
        "SELECT organization_id, actor_id FROM emailmonitor.audit_events "
        "WHERE action='identity_bootstrap' AND actor_id IN (:a, :b)",
        a=UUID(str(a["identity"])),
        b=UUID(str(b["identity"])),
    )
    assert sorted((str(o), str(i)) for o, i in audit) == sorted(
        [(a["organization"], a["identity"]), (b["organization"], b["identity"])]
    )
    # Running it again for the same owner and name changes nothing.
    again = bootstrap_owner(
        admin_url, issuer=ISSUER, subject=f"a-{run}", name=f"Tenant A {run}", region="eu"
    )
    assert again == {
        "status": "already_registered",
        "organization": a["organization"],
        "identity": a["identity"],
    }
    # Another person cannot take over an existing organisation by name.
    with pytest.raises(BootstrapRefused, match="organization_exists"):
        bootstrap_owner(
            admin_url, issuer=ISSUER, subject=f"b-{run}", name=f"Tenant A {run}", region="eu"
        )
    assert (
        rows(
            admin_url,
            "SELECT count(*) FROM emailmonitor.memberships WHERE organization_id=:org",
            org=UUID(str(a["organization"])),
        )[0][0]
        == 1
    )
