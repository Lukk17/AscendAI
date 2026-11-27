"""A saved capture holds only the cookies Chromium and Camoufox can both restore."""

import logging
import time
from typing import Any

import pytest

from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare.cookie_manager import PRODUCED_BY_NOVNC, CookieManager
from tests.stored_cookie_values import cookie_values

_URL = "https://app.example.com/dashboard"
_PROFILE = "work"


def _fresh() -> CookieManager:
    CookieManager._instance = None
    manager = CookieManager()
    manager._memory_store = {}
    manager.redis_client = None

    return manager


def _cookie(name: str, value: str, **fields: Any) -> dict[str, Any]:
    return {
        "name": name,
        "value": value,
        "domain": ".example.com",
        "path": "/",
        "expires": -1,
        "httpOnly": False,
        "secure": True,
        "sameSite": "Lax",
        **fields,
    }


def _stored_cookie_names(manager: CookieManager, entry: str) -> list[str]:
    record = manager._memory_store[f"example.com:{_PROFILE}"]

    return [cookie["name"] for cookie in record[entry]["storage_state"]["cookies"]]


async def test_a_capture_is_saved_without_the_cookies_a_browser_cannot_restore(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager = _fresh()
    capture = {
        "cookies": [
            _cookie("session", "s"),
            _cookie("tabbed", "secret-one\tsecret-two"),
            _cookie("__Http-token", "secret-http"),
            _cookie("cf_clearance", "c"),
            _cookie("__cf_bm", " secret-spaced"),
        ],
        "origins": [],
    }

    # when
    with caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"):
        await manager.save_storage_state(
            _URL, capture, None, _PROFILE, PRODUCED_BY_NOVNC, replaces_login=True
        )

    # then
    assert _stored_cookie_names(manager, "auth") == ["session"]
    assert _stored_cookie_names(manager, "waf") == ["cf_clearance"]
    warnings = [record.getMessage() for record in caplog.records if "cookies" in record.getMessage()]
    assert len(warnings) == 1
    assert "example.com" in warnings[0]
    assert f"profile={_PROFILE}" in warnings[0]
    assert " 3 " in warnings[0]
    assert "secret" not in caplog.text


async def test_a_capture_whose_cookies_all_restore_is_saved_whole_and_logs_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    manager = _fresh()
    capture = {
        "cookies": [_cookie("session", 'a b, "c" \\ zażółć'), _cookie("cf_clearance", "c")],
        "origins": [],
    }

    # when
    with caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"):
        await manager.save_storage_state(
            _URL, capture, None, _PROFILE, PRODUCED_BY_NOVNC, replaces_login=True
        )

    # then
    record = manager._memory_store[f"example.com:{_PROFILE}"]
    assert record["auth"]["storage_state"]["cookies"] == [capture["cookies"][0]]
    assert record["waf"]["storage_state"]["cookies"] == [capture["cookies"][1]]
    assert "cookies" not in caplog.text


async def test_a_capture_without_a_restorable_cookie_keeps_the_stored_login() -> None:
    # given
    manager = _fresh()
    login = {"cookies": [_cookie("session", "s")], "origins": []}
    await manager.save_storage_state(_URL, login, None, _PROFILE, PRODUCED_BY_NOVNC, replaces_login=True)

    # when
    await manager.save_storage_state(
        _URL, {"cookies": [_cookie("session", "s\tt")], "origins": []}, None, _PROFILE, PRODUCED_BY_NOVNC
    )

    # then
    stored = manager._memory_store[f"example.com:{_PROFILE}"]["auth"]["storage_state"]["cookies"]
    assert stored == login["cookies"]


@pytest.mark.parametrize(
    ("stored_domain", "captured_domain"),
    [
        pytest.param("example.com.", "example.com", id="stored-with-a-trailing-dot"),
        pytest.param(".Example.COM", ".example.com", id="stored-in-capitals"),
        pytest.param("app.example.com:443", "app.example.com", id="stored-with-a-port"),
        pytest.param("\u00e9.example.com", "xn--9ca.example.com", id="stored-not-ascii"),
    ],
)
async def test_a_capture_of_the_host_the_browsers_store_replaces_a_login_stored_another_way(
    stored_domain: str, captured_domain: str
) -> None:
    # given
    manager = _fresh()
    login = {"cookies": [_cookie("session", "stale", domain=stored_domain)], "origins": []}
    await manager.save_storage_state(_URL, login, None, _PROFILE, PRODUCED_BY_NOVNC, replaces_login=True)
    capture = {"cookies": [_cookie("session", "fresh", domain=captured_domain)], "origins": []}

    # when
    await manager.save_storage_state(_URL, capture, None, _PROFILE, PRODUCED_BY_NOVNC)

    # then
    stored = manager._memory_store[f"example.com:{_PROFILE}"]["auth"]["storage_state"]["cookies"]
    assert stored == capture["cookies"]


async def test_a_capture_of_only_the_host_only_cookie_keeps_the_stored_domain_cookie_of_that_name() -> None:
    # given
    manager = _fresh()
    login = {"cookies": [_cookie("sid", "domain-login", domain=".example.com")], "origins": []}
    await manager.save_storage_state(_URL, login, None, _PROFILE, PRODUCED_BY_NOVNC, replaces_login=True)
    capture = {"cookies": [_cookie("sid", "host-only", domain="example.com")], "origins": []}

    # when
    await manager.save_storage_state(_URL, capture, None, _PROFILE, PRODUCED_BY_NOVNC)

    # then
    stored = manager._memory_store[f"example.com:{_PROFILE}"]["auth"]["storage_state"]["cookies"]
    assert stored == login["cookies"]


async def test_a_capture_of_both_cookies_of_one_name_replaces_the_stored_domain_cookie() -> None:
    # given
    manager = _fresh()
    login = {"cookies": [_cookie("sid", "domain-login", domain=".example.com")], "origins": []}
    await manager.save_storage_state(_URL, login, None, _PROFILE, PRODUCED_BY_NOVNC, replaces_login=True)
    capture = {
        "cookies": [
            _cookie("sid", "host-only", domain="example.com"),
            _cookie("sid", "domain-fresh", domain=".example.com"),
        ],
        "origins": [],
    }

    # when
    await manager.save_storage_state(_URL, capture, None, _PROFILE, PRODUCED_BY_NOVNC)

    # then
    stored = manager._memory_store[f"example.com:{_PROFILE}"]["auth"]["storage_state"]["cookies"]
    assert stored == capture["cookies"]


async def test_a_capture_with_a_host_of_200000_characters_is_saved_without_it_within_one_second() -> None:
    # given
    manager = _fresh()
    attack = "xn--a-" + "b" * 200_000
    capture = {
        "cookies": [_cookie("session", "s"), _cookie("attack", "a", domain=attack)],
        "origins": [
            {"origin": f"https://{attack}", "localStorage": [{"name": "token", "value": "t"}]},
            {"origin": "https://app.example.com", "localStorage": [{"name": "token", "value": "t"}]},
        ],
    }
    started = time.perf_counter()

    # when
    await manager.save_storage_state(_URL, capture, None, _PROFILE, PRODUCED_BY_NOVNC, replaces_login=True)

    # then
    assert time.perf_counter() - started < 1.0
    stored = manager._memory_store[f"example.com:{_PROFILE}"]["auth"]["storage_state"]
    assert [cookie["name"] for cookie in stored["cookies"]] == ["session"]


async def test_a_replay_of_an_older_record_leaves_out_the_cookies_no_browser_restores() -> None:
    # given
    manager = _fresh()
    capture = {"cookies": [_cookie("session", "s"), _cookie("cf_clearance", "c")], "origins": []}
    await manager.save_storage_state(_URL, capture, None, _PROFILE, PRODUCED_BY_NOVNC, replaces_login=True)
    record = manager._memory_store[f"example.com:{_PROFILE}"]
    record["auth"]["storage_state"]["cookies"].append(_cookie("tabbed", "secret-one\tsecret-two"))
    record["waf"]["storage_state"]["cookies"].append(_cookie("__cf_bm", " secret-spaced"))

    # when
    replay = await manager.get_replay(_URL, _PROFILE, family=BrowserFamily.CHROMIUM)

    # then
    assert replay.storage_state is not None
    assert [cookie["name"] for cookie in replay.storage_state["cookies"]] == ["session", "cf_clearance"]


async def test_a_capture_of_an_address_replaces_the_cookie_imported_for_the_address_written_another_way() -> (
    None
):
    # given
    manager = _fresh()
    url = "http://[::1]:8080/"
    imported = {"cookies": [_cookie("sid", "stale-import", domain="[0:0::1]", secure=False)], "origins": []}
    await manager.save_storage_state(url, imported, None, _PROFILE, PRODUCED_BY_NOVNC, replaces_login=True)
    capture = {"cookies": [_cookie("sid", "fresh-capture", domain="[::1]", secure=False)], "origins": []}

    # when
    await manager.save_storage_state(url, capture, None, _PROFILE, PRODUCED_BY_NOVNC)

    # then
    replay = await manager.get_replay("http://[0:0::1]:8080/", _PROFILE, family=BrowserFamily.CHROMIUM)
    assert cookie_values(replay.cookies) == {"sid": "fresh-capture"}


@pytest.mark.parametrize(
    ("url", "key"),
    [
        pytest.param("https://é.com/a", "xn--9ca.com", id="a-unicode-name"),
        pytest.param("https://WWW.FAß.DE/a", "xn--fa-hia.de", id="a-name-with-sharp-s-in-capitals"),
        pytest.param(
            "https://\uff46\uff41\u00df\uff0e\uff44\uff45/", "xn--fa-hia.de", id="a-full-width-name"
        ),
        pytest.param("http://[0:0::1]:8080/", "::1", id="an-uncompressed-ipv6-address"),
        pytest.param("http://0x7f.1/", "127.0.0.1", id="an-ipv4-address-in-hex"),
    ],
)
def test_a_session_is_keyed_by_the_site_of_the_host_a_browser_reaches(url: str, key: str) -> None:
    # when / then
    assert CookieManager.registrable_domain(url) == key
