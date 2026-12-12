"""Owner decisions D5-D7 (WP-7.3, document 101): safe defaults and decided answers.

When the owner decides one of these, this test changes in the same pull request.
D7 was decided on 2026-12-12 (option A); D5 and D6 change with their own work.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "backend" / "src"))

from emailmonitor.api import Capabilities  # noqa: E402

GMAIL_SCOPE = re.compile(r"gmail\.(readonly|modify|send|compose|insert|labels|metadata)|auth/gmail")


def _sources() -> list[Path]:
    roots = [ROOT / "services" / "backend" / "src", ROOT / "apps" / "web" / "src"]
    return [p for r in roots for p in r.rglob("*") if p.suffix in {".py", ".ts", ".tsx"}]


def test_d5_no_gmail_scope_and_sign_in_asks_only_openid() -> None:
    offenders = [str(p) for p in _sources() if GMAIL_SCOPE.search(p.read_text(encoding="utf-8"))]
    assert offenders == []
    oidc = (ROOT / "services/backend/src/emailmonitor/identity/oidc.py").read_text(encoding="utf-8")
    assert re.findall(r'"scope":\s*"([^"]*)"', oidc) == ["openid"]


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
