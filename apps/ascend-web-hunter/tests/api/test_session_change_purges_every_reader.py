"""A session import or clear on one surface drops the cached reads of the site in every reader of the process,
the other surface's included, even when the purge message to the other containers cannot be published, and
a read after an import never answers with the page of the login it replaced."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from src.api.mcp import mcp_server
from src.api.rest import rest_endpoints
from src.reader.cloudflare.cookie_manager import cookie_manager
from src.reader.web_reader import WebReader, _cache_key

_URL = "https://app.example.com/inbox"
_SITE = "example.com"
_SECRET = "redis://:hunter2@redis.internal:6379"


def _login(account: str) -> dict[str, Any]:
    return {
        "cookies": [
            {
                "name": "session",
                "value": account,
                "domain": f".{_SITE}",
                "path": "/",
                "expires": -1,
                "httpOnly": False,
                "secure": True,
                "sameSite": "Lax",
            }
        ],
        "origins": [],
    }


@contextmanager
def _publish_fails() -> Iterator[None]:
    failing = AsyncMock(side_effect=ConnectionError(f"lost {_SECRET}"))
    with patch.object(cookie_manager.redis_client, "publish", new=failing):
        yield


@contextmanager
def _reads_as(reader: WebReader, page: str) -> Iterator[None]:
    async def execute(name: str, _strategy: Any, _url: str, **_kwargs: Any) -> dict[str, Any]:
        return {"content": page, "status": "success", "mode": name}

    with patch.object(reader, "_execute_strategy", side_effect=execute):
        yield


def _seed(reader: WebReader) -> None:
    reader._cache_put(
        _cache_key(_URL, False, False, None, "text"), {"content": "cached", "status": "success"}
    )


async def _rest_import(client: AsyncClient) -> None:
    payload = {"url": _URL, "storage_state": _login("bob"), "user_agent": "Mozilla/5.0 Chrome/148.0.0.0"}
    response = await client.post("/api/v2/web/session/import", json=payload)
    assert response.status_code == 200


async def _rest_clear(client: AsyncClient) -> None:
    response = await client.post("/api/v2/web/session/clear", json={"url": _URL})
    assert response.status_code == 200


async def _mcp_clear(_client: AsyncClient) -> None:
    await mcp_server.session_clear(_URL)


async def test_a_rest_import_whose_purge_message_failed_never_lets_the_mcp_reader_answer_the_old_login(
    client: AsyncClient,
) -> None:
    # given
    await cookie_manager.import_login(_URL, _login("alice"), "ua", None)
    with _reads_as(mcp_server.web_reader, "inbox of alice"):
        await mcp_server.web_reader.read(_URL)

    # when
    with _publish_fails():
        await _rest_import(client)
    with _reads_as(mcp_server.web_reader, "inbox of bob"):
        answer = await mcp_server.web_reader.read(_URL)

    # then
    assert answer["content"] == "inbox of bob"


@pytest.mark.parametrize(
    ("change", "other"),
    [
        (_rest_import, mcp_server.web_reader),
        (_rest_clear, mcp_server.web_reader),
        (_mcp_clear, rest_endpoints.web_reader),
    ],
    ids=["rest-import", "rest-clear", "mcp-clear"],
)
async def test_a_session_change_whose_purge_message_failed_empties_the_other_surface_reader(
    client: AsyncClient, change: Callable[[AsyncClient], Any], other: WebReader
) -> None:
    # given
    _seed(other)

    # when
    with _publish_fails():
        await change(client)

    # then
    assert other._memory_cache == {}
