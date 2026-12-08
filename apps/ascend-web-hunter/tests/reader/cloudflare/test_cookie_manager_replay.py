"""One replay reads one session record and hands out cookies and an agent of the asking browser family."""

import time
from typing import Any
from unittest.mock import patch

from src.config.config import settings
from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare.cookie_manager import (
    PRODUCED_BY_CAMOUFOX,
    PRODUCED_BY_NOVNC,
    PRODUCED_BY_PATCHRIGHT,
    CookieManager,
)
from tests.reader.cloudflare.stored_session_records import store_record, stored_record
from tests.stored_cookie_values import cookie_values

_URL = "https://www.example.com/page"
_CHROMIUM_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/148.0.0.0 Safari/537.36"
_CHROMIUM_CLEARANCE_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/147.0.0.0 Safari/537.36"
_FIREFOX_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:135.0) Gecko/20100101 Firefox/135.0"
_LOGIN_COOKIE = {"name": "session", "value": "s", "domain": ".example.com", "path": "/"}
_CLEARANCE_COOKIE = {"name": "cf_clearance", "value": "c", "domain": ".example.com", "path": "/"}
_LOCAL_STORAGE_ORIGIN = {
    "origin": "https://www.example.com",
    "localStorage": [{"name": "token", "value": "t"}],
}


def _fresh() -> CookieManager:
    CookieManager._instance = None

    return CookieManager()


async def _store_login(manager: CookieManager) -> None:
    await manager.save_storage_state(
        _URL,
        {"cookies": [_LOGIN_COOKIE], "origins": [_LOCAL_STORAGE_ORIGIN]},
        _CHROMIUM_AGENT,
        None,
        PRODUCED_BY_NOVNC,
        replaces_login=True,
        browser_family=BrowserFamily.CHROMIUM,
    )


async def _store_clearance(manager: CookieManager, agent: str, family: BrowserFamily, producer: str) -> None:
    await manager.save_storage_state(
        _URL, {"cookies": [_CLEARANCE_COOKIE], "origins": []}, agent, None, producer, browser_family=family
    )


def _cookie_names(state: dict[str, Any] | None) -> list[str]:
    return sorted(cookie["name"] for cookie in (state or {}).get("cookies", []))


async def test_a_chromium_replay_leaves_out_the_clearance_a_firefox_browser_earned() -> None:
    # given
    manager = _fresh()
    await _store_login(manager)
    await _store_clearance(manager, _FIREFOX_AGENT, BrowserFamily.FIREFOX, PRODUCED_BY_CAMOUFOX)

    # when
    replay = await manager.get_replay(_URL, None, family=BrowserFamily.CHROMIUM)

    # then
    assert replay.user_agent == _CHROMIUM_AGENT
    assert _cookie_names(replay.storage_state) == ["session"]
    assert replay.storage_state is not None
    assert replay.storage_state["origins"] == [_LOCAL_STORAGE_ORIGIN]
    assert cookie_values(replay.cookies) == {"session": "s"}


async def test_a_firefox_replay_gets_the_firefox_clearance_and_its_agent() -> None:
    # given
    manager = _fresh()
    await _store_login(manager)
    await _store_clearance(manager, _FIREFOX_AGENT, BrowserFamily.FIREFOX, PRODUCED_BY_CAMOUFOX)

    # when
    replay = await manager.get_replay(_URL, None, family=BrowserFamily.FIREFOX)

    # then
    assert replay.user_agent == _FIREFOX_AGENT
    assert _cookie_names(replay.storage_state) == ["cf_clearance", "session"]


async def test_a_chromium_replay_takes_the_chromium_clearance_with_its_agent() -> None:
    # given
    manager = _fresh()
    await _store_login(manager)
    await _store_clearance(manager, _CHROMIUM_CLEARANCE_AGENT, BrowserFamily.CHROMIUM, PRODUCED_BY_PATCHRIGHT)

    # when
    replay = await manager.get_replay(_URL, None, family=BrowserFamily.CHROMIUM)

    # then
    assert replay.user_agent == _CHROMIUM_CLEARANCE_AGENT
    assert _cookie_names(replay.storage_state) == ["cf_clearance", "session"]


async def test_an_expired_clearance_of_the_same_family_is_left_out() -> None:
    # given
    manager = _fresh()
    await _store_login(manager)
    await _store_clearance(manager, _CHROMIUM_CLEARANCE_AGENT, BrowserFamily.CHROMIUM, PRODUCED_BY_PATCHRIGHT)
    record = stored_record(manager.registrable_domain(_URL))
    record["waf"]["saved_at"] = time.time() - settings.SESSION_WAF_TTL_SECONDS - 1
    store_record(record, manager.registrable_domain(_URL))

    # when
    replay = await manager.get_replay(_URL, None, family=BrowserFamily.CHROMIUM)

    # then
    assert (replay.user_agent, _cookie_names(replay.storage_state)) == (_CHROMIUM_AGENT, ["session"])


async def test_a_replay_loads_the_session_record_once() -> None:
    # given
    manager = _fresh()
    await _store_login(manager)
    await _store_clearance(manager, _CHROMIUM_CLEARANCE_AGENT, BrowserFamily.CHROMIUM, PRODUCED_BY_PATCHRIGHT)

    # when
    with patch.object(manager, "_load_record", wraps=manager._load_record) as load:
        await manager.get_replay(_URL, None, family=BrowserFamily.CHROMIUM)

    # then
    assert load.await_count == 1


async def test_a_replay_without_a_stored_session_is_empty() -> None:
    # given
    manager = _fresh()

    # when
    replay = await manager.get_replay(_URL, None, family=BrowserFamily.CHROMIUM)

    # then
    assert (replay.storage_state, replay.user_agent, cookie_values(replay.cookies)) == (None, None, {})


async def test_a_replay_with_only_a_clearance_of_the_other_family_holds_no_state() -> None:
    # given
    manager = _fresh()
    await _store_clearance(manager, _FIREFOX_AGENT, BrowserFamily.FIREFOX, PRODUCED_BY_CAMOUFOX)

    # when
    replay = await manager.get_replay(_URL, None, family=BrowserFamily.CHROMIUM)

    # then
    assert (replay.storage_state, replay.user_agent) == (None, None)
