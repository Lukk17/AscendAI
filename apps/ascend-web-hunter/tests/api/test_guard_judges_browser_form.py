"""Every surface judges an address in the form a browser reaches and hands that form on."""

from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
import redis.asyncio as redis
from ascend_python_common.uri_guard import UnsafeUriError
from fastmcp.exceptions import ToolError
from httpx import ASGITransport, AsyncClient
from limits.storage import MemoryStorage

from src import main as main_module
from src.api.mcp import mcp_server
from src.api.mcp.mcp_server import (
    crawl_submit,
    session_clear,
    session_establish,
    session_status,
    web_download_file,
    web_read,
)
from src.api.rest import download_endpoints
from src.config.config import settings
from src.download.download_store import DownloadStore
from src.download.downloader import Downloader
from src.download.service import DownloadService
from src.main import create_app
from src.session.session_manager import session_manager
from tests.api.rest.test_session_import import _URL as _SESSION_URL
from tests.api.rest.test_session_import import _payload
from tests.download.conftest import FakeClock, MemoryObjectStore

_UNICODE = "https://faß.de/page"
_REACHED = "https://xn--fa-hia.de/page"
_NO_BROWSER_FORM = "https://\u0378.com/page"
_NO_BROWSER_FORMS = (
    pytest.param(_NO_BROWSER_FORM, id="a-unicode-name"),
    pytest.param("https://%65vil.example/page", id="a-percent-encoded-name"),
    pytest.param("https://127.0.0.1\\.evil.example/page", id="a-backslash-in-the-name"),
    pytest.param("https://foo.123/page", id="a-name-ending-in-a-number"),
)

_REST_GUARD = "src.api.rest.rest_endpoints.check_fetch_uri"
_MCP_GUARD = "src.api.mcp.mcp_server.check_fetch_uri"
_CRAWL_GUARD = "src.crawl.job_service.check_fetch_uri"
_DOWNLOAD_GUARD = "src.download.downloader.check_fetch_uri"

_REST_READ_ROUTES = ("/api/v2/web/read", "/api/v2/web/session/establish")
_REST_URL_ROUTES = (*_REST_READ_ROUTES, "/api/v2/web/session/clear")

_MCP_GUARDED_TOOLS: tuple[Callable[..., Any], ...] = (web_read, session_establish)
_MCP_URL_TOOLS: tuple[Callable[..., Any], ...] = (*_MCP_GUARDED_TOOLS, session_status, session_clear)


class _RefusingGuard:
    def __init__(self) -> None:
        self.judged: list[str] = []

    async def __call__(self, url: str, _policy: object) -> None:
        self.judged.append(url)
        raise UnsafeUriError("refused")


@pytest.fixture
def downloads_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ASCEND_MODULES", ("web-download",))


@pytest.fixture
def real_downloader(monkeypatch: pytest.MonkeyPatch) -> None:
    store = DownloadStore(
        MemoryObjectStore(),
        redis.Redis.from_url(settings.REDIS_URL.get_secret_value(), decode_responses=True),
        FakeClock(datetime(2026, 11, 27, 9, 0, 0, tzinfo=UTC)),
    )
    service = DownloadService(store, Downloader(store, MagicMock(), AsyncMock()))
    monkeypatch.setattr(download_endpoints, "download_service", service)
    monkeypatch.setattr(mcp_server, "download_service", service)


@pytest_asyncio.fixture
async def download_api(
    downloads_on: None, real_downloader: None, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    fresh = MemoryStorage()
    monkeypatch.setattr(download_endpoints.limiter, "_storage", fresh)
    monkeypatch.setattr(download_endpoints.limiter._limiter, "storage", fresh)
    monkeypatch.setattr(main_module, "register_download_tools", MagicMock())
    transport = ASGITransport(app=create_app(), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest.mark.asyncio
@pytest.mark.parametrize("route", _REST_READ_ROUTES)
async def test_a_rest_address_is_judged_in_the_form_a_browser_reaches(
    client: AsyncClient, route: str
) -> None:
    # given
    guard = _RefusingGuard()

    # when
    with patch(_REST_GUARD, new=guard):
        resp = await client.post(route, json={"url": _UNICODE})

    # then
    assert (resp.status_code, resp.json()["code"]) == (400, "unsafe_uri")
    assert guard.judged == [_REACHED]


@pytest.mark.asyncio
@pytest.mark.parametrize("route", _REST_URL_ROUTES)
async def test_a_rest_address_with_no_browser_form_is_refused_before_the_guard(
    client: AsyncClient, route: str
) -> None:
    # given
    guard = _RefusingGuard()

    # when
    with patch(_REST_GUARD, new=guard):
        resp = await client.post(route, json={"url": _NO_BROWSER_FORM})

    # then
    assert (resp.status_code, resp.json()["code"]) == (400, "validation")
    assert guard.judged == []


@pytest.mark.asyncio
async def test_a_rest_crawl_seed_is_judged_in_the_form_a_browser_reaches(client: AsyncClient) -> None:
    # given
    guard = _RefusingGuard()

    # when
    with patch(_CRAWL_GUARD, new=guard):
        resp = await client.post("/api/v1/crawl/jobs", json={"seeds": [_UNICODE]})

    # then
    assert (resp.status_code, resp.json()["code"]) == (400, "unsafe_uri")
    assert guard.judged == [_REACHED]


@pytest.mark.asyncio
async def test_a_rest_crawl_seed_with_no_browser_form_is_refused_before_the_guard(
    client: AsyncClient,
) -> None:
    # given
    guard = _RefusingGuard()

    # when
    with patch(_CRAWL_GUARD, new=guard):
        resp = await client.post("/api/v1/crawl/jobs", json={"seeds": [_NO_BROWSER_FORM]})

    # then
    assert (resp.status_code, resp.json()["code"]) == (400, "validation")
    assert guard.judged == []


@pytest.mark.asyncio
async def test_a_rest_download_address_is_judged_in_the_form_a_browser_reaches(
    download_api: AsyncClient,
) -> None:
    # given
    guard = _RefusingGuard()

    # when
    with patch(_DOWNLOAD_GUARD, new=guard):
        resp = await download_api.post("/api/v2/web/downloads", json={"url": _UNICODE})

    # then
    assert (resp.status_code, resp.json()["code"]) == (400, "unsafe_uri")
    assert guard.judged == [_REACHED]


@pytest.mark.asyncio
@pytest.mark.parametrize("url", _NO_BROWSER_FORMS)
async def test_a_rest_download_address_with_no_browser_form_is_refused_as_unsafe(
    download_api: AsyncClient, url: str
) -> None:
    # given
    guard = _RefusingGuard()

    # when
    with patch(_DOWNLOAD_GUARD, new=guard):
        resp = await download_api.post("/api/v2/web/downloads", json={"url": url})

    # then
    assert (resp.status_code, resp.json()["code"]) == (400, "unsafe_uri")
    assert guard.judged == []


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", _MCP_GUARDED_TOOLS, ids=lambda tool: tool.__name__)
async def test_an_mcp_address_is_judged_in_the_form_a_browser_reaches(tool: Callable[..., Any]) -> None:
    # given
    guard = _RefusingGuard()

    # when
    with patch(_MCP_GUARD, new=guard), pytest.raises(ToolError) as refused:
        await tool(_UNICODE)

    # then
    assert str(refused.value).startswith("unsafe_uri: ")
    assert guard.judged == [_REACHED]


@pytest.mark.asyncio
@pytest.mark.parametrize("url", _NO_BROWSER_FORMS)
@pytest.mark.parametrize("tool", _MCP_URL_TOOLS, ids=lambda tool: tool.__name__)
async def test_an_mcp_address_with_no_browser_form_is_refused_as_unsafe(
    tool: Callable[..., Any], url: str
) -> None:
    # given
    guard = _RefusingGuard()

    # when
    with patch(_MCP_GUARD, new=guard), pytest.raises(ToolError) as refused:
        await tool(url)

    # then
    assert str(refused.value).startswith("unsafe_uri: ")
    assert guard.judged == []


@pytest.mark.asyncio
async def test_an_mcp_read_reads_the_address_a_browser_reaches() -> None:
    # when
    with (
        patch(_MCP_GUARD, new=AsyncMock()),
        patch.object(
            mcp_server.web_reader, "read", new=AsyncMock(return_value={"status": "success"})
        ) as read,
    ):
        await web_read(_UNICODE)

    # then
    assert read.await_args is not None
    assert read.await_args.args[0] == _REACHED


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "operation"),
    [(session_establish, "establish"), (session_status, "status"), (session_clear, "clear")],
    ids=["session_establish", "session_status", "session_clear"],
)
async def test_an_mcp_session_tool_keys_the_session_by_the_address_a_browser_reaches(
    tool: Callable[..., Any], operation: str
) -> None:
    # given
    answers = {
        "establish": SimpleNamespace(
            intervention_type="login",
            vnc_url="https://vnc.example.com",
            flow_id="f",
            joined=False,
            window=None,
        ),
        "status": SimpleNamespace(to_dict=dict),
        "clear": False,
    }

    guard = AsyncMock()

    # when
    with (
        patch(_MCP_GUARD, new=guard),
        patch.object(session_manager, operation, new=AsyncMock(return_value=answers[operation])) as called,
        patch.object(mcp_server, "publish_purge", new=AsyncMock()),
    ):
        await tool(_UNICODE)

    # then
    assert called.await_args is not None
    assert called.await_args.args[0] == _REACHED
    assert guard.await_count == (1 if operation == "establish" else 0)


@pytest.mark.asyncio
async def test_an_mcp_crawl_seed_is_judged_in_the_form_a_browser_reaches() -> None:
    # given
    guard = _RefusingGuard()

    # when
    with patch(_CRAWL_GUARD, new=guard), pytest.raises(ToolError) as refused:
        await crawl_submit([_UNICODE])

    # then
    assert str(refused.value).startswith("unsafe_uri: ")
    assert guard.judged == [_REACHED]


@pytest.mark.asyncio
async def test_an_mcp_crawl_seed_with_no_browser_form_is_refused_before_the_guard() -> None:
    # given
    guard = _RefusingGuard()

    # when
    with patch(_CRAWL_GUARD, new=guard), pytest.raises(ToolError) as refused:
        await crawl_submit([_NO_BROWSER_FORM])

    # then
    assert str(refused.value).startswith("validation: ")
    assert guard.judged == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("downloads_on", "real_downloader")
async def test_an_mcp_download_address_is_judged_in_the_form_a_browser_reaches() -> None:
    # given
    guard = _RefusingGuard()

    # when
    with patch(_DOWNLOAD_GUARD, new=guard), pytest.raises(ToolError) as refused:
        await web_download_file(_UNICODE)

    # then
    assert str(refused.value).startswith("unsafe_uri: ")
    assert guard.judged == [_REACHED]


@pytest.mark.asyncio
@pytest.mark.parametrize("url", _NO_BROWSER_FORMS)
@pytest.mark.usefixtures("downloads_on", "real_downloader")
async def test_an_mcp_download_address_with_no_browser_form_is_refused_as_unsafe(url: str) -> None:
    # given
    guard = _RefusingGuard()

    # when
    with patch(_DOWNLOAD_GUARD, new=guard), pytest.raises(ToolError) as refused:
        await web_download_file(url)

    # then
    assert str(refused.value).startswith("unsafe_uri: ")
    assert guard.judged == []


async def _imported_session(client: AsyncClient) -> None:
    imported = await client.post("/api/v2/web/session/import", json=_payload())
    assert imported.status_code == 200


@pytest.mark.asyncio
async def test_a_rest_clear_of_a_stored_session_whose_name_does_not_resolve_clears_it(
    client: AsyncClient,
) -> None:
    # given
    await _imported_session(client)
    guard = _RefusingGuard()

    # when
    with patch(_REST_GUARD, new=guard):
        resp = await client.post("/api/v2/web/session/clear", json={"url": _SESSION_URL, "profile": "e2e"})

    # then
    assert (resp.status_code, resp.json()["existed"]) == (200, True)
    assert guard.judged == []


@pytest.mark.asyncio
async def test_an_mcp_clear_of_a_stored_session_whose_name_does_not_resolve_clears_it(
    client: AsyncClient,
) -> None:
    # given
    await _imported_session(client)
    guard = _RefusingGuard()

    # when
    with patch(_MCP_GUARD, new=guard):
        result = await session_clear(_SESSION_URL, "e2e")

    # then
    assert (result["status"], result["existed"]) == ("cleared", True)
    assert guard.judged == []


@pytest.mark.asyncio
async def test_an_mcp_status_answers_what_the_rest_status_answers(client: AsyncClient) -> None:
    # given
    await _imported_session(client)
    guard = _RefusingGuard()

    # when
    with patch(_MCP_GUARD, new=guard), patch(_REST_GUARD, new=guard):
        rest = (
            await client.post("/api/v2/web/session/status", json={"url": _SESSION_URL, "profile": "e2e"})
        ).json()
        mcp = await session_status(_SESSION_URL, "e2e")

    # then
    ttl = "auth_ttl_remaining_seconds"
    assert {**mcp, ttl: None} == {**rest, ttl: None}
    assert abs(float(mcp[ttl]) - float(rest[ttl])) <= 1.0
    assert guard.judged == []


_LABEL_TOO_LONG = "https://" + "a" * 64 + ".example.net/page"


@pytest.mark.asyncio
async def test_a_rest_status_of_a_host_with_no_browser_form_answers_unsafe_uri(client: AsyncClient) -> None:
    # when
    resp = await client.post("/api/v2/web/session/status", json={"url": _LABEL_TOO_LONG})

    # then
    assert (resp.status_code, resp.json()["code"]) == (400, "unsafe_uri")


@pytest.mark.asyncio
async def test_an_mcp_status_of_a_host_with_no_browser_form_answers_unsafe_uri() -> None:
    # when
    with pytest.raises(ToolError) as refused:
        await session_status(_LABEL_TOO_LONG)

    # then
    assert str(refused.value).startswith("unsafe_uri: ")


@pytest.mark.asyncio
async def test_a_rest_status_reads_the_session_of_the_address_a_browser_reaches(client: AsyncClient) -> None:
    # given
    status = AsyncMock(return_value=SimpleNamespace(to_dict=dict))

    # when
    with patch.object(session_manager, "status", new=status):
        resp = await client.post("/api/v2/web/session/status", json={"url": _UNICODE})

    # then
    assert resp.status_code == 200
    assert status.await_args is not None
    assert status.await_args.args[0] == _REACHED
