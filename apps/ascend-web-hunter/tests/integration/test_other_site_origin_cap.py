"""A replay in a real Chromium restores every origin of its own site and the first
SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS origins of other sites only, whatever they store.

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


def _indexed_db_only_origin(address: str) -> dict[str, Any]:
    return {
        "origin": address,
        "localStorage": [],
        "indexedDB": [
            {
                "name": "login",
                "version": 1,
                "stores": [
                    {
                        "name": "tokens",
                        "autoIncrement": False,
                        "keyPath": "id",
                        "records": [{"value": {"id": "token", "value": address}}],
                        "indexes": [],
                    }
                ],
            }
        ],
    }


def _origin_with_both(address: str) -> dict[str, Any]:
    return {**_indexed_db_only_origin(address), "localStorage": [{"name": "token", "value": address}]}


@pytest.fixture(autouse=True)
def other_site_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("src.config.config.settings.SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS", _CAP)


async def _restored_origins(state: dict[str, Any]) -> list[str]:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        try:
            context = await new_replay_context(
                browser.new_context, _URL, None, state, family=BrowserFamily.CHROMIUM
            )
            restored = await context.storage_state(indexed_db=True)
            await context.close()
        finally:
            await browser.close()

    return [origin["origin"] for origin in restored["origins"]]


async def test_chromium_holds_the_own_site_and_the_first_other_site_local_storage_only() -> None:
    # given
    state = {
        "cookies": [],
        "origins": [_origin(address) for address in (*_OTHER_SITE_ORIGINS, *_OWN_SITE_ORIGINS)],
    }

    # when
    restored = await _restored_origins(state)

    # then
    assert restored == [*_OTHER_SITE_ORIGINS[:_CAP], *_OWN_SITE_ORIGINS]


async def test_chromium_holds_the_indexed_db_of_the_first_other_sites_only() -> None:
    # given
    state = {
        "cookies": [],
        "origins": [
            *(_indexed_db_only_origin(address) for address in _OTHER_SITE_ORIGINS),
            *(_indexed_db_only_origin(address) for address in _OWN_SITE_ORIGINS),
        ],
    }

    # when
    restored = await _restored_origins(state)

    # then
    assert restored == [*_OTHER_SITE_ORIGINS[:_CAP], *_OWN_SITE_ORIGINS]


async def test_chromium_counts_every_origin_of_another_site_whatever_it_stores_under_one_cap() -> None:
    # given
    first, second, third, fourth = _OTHER_SITE_ORIGINS
    state = {
        "cookies": [],
        "origins": [
            _indexed_db_only_origin(first),
            _origin(second),
            _origin_with_both(third),
            _indexed_db_only_origin(fourth),
            *(_origin(address) for address in _OWN_SITE_ORIGINS),
        ],
    }

    # when
    restored = await _restored_origins(state)

    # then
    assert restored == [first, second, *_OWN_SITE_ORIGINS]
