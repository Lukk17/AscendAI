"""A stored user agent fits in one header line, or it is never stored and never replayed."""

import time
from typing import Any

import pytest

from src.config.config import settings
from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare.cookie_manager import (
    PRODUCED_BY_NOVNC,
    PRODUCED_BY_PATCHRIGHT,
    USER_AGENT_MAX_CHARS,
    CookieManager,
    is_browser_user_agent,
    is_sendable_user_agent,
)

_URL = "https://www.example.com/page"
_CHROMIUM_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/148.0.0.0 Safari/537.36"
_FIREFOX_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:135.0) Gecko/20100101 Firefox/135.0"
_SAFARI_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/605.1.15 Version/17.5 Safari/605.1.15"
)

_BROKEN_AGENTS: list[Any] = [
    pytest.param("Mozilla/5.0 Chrome/148.0\r\nX-Injected: 1", id="line-break-inside"),
    pytest.param("Mozilla/5.0 Chrome/148.0\n", id="line-feed-at-the-end"),
    pytest.param("   ", id="only-spaces"),
    pytest.param(" Mozilla/5.0 Chrome/148.0", id="leading-space"),
    pytest.param("Mozilla/5.0 Chrome/148.0 ", id="trailing-space"),
    pytest.param("Mozilla/5.0\tChrome/148.0", id="tab"),
    pytest.param("Mozilla/5.0 Chrome/148.0 Ünïcode", id="not-ascii"),
    pytest.param("Mozilla/5.0 Chrome/148.0 " + "x" * USER_AGENT_MAX_CHARS, id="over-the-limit"),
    pytest.param("", id="empty"),
]


def _fresh() -> CookieManager:
    CookieManager._instance = None
    manager = CookieManager()
    manager._memory_store = {}
    manager.redis_client = None

    return manager


def _state() -> dict[str, Any]:
    return {
        "cookies": [
            {"name": "session", "value": "s", "domain": ".example.com", "path": "/"},
            {"name": "cf_clearance", "value": "c", "domain": ".example.com", "path": "/"},
        ],
        "origins": [],
    }


def _record(manager: CookieManager) -> dict[str, Any]:
    return manager._memory_store[f"{manager.registrable_domain(_URL)}:{settings.SESSION_DEFAULT_PROFILE}"]


def test_the_user_agent_limit_is_512_characters() -> None:
    # when / then
    assert USER_AGENT_MAX_CHARS == 512


@pytest.mark.parametrize("agent", _BROKEN_AGENTS)
def test_an_agent_that_does_not_fit_in_one_header_line_is_not_sendable(agent: str) -> None:
    # when / then
    assert not is_sendable_user_agent(agent)


@pytest.mark.parametrize(
    "agent",
    [_CHROMIUM_AGENT, _FIREFOX_AGENT, "Chrome/" + "x" * (USER_AGENT_MAX_CHARS - len("Chrome/"))],
    ids=["chromium", "firefox", "exactly-512-characters"],
)
def test_a_printable_agent_within_the_limit_is_sendable(agent: str) -> None:
    # when / then
    assert is_sendable_user_agent(agent)


@pytest.mark.parametrize(
    ("agent", "browser"),
    [(_CHROMIUM_AGENT, True), (_FIREFOX_AGENT, True), (_SAFARI_AGENT, False), ("curl/8.0", False)],
    ids=["chromium", "firefox", "safari", "curl"],
)
def test_only_an_agent_that_names_chrome_or_firefox_is_a_browser_agent(agent: str, browser: bool) -> None:
    # when / then
    assert is_browser_user_agent(agent) is browser


def test_a_browser_agent_must_also_be_sendable() -> None:
    # when / then
    assert not is_browser_user_agent(_CHROMIUM_AGENT + "\r\nX-Injected: 1")


@pytest.mark.parametrize("agent", _BROKEN_AGENTS)
async def test_a_capture_whose_agent_breaks_the_rule_is_saved_without_an_agent(agent: str) -> None:
    # given
    manager = _fresh()

    # when
    await manager.save_storage_state(
        _URL, _state(), agent, None, PRODUCED_BY_PATCHRIGHT, browser_family=BrowserFamily.CHROMIUM
    )

    # then
    record = _record(manager)
    assert (record["auth"]["user_agent"], record["waf"]["user_agent"]) == (None, None)
    assert [cookie["name"] for cookie in record["auth"]["storage_state"]["cookies"]] == ["session"]
    assert [cookie["name"] for cookie in record["waf"]["storage_state"]["cookies"]] == ["cf_clearance"]
    assert record["waf"]["browser_family"] == BrowserFamily.CHROMIUM


async def test_a_capture_with_a_sendable_agent_keeps_it() -> None:
    # given
    manager = _fresh()

    # when
    await manager.save_storage_state(
        _URL, _state(), _CHROMIUM_AGENT, None, PRODUCED_BY_NOVNC, browser_family=BrowserFamily.CHROMIUM
    )

    # then
    record = _record(manager)
    assert (record["auth"]["user_agent"], record["waf"]["user_agent"]) == (_CHROMIUM_AGENT, _CHROMIUM_AGENT)


@pytest.mark.parametrize("agent", _BROKEN_AGENTS)
async def test_a_stored_agent_that_breaks_the_rule_is_never_replayed(agent: str) -> None:
    # given a record saved before the rule existed
    manager = _fresh()
    manager._memory_store[f"{manager.registrable_domain(_URL)}:{settings.SESSION_DEFAULT_PROFILE}"] = {
        "auth": {
            "storage_state": {"cookies": _state()["cookies"][:1], "origins": []},
            "user_agent": agent,
            "browser_family": "chromium",
            "saved_at": time.time(),
        },
        "waf": {
            "storage_state": {"cookies": _state()["cookies"][1:], "origins": []},
            "user_agent": agent,
            "browser_family": "chromium",
            "saved_at": time.time(),
        },
    }

    # when
    replay = await manager.get_replay(_URL, None, family=BrowserFamily.CHROMIUM)

    # then
    assert replay.user_agent is None
    assert replay.storage_state is not None
    assert sorted(cookie["name"] for cookie in replay.storage_state["cookies"]) == ["cf_clearance", "session"]
