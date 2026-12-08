"""A stored user agent is handed only to a tier of the browser family that saved it.

A pass cookie such as `cf_clearance` is bound to the user agent that earned it, so the agent of a valid
clearance wins over the agent of the stored login.
"""

import time
from typing import Any

import pytest

from src.config.config import settings
from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare.cookie_manager import (
    PRODUCED_BY_CAMOUFOX,
    PRODUCED_BY_NOVNC,
    PRODUCED_BY_PATCHRIGHT,
    CookieManager,
    browser_family_of,
)
from tests.reader.cloudflare.stored_session_records import store_record, stored_record

_URL = "https://www.example.com/page"
_CHROMIUM_LOGIN_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/148.0.0.0 Safari/537.36"
_CHROMIUM_CLEARANCE_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/147.0.0.0 Safari/537.36"
_FIREFOX_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:135.0) Gecko/20100101 Firefox/135.0"


def _fresh() -> CookieManager:
    CookieManager._instance = None

    return CookieManager()


def _login_state() -> dict[str, Any]:
    return {
        "cookies": [{"name": "session", "value": "s", "domain": ".example.com", "path": "/"}],
        "origins": [],
    }


def _clearance_state() -> dict[str, Any]:
    return {
        "cookies": [{"name": "cf_clearance", "value": "c", "domain": ".example.com", "path": "/"}],
        "origins": [],
    }


async def _store_login(manager: CookieManager, agent: str, family: BrowserFamily) -> None:
    await manager.save_storage_state(
        _URL, _login_state(), agent, None, PRODUCED_BY_NOVNC, replaces_login=True, browser_family=family
    )


async def _store_clearance(manager: CookieManager, agent: str, family: BrowserFamily, producer: str) -> None:
    await manager.save_storage_state(_URL, _clearance_state(), agent, None, producer, browser_family=family)


async def _agents(manager: CookieManager) -> tuple[str | None, str | None]:
    return (
        (await manager.get_replay(_URL, None, family=BrowserFamily.CHROMIUM)).user_agent,
        (await manager.get_replay(_URL, None, family=BrowserFamily.FIREFOX)).user_agent,
    )


def _record(manager: CookieManager) -> dict[str, Any]:
    return stored_record(manager.registrable_domain(_URL))


async def test_a_clearance_a_firefox_browser_earned_is_never_handed_to_a_chromium_tier() -> None:
    # given
    manager = _fresh()
    await _store_clearance(manager, _FIREFOX_AGENT, BrowserFamily.FIREFOX, PRODUCED_BY_CAMOUFOX)

    # when
    agents = await _agents(manager)

    # then
    assert agents == (None, _FIREFOX_AGENT)


async def test_the_agent_of_a_valid_clearance_wins_over_the_agent_of_the_stored_login() -> None:
    # given
    manager = _fresh()
    await _store_login(manager, _CHROMIUM_LOGIN_AGENT, BrowserFamily.CHROMIUM)
    await _store_clearance(manager, _CHROMIUM_CLEARANCE_AGENT, BrowserFamily.CHROMIUM, PRODUCED_BY_PATCHRIGHT)

    # when
    agents = await _agents(manager)

    # then
    assert agents == (_CHROMIUM_CLEARANCE_AGENT, None)


async def test_an_expired_clearance_leaves_the_agent_of_the_stored_login() -> None:
    # given
    manager = _fresh()
    await _store_login(manager, _CHROMIUM_LOGIN_AGENT, BrowserFamily.CHROMIUM)
    await _store_clearance(manager, _CHROMIUM_CLEARANCE_AGENT, BrowserFamily.CHROMIUM, PRODUCED_BY_PATCHRIGHT)
    record = _record(manager)
    record["waf"]["saved_at"] = time.time() - settings.SESSION_WAF_TTL_SECONDS - 1
    store_record(record, manager.registrable_domain(_URL))

    # when
    agents = await _agents(manager)

    # then
    assert agents == (_CHROMIUM_LOGIN_AGENT, None)


async def test_a_chromium_tier_keeps_the_login_agent_when_the_clearance_was_earned_in_firefox() -> None:
    # given
    manager = _fresh()
    await _store_login(manager, _CHROMIUM_LOGIN_AGENT, BrowserFamily.CHROMIUM)
    await _store_clearance(manager, _FIREFOX_AGENT, BrowserFamily.FIREFOX, PRODUCED_BY_CAMOUFOX)

    # when
    agents = await _agents(manager)

    # then
    assert agents == (_CHROMIUM_LOGIN_AGENT, _FIREFOX_AGENT)


async def test_both_entries_store_the_browser_family_next_to_the_user_agent() -> None:
    # given
    manager = _fresh()
    await _store_login(manager, _CHROMIUM_LOGIN_AGENT, BrowserFamily.CHROMIUM)
    await _store_clearance(manager, _FIREFOX_AGENT, BrowserFamily.FIREFOX, PRODUCED_BY_CAMOUFOX)

    # when
    record = _record(manager)

    # then
    assert (record["auth"]["user_agent"], record["auth"]["browser_family"]) == (
        _CHROMIUM_LOGIN_AGENT,
        "chromium",
    )
    assert (record["waf"]["user_agent"], record["waf"]["browser_family"]) == (_FIREFOX_AGENT, "firefox")


@pytest.mark.parametrize(
    ("agent", "family"),
    [
        (_FIREFOX_AGENT, BrowserFamily.FIREFOX),
        (_CHROMIUM_LOGIN_AGENT, BrowserFamily.CHROMIUM),
        ("Mozilla/5.0 (X11; Linux x86_64) Chrome/148.0.0.0 Firefox/135.0", BrowserFamily.CHROMIUM),
        ("import-test/1.0", BrowserFamily.CHROMIUM),
    ],
    ids=["firefox", "chromium", "both-names", "neither-name"],
)
async def test_a_save_that_names_no_family_classifies_the_agent_it_was_given(
    agent: str, family: BrowserFamily
) -> None:
    # given
    manager = _fresh()

    # when
    await manager.save_storage_state(
        _URL, _login_state(), agent, None, PRODUCED_BY_NOVNC, replaces_login=True
    )

    # then
    assert _record(manager)["auth"]["browser_family"] == family
    assert (await manager.get_replay(_URL, None, family=family)).user_agent == agent


@pytest.mark.parametrize(
    ("agent", "family"),
    [
        (_FIREFOX_AGENT, BrowserFamily.FIREFOX),
        (_CHROMIUM_LOGIN_AGENT, BrowserFamily.CHROMIUM),
        ("Mozilla/5.0 (X11; Linux x86_64) Chrome/148.0.0.0 Firefox/135.0", BrowserFamily.CHROMIUM),
    ],
    ids=["firefox", "chromium", "both-names"],
)
async def test_a_record_saved_before_the_family_was_stored_is_classified_by_its_agent(
    agent: str, family: BrowserFamily
) -> None:
    # given
    manager = _fresh()
    domain = manager.registrable_domain(_URL)
    store_record(
        {
            "auth": {"storage_state": _login_state(), "user_agent": agent, "saved_at": time.time()},
            "waf": {"storage_state": _clearance_state(), "user_agent": agent, "saved_at": time.time()},
        },
        domain,
    )
    other = BrowserFamily.CHROMIUM if family is BrowserFamily.FIREFOX else BrowserFamily.FIREFOX

    # when
    agents = (
        (await manager.get_replay(_URL, None, family=family)).user_agent,
        (await manager.get_replay(_URL, None, family=other)).user_agent,
    )

    # then
    assert agents == (agent, None)


@pytest.mark.parametrize(
    ("agent", "family"),
    [
        (_FIREFOX_AGENT, BrowserFamily.FIREFOX),
        ("Mozilla/5.0 Firefox/135.0 Chrome/148.0.0.0", BrowserFamily.CHROMIUM),
        (_CHROMIUM_LOGIN_AGENT, BrowserFamily.CHROMIUM),
        ("", BrowserFamily.CHROMIUM),
    ],
    ids=["firefox", "both-names", "chromium", "empty"],
)
def test_an_agent_is_firefox_only_when_it_names_firefox_and_not_chrome(
    agent: str, family: BrowserFamily
) -> None:
    # when / then
    assert browser_family_of(agent) is family


async def test_an_entry_with_no_agent_string_hands_out_no_agent() -> None:
    # given
    manager = _fresh()
    domain = manager.registrable_domain(_URL)
    store_record(
        {
            "auth": {"storage_state": _login_state(), "user_agent": None, "saved_at": time.time()},
            "waf": {"storage_state": _clearance_state(), "user_agent": 7, "saved_at": time.time()},
        },
        domain,
    )

    # when
    agents = await _agents(manager)

    # then
    assert agents == (None, None)
