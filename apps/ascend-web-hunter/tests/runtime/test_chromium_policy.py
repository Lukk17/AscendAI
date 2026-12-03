"""The Chromium policy the image installs blocks every address that shows a human in the NoVNC window a local
file, a browser page or an extension page, and gives that human no second profile to switch to."""

import json
from pathlib import Path
from typing import Any, Final

_POLICY_FILE: Final[Path] = Path(__file__).resolve().parents[2] / "novnc" / "chromium-policy.json"


def _policy() -> dict[str, Any]:
    policy: dict[str, Any] = json.loads(_POLICY_FILE.read_text(encoding="utf-8"))

    return policy


def test_the_policy_blocks_the_pages_of_the_browser_its_untrusted_pages_and_local_files() -> None:
    # when
    blocked = _policy()["URLBlocklist"]

    # then
    assert blocked == ["file://*", "chrome://*", "chrome-untrusted://*", "view-source:*", "devtools://*"]


def test_the_policy_offers_no_guest_profile_and_no_new_person() -> None:
    # when
    policy = _policy()

    # then
    assert policy["BrowserGuestModeEnabled"] is False
    assert policy["BrowserAddPersonEnabled"] is False
