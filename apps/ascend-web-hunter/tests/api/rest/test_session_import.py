import json
import re
import time
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from src.config.config import settings
from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare.cookie_manager import PRODUCED_BY_IMPORT, PRODUCED_BY_NOVNC
from src.session.cookie_shape import LOCAL_STORAGE_MAX_UNITS_PER_ORIGIN
from src.session.session_manager import SessionManager
from tests.shared_encoded_arrays import doubling_encoded_array, value_holding, value_referencing_a_chain
from tests.stored_cookie_values import cookie_values

_URL = "https://www.example.net/page"
_STORAGE = {
    "cookies": [
        {
            "name": "sessionid",
            "value": "canary-auth-1",
            "domain": ".example.net",
            "path": "/",
            "expires": -1,
            "httpOnly": False,
            "secure": True,
            "sameSite": "Lax",
        },
        {
            "name": "cf_clearance",
            "value": "canary-waf-1",
            "domain": ".example.net",
            "path": "/",
            "expires": -1,
            "httpOnly": True,
            "secure": True,
            "sameSite": "None",
        },
        {
            "name": "other",
            "value": "drop-me",
            "domain": ".example.org",
            "path": "/",
            "expires": -1,
            "httpOnly": False,
            "secure": True,
            "sameSite": "Lax",
        },
    ],
    "origins": [],
}

_TRACE_RE = re.compile(r"[0-9a-f]{32}")
_IMPORT_AGENT = "Mozilla/5.0 (X11; Linux x86_64) Chrome/148.0.0.0 import-test/1.0"
_DATE = "2026-01-01T00:00:00.000Z"


def _payload(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "url": _URL,
        "profile": "e2e",
        "storage_state": _STORAGE,
        "user_agent": _IMPORT_AGENT,
    }
    base.update(overrides)

    return base


def _assert_problem(body: dict[str, Any], code: str, instance: str = "/api/v2/web/session/import") -> None:
    assert body["code"] == code
    assert body["type"] == f"https://ascend.ai/errors/{code.replace('_', '-')}"
    assert body["status"] == 400
    assert body["instance"] == instance
    assert _TRACE_RE.fullmatch(body["traceId"]) is not None


@pytest.mark.asyncio
async def test_import_success_returns_d3_body_and_stores_filtered(client: AsyncClient) -> None:
    # when
    with (
        patch(
            "src.api.rest.rest_endpoints.cookie_manager.save_storage_state",
            new=AsyncMock(),
        ) as mock_save,
        patch(
            "src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain",
            return_value=1,
        ) as mock_purge,
    ):
        resp = await client.post("/api/v2/web/session/import", json=_payload())

    # then
    assert resp.status_code == 200
    body = resp.json()
    assert body == {
        "status": "imported",
        "domain": "example.net",
        "profile": "e2e",
        "auth_cookies": 1,
        "waf_cookies": 1,
        "dropped_cookies": 1,
    }
    mock_save.assert_awaited_once()
    _, kwargs = mock_save.call_args
    assert kwargs["produced_by"] == PRODUCED_BY_IMPORT
    assert kwargs["produced_by"] == "import"
    saved_state = mock_save.call_args.args[1]
    saved_names = {c["name"] for c in saved_state["cookies"]}
    assert saved_names == {"sessionid", "cf_clearance"}
    mock_purge.assert_called_once_with("example.net")


@pytest.mark.asyncio
async def test_import_success_defaults_profile(client: AsyncClient) -> None:
    # given
    payload = _payload()
    del payload["profile"]

    # when
    with (
        patch(
            "src.api.rest.rest_endpoints.cookie_manager.save_storage_state",
            new=AsyncMock(),
        ) as mock_save,
        patch(
            "src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain",
            return_value=0,
        ),
    ):
        resp = await client.post("/api/v2/web/session/import", json=payload)

    # then
    assert resp.status_code == 200
    assert resp.json()["profile"] == "default"
    _, kwargs = mock_save.call_args
    assert kwargs["produced_by"] == PRODUCED_BY_IMPORT


@pytest.mark.asyncio
async def test_import_empty_profile_uses_the_default_profile(client: AsyncClient) -> None:
    # when
    with (
        patch(
            "src.api.rest.rest_endpoints.cookie_manager.save_storage_state",
            new=AsyncMock(),
        ) as mock_save,
        patch(
            "src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain",
            return_value=0,
        ),
    ):
        resp = await client.post("/api/v2/web/session/import", json=_payload(profile=""))

    # then
    assert resp.status_code == 200
    assert resp.json()["profile"] == "default"
    assert mock_save.await_args is not None
    assert mock_save.await_args.args[3] == "default"


@pytest.mark.asyncio
async def test_import_accepts_1000_cookies_for_domain(client: AsyncClient) -> None:
    # given
    cookies = [
        {
            "name": f"c{i}",
            "value": "v",
            "domain": ".example.net",
            "path": "/",
            "expires": -1,
            "httpOnly": False,
            "secure": True,
            "sameSite": "Lax",
        }
        for i in range(1000)
    ]
    payload = _payload(storage_state={"cookies": cookies, "origins": []})

    # when
    with (
        patch(
            "src.api.rest.rest_endpoints.cookie_manager.save_storage_state",
            new=AsyncMock(),
        ) as mock_save,
        patch(
            "src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain",
            return_value=0,
        ),
    ):
        resp = await client.post("/api/v2/web/session/import", json=payload)

    # then
    assert resp.status_code == 200
    body = resp.json()
    assert body["auth_cookies"] == 1000
    assert body["waf_cookies"] == 0
    assert body["dropped_cookies"] == 0
    mock_save.assert_awaited_once()


@pytest.mark.asyncio
async def test_import_bad_url_answers_validation(client: AsyncClient) -> None:
    # when
    with (
        patch(
            "src.api.rest.rest_endpoints.cookie_manager.save_storage_state",
            new=AsyncMock(),
        ) as mock_save,
        patch(
            "src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain",
            return_value=0,
        ) as mock_purge,
    ):
        resp = await client.post("/api/v2/web/session/import", json=_payload(url="not-a-url"))

    # then
    assert resp.status_code == 400
    assert "application/problem+json" in resp.headers["content-type"]
    body = resp.json()
    assert body["code"] == "validation"
    assert isinstance(body["errors"], list)
    assert len(body["errors"]) > 0
    mock_save.assert_not_awaited()
    mock_purge.assert_not_called()


@pytest.mark.asyncio
async def test_import_unknown_field_answers_validation(client: AsyncClient) -> None:
    # given
    payload = _payload()
    payload["unknown_field"] = "nope"

    # when
    with (
        patch(
            "src.api.rest.rest_endpoints.cookie_manager.save_storage_state",
            new=AsyncMock(),
        ) as mock_save,
        patch(
            "src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain",
            return_value=0,
        ) as mock_purge,
    ):
        resp = await client.post("/api/v2/web/session/import", json=payload)

    # then
    assert resp.status_code == 400
    assert "application/problem+json" in resp.headers["content-type"]
    assert resp.json()["code"] == "validation"
    mock_save.assert_not_awaited()
    mock_purge.assert_not_called()


@pytest.mark.asyncio
async def test_import_unknown_storage_field_answers_validation(client: AsyncClient) -> None:
    # given
    payload = _payload(storage_state={"cookies": [], "origins": [], "extra": 1})

    # when
    with (
        patch(
            "src.api.rest.rest_endpoints.cookie_manager.save_storage_state",
            new=AsyncMock(),
        ) as mock_save,
        patch(
            "src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain",
            return_value=0,
        ) as mock_purge,
    ):
        resp = await client.post("/api/v2/web/session/import", json=payload)

    # then
    assert resp.status_code == 400
    assert resp.json()["code"] == "validation"
    mock_save.assert_not_awaited()
    mock_purge.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/admin",
        "http://[::1]/",
        "http://localhost/",
        "http://singlelabel/",
    ],
    ids=["ipv4", "ipv6", "localhost", "single-label"],
)
async def test_import_host_without_registrable_domain_answers_unsafe_uri(
    client: AsyncClient, url: str
) -> None:
    # when
    with (
        patch(
            "src.api.rest.rest_endpoints.cookie_manager.save_storage_state",
            new=AsyncMock(),
        ) as mock_save,
        patch(
            "src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain",
            return_value=0,
        ) as mock_purge,
        patch("socket.getaddrinfo", side_effect=AssertionError("no lookup allowed")),
    ):
        resp = await client.post("/api/v2/web/session/import", json=_payload(url=url))

    # then
    assert resp.status_code == 400
    assert "application/problem+json" in resp.headers["content-type"]
    _assert_problem(resp.json(), "unsafe_uri")
    mock_save.assert_not_awaited()
    mock_purge.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "profile",
    ["bad profile!", "a" * 65, "with/slash", "semi;colon", "a\nb"],
    ids=["space-bang", "too-long", "slash", "semicolon", "newline"],
)
async def test_import_bad_profile_answers_invalid_profile(client: AsyncClient, profile: str) -> None:
    # when
    with (
        patch(
            "src.api.rest.rest_endpoints.cookie_manager.save_storage_state",
            new=AsyncMock(),
        ) as mock_save,
        patch(
            "src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain",
            return_value=0,
        ) as mock_purge,
    ):
        resp = await client.post("/api/v2/web/session/import", json=_payload(profile=profile))

    # then
    assert resp.status_code == 400
    assert "application/problem+json" in resp.headers["content-type"]
    _assert_problem(resp.json(), "invalid_profile")
    mock_save.assert_not_awaited()
    mock_purge.assert_not_called()


@pytest.mark.asyncio
async def test_import_without_a_profile_answers_invalid_profile_for_a_bad_default_profile(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    payload = _payload()
    del payload["profile"]
    monkeypatch.setattr(settings, "SESSION_DEFAULT_PROFILE", "bad profile!")

    # when
    with patch(
        "src.api.rest.rest_endpoints.cookie_manager.save_storage_state",
        new=AsyncMock(),
    ) as mock_save:
        resp = await client.post("/api/v2/web/session/import", json=payload)

    # then
    assert resp.status_code == 400
    _assert_problem(resp.json(), "invalid_profile")
    mock_save.assert_not_awaited()


@pytest.mark.asyncio
async def test_import_url_with_user_info_answers_validation(client: AsyncClient) -> None:
    # when
    with patch(
        "src.api.rest.rest_endpoints.cookie_manager.save_storage_state",
        new=AsyncMock(),
    ) as mock_save:
        resp = await client.post(
            "/api/v2/web/session/import", json=_payload(url="https://x.com:443@www.example.net/page")
        )

    # then
    assert resp.status_code == 400
    _assert_problem(resp.json(), "validation")
    assert [error["field"] for error in resp.json()["errors"]] == ["url"]
    mock_save.assert_not_awaited()


@pytest.mark.asyncio
async def test_import_no_cookie_for_domain_answers_no_cookies_for_domain(
    client: AsyncClient,
) -> None:
    # given
    foreign = {
        "cookies": [
            {
                "name": "other",
                "value": "x",
                "domain": ".example.org",
                "path": "/",
                "expires": -1,
                "httpOnly": False,
                "secure": True,
                "sameSite": "Lax",
            }
        ],
        "origins": [],
    }

    # when
    with (
        patch(
            "src.api.rest.rest_endpoints.cookie_manager.save_storage_state",
            new=AsyncMock(),
        ) as mock_save,
        patch(
            "src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain",
            return_value=0,
        ) as mock_purge,
    ):
        resp = await client.post("/api/v2/web/session/import", json=_payload(storage_state=foreign))

    # then
    assert resp.status_code == 400
    assert "application/problem+json" in resp.headers["content-type"]
    _assert_problem(resp.json(), "no_cookies_for_domain")
    mock_save.assert_not_awaited()
    mock_purge.assert_not_called()


@pytest.mark.asyncio
async def test_import_success_publishes_domain_purge_once(client: AsyncClient) -> None:
    # when
    with (
        patch(
            "src.api.rest.rest_endpoints.cookie_manager.save_storage_state",
            new=AsyncMock(),
        ),
        patch(
            "src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain",
            return_value=1,
        ) as mock_clear,
        patch(
            "src.api.rest.rest_endpoints.publish_purge",
            new=AsyncMock(return_value=True),
        ) as mock_publish,
    ):
        resp = await client.post("/api/v2/web/session/import", json=_payload())

    # then
    assert resp.status_code == 200
    mock_clear.assert_called_once_with("example.net")
    mock_publish.assert_awaited_once_with("example.net")


@pytest.mark.asyncio
async def test_session_clear_still_publishes_domain_purge_once(client: AsyncClient) -> None:
    # when
    with (
        patch("src.api.rest.rest_endpoints.check_fetch_uri", return_value=True),
        patch.object(SessionManager, "clear", new=AsyncMock(return_value=True)),
        patch(
            "src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain",
            return_value=2,
        ) as mock_clear,
        patch(
            "src.api.rest.rest_endpoints.publish_purge",
            new=AsyncMock(return_value=True),
        ) as mock_publish,
    ):
        resp = await client.post(
            "/api/v2/web/session/clear",
            json={"url": "https://www.example.net/page"},
        )

    # then
    assert resp.status_code == 200
    mock_clear.assert_called_once_with("example.net")
    mock_publish.assert_awaited_once_with("example.net")


# ---------------------------------------------------------------------------
# sameSite is one of Playwright's three values, and foreign origins are dropped
# ---------------------------------------------------------------------------


def _cookie_with_same_site(same_site: str) -> dict[str, Any]:
    return {
        "name": "sessionid",
        "value": "canary-auth-1",
        "domain": ".example.net",
        "path": "/",
        "expires": -1,
        "httpOnly": False,
        "secure": True,
        "sameSite": same_site,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("same_site", ["lax", "Bogus", ""])
async def test_import_same_site_outside_playwright_values_answers_validation(
    client: AsyncClient, same_site: str
) -> None:
    # given
    payload = _payload(storage_state={"cookies": [_cookie_with_same_site(same_site)], "origins": []})

    # when
    with patch("src.api.rest.rest_endpoints.cookie_manager.save_storage_state", new=AsyncMock()) as mock_save:
        resp = await client.post("/api/v2/web/session/import", json=payload)

    # then
    assert resp.status_code == 400
    assert resp.json()["code"] == "validation"
    mock_save.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("same_site", ["Strict", "Lax", "None"])
async def test_import_accepts_each_playwright_same_site_value(client: AsyncClient, same_site: str) -> None:
    # given
    payload = _payload(storage_state={"cookies": [_cookie_with_same_site(same_site)], "origins": []})

    # when
    with (
        patch("src.api.rest.rest_endpoints.cookie_manager.save_storage_state", new=AsyncMock()) as mock_save,
        patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0),
    ):
        resp = await client.post("/api/v2/web/session/import", json=payload)

    # then
    assert resp.status_code == 200
    assert mock_save.call_args.args[1]["cookies"][0]["sameSite"] == same_site


@pytest.mark.asyncio
async def test_import_drops_local_storage_of_other_sites(client: AsyncClient) -> None:
    # given
    origins = [
        {"origin": "https://www.example.net", "localStorage": [{"name": "token", "value": "keep-1"}]},
        {"origin": "https://example.net:8443", "localStorage": [{"name": "token", "value": "keep-2"}]},
        {"origin": "https://example.org", "localStorage": [{"name": "token", "value": "drop-1"}]},
        {"origin": "https://notexample.net", "localStorage": [{"name": "token", "value": "drop-2"}]},
    ]
    payload = _payload(storage_state={"cookies": _STORAGE["cookies"], "origins": origins})

    # when
    with (
        patch("src.api.rest.rest_endpoints.cookie_manager.save_storage_state", new=AsyncMock()) as mock_save,
        patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0),
    ):
        resp = await client.post("/api/v2/web/session/import", json=payload)

    # then
    assert resp.status_code == 200
    stored_origins = [origin["origin"] for origin in mock_save.call_args.args[1]["origins"]]
    assert stored_origins == ["https://www.example.net", "https://example.net:8443"]


@pytest.mark.asyncio
async def test_import_replaces_a_stored_login(client: AsyncClient) -> None:
    """An import is a new login: it replaces the login stored for the site and
    profile even when it carries none of the stored login's cookies."""
    # given
    from src.reader.cloudflare.cookie_manager import cookie_manager

    await cookie_manager.save_storage_state(
        _URL,
        {
            "cookies": [{"name": "old_login", "value": "OLD", "domain": "example.net", "path": "/"}],
            "origins": [],
        },
        "UA",
        "e2e",
    )

    # when
    with patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0):
        resp = await client.post("/api/v2/web/session/import", json=_payload())

    # then
    assert resp.status_code == 200
    flat = cookie_values(
        (await cookie_manager.get_replay(_URL, "e2e", family=BrowserFamily.CHROMIUM)).cookies
    )
    assert flat == {"sessionid": "canary-auth-1", "cf_clearance": "canary-waf-1"}


@pytest.mark.asyncio
async def test_import_under_a_private_suffix_keeps_only_the_cookies_of_its_own_owner(
    client: AsyncClient,
) -> None:
    # given
    alice = {"name": "sessionid", "value": "alice-login", "domain": ".alice.github.io", "path": "/"}
    bob = {"name": "sessionid", "value": "bob-login", "domain": ".bob.github.io", "path": "/"}
    payload = _payload(
        url="https://alice.github.io/repo", storage_state={"cookies": [alice, bob], "origins": []}
    )

    # when
    with (
        patch("src.api.rest.rest_endpoints.cookie_manager.save_storage_state", new=AsyncMock()) as mock_save,
        patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0) as mock_purge,
    ):
        resp = await client.post("/api/v2/web/session/import", json=payload)

    # then
    assert (resp.status_code, resp.json()["domain"], resp.json()["dropped_cookies"]) == (
        200,
        "alice.github.io",
        1,
    )
    assert [cookie["value"] for cookie in mock_save.call_args.args[1]["cookies"]] == ["alice-login"]
    mock_purge.assert_called_once_with("alice.github.io")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("url", "domain", "site", "stored"),
    [
        pytest.param(
            "https://app.example.com/",
            "app.example.com:443",
            "example.com",
            "app.example.com",
            id="domain-with-a-port",
        ),
        pytest.param(
            "https://example.com/",
            "example.com.",
            "example.com",
            "example.com",
            id="domain-with-a-trailing-dot",
        ),
        pytest.param(
            "https://\u00e9.com/",
            "\u00e9.com",
            "xn--9ca.com",
            "xn--9ca.com",
            id="unicode-domain-of-a-punycode-site",
        ),
        pytest.param(
            "https://example.com/",
            ".EXAMPLE.com.",
            "example.com",
            ".example.com",
            id="domain-cookie-in-capitals",
        ),
    ],
)
async def test_import_keeps_a_cookie_whose_stored_host_is_on_the_site(
    client: AsyncClient, url: str, domain: str, site: str, stored: str
) -> None:
    # given
    cookie = {"name": "sessionid", "value": "login", "domain": domain, "path": "/"}
    payload = _payload(url=url, storage_state={"cookies": [cookie], "origins": []})

    # when
    with (
        patch("src.api.rest.rest_endpoints.cookie_manager.save_storage_state", new=AsyncMock()) as mock_save,
        patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0),
    ):
        resp = await client.post("/api/v2/web/session/import", json=payload)

    # then
    assert (resp.status_code, resp.json()["domain"], resp.json()["dropped_cookies"]) == (200, site, 0)
    assert [item["domain"] for item in mock_save.call_args.args[1]["cookies"]] == [stored]


def test_endpoints_use_the_one_shared_fetch_policy() -> None:
    # given
    from src.api.mcp import mcp_server
    from src.api.rest import rest_endpoints
    from src.reader import browser_guard

    # when / then
    assert getattr(rest_endpoints, "web_hunter_fetch_policy", None) is browser_guard.web_hunter_fetch_policy
    assert getattr(mcp_server, "web_hunter_fetch_policy", None) is browser_guard.web_hunter_fetch_policy
    assert not hasattr(rest_endpoints, "_fetch_policy")
    assert not hasattr(mcp_server, "_fetch_policy")


def test_import_counts_cookies_with_the_one_shared_waf_cookie_rule() -> None:
    # given
    from src.api.rest import rest_endpoints
    from src.reader.cloudflare import cookie_manager as cookie_manager_module

    # when / then
    assert getattr(rest_endpoints, "is_waf_cookie", None) is cookie_manager_module.is_waf_cookie
    assert not hasattr(rest_endpoints, "_WAF_COOKIE_NAMES")


@pytest.mark.asyncio
async def test_import_accepts_a_login_held_only_in_local_storage_of_the_site(client: AsyncClient) -> None:
    # given
    from src.reader.cloudflare.cookie_manager import cookie_manager

    state = {
        "cookies": [],
        "origins": [
            {"origin": "https://www.example.net", "localStorage": [{"name": "auth_token", "value": "jwt"}]}
        ],
    }

    # when
    with patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0):
        resp = await client.post("/api/v2/web/session/import", json=_payload(storage_state=state))
        status = await client.post("/api/v2/web/session/status", json={"url": _URL, "profile": "e2e"})

    # then
    assert resp.status_code == 200
    assert resp.json()["auth_cookies"] == 0
    assert resp.json()["waf_cookies"] == 0
    assert await cookie_manager.has_auth_state(_URL, "e2e") is True
    assert await cookie_manager.has_valid_login(_URL, "e2e") is True
    assert status.json()["status"] == "active"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "origins",
    [
        [],
        [{"origin": "https://example.org", "localStorage": [{"name": "auth_token", "value": "jwt"}]}],
        [{"origin": "https://www.example.net", "localStorage": [{"name": "_ga", "value": "GA1"}]}],
    ],
    ids=["nothing", "other-site-only", "tracking-only"],
)
async def test_import_without_cookie_or_site_local_storage_answers_no_cookies_for_domain(
    client: AsyncClient, origins: list[dict[str, Any]]
) -> None:
    # given
    state = {"cookies": [], "origins": origins}

    # when
    with (
        patch("src.api.rest.rest_endpoints.cookie_manager.save_storage_state", new=AsyncMock()) as mock_save,
        patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0) as mock_purge,
    ):
        resp = await client.post("/api/v2/web/session/import", json=_payload(storage_state=state))

    # then
    assert resp.status_code == 400
    _assert_problem(resp.json(), "no_cookies_for_domain")
    assert resp.json()["detail"] == (
        "no cookie, no localStorage entry and no IndexedDB record of the site belongs to example.net"
    )
    mock_save.assert_not_awaited()
    mock_purge.assert_not_called()


def _firebase_origin(address: str) -> dict[str, Any]:
    return {
        "origin": address,
        "localStorage": [],
        "indexedDB": [
            {
                "name": "firebaseLocalStorageDb",
                "version": 1,
                "stores": [
                    {
                        "name": "firebaseLocalStorage",
                        "autoIncrement": False,
                        "keyPath": "fbase_key",
                        "records": [
                            {"value": {"fbase_key": "firebase:authUser:k", "value": {"uid": "u", "n": None}}}
                        ],
                        "indexes": [
                            {"name": "by_uid", "keyPath": "uid", "multiEntry": False, "unique": True}
                        ],
                    },
                    {
                        "name": "blobs",
                        "autoIncrement": False,
                        "records": [
                            {"keyEncoded": {"d": _DATE}, "valueEncoded": {"a": [1, {"d": _DATE}], "id": 1}},
                            {"key": ["k", 2], "value": "text"},
                        ],
                        "indexes": [],
                    },
                    {
                        "name": "pairs",
                        "autoIncrement": False,
                        "keyPathArray": ["a", "b"],
                        "records": [{"value": {"a": 1, "b": "x"}}, {"value": {"a": 1, "b": "y"}}],
                        "indexes": [{"name": "by_b", "keyPath": "b", "multiEntry": False, "unique": False}],
                    },
                    {
                        "name": "counters",
                        "autoIncrement": True,
                        "records": [{"key": 1, "value": 5}],
                        "indexes": [],
                    },
                ],
            }
        ],
    }


@pytest.mark.asyncio
async def test_import_accepts_and_stores_a_login_held_only_in_indexed_db_of_the_site(
    client: AsyncClient,
) -> None:
    # given
    from src.reader.cloudflare.cookie_manager import cookie_manager

    origin = _firebase_origin("https://www.example.net")
    state = {"cookies": [], "origins": [origin, _firebase_origin("https://example.org")]}

    # when
    with patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0):
        resp = await client.post("/api/v2/web/session/import", json=_payload(storage_state=state))
        status = await client.post("/api/v2/web/session/status", json={"url": _URL, "profile": "e2e"})

    # then
    assert resp.status_code == 200
    assert await cookie_manager.get_storage_state(_URL, "e2e") == {"cookies": [], "origins": [origin]}
    assert await cookie_manager.has_valid_login(_URL, "e2e") is True
    assert status.json()["status"] == "active"


@pytest.mark.asyncio
async def test_import_without_indexed_db_stores_no_indexed_db_field(client: AsyncClient) -> None:
    # given
    state = {
        "cookies": [],
        "origins": [{"origin": "https://www.example.net", "localStorage": [{"name": "t", "value": "v"}]}],
    }

    # when
    with (
        patch("src.api.rest.rest_endpoints.cookie_manager.save_storage_state", new=AsyncMock()) as mock_save,
        patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0),
    ):
        resp = await client.post("/api/v2/web/session/import", json=_payload(storage_state=state))

    # then
    assert resp.status_code == 200
    assert mock_save.call_args.args[1]["origins"] == state["origins"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "database",
    [
        {"name": "d", "version": 1},
        {"name": "d", "version": 1, "stores": [{"name": "s", "records": [], "indexes": []}]},
        {"name": "d", "version": 1, "stores": [{"name": "s", "autoIncrement": False, "records": []}]},
        {"name": "d", "version": 1, "stores": [], "extra": 1},
    ],
    ids=["no-stores", "no-auto-increment", "no-indexes", "unknown-field"],
)
async def test_import_refuses_an_indexed_db_that_playwright_could_not_restore(
    client: AsyncClient, database: dict[str, Any]
) -> None:
    # given
    origin = {"origin": "https://www.example.net", "localStorage": [], "indexedDB": [database]}
    state = {"cookies": _STORAGE["cookies"], "origins": [origin]}

    # when
    with patch("src.api.rest.rest_endpoints.cookie_manager.save_storage_state", new=AsyncMock()) as mock_save:
        resp = await client.post("/api/v2/web/session/import", json=_payload(storage_state=state))

    # then
    assert resp.status_code == 400
    assert resp.json()["code"] == "validation"
    mock_save.assert_not_awaited()


async def _import_origin(client: AsyncClient, origin: dict[str, Any]) -> tuple[Any, AsyncMock]:
    state = {"cookies": _STORAGE["cookies"], "origins": [origin]}
    with patch("src.api.rest.rest_endpoints.cookie_manager.save_storage_state", new=AsyncMock()) as mock_save:
        resp = await client.post("/api/v2/web/session/import", json=_payload(storage_state=state))

    return resp, mock_save


def _assert_refused_at(resp: Any, mock_save: AsyncMock, field: str) -> None:
    assert resp.status_code == 400
    assert resp.json()["code"] == "validation"
    assert any(field in error["field"] for error in resp.json()["errors"])
    mock_save.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("version", [0, -1])
async def test_import_refuses_an_indexed_db_version_below_one(client: AsyncClient, version: int) -> None:
    # given
    origin = _firebase_origin("https://www.example.net")
    origin["indexedDB"][0]["version"] = version

    # when
    resp, mock_save = await _import_origin(client, origin)

    # then
    _assert_refused_at(resp, mock_save, "version")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("store", "record"),
    [(1, {"key": "k"}), (3, {})],
    ids=["falsy-value", "falsy-key-and-value-in-an-auto-increment-store"],
)
async def test_import_accepts_a_record_playwright_wrote_for_a_falsy_value(
    client: AsyncClient, store: int, record: dict[str, Any]
) -> None:
    # given a record the way Playwright's own capture writes a value such as 0, false or an empty string
    origin = _firebase_origin("https://www.example.net")
    origin["indexedDB"][0]["stores"][store]["records"] = [record]

    # when
    with patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0):
        resp, mock_save = await _import_origin(client, origin)

    # then
    assert resp.status_code == 200
    assert mock_save.call_args.args[1]["origins"] == [origin]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("place", "field"),
    [
        ("store", "keyPath"),
        ("store", "keyPathArray"),
        ("index", "keyPath"),
        ("index", "keyPathArray"),
    ],
    ids=["store-key-path", "store-key-path-array", "index-key-path", "index-key-path-array"],
)
async def test_import_refuses_an_explicit_null_key_path(client: AsyncClient, place: str, field: str) -> None:
    # given
    origin = _firebase_origin("https://www.example.net")
    store = origin["indexedDB"][0]["stores"][0]
    target = store if place == "store" else store["indexes"][0]
    target[field] = None

    # when
    resp, mock_save = await _import_origin(client, origin)

    # then
    _assert_refused_at(resp, mock_save, field)


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["keyEncoded", "valueEncoded"])
async def test_import_refuses_an_explicit_null_encoded_field(client: AsyncClient, field: str) -> None:
    # given
    origin = _firebase_origin("https://www.example.net")
    origin["indexedDB"][0]["stores"][1]["records"] = [{"keyEncoded": {"d": _DATE}, "value": "v", field: None}]

    # when
    resp, mock_save = await _import_origin(client, origin)

    # then
    _assert_refused_at(resp, mock_save, field)


@pytest.mark.asyncio
async def test_import_refuses_an_origin_with_a_misspelt_indexed_db_field(client: AsyncClient) -> None:
    # given
    origin = _firebase_origin("https://www.example.net")
    origin["indexedDb"] = origin.pop("indexedDB")

    # when
    resp, mock_save = await _import_origin(client, origin)

    # then
    _assert_refused_at(resp, mock_save, "indexedDb")


@pytest.mark.asyncio
async def test_import_refuses_a_local_storage_item_with_an_unknown_field(client: AsyncClient) -> None:
    # given
    origin = {
        "origin": "https://www.example.net",
        "localStorage": [{"name": "t", "value": "v", "expires": 1}],
    }

    # when
    resp, mock_save = await _import_origin(client, origin)

    # then
    _assert_refused_at(resp, mock_save, "expires")


_STORED_LOGIN = {
    "cookies": [{"name": "old_login", "value": "OLD", "domain": ".example.net", "path": "/"}],
    "origins": [],
}


async def _stored_record() -> dict[str, Any] | None:
    from src.reader.cloudflare.cookie_manager import cookie_manager

    return await cookie_manager._load_record("example.net", "e2e")


async def _refused_import_keeps_the_stored_record(
    client: AsyncClient, payload: dict[str, Any], field: str
) -> list[str]:
    from src.reader.cloudflare.cookie_manager import cookie_manager

    await cookie_manager.save_storage_state(_URL, _STORED_LOGIN, _IMPORT_AGENT, "e2e", PRODUCED_BY_IMPORT)
    before = await _stored_record()

    with patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0) as mock_purge:
        resp = await client.post("/api/v2/web/session/import", json=payload)

    assert resp.status_code == 400
    assert resp.json()["code"] == "validation"
    assert any(field in error["field"] for error in resp.json()["errors"])
    assert await _stored_record() == before
    mock_purge.assert_not_called()

    return [error["field"] for error in resp.json()["errors"]]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "agent",
    [
        "Mozilla/5.0 Chrome/148.0.0.0\r\nX-Injected: 1",
        "Mozilla/5.0 Chrome/148.0.0.0\n",
        "     ",
        "Mozilla/5.0 Chrome/148.0.0.0 " + "x" * 512,
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/605.1.15 Version/17.5 Safari/605.1.15",
    ],
    ids=["line-break-inside", "line-feed-at-the-end", "only-spaces", "over-512-characters", "safari"],
)
async def test_import_refuses_a_user_agent_that_is_no_chrome_or_firefox_header_line(
    client: AsyncClient, agent: str
) -> None:
    # when / then
    await _refused_import_keeps_the_stored_record(client, _payload(user_agent=agent), "user_agent")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "agent",
    [
        "Mozilla/5.0 (X11; Linux x86_64; rv:135.0) Gecko/20100101 Firefox/135.0",
        "Chrome/" + "x" * (512 - len("Chrome/")),
    ],
    ids=["firefox", "chrome-of-exactly-512-characters"],
)
async def test_import_stores_a_chrome_or_firefox_user_agent(client: AsyncClient, agent: str) -> None:
    # when
    with patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0):
        resp = await client.post("/api/v2/web/session/import", json=_payload(user_agent=agent))

    # then
    assert resp.status_code == 200
    record = await _stored_record()
    assert record is not None
    assert record["auth"]["user_agent"] == agent


def _origin_of(address: str) -> dict[str, Any]:
    origin = _firebase_origin("https://www.example.net")
    origin["origin"] = address

    return origin


def _with_database(change: Any) -> dict[str, Any]:
    origin = _firebase_origin("https://www.example.net")
    change(origin["indexedDB"][0])

    return origin


def _with_store(index: int, change: Any) -> dict[str, Any]:
    return _with_database(lambda database: change(database["stores"][index]))


def _with_records(index: int, records: list[dict[str, Any]]) -> dict[str, Any]:
    return _with_store(index, lambda store: store.update(records=records))


def _multi_entry_over_a_key_path_array(store: dict[str, Any]) -> None:
    store["indexes"][0] = {
        "name": "by_pair",
        "keyPathArray": ["uid", "n"],
        "multiEntry": True,
        "unique": False,
    }


def _two_records_of_one_unique_multi_entry_item(store: dict[str, Any]) -> None:
    store["indexes"] = [{"name": "by_tag", "keyPath": "tags", "multiEntry": True, "unique": True}]
    store["records"] = [
        {"value": {"fbase_key": "a", "tags": ["x", "y"]}},
        {"value": {"fbase_key": "b", "tags": ["y"]}},
    ]


def _two_records_of_one_unique_key_path_array_key(store: dict[str, Any]) -> None:
    store["indexes"] = [
        {"name": "by_pair", "keyPathArray": ["uid", "n"], "multiEntry": False, "unique": True}
    ]
    store["records"] = [
        {"value": {"fbase_key": "a", "uid": "u", "n": 1}},
        {"value": {"fbase_key": "b", "uid": "u", "n": 1}},
    ]


_UNRESTORABLE: list[Any] = [
    pytest.param(_origin_of("https://www.example.net/account"), "origin", id="origin-with-a-path"),
    pytest.param(_origin_of("https://www.example.net/"), "origin", id="origin-with-a-slash"),
    pytest.param(_origin_of("https://user@www.example.net"), "origin", id="origin-with-a-user"),
    pytest.param(_origin_of("https://www.example.net?next=1"), "origin", id="origin-with-a-query"),
    pytest.param(_origin_of("https://www.example.net#top"), "origin", id="origin-with-a-fragment"),
    pytest.param(_origin_of("ftp://www.example.net"), "origin", id="origin-not-http"),
    pytest.param(_origin_of("not a url"), "origin", id="origin-not-an-address"),
    pytest.param(_origin_of("https://www.example.net:99999"), "origin", id="origin-with-a-bad-port"),
    pytest.param(
        _with_database(lambda database: database.update(version=9_007_199_254_740_992)),
        "version",
        id="version-above-9007199254740991",
    ),
    pytest.param(
        _with_store(0, lambda store: store.update(name="pairs")), "stores", id="duplicate-store-names"
    ),
    pytest.param(
        _with_store(0, lambda store: store["indexes"].append(dict(store["indexes"][0]))),
        "indexes",
        id="duplicate-index-names",
    ),
    pytest.param(
        _with_records(0, [{"key": "k", "value": {"fbase_key": "a"}}]), "records", id="key-in-a-key-path-store"
    ),
    pytest.param(
        _with_records(2, [{"keyEncoded": {"d": _DATE}, "value": {"a": 1, "b": "x"}}]),
        "records",
        id="encoded-key-in-a-key-path-array-store",
    ),
    pytest.param(
        _with_records(1, [{"value": "no key"}]),
        "records",
        id="no-key-in-an-out-of-line-store-without-auto-increment",
    ),
    pytest.param(
        _with_records(1, [{"key": "k", "value": 1}, {"key": "k", "value": 2}]), "records", id="duplicate-keys"
    ),
    pytest.param(
        _with_records(1, [{"key": 1, "value": 1}, {"key": 1.0, "value": 2}]),
        "records",
        id="duplicate-numeric-keys",
    ),
    pytest.param(
        _with_records(
            1, [{"keyEncoded": {"d": _DATE}, "value": 1}, {"keyEncoded": {"d": _DATE}, "value": 2}]
        ),
        "records",
        id="duplicate-encoded-keys",
    ),
    pytest.param(
        _with_records(0, [{"value": {"fbase_key": "a"}}, {"value": {"fbase_key": "a"}}]),
        "records",
        id="duplicate-in-line-keys",
    ),
    pytest.param(
        _with_records(2, [{"value": {"a": 1, "b": "x"}}, {"value": {"a": 1, "b": "x"}}]),
        "records",
        id="duplicate-key-path-array-keys",
    ),
    pytest.param(_with_records(1, [{"key": True, "value": 1}]), "key", id="boolean-key"),
    pytest.param(_with_records(1, [{"key": {"k": 1}, "value": 1}]), "key", id="object-key"),
    pytest.param(
        _with_records(1, [{"key": ["k", False], "value": 1}]), "key", id="array-key-holding-a-boolean"
    ),
    pytest.param(
        _with_records(1, [{"keyEncoded": {"v": "null"}, "value": 1}]), "keyEncoded", id="null-encoded-key"
    ),
    pytest.param(
        _with_records(1, [{"keyEncoded": {"o": [], "id": 1}, "value": 1}]),
        "keyEncoded",
        id="object-encoded-key",
    ),
    pytest.param(
        _with_records(1, [{"keyEncoded": {"d": "not a date"}, "value": 1}]),
        "keyEncoded",
        id="bad-date-encoded-key",
    ),
    pytest.param(
        _with_store(0, lambda store: store.update(keyPath="a..b")), "keyPath", id="key-path-empty-step"
    ),
    pytest.param(
        _with_store(0, lambda store: store.update(keyPath="1a")), "keyPath", id="key-path-digit-first"
    ),
    pytest.param(
        _with_store(0, lambda store: store.update(keyPath="a b")), "keyPath", id="key-path-with-a-space"
    ),
    pytest.param(
        _with_store(2, lambda store: store.update(keyPathArray=[])), "keyPathArray", id="empty-key-path-array"
    ),
    pytest.param(
        _with_store(2, lambda store: store.update(keyPathArray=["a", "b-c"])),
        "keyPathArray",
        id="bad-key-path-in-an-array",
    ),
    pytest.param(
        _with_store(0, lambda store: store["indexes"][0].update(keyPath="u-id")),
        "keyPath",
        id="bad-index-key-path",
    ),
    pytest.param(
        _with_store(0, _multi_entry_over_a_key_path_array),
        "indexes",
        id="multi-entry-index-with-a-key-path-array",
    ),
    pytest.param(
        _with_store(2, lambda store: store.update(autoIncrement=True)),
        "keyPathArray",
        id="auto-increment-with-a-key-path-array",
    ),
    pytest.param(
        _with_store(0, lambda store: store.update(keyPath="", autoIncrement=True, records=[])),
        "keyPath",
        id="auto-increment-with-an-empty-key-path",
    ),
    pytest.param(
        _with_records(1, [{"key": "k", "valueEncoded": {"x": 1}}]), "valueEncoded", id="unknown-tag"
    ),
    pytest.param(
        _with_records(1, [{"key": "k", "valueEncoded": {"v": "never"}}]), "valueEncoded", id="unknown-special"
    ),
    pytest.param(
        _with_records(1, [{"key": "k", "valueEncoded": {"d": 1}}]), "valueEncoded", id="date-not-a-string"
    ),
    pytest.param(
        _with_records(1, [{"key": "k", "valueEncoded": {"h": 0}}]), "valueEncoded", id="handle-reference"
    ),
    pytest.param(
        _with_records(1, [{"key": "k", "valueEncoded": {"o": [{"k": 1, "v": 2}], "id": 1}}]),
        "valueEncoded",
        id="object-entry-with-a-number-name",
    ),
    pytest.param(
        _with_records(1, [{"key": "k", "valueEncoded": {"a": [None], "id": 1}}]),
        "valueEncoded",
        id="raw-null-item",
    ),
    pytest.param(
        _with_records(1, [{"key": "k", "valueEncoded": {"ta": {"b": "!!", "k": "ui8"}}}]),
        "valueEncoded",
        id="typed-array-not-base64",
    ),
    pytest.param(
        _with_records(1, [{"key": "k", "valueEncoded": {"ta": {"b": "AA==", "k": "f16"}}}]),
        "valueEncoded",
        id="typed-array-of-an-unknown-kind",
    ),
    pytest.param(
        _with_records(1, [{"key": "k", "valueEncoded": {"bi": "12a"}}]),
        "valueEncoded",
        id="big-integer-not-digits",
    ),
    pytest.param(
        _with_records(1, [{"key": "k", "valueEncoded": {"r": {"p": "a", "f": "gg"}}}]),
        "valueEncoded",
        id="regular-expression-with-repeated-flags",
    ),
    pytest.param(
        _with_records(1, [{"key": "k", "valueEncoded": {"d": _DATE, "u": "https://a"}}]),
        "valueEncoded",
        id="two-tags",
    ),
    pytest.param(_origin_of("https://www.example.net\\"), "origin", id="origin-with-a-backslash"),
    pytest.param(
        _with_records(1, [{"key": "k", "valueEncoded": {"ta": {"b": 1, "k": "ui8"}}}]),
        "valueEncoded",
        id="typed-array-of-a-number",
    ),
    pytest.param(
        _with_records(1, [{"key": "k", "valueEncoded": {"r": {"p": 1, "f": "g"}}}]),
        "valueEncoded",
        id="regular-expression-pattern-not-a-string",
    ),
    pytest.param(
        _with_records(1, [{"keyEncoded": {"x": 1}, "value": "v"}]),
        "keyEncoded",
        id="encoded-key-of-an-unknown-tag",
    ),
    pytest.param(
        _with_records(1, [{"keyEncoded": {"a": [{"o": [], "id": 2}], "id": 1}, "value": "v"}]),
        "keyEncoded",
        id="encoded-array-key-holding-an-object",
    ),
    pytest.param(
        _with_records(0, [{"value": {"other": "a"}}]), "records", id="in-line-value-without-its-key"
    ),
    pytest.param(
        _with_records(0, [{"value": {"fbase_key": True}}]), "records", id="in-line-value-with-a-boolean-key"
    ),
    pytest.param(
        _with_records(2, [{"value": {"a": 1}}]), "records", id="key-path-array-value-missing-a-part"
    ),
    pytest.param(_with_records(0, [{}]), "records", id="in-line-record-without-a-value"),
    pytest.param(
        _with_store(0, lambda store: store.update(autoIncrement=True, records=[{}])),
        "records",
        id="auto-increment-in-line-record-without-a-value",
    ),
    pytest.param(
        _with_records(
            0, [{"value": {"fbase_key": "a", "uid": "u"}}, {"value": {"fbase_key": "b", "uid": "u"}}]
        ),
        "records",
        id="two-records-of-one-unique-index-key",
    ),
    pytest.param(
        _with_store(0, _two_records_of_one_unique_multi_entry_item),
        "records",
        id="two-records-of-one-unique-multi-entry-item",
    ),
    pytest.param(
        _with_store(0, _two_records_of_one_unique_key_path_array_key),
        "records",
        id="two-records-of-one-unique-key-path-array-key",
    ),
    pytest.param(
        _with_records(0, [{"valueEncoded": {"o": [], "id": 1}}]),
        "records",
        id="in-line-encoded-value-without-its-key",
    ),
    pytest.param(
        _with_records(
            0,
            [
                {"value": {"fbase_key": "a", "uid": "u"}},
                {"valueEncoded": {"o": [{"k": "fbase_key", "v": "b"}, {"k": "uid", "v": "u"}], "id": 1}},
            ],
        ),
        "records",
        id="two-records-of-one-unique-index-key-through-an-encoded-value",
    ),
    pytest.param(
        _with_records(
            0,
            [
                {"valueEncoded": {"o": [{"k": "fbase_key", "v": "a"}, {"k": "uid", "v": "u"}], "id": 1}},
                {"valueEncoded": {"o": [{"k": "fbase_key", "v": "b"}, {"k": "uid", "v": "u"}], "id": 1}},
            ],
        ),
        "records",
        id="two-encoded-values-of-one-unique-index-key",
    ),
    pytest.param(
        _with_records(
            1,
            [
                {"keyEncoded": {"d": None}, "value": 1},
                {"keyEncoded": {"d": "1970-01-01T00:00:00.000Z"}, "value": 2},
            ],
        ),
        "records",
        id="two-date-keys-of-one-moment",
    ),
    pytest.param(
        _with_records(1, [{"keyEncoded": {"d": "2026-01-01T00:00:00Z"}, "value": 1}]),
        "keyEncoded",
        id="date-key-of-the-moment-of-another-key-not-in-the-to-iso-string-form",
    ),
    pytest.param(
        _with_records(1, [{"key": "k", "valueEncoded": {"d": "2026-01-01"}}]),
        "valueEncoded",
        id="date-value-not-in-the-to-iso-string-form",
    ),
    pytest.param(_with_records(1, [{"key": 10**400, "value": 1}]), "key", id="key-of-400-digits"),
    pytest.param(
        _with_records(1, [{"key": ["k", 10**400], "value": 1}]), "key", id="array-key-holding-400-digits"
    ),
    pytest.param(
        _with_store(
            0, lambda store: store.update(autoIncrement=True, records=[{"value": {"fbase_key": None}}])
        ),
        "records",
        id="auto-increment-in-line-key-that-is-no-valid-key",
    ),
    pytest.param(
        _with_store(0, lambda store: store.update(autoIncrement=True, records=[{"value": "text"}])),
        "records",
        id="auto-increment-value-its-generated-key-cannot-be-written-into",
    ),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("origin", "field"), _UNRESTORABLE)
async def test_import_refuses_an_indexed_db_playwright_cannot_restore(
    client: AsyncClient, origin: dict[str, Any], field: str
) -> None:
    # given
    payload = _payload(storage_state={"cookies": _STORAGE["cookies"], "origins": [origin]})

    # when / then
    await _refused_import_keeps_the_stored_record(client, payload, field)


@pytest.mark.asyncio
async def test_import_refuses_two_databases_of_one_name_in_an_origin(client: AsyncClient) -> None:
    # given
    origin = _firebase_origin("https://www.example.net")
    origin["indexedDB"].append(dict(origin["indexedDB"][0]))
    payload = _payload(storage_state={"cookies": _STORAGE["cookies"], "origins": [origin]})

    # when / then
    await _refused_import_keeps_the_stored_record(client, payload, "indexedDB")


_PLAYWRIGHT_WRITES: list[Any] = [
    pytest.param({"keyEncoded": {"d": _DATE}, "value": "v"}, id="date-key"),
    pytest.param({"keyEncoded": {"ta": {"b": "AAE=", "k": "ui8"}}, "value": "v"}, id="binary-key"),
    pytest.param({"keyEncoded": {"a": [{"d": _DATE}, 1], "id": 1}, "value": "v"}, id="array-key-with-a-date"),
    pytest.param({"keyEncoded": {"v": "Infinity"}, "value": "v"}, id="infinite-key"),
    pytest.param({"key": "k", "valueEncoded": {"v": "undefined"}}, id="undefined-value"),
    pytest.param({"key": "k", "valueEncoded": {"bi": "-12"}}, id="big-integer-value"),
    pytest.param({"key": "k", "valueEncoded": {"u": "https://www.example.net/a"}}, id="address-value"),
    pytest.param(
        {"key": "k", "valueEncoded": {"r": {"p": "^a+$", "f": "gi"}}}, id="regular-expression-value"
    ),
    pytest.param(
        {"key": "k", "valueEncoded": {"e": {"n": "Error", "m": "m", "s": "Error: m"}}}, id="error-value"
    ),
    pytest.param({"key": "k", "valueEncoded": {"ab": {"b": "AAE="}}}, id="buffer-value"),
    pytest.param(
        {"key": "k", "valueEncoded": {"o": [{"k": "self", "v": {"ref": 1}}, {"k": "s", "v": "x"}], "id": 1}},
        id="object-value-that-refers-to-itself-and-holds-a-string",
    ),
    pytest.param({"key": [1, "a", [2]], "value": {"nested": [1, None]}}, id="array-key-and-plain-value"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("record", _PLAYWRIGHT_WRITES)
async def test_import_accepts_every_record_shape_playwright_writes(
    client: AsyncClient, record: dict[str, Any]
) -> None:
    # given
    origin = _with_records(1, [record])

    # when
    with patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0):
        resp, mock_save = await _import_origin(client, origin)

    # then
    assert resp.status_code == 200
    assert mock_save.call_args.args[1]["origins"] == [origin]


_INDEX_SHAPES_PLAYWRIGHT_RESTORES: list[Any] = [
    pytest.param(
        [{"value": {"fbase_key": "a", "uid": True}}, {"value": {"fbase_key": "b", "uid": True}}],
        id="unique-index-values-that-are-no-keys",
    ),
    pytest.param(
        [{"value": {"fbase_key": "a", "uid": "u"}}, {"value": {"fbase_key": "b", "uid": "v"}}],
        id="unique-index-keys-that-differ",
    ),
    pytest.param(
        [{"valueEncoded": {"o": [{"k": "fbase_key", "v": "a"}, {"k": "uid", "v": "u"}], "id": 1}}],
        id="an-encoded-value-holding-its-in-line-key-and-a-unique-index-key",
    ),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("records", _INDEX_SHAPES_PLAYWRIGHT_RESTORES)
async def test_import_accepts_unique_index_values_no_rule_refuses(
    client: AsyncClient, records: list[dict[str, Any]]
) -> None:
    # given
    origin = _with_records(0, records)

    # when
    with patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0):
        resp, mock_save = await _import_origin(client, origin)

    # then
    assert resp.status_code == 200
    assert mock_save.call_args.args[1]["origins"] == [origin]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "address",
    ["https://www.example.net", "http://www.example.net:8080", "https://WWW.example.net:443"],
    ids=["https", "http-with-a-port", "upper-case-host-with-the-default-port"],
)
async def test_import_accepts_an_origin_of_scheme_host_and_port(client: AsyncClient, address: str) -> None:
    # given
    origin = _origin_of(address)

    # when
    with patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0):
        resp, _ = await _import_origin(client, origin)

    # then
    assert resp.status_code == 200


def _raw_payload(origin: dict[str, Any] | None = None, **cookie: Any) -> str:
    cookies = [{**_STORAGE["cookies"][0], **cookie}]
    state = {"cookies": cookies, "origins": [] if origin is None else [origin]}

    return json.dumps(_payload(storage_state=state))


_NON_FINITE_NUMBERS: list[Any] = [
    pytest.param(_raw_payload(expires=float("nan")), "expires", id="cookie-expires-nan"),
    pytest.param(
        _raw_payload(_with_records(1, [{"key": "k", "value": float("inf")}])), "value", id="value-infinity"
    ),
    pytest.param(
        _raw_payload(_with_records(1, [{"key": "k", "value": float("nan")}])), "value", id="value-nan"
    ),
    pytest.param(
        _raw_payload(_with_records(1, [{"key": "k", "value": {"nested": [1, float("nan")]}}])),
        "value",
        id="nested-value-nan",
    ),
    pytest.param(
        _raw_payload(_with_records(1, [{"key": float("-inf"), "value": 1}])), "key", id="key-minus-infinity"
    ),
    pytest.param(
        _raw_payload(_with_records(1, [{"keyEncoded": {"a": [1, float("inf")], "id": 1}, "value": 1}])),
        "keyEncoded",
        id="key-encoded-infinity",
    ),
    pytest.param(
        _raw_payload(_with_records(1, [{"key": "k", "valueEncoded": float("nan")}])),
        "valueEncoded",
        id="value-encoded-nan",
    ),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("body", "field"), _NON_FINITE_NUMBERS)
async def test_import_refuses_a_number_that_is_not_finite_anywhere_in_the_body(
    client: AsyncClient, body: str, field: str
) -> None:
    # given
    from src.reader.cloudflare.cookie_manager import cookie_manager

    await cookie_manager.save_storage_state(_URL, _STORED_LOGIN, _IMPORT_AGENT, "e2e", PRODUCED_BY_IMPORT)
    before = await _stored_record()

    # when
    resp = await client.post(
        "/api/v2/web/session/import", content=body, headers={"content-type": "application/json"}
    )

    # then
    assert resp.status_code == 400
    assert resp.json()["code"] == "validation"
    assert any(field in error["field"] for error in resp.json()["errors"])
    assert await _stored_record() == before


def _cookie_payload(**cookie: Any) -> dict[str, Any]:
    return _payload(storage_state={"cookies": [{**_STORAGE["cookies"][0], **cookie}], "origins": []})


_REFUSED_COOKIES: list[Any] = [
    pytest.param({"value": "a\r\nSet-Cookie: b=c"}, "value", id="value-with-a-line-break"),
    pytest.param({"value": "a;b"}, "value", id="value-with-a-semicolon"),
    pytest.param({"value": "a\tb"}, "value", id="value-with-a-tab"),
    pytest.param({"value": "a\x00b"}, "value", id="value-with-a-null-character"),
    pytest.param({"value": "a\x7fb"}, "value", id="value-with-a-delete-character"),
    pytest.param({"value": " ab"}, "value", id="value-starting-with-a-space"),
    pytest.param({"value": "ab "}, "value", id="value-ending-with-a-space"),
    pytest.param({"name": "a=b"}, "name", id="name-with-an-equals-sign"),
    pytest.param({"name": "a;b"}, "name", id="name-with-a-semicolon"),
    pytest.param({"name": "a\tb"}, "name", id="name-with-a-tab"),
    pytest.param({"name": "a\x7fb"}, "name", id="name-with-a-delete-character"),
    pytest.param({"name": " ab"}, "name", id="name-starting-with-a-space"),
    pytest.param({"name": "ab "}, "name", id="name-ending-with-a-space"),
    pytest.param({"domain": "www.example.net:65536"}, "domain", id="domain-with-a-port-above-65535"),
    pytest.param({"domain": ".example.net:443"}, "domain", id="domain-with-a-leading-dot-and-a-port"),
    pytest.param({"domain": "www example.net"}, "domain", id="domain-with-a-space"),
    pytest.param({"domain": "www..example.net"}, "domain", id="domain-with-an-empty-label"),
    pytest.param({"domain": "xn--a.example.net"}, "domain", id="domain-with-punycode-that-does-not-decode"),
    pytest.param(
        {"domain": "w\u00a0w.example.net"}, "domain", id="domain-with-a-character-that-maps-to-a-space"
    ),
    pytest.param(
        {"domain": "a\u05c8b.example.net"}, "domain", id="domain-with-a-code-point-python-3-12-does-not-know"
    ),
    pytest.param({"domain": "..example.net"}, "domain", id="domain-with-two-leading-dots"),
    pytest.param({"domain": "a" * 4988 + ".example.net"}, "domain", id="domain-of-5000-characters"),
    pytest.param({"domain": "a" * 64 + ".example.net"}, "domain", id="domain-with-a-label-of-64-characters"),
    pytest.param({"domain": ""}, "domain", id="empty-domain"),
    pytest.param({"path": "account"}, "path", id="path-without-a-leading-slash"),
    pytest.param({"path": ""}, "path", id="empty-path"),
    pytest.param({"path": "/a;b"}, "path", id="path-with-a-semicolon"),
    pytest.param({"path": "/a\r\nb"}, "path", id="path-with-a-line-break"),
    pytest.param({"path": "/a\x00b"}, "path", id="path-with-a-null-character"),
    pytest.param({"path": "/a "}, "path", id="path-ending-with-a-space"),
    pytest.param({"path": "/a\t"}, "path", id="path-ending-with-a-tab"),
    pytest.param({"expires": -5}, "expires", id="expires-below-minus-one"),
    pytest.param({"expires": 253_402_300_800}, "expires", id="expires-after-the-year-9999"),
    pytest.param({"name": "n", "value": "x" * 4096}, "value", id="name-and-value-over-4096-bytes"),
]


_REFUSED_COOKIE_COMBINATIONS: list[Any] = [
    pytest.param({"name": "", "value": ""}, id="empty-name-and-empty-value"),
    pytest.param({"name": "", "value": "__Host-x"}, id="empty-name-and-a-value-with-a-prefix"),
    pytest.param({"name": "__Secure-x", "secure": False}, id="secure-prefix-without-secure"),
    pytest.param({"name": "__SECURE-x", "secure": False}, id="secure-prefix-in-capitals-without-secure"),
    pytest.param({"name": "__Host-x"}, id="host-prefix-on-a-domain-cookie"),
    pytest.param(
        {"name": "__Host-x", "domain": "www.example.net", "path": "/a"},
        id="host-prefix-on-another-path",
    ),
    pytest.param(
        {"name": "__Host-x", "domain": "www.example.net", "secure": False},
        id="host-prefix-without-secure",
    ),
    pytest.param({"name": "__Http-x"}, id="http-prefix-without-http-only"),
    pytest.param({"name": "__Http-x", "httpOnly": True, "secure": False}, id="http-prefix-without-secure"),
    pytest.param(
        {"name": "__Host-Http-x", "domain": "www.example.net"},
        id="host-http-prefix-without-http-only",
    ),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("cookie", _REFUSED_COOKIE_COMBINATIONS)
async def test_import_refuses_a_cookie_whose_fields_together_chromium_cannot_restore(
    client: AsyncClient, cookie: dict[str, Any]
) -> None:
    # when
    fields = await _refused_import_keeps_the_stored_record(client, _cookie_payload(**cookie), "cookies")

    # then
    assert fields == ["storage_state.cookies.0"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("cookie", "field"), _REFUSED_COOKIES)
async def test_import_refuses_a_cookie_chromium_or_camoufox_cannot_restore(
    client: AsyncClient, cookie: dict[str, Any], field: str
) -> None:
    # when / then
    await _refused_import_keeps_the_stored_record(client, _cookie_payload(**cookie), field)


_ACCEPTED_COOKIES: list[Any] = [
    pytest.param({"value": '"quoted"'}, id="value-in-double-quotes"),
    pytest.param({"value": ""}, id="empty-value"),
    pytest.param({"value": "a=b/c+d"}, id="value-with-equals-slash-and-plus"),
    pytest.param({"value": "a b"}, id="value-with-a-space"),
    pytest.param({"value": "a,b"}, id="value-with-a-comma"),
    pytest.param({"value": "a\\b"}, id="value-with-a-backslash"),
    pytest.param({"value": 'a"b'}, id="value-with-a-quote-inside"),
    pytest.param({"value": "zażółć gęślą jaźń"}, id="value-not-ascii"),
    pytest.param({"name": "a b"}, id="name-with-a-space"),
    pytest.param({"name": "café"}, id="name-not-ascii"),
    pytest.param({"name": "żółw"}, id="name-beyond-latin-1"),
    pytest.param({"name": ""}, id="empty-name"),
    pytest.param({"name": "__Secure-x"}, id="secure-prefix-on-a-secure-cookie"),
    pytest.param({"name": "__Host-x", "domain": "www.example.net"}, id="host-prefix-on-a-host-cookie"),
    pytest.param({"name": "__Http-x", "httpOnly": True}, id="http-prefix-on-an-http-only-cookie"),
    pytest.param(
        {"name": "__Host-Http-x", "domain": "www.example.net", "httpOnly": True}, id="host-http-prefix"
    ),
    pytest.param({"name": "x__Host-y"}, id="prefix-text-inside-a-name"),
    pytest.param({"domain": "www.example.net"}, id="domain-without-a-leading-dot"),
    pytest.param({"domain": "a_b.example.net"}, id="domain-with-an-underscore"),
    pytest.param({"domain": "www.example.net:443"}, id="domain-with-a-port"),
    pytest.param({"domain": "www.example.net."}, id="domain-with-a-trailing-dot"),
    pytest.param({"domain": ".example.net."}, id="domain-with-a-leading-and-a-trailing-dot"),
    pytest.param({"domain": "*.example.net"}, id="domain-with-a-wildcard-label"),
    pytest.param({"domain": "WWW.EXAMPLE.NET"}, id="domain-in-capitals"),
    pytest.param({"domain": "\u017c\u00f3\u0142w.example.net"}, id="domain-not-ascii"),
    pytest.param({"domain": "xn--9ca.example.net"}, id="domain-in-punycode"),
    pytest.param({"domain": "a" * 63 + ".example.net"}, id="domain-with-a-label-of-63-characters"),
    pytest.param({"path": "/a b"}, id="path-with-a-space"),
    pytest.param({"path": "/a\tb"}, id="path-with-a-tab-inside"),
    pytest.param({"path": "/a\x01\x7fb"}, id="path-with-other-control-characters-inside"),
    pytest.param({"expires": 0}, id="expires-zero"),
    pytest.param({"expires": 1_893_456_000.5}, id="expires-with-a-fraction"),
    pytest.param({"expires": 253_402_300_799}, id="expires-at-the-end-of-the-year-9999"),
    pytest.param({"name": "n", "value": "x" * 4095}, id="name-and-value-of-4096-bytes"),
]


_STORED_DOMAINS = {
    "www.example.net:443": "www.example.net",
    "www.example.net.": "www.example.net",
    ".example.net.": ".example.net",
    "WWW.EXAMPLE.NET": "www.example.net",
    "\u017c\u00f3\u0142w.example.net": "xn--w-uga1v8h.example.net",
}


@pytest.mark.asyncio
@pytest.mark.parametrize("cookie", _ACCEPTED_COOKIES)
async def test_import_accepts_a_cookie_both_browsers_restore(
    client: AsyncClient, cookie: dict[str, Any]
) -> None:
    # when
    with patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0):
        resp = await client.post("/api/v2/web/session/import", json=_cookie_payload(**cookie))

    # then
    assert resp.status_code == 200
    record = await _stored_record()
    assert record is not None
    stored = record["auth"]["storage_state"]["cookies"]
    domain = cookie.get("domain", ".example.net")
    assert [(item["name"], item["value"], item["domain"]) for item in stored] == [
        (
            cookie.get("name", "sessionid"),
            cookie.get("value", "canary-auth-1"),
            _STORED_DOMAINS.get(domain, domain),
        )
    ]


def _local_storage_origin(*items: tuple[str, str]) -> dict[str, Any]:
    return {
        "origin": "https://www.example.net",
        "localStorage": [{"name": name, "value": value} for name, value in items],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "origin",
    [
        _local_storage_origin(("k", "x" * LOCAL_STORAGE_MAX_UNITS_PER_ORIGIN)),
        _local_storage_origin(
            ("a", "x" * (LOCAL_STORAGE_MAX_UNITS_PER_ORIGIN // 2)),
            ("b", "x" * (LOCAL_STORAGE_MAX_UNITS_PER_ORIGIN // 2)),
        ),
        _local_storage_origin(("k", "\U0001f600" * (LOCAL_STORAGE_MAX_UNITS_PER_ORIGIN // 2))),
    ],
    ids=["one-item-over-the-limit", "two-items-over-the-limit-together", "characters-of-two-utf-16-units"],
)
async def test_import_refuses_an_origin_over_the_local_storage_limit(
    client: AsyncClient, origin: dict[str, Any]
) -> None:
    # given
    payload = _payload(storage_state={"cookies": _STORAGE["cookies"], "origins": [origin]})

    # when / then
    await _refused_import_keeps_the_stored_record(client, payload, "localStorage")


@pytest.mark.asyncio
async def test_import_accepts_an_origin_at_the_local_storage_limit(client: AsyncClient) -> None:
    # given
    origin = _local_storage_origin(("k", "x" * (LOCAL_STORAGE_MAX_UNITS_PER_ORIGIN - 1)))

    # when
    with patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0):
        resp, mock_save = await _import_origin(client, origin)

    # then
    assert resp.status_code == 200
    assert mock_save.call_args.args[1]["origins"] == [origin]


_ATTACK_HOST = "xn--a-" + "b" * 200_000
_ONE_SECOND = 1.0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "field"),
    [
        pytest.param(_cookie_payload(domain=_ATTACK_HOST), "domain", id="cookie-domain"),
        pytest.param(
            _payload(storage_state={"cookies": [], "origins": [_origin_of(f"https://{_ATTACK_HOST}")]}),
            "origin",
            id="origin-host",
        ),
    ],
)
async def test_import_refuses_a_host_of_200000_characters_within_one_second(
    client: AsyncClient, payload: dict[str, Any], field: str
) -> None:
    # given
    started = time.perf_counter()

    # when
    fields = await _refused_import_keeps_the_stored_record(client, payload, field)

    # then
    assert time.perf_counter() - started < _ONE_SECOND
    assert all(field in name for name in fields)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("origin", "field"),
    [
        pytest.param(
            _with_records(1, [{"keyEncoded": doubling_encoded_array(40), "value": "v"}]),
            "keyEncoded",
            id="key-encoded-of-40-doubling-levels",
        ),
        pytest.param(
            _with_records(0, [{"valueEncoded": value_holding("fbase_key", doubling_encoded_array(40))}]),
            "records",
            id="value-encoded-of-40-doubling-levels-at-the-store-key-path",
        ),
        pytest.param(
            _with_records(0, [{"valueEncoded": value_referencing_a_chain("fbase_key", 3000)}]),
            "records",
            id="value-encoded-nesting-3000-levels-through-references-at-the-store-key-path",
        ),
    ],
)
async def test_import_refuses_a_key_that_reaches_one_array_twice_or_too_deep_within_one_second(
    client: AsyncClient, origin: dict[str, Any], field: str
) -> None:
    # given
    payload = _payload(storage_state={"cookies": _STORAGE["cookies"], "origins": [origin]})
    started = time.perf_counter()

    # when
    fields = await _refused_import_keeps_the_stored_record(client, payload, field)

    # then
    assert time.perf_counter() - started < _ONE_SECOND
    assert all(field in name for name in fields)


@pytest.mark.asyncio
async def test_a_capture_of_the_canonical_host_replaces_an_imported_login_written_another_way(
    client: AsyncClient,
) -> None:
    # given
    from src.reader.cloudflare.cookie_manager import cookie_manager

    imported = {"name": "sessionid", "value": "stale-import", "domain": "example.com.", "path": "/"}
    payload = _payload(url="https://example.com/", storage_state={"cookies": [imported], "origins": []})
    with patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0):
        assert (await client.post("/api/v2/web/session/import", json=payload)).status_code == 200
    captured = {"name": "sessionid", "value": "fresh-capture", "domain": "example.com", "path": "/"}

    # when
    await cookie_manager.save_storage_state(
        "https://example.com/",
        {"cookies": [captured], "origins": []},
        _IMPORT_AGENT,
        "e2e",
        PRODUCED_BY_NOVNC,
    )

    # then
    replay = await cookie_manager.get_replay("https://example.com/", "e2e", family=BrowserFamily.CHROMIUM)
    assert cookie_values(replay.cookies) == {"sessionid": "fresh-capture"}


def _nested_value_encoded(levels: int) -> str:
    return '{"a": [' * levels + "1" + "]" + ', "id": 1}]' * (levels - 1) + ', "id": 1}'


@pytest.mark.asyncio
@pytest.mark.parametrize("levels", [900, 5000])
async def test_import_refuses_a_value_encoded_nested_too_deep(client: AsyncClient, levels: int) -> None:
    # given
    from src.reader.cloudflare.cookie_manager import cookie_manager

    origin = _with_records(1, [{"key": "k", "valueEncoded": "PLACEHOLDER"}])
    body = _raw_payload(origin).replace('"PLACEHOLDER"', _nested_value_encoded(levels))
    await cookie_manager.save_storage_state(_URL, _STORED_LOGIN, _IMPORT_AGENT, "e2e", PRODUCED_BY_IMPORT)
    before = await _stored_record()

    # when
    resp = await client.post(
        "/api/v2/web/session/import", content=body, headers={"content-type": "application/json"}
    )

    # then
    assert resp.status_code == 400
    assert await _stored_record() == before


def _nested_value(depth: int) -> Any:
    value: Any = 1
    for _ in range(depth):
        value = {"a": value}

    return value


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("record", "field"),
    [
        pytest.param({"key": "k", "value": _nested_value(201)}, "value", id="value"),
        pytest.param(
            {"key": "k", "valueEncoded": json.loads(_nested_value_encoded(101))},
            "valueEncoded",
            id="value-encoded",
        ),
        pytest.param({"key": json.loads("[" * 201 + '"k"' + "]" * 201), "value": 1}, "key", id="key"),
    ],
)
async def test_import_refuses_a_record_nested_deeper_than_the_limit_at_its_field(
    client: AsyncClient, record: dict[str, Any], field: str
) -> None:
    # given
    payload = _payload(storage_state={"cookies": [], "origins": [_with_records(1, [record])]})

    # when
    fields = await _refused_import_keeps_the_stored_record(client, payload, field)

    # then
    assert [name.rsplit(".", 1)[-1] for name in fields] == [field]


_KEY_PARTS_AND_ITEMS = 200_000
_TEN_SECONDS = 10.0


def _every_key_part_reaching_one_large_array(store: dict[str, Any]) -> None:
    store.pop("keyPath")
    store["keyPathArray"] = ["a"] * _KEY_PARTS_AND_ITEMS
    store["indexes"] = []
    store["records"] = [{"value": {"a": list(range(_KEY_PARTS_AND_ITEMS))}}]


@pytest.mark.asyncio
async def test_import_refuses_a_key_of_200000_parts_that_each_reach_one_200000_item_array_within_ten_seconds(
    client: AsyncClient,
) -> None:
    # given
    origin = _with_store(0, _every_key_part_reaching_one_large_array)
    payload = _payload(storage_state={"cookies": _STORAGE["cookies"], "origins": [origin]})
    started = time.perf_counter()

    # when
    fields = await _refused_import_keeps_the_stored_record(client, payload, "records")

    # then
    assert time.perf_counter() - started < _TEN_SECONDS
    assert all("records" in name for name in fields)


@pytest.mark.asyncio
async def test_an_import_for_a_unicode_address_is_replayed_for_its_ascii_name(client: AsyncClient) -> None:
    # given
    from src.reader.cloudflare.cookie_manager import cookie_manager

    cookie = {"name": "sessionid", "value": "unicode-login", "domain": "xn--9ca.com", "path": "/"}
    payload = _payload(url="https://é.com/", storage_state={"cookies": [cookie], "origins": []})

    # when
    with patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0):
        response = await client.post("/api/v2/web/session/import", json=payload)

    # then
    assert response.status_code == 200
    replay = await cookie_manager.get_replay("https://xn--9ca.com/", "e2e", family=BrowserFamily.CHROMIUM)
    assert cookie_values(replay.cookies) == {"sessionid": "unicode-login"}
