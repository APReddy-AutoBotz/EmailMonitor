"""The decision settings screen lists exactly the provider buckets (WP-5.2)."""

from __future__ import annotations

import re
from pathlib import Path

from emailmonitor.monitor.decisions import BUCKETS, DEFAULT_THRESHOLD


def test_screen_buckets_and_default_match_the_server() -> None:
    source = (Path(__file__).resolve().parents[3] / "apps/web/src/decisionSettings.tsx").read_text(
        encoding="utf-8"
    )
    listed = re.findall(r"^  \['([a-z_]+)', '", source, flags=re.M)
    assert listed == [name for name in BUCKETS if name != "needs_person"]
    assert f"export const DEFAULT_THRESHOLD = {DEFAULT_THRESHOLD}" in source
