"""The Chromium policy the image installs blocks every address that shows a human in the NoVNC window a local
file, a browser page or an extension page, and gives that human no second profile to switch to."""

import json
from pathlib import Path
from typing import Any, Final

_POLICY_FILE: Final[Path] = Path(__file__).resolve().parents[2] / "novnc" / "chromium-policy.json"


def _policy() -> dict[str, Any]:
    policy: dict[str, Any] = json.loads(_POLICY_FILE.read_text(encoding="utf-8"))

    return policy


def test_the_policy_blocks_the_pages_of_the_browser_its_untrusted_pages_extensions_and_local_files() -> None:
    # when
    blocked = _policy()["URLBlocklist"]

    # then
    assert blocked == [
        "file://*",
        "chrome://*",
        "chrome-untrusted://*",
        "chrome-extension://*",
        "view-source:*",
        "devtools://*",
    ]


def test_the_policy_opens_only_the_built_in_pdf_viewer_among_the_extension_pages() -> None:
    # when
    allowed = _policy()["URLAllowlist"]

    # then
    assert allowed == ["chrome-extension://mhjfbmdgcfjbbpaeojofohoefgiehjai"]


def test_the_policy_keeps_the_debugging_pipe_playwright_and_patchright_drive_the_browser_with() -> None:
    # when
    policy = _policy()

    # then
    assert "DeveloperToolsAvailability" not in policy


def test_the_policy_offers_no_guest_profile_and_no_new_person() -> None:
    # when
    policy = _policy()

    # then
    assert policy["BrowserGuestModeEnabled"] is False
    assert policy["BrowserAddPersonEnabled"] is False
