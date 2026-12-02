from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from src.api.exceptions import SessionStoreUnavailableError
from src.config.config import settings
from src.reader.cloudflare.cookie_manager import CookieManager, belongs_to_site


def _cookie_values(state: dict[str, Any]) -> dict[str, str]:
    return {cookie["name"]: cookie["value"] for cookie in state["cookies"]}


def _fresh_manager() -> CookieManager:
    CookieManager._instance = None
    manager = CookieManager()
    manager._memory_store = {}
    manager.redis_client = None

    return manager


def _current_instance() -> CookieManager | None:
    return CookieManager._instance


@pytest.mark.asyncio
async def test_cookie_manager_save_and_get_via_memory() -> None:
    # given
    manager = _fresh_manager()
    url = "https://www.linkedin.com/jobs"
    await manager.save_session_data(url, {"cf_clearance": "abc"}, "UA")

    # when
    data = await manager.get_storage_state("https://login.linkedin.com/uas")

    # then
    assert data is not None
    assert _cookie_values(data)["cf_clearance"] == "abc"


@pytest.mark.asyncio
async def test_apex_extraction_treats_cctlds_separately() -> None:
    # given
    manager = _fresh_manager()
    await manager.save_session_data("https://attacker.co.uk/path", {"k": "atk"}, "UA")
    await manager.save_session_data("https://victim.co.uk/path", {"k": "vct"}, "UA")

    victim = await manager.get_storage_state("https://victim.co.uk/x")

    # when
    attacker = await manager.get_storage_state("https://attacker.co.uk/x")

    # then
    assert victim is not None
    assert attacker is not None
    assert _cookie_values(victim)["k"] == "vct"
    assert _cookie_values(attacker)["k"] == "atk"


@pytest.mark.asyncio
async def test_get_domain_strips_subdomain_and_port() -> None:
    # given
    manager = _fresh_manager()
    await manager.save_session_data("https://www.example.com:8443/path", {"k": "v"}, "UA")

    # when
    data = await manager.get_storage_state("https://api.example.com/x")

    # then
    assert data is not None
    assert _cookie_values(data)["k"] == "v"


@pytest.mark.asyncio
async def test_redis_get_returns_parsed_payload() -> None:
    # given
    manager = _fresh_manager()
    mock_redis = AsyncMock()
    # New record format: auth/waf sub-records
    import json
    import time

    record = {
        "auth": {
            "storage_state": {
                "cookies": [{"name": "cf_clearance", "value": "z", "domain": "example.com", "path": "/"}],
                "origins": [],
            },
            "user_agent": "UA",
            "saved_at": time.time(),
        }
    }
    mock_redis.get = AsyncMock(return_value=json.dumps(record))
    manager.redis_client = mock_redis

    # when
    data = await manager.get_storage_state("https://example.com")

    # then
    assert data is not None
    assert _cookie_values(data)["cf_clearance"] == "z"


@pytest.mark.asyncio
async def test_a_redis_miss_answers_no_session_while_memory_holds_one() -> None:
    # given
    manager = _fresh_manager()
    mock_redis = AsyncMock()
    mock_redis.get = AsyncMock(return_value=None)
    manager.redis_client = mock_redis

    import time

    manager._memory_store["example.com:default"] = {
        "auth": {
            "storage_state": {
                "cookies": [{"name": "k", "value": "m", "domain": "example.com", "path": "/"}],
                "origins": [],
            },
            "user_agent": "UA",
            "saved_at": time.time(),
        }
    }

    # when
    data = await manager.get_storage_state("https://example.com")

    # then
    assert data is None


@pytest.mark.asyncio
async def test_a_redis_read_error_answers_no_session_while_memory_holds_one() -> None:
    # given
    manager = _fresh_manager()
    mock_redis = AsyncMock()
    mock_redis.get = AsyncMock(side_effect=RuntimeError("down"))
    manager.redis_client = mock_redis

    import time

    manager._memory_store["example.com:default"] = {
        "auth": {
            "storage_state": {
                "cookies": [{"name": "k", "value": "m", "domain": "example.com", "path": "/"}],
                "origins": [],
            },
            "user_agent": "UA",
            "saved_at": time.time(),
        }
    }

    # when
    data = await manager.get_storage_state("https://example.com")

    # then
    assert data is None


@pytest.mark.asyncio
async def test_save_via_redis_success() -> None:
    # given
    manager = _fresh_manager()
    mock_redis = AsyncMock()
    mock_redis.get = AsyncMock(return_value=None)
    mock_redis.eval = AsyncMock(return_value=1)
    manager.redis_client = mock_redis

    # when
    await manager.save_session_data("https://example.com", {"k": "v"}, "UA")

    # then
    mock_redis.eval.assert_awaited_once()
    assert mock_redis.eval.await_args.args[-1] == settings.SESSION_AUTH_TTL_SECONDS


@pytest.mark.asyncio
async def test_a_redis_save_error_writes_nothing_to_memory() -> None:
    # given
    manager = _fresh_manager()
    mock_redis = AsyncMock()
    mock_redis.get = AsyncMock(return_value=None)
    mock_redis.eval = AsyncMock(side_effect=RuntimeError("down"))
    manager.redis_client = mock_redis

    # when
    await manager.save_session_data("https://example.com", {"k": "v"}, "UA")

    # then
    assert manager._memory_store == {}


@pytest.mark.asyncio
async def test_init_with_no_redis_url_leaves_client_none() -> None:
    # given
    CookieManager._instance = None

    # when
    with patch("src.reader.cloudflare.cookie_manager.settings.REDIS_URL", ""):
        manager = CookieManager()

    # then
    assert manager.redis_client is None


@pytest.mark.asyncio
async def test_init_with_a_redis_url_that_cannot_be_used_refuses_to_start() -> None:
    # given
    CookieManager._instance = None

    # when
    with (
        patch("src.reader.cloudflare.cookie_manager.settings.REDIS_URL", "redis://localhost:6379"),
        patch(
            "src.reader.cloudflare.cookie_manager.redis_from_url",
            side_effect=RuntimeError("REDIS_URL is not a Redis URL: ValueError"),
        ),
        pytest.raises(RuntimeError, match="REDIS_URL is not a Redis URL"),
    ):
        CookieManager()

    # then
    refused = _current_instance()
    assert refused is not None
    assert refused._initialized is False


@pytest.mark.asyncio
async def test_init_reentry_returns_existing_singleton() -> None:
    # when
    manager_a = _fresh_manager()

    # then
    manager_b = CookieManager()
    assert manager_a is manager_b


@pytest.mark.asyncio
async def test_get_domain_handles_bare_host_without_scheme() -> None:
    # given
    import time

    manager = _fresh_manager()
    manager._memory_store["example.com:default"] = {
        "auth": {
            "storage_state": {
                "cookies": [{"name": "k", "value": "v", "domain": "example.com", "path": "/"}],
                "origins": [],
            },
            "user_agent": "UA",
            "saved_at": time.time(),
        }
    }

    # when
    data = await manager.get_storage_state("example.com/path")

    # then
    assert data is not None
    assert _cookie_values(data)["k"] == "v"


@pytest.mark.asyncio
async def test_get_domain_returns_empty_for_empty_url() -> None:
    # given
    import time

    manager = _fresh_manager()
    manager._memory_store[":default"] = {
        "auth": {
            "storage_state": {
                "cookies": [{"name": "k", "value": "v", "domain": "", "path": "/"}],
                "origins": [],
            },
            "user_agent": "UA",
            "saved_at": time.time(),
        }
    }

    # when
    data = await manager.get_storage_state("")

    # then
    assert data is not None
    assert _cookie_values(data)["k"] == "v"


@pytest.mark.asyncio
async def test_get_domain_returns_host_when_no_psl_suffix() -> None:
    """tldextract cannot recognise non-PSL hosts (intranet, localhost). The fallback
    is to keep the host as-is so internal addresses still get a unique key."""
    # given
    import time

    manager = _fresh_manager()
    manager._memory_store["intranet-host:default"] = {
        "auth": {
            "storage_state": {
                "cookies": [{"name": "k", "value": "v", "domain": "intranet-host", "path": "/"}],
                "origins": [],
            },
            "user_agent": "UA",
            "saved_at": time.time(),
        }
    }

    # when
    data = await manager.get_storage_state("http://intranet-host/path")

    # then
    assert data is not None
    assert _cookie_values(data)["k"] == "v"


@pytest.mark.asyncio
async def test_clear_session_removes_memory_record_and_reports_existed() -> None:
    # given
    manager = _fresh_manager()
    await manager.save_session_data("https://example.com", {"k": "v"}, "UA")

    # when
    existed = await manager.clear_session("https://example.com")

    # then
    assert existed is True
    assert manager._memory_store.get("example.com:default") is None
    data = await manager.get_storage_state("https://example.com")
    assert data is None


@pytest.mark.asyncio
async def test_clear_session_is_idempotent_when_nothing_stored() -> None:
    # given
    manager = _fresh_manager()

    # when
    existed = await manager.clear_session("https://never-stored.example.com")

    # then
    assert existed is False


@pytest.mark.asyncio
async def test_clear_session_deletes_via_redis() -> None:
    # given
    manager = _fresh_manager()
    mock_redis = AsyncMock()
    mock_redis.delete = AsyncMock(return_value=1)
    manager.redis_client = mock_redis

    # when
    existed = await manager.clear_session("https://example.com")

    # then
    assert existed is True
    mock_redis.delete.assert_awaited_once_with("session:example.com:default")


@pytest.mark.asyncio
async def test_a_redis_clear_error_is_refused_as_an_unavailable_session_store() -> None:
    # given
    manager = _fresh_manager()
    await manager.save_session_data("https://example.com", {"k": "v"}, "UA")
    mock_redis = AsyncMock()
    mock_redis.delete = AsyncMock(side_effect=RuntimeError("down"))
    manager.redis_client = mock_redis

    # when
    with pytest.raises(SessionStoreUnavailableError):
        await manager.clear_session("https://example.com")

    # then
    mock_redis.delete.assert_awaited_once_with("session:example.com:default")


@pytest.mark.asyncio
async def test_schemeless_url_resolves_to_same_apex_as_scheme_qualified() -> None:
    """Security: `evil.com/path` (no scheme) must produce the same key as
    `https://evil.com/path` - otherwise an attacker can poison a parallel bucket
    with a literal `evil.com/path` key that the legitimate `evil.com` lookup
    will never read back, creating a confused-deputy."""
    # given
    manager = _fresh_manager()
    await manager.save_session_data("https://evil.com/path", {"k": "v"}, "UA")

    # when
    data = await manager.get_storage_state("evil.com/other")

    # then
    assert data is not None
    assert _cookie_values(data)["k"] == "v"


@pytest.mark.asyncio
async def test_a_session_address_whose_user_info_looks_like_a_port_is_keyed_by_its_real_host() -> None:
    # given
    manager = _fresh_manager()
    mock_redis = AsyncMock()
    mock_redis.delete = AsyncMock(return_value=1)
    manager.redis_client = mock_redis

    # when
    await manager.clear_session("https://x.com:443@y.com/")

    # then
    assert CookieManager.registrable_domain("https://x.com:443@y.com/") == "y.com"
    mock_redis.delete.assert_awaited_once_with("session:y.com:default")


@pytest.mark.parametrize(
    ("address", "domain"),
    [
        ("https://WWW.Example.COM:8443/path", "example.com"),
        ("www.shop-site.com", "shop-site.com"),
        ("example.com:8080/path", "example.com"),
        ("", ""),
        ("/relative/path", ""),
    ],
)
def test_registrable_domain_reads_the_host_of_full_and_bare_addresses(address: str, domain: str) -> None:
    # when / then
    assert CookieManager.registrable_domain(address) == domain


@pytest.mark.parametrize(
    ("address", "site"),
    [
        pytest.param("app.example.com:443", "example.com", id="cookie-domain-with-a-port"),
        pytest.param("example.com.", "example.com", id="cookie-domain-with-a-trailing-dot"),
        pytest.param("\u00e9.com", "xn--9ca.com", id="unicode-cookie-domain-of-a-punycode-site"),
        pytest.param(".www.example.com", "example.com", id="cookie-domain-with-a-leading-dot"),
        pytest.param("https://www.example.com/a", "example.com", id="origin-address"),
    ],
)
def test_an_address_whose_stored_host_is_on_the_site_belongs_to_it(address: str, site: str) -> None:
    # when / then
    assert belongs_to_site(address, site) is True


@pytest.mark.parametrize(
    ("address", "site"),
    [
        pytest.param("app.example.org:443", "example.com", id="other-site-with-a-port"),
        pytest.param("example.com", "", id="no-site"),
        pytest.param(
            "https://xn--a-" + "b" * 1000 + ".example.com",
            "example.com",
            id="origin-with-a-label-no-host-can-have",
        ),
        pytest.param(
            "https://www.xn--a-" + "b" * 1000 + ".example.com/frame",
            "example.com",
            id="frame-with-a-long-punycode-label",
        ),
    ],
)
def test_an_address_of_another_site_does_not_belong_to_it(address: str, site: str) -> None:
    # when / then
    assert belongs_to_site(address, site) is False
