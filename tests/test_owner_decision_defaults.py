"""Owner decisions D5-D7 (WP-7.3, document 101): safe defaults and decided answers.

When the owner decides one of these, this test changes in the same pull request.
D5 and D7 were decided on 2026-12-12 (option A each); D6 ("go") changes with its own work.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "backend" / "src"))

from emailmonitor.api import Capabilities  # noqa: E402

# Restricted or broader Gmail scopes (reading, changing or full access) need Google's
# verification and a yearly security assessment; option A never asks for them.
RESTRICTED_GMAIL = re.compile(
    r"gmail\.(readonly|modify|compose|insert|labels|metadata|settings)|mail\.google\.com"
)
GMAIL_ANY = re.compile(r"auth/gmail\.[a-z.]+")


def _sources() -> list[Path]:
    roots = [ROOT / "services" / "backend" / "src", ROOT / "apps" / "web" / "src"]
    return [p for r in roots for p in r.rglob("*") if p.suffix in {".py", ".ts", ".tsx"}]


def test_d5_gmail_own_app_asks_only_to_send_and_sign_in_asks_only_openid() -> None:
    """Owner decision D5, option A (2026-12-12): each publisher's own Google app."""
    offenders = [str(p) for p in _sources() if RESTRICTED_GMAIL.search(p.read_text("utf-8"))]
    assert offenders == []
    scopes = {
        str(p.relative_to(ROOT)): sorted(set(GMAIL_ANY.findall(p.read_text("utf-8"))))
        for p in _sources()
        if GMAIL_ANY.search(p.read_text("utf-8"))
    }
    assert scopes == {"services/backend/src/emailmonitor/reach/oauth.py": ["auth/gmail.send"]}
    oidc = (ROOT / "services/backend/src/emailmonitor/identity/oidc.py").read_text(encoding="utf-8")
    assert re.findall(r'"scope":\s*"([^"]*)"', oidc) == ["openid"]
    services = (ROOT / "deploy/compose/egress-proxy/approved-services.json").read_text("utf-8")
    assert '"mail-provider-google"' in services and "D5" in services


def test_d6_outbound_email_and_external_ai_reported_off() -> None:
    capabilities = Capabilities(implementation_stage="scaffold")
    assert capabilities.outbound_email_enabled is False
    assert capabilities.external_ai_enabled is False


def test_d7_proprietary_licence_and_shipped_notices() -> None:
    """Owner decision D7, option A (2026-12-12): proprietary licence, notices in the image."""
    licence = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "proprietary" in licence and "All rights reserved." in licence
    assert "THIRD-PARTY-NOTICES.md" in licence
    assert not any((ROOT / name).exists() for name in ("LICENCE", "COPYING", "LICENSE.md"))
    assert "No project software license" not in (ROOT / "NOTICE.md").read_text(encoding="utf-8")
    dockerfile = (ROOT / "deploy/compose/app.Dockerfile").read_text(encoding="utf-8")
    assert "notices.py --web /web-modules --out /notices/THIRD-PARTY-NOTICES.md" in dockerfile
    shipped = "COPY --from=notices /notices/THIRD-PARTY-NOTICES.md ./THIRD-PARTY-NOTICES.md"
    assert shipped in dockerfile
    assert "COPY LICENSE ./LICENSE" in dockerfile
    assert 'org.opencontainers.image.licenses="LicenseRef-EmailMonitor-Proprietary"' in dockerfile
    ignore = (ROOT / "deploy/compose/app.Dockerfile.dockerignore").read_text(encoding="utf-8")
    for path in ("!LICENSE", "!scripts/selfhost/notices.py", "!deploy/compose/compose.yaml"):
        assert path in ignore.splitlines()
