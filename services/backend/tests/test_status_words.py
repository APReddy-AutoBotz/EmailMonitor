"""The browser test must look for the words that the page really shows."""

import re
from pathlib import Path

from operator_ui_acceptance import status_words

WORDS = Path(__file__).resolve().parents[3] / "apps/web/src/words.ts"


def test_browser_test_uses_the_status_words_of_the_page() -> None:
    page = dict(re.findall(r"(\w+): '([^']+)'", WORDS.read_text()))
    for state in ("policy_blocked", "access_blocked", "unsupported", "failed", "succeeded"):
        assert status_words(state) == page.get(state, state.replace("_", " "))
    assert status_words("no_contact") == "no contact" and "no_contact" not in page
