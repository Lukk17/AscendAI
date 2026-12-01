"""A replay in a real Chromium restores the localStorage of every origin of its own site and of the first
SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS origins of other sites only.

Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

from typing import Any

import pytest
from playwright.async_api import async_playwright

from src.reader.browser_guard import BrowserFamily
from src.session.replay_context import new_replay_context

_URL = "https://app.example.com/account"
_OWN_SITE_ORIGINS = ("https://app.example.com", "https://auth.example.com")
_OTHER_SITE_ORIGINS = tuple(f"https://login.provider{number}.net" for number in range(4))
_CAP = 2


def _origin(address: str) -> dict[str, Any]:
    return {"origin": address, "localStorage": [{"name": "token", "value": address}]}


@pytest.fixture(autouse=True)
def other_site_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("src.config.config.settings.SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS", _CAP)


async def test_chromium_holds_the_own_site_and_the_first_other_site_local_storage_only() -> None:
    # given
    state = {
        "cookies": [],
        "origins": [_origin(address) for address in (*_OTHER_SITE_ORIGINS, *_OWN_SITE_ORIGINS)],
    }

    # when
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        try:
            context = await new_replay_context(
                browser.new_context, _URL, None, state, family=BrowserFamily.CHROMIUM
            )
            restored = await context.storage_state()
            await context.close()
        finally:
            await browser.close()

    # then
    assert [origin["origin"] for origin in restored["origins"]] == [
        *_OTHER_SITE_ORIGINS[:_CAP],
        *_OWN_SITE_ORIGINS,
    ]
