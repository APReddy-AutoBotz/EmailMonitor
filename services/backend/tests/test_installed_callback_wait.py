"""WP-CI part 2: the installed login waits for the callback response, then the app.

Owner decision 2026-12-06. The callback document is fulfilled quickly; the slow
part on a loaded runner is the app bundle loading through the controlled relay.
The browser script must wait for the response (``commit``) and then for the
sign-in control under its own explicit bound, not DOMContentLoaded inside the
10 s login budget. The other login steps keep that budget. Static check of the
script that runs inside the browser image.
"""

from __future__ import annotations

import ast
from pathlib import Path

SCRIPT = (
    Path(__file__).resolve().parents[3] / "scripts" / "isolation" / "installed_operator_browser.py"
)


def test_callback_navigation_waits_for_commit_then_bounded_sign_in_control() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    tree = ast.parse(source)
    bound = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and any(
            isinstance(t, ast.Name) and t.id == "CALLBACK_SESSION_TIMEOUT_S" for t in node.targets
        )
    ]
    assert len(bound) == 1
    value = ast.literal_eval(bound[0].value)
    assert isinstance(value, int) and 10 < value <= 60
    assert source.count('await page.goto(callback, wait_until="commit")') == 1
    assert 'page.goto(callback, wait_until="domcontentloaded")' not in source
    start = source.index('await page.goto(callback, wait_until="commit")')
    after = source[start : source.index('login_phase = "callback_complete"', start)]
    assert 'login_phase = "callback_session"' in after
    assert "async with asyncio.timeout(CALLBACK_SESSION_TIMEOUT_S):" in after
    assert ".to_be_enabled(timeout=CALLBACK_SESSION_TIMEOUT_S * 1000)" in after
    # The callback commit stays inside the shared 10 s budget; the session wait does not.
    before = source[source.index("async def login()") : start]
    assert before.count("async with asyncio.timeout_at(budget):") == 1
    # The other navigations keep their reviewed waits.
    assert source.count('wait_until="domcontentloaded"') == 4
