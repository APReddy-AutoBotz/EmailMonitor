"""Safe defaults for open owner decisions D5-D7 (WP-7.3, document 101).

When the owner decides one of these, this test changes in the same pull request.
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


def test_d7_no_licence_file_until_the_owner_decides() -> None:
    assert not any(
        (ROOT / name).exists() for name in ("LICENSE", "LICENSE.md", "LICENCE", "COPYING")
    )
    assert "No project software license" in (ROOT / "NOTICE.md").read_text(encoding="utf-8")
