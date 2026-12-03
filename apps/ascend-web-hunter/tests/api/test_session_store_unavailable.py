"""A session import or clear that stored or deleted nothing because Redis failed answers 503
`storage_unavailable` on REST and the `storage_unavailable: ` tool error on MCP, and purges no read cache. A
session status or establish whose read of the session store fails answers the same, never `none`, and an
establish then opens no window."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastmcp.exceptions import ToolError
from httpx import AsyncClient

from src.api.mcp.mcp_server import session_clear, session_establish, session_status
from src.reader.cloudflare.cookie_manager import cookie_manager
from src.reader.strategies.novnc_strategy import NoVNCStrategy

_URL = "https://www.example.net/page"
_SECRET = "redis://:hunter2@redis.internal:6379"
_STORAGE_STATE = {
    "cookies": [
        {
            "name": "sessionid",
            "value": "login",
            "domain": ".example.net",
            "path": "/",
            "expires": -1,
            "httpOnly": False,
            "secure": True,
            "sameSite": "Lax",
        }
    ],
    "origins": [],
}
_DETAIL = "The session store could not be reached."


@contextmanager
def _redis_fails(call: str) -> Iterator[None]:
    client = cookie_manager.redis_client
    assert client is not None
    with patch.object(client, call, new=AsyncMock(side_effect=ConnectionError(f"lost {_SECRET}"))):
        yield


@contextmanager
def _purges() -> Iterator[tuple[Any, Any]]:
    with (
        patch("src.api.rest.rest_endpoints.web_reader.clear_cache_for_domain", return_value=0) as rest_purge,
        patch("src.api.mcp.mcp_server.web_reader.clear_cache_for_domain", return_value=0) as mcp_purge,
        patch("src.api.rest.rest_endpoints.publish_purge", new=AsyncMock()) as rest_publish,
        patch("src.api.mcp.mcp_server.publish_purge", new=AsyncMock()) as mcp_publish,
    ):
        yield (rest_purge, rest_publish), (mcp_purge, mcp_publish)


def _assert_storage_unavailable(status: int, body: dict[str, Any], instance: str) -> None:
    assert status == 503
    assert body["code"] == "storage_unavailable"
    assert body["status"] == 503
    assert body["detail"] == _DETAIL
    assert body["instance"] == instance
    assert "hunter2" not in str(body)


@pytest.mark.parametrize("failing_call", ["get", "eval"])
async def test_an_import_redis_could_not_store_answers_503_and_purges_no_read_cache(
    client: AsyncClient, failing_call: str
) -> None:
    # given
    payload = {"url": _URL, "storage_state": _STORAGE_STATE, "user_agent": "Mozilla/5.0 Chrome/148.0.0.0"}

    # when
    with _purges() as ((purge, publish), _), _redis_fails(failing_call):
        response = await client.post("/api/v2/web/session/import", json=payload)

    # then
    _assert_storage_unavailable(response.status_code, response.json(), "/api/v2/web/session/import")
    purge.assert_not_called()
    publish.assert_not_awaited()


async def test_a_clear_redis_could_not_delete_answers_503_and_purges_no_read_cache(
    client: AsyncClient,
) -> None:
    # when
    with (
        _purges() as ((purge, publish), _),
        _redis_fails("delete"),
    ):
        response = await client.post("/api/v2/web/session/clear", json={"url": _URL})

    # then
    _assert_storage_unavailable(response.status_code, response.json(), "/api/v2/web/session/clear")
    purge.assert_not_called()
    publish.assert_not_awaited()


async def test_an_mcp_clear_redis_could_not_delete_is_the_storage_unavailable_tool_error() -> None:
    # when
    with (
        _purges() as (_, (purge, publish)),
        _redis_fails("delete"),
        pytest.raises(ToolError) as raised,
    ):
        await session_clear(_URL)

    # then
    assert str(raised.value) == f"storage_unavailable: {_DETAIL}"
    purge.assert_not_called()
    publish.assert_not_awaited()


async def test_a_status_redis_could_not_read_answers_503_storage_unavailable(client: AsyncClient) -> None:
    # when
    with _redis_fails("get"):
        response = await client.post("/api/v2/web/session/status", json={"url": _URL})

    # then
    _assert_storage_unavailable(response.status_code, response.json(), "/api/v2/web/session/status")


async def test_an_mcp_status_redis_could_not_read_is_the_storage_unavailable_tool_error() -> None:
    # when
    with _redis_fails("get"), pytest.raises(ToolError) as raised:
        await session_status(_URL)

    # then
    assert str(raised.value) == f"storage_unavailable: {_DETAIL}"


async def test_an_establish_redis_could_not_read_answers_503_and_opens_no_window(client: AsyncClient) -> None:
    # when
    with (
        patch("src.api.rest.rest_endpoints.check_fetch_uri", return_value=True),
        patch.object(NoVNCStrategy, "get_html", new=AsyncMock()) as window,
        _redis_fails("get"),
    ):
        response = await client.post("/api/v2/web/session/establish", json={"url": _URL})

    # then
    _assert_storage_unavailable(response.status_code, response.json(), "/api/v2/web/session/establish")
    window.assert_not_awaited()


async def test_an_mcp_establish_redis_could_not_read_is_the_storage_unavailable_tool_error() -> None:
    # when
    with (
        patch("src.api.mcp.mcp_server.check_fetch_uri", return_value=True),
        patch.object(NoVNCStrategy, "get_html", new=AsyncMock()) as window,
        _redis_fails("get"),
        pytest.raises(ToolError) as raised,
    ):
        await session_establish(_URL)

    # then
    assert str(raised.value) == f"storage_unavailable: {_DETAIL}"
    window.assert_not_awaited()
