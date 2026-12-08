import inspect
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
import redis.asyncio as redis
from ascend_python_common.errors.mcp import McpRefusalMiddleware
from ascend_python_common.rate_limit import McpRateLimitMiddleware
from fastmcp.exceptions import ToolError
from httpx import ASGITransport, AsyncClient
from limits.storage import MemoryStorage

from src import main as main_module
from src.api.exception_handlers import error_registry
from src.api.exceptions import HumanInterventionRequiredException, NoVNCFlowBusyException
from src.api.mcp import mcp_server
from src.api.mcp.mcp_server import (
    DOWNLOAD_TOOLS,
    register_download_tools,
    web_download_delete,
    web_download_file,
    web_download_get,
    web_download_keep,
    web_download_kept_delete,
    web_download_kept_get,
    web_download_kept_list,
    web_download_list,
    web_read,
)
from src.api.rest import download_endpoints
from src.config.config import settings
from src.download.download_store import DownloadStore
from src.download.errors import (
    DownloadSessionExpiredError,
    ScannerUnavailableError,
    StorageUnavailableError,
    TooManyDownloadsError,
    TypeMismatchError,
)
from src.download.service import DownloadService
from src.tenant import mcp_request_id
from tests.download.conftest import FakeClock, FakeDownloader, MemoryObjectStore

_START = datetime(2026, 11, 11, 9, 0, 0, tzinfo=UTC)
_URL = "https://files.example.test/a.pdf"
_TENANT = {"X-Ascend-Tenant": "default"}
_DOWNLOADS = "/api/v2/web/downloads"
_REFUSAL_LOGGER = "ascend_python_common.errors.refusals"


def _ctx(tenant: str | None = None, request_id: str | None = None) -> Any:
    meta = {
        key: value
        for key, value in (("ascend.ai/tenant_id", tenant), ("ascend.ai/request_id", request_id))
        if value
    }
    return SimpleNamespace(request_context=SimpleNamespace(meta=meta))


@pytest.fixture
def downloader(tmp_path: Path) -> FakeDownloader:
    client = redis.Redis.from_url(settings.REDIS_URL.get_secret_value(), decode_responses=True)
    return FakeDownloader(DownloadStore(MemoryObjectStore(), client, FakeClock(_START)), tmp_path)


@pytest.fixture(autouse=True)
def tools_kept_off_the_shared_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main_module, "register_download_tools", MagicMock())


@pytest.fixture(autouse=True)
def service(downloader: FakeDownloader, monkeypatch: pytest.MonkeyPatch) -> DownloadService:
    built = DownloadService(downloader.store, downloader)
    monkeypatch.setattr(mcp_server, "download_service", built)
    monkeypatch.setattr(download_endpoints, "download_service", built)
    return built


async def test_a_download_answers_the_record_with_a_link_for_the_meta_tenant(
    downloader: FakeDownloader,
) -> None:
    # when
    record = await web_download_file(_URL, expected_type="pdf", ctx=_ctx("team-a", "req-7"))

    # then
    assert re.fullmatch(r"[0-9a-f]{64}", record["download_id"]) is not None
    assert record["deduplicated"] is False
    assert "download_url" in record
    tenant, request, request_id = downloader.calls[0]
    assert (tenant, request.expected_type, request_id) == ("team-a", "pdf", "req-7")


async def test_no_context_runs_as_the_default_tenant(downloader: FakeDownloader) -> None:
    # when
    await web_download_file(_URL)

    # then
    assert downloader.calls[0][0] == "default"
    assert downloader.calls[0][2] is None


async def test_each_tool_answers_the_fields_of_its_rest_twin(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(settings, "ASCEND_MODULES", ("web-download",))
    created = await web_download_file(_URL)
    download_id = created["download_id"]
    kept = await web_download_keep(download_id, file_name="kept.pdf")
    transport = ASGITransport(app=main_module.create_app(), raise_app_exceptions=False)

    # when
    async with AsyncClient(transport=transport, base_url="http://testserver") as api:
        rest = {
            "get": (await api.get(f"{_DOWNLOADS}/{download_id}", headers=_TENANT)).json(),
            "list": (await api.get(_DOWNLOADS, headers=_TENANT)).json(),
            "kept_get": (await api.get(f"{_DOWNLOADS}/kept/{download_id}", headers=_TENANT)).json(),
            "kept_list": (await api.get(f"{_DOWNLOADS}/kept", headers=_TENANT)).json(),
            "keep": (await api.post(f"{_DOWNLOADS}/{download_id}/keep", headers=_TENANT)).json(),
            "file": (await api.post(_DOWNLOADS, json={"url": _URL}, headers=_TENANT)).json(),
        }
    tools = {
        "get": await web_download_get(download_id),
        "list": await web_download_list(),
        "kept_get": await web_download_kept_get(download_id),
        "kept_list": await web_download_kept_list(),
        "keep": kept,
        "file": created,
    }

    # then
    assert {name: set(body) for name, body in tools.items()} == {
        name: set(body) for name, body in rest.items()
    }
    assert tools["get"]["storage"] == rest["get"]["storage"]


async def test_list_tools_page_with_a_cursor(downloader: FakeDownloader) -> None:
    # given
    for index in range(3):
        await web_download_file(f"https://files.example.test/{index}.pdf")
        assert isinstance(downloader.store.clock, FakeClock)
        downloader.store.clock.advance(seconds=1)

    # when
    first = await web_download_list(limit=2)
    second = await web_download_list(limit=2, cursor=first["next_cursor"])

    # then
    assert (len(first["items"]), len(second["items"]), second["next_cursor"]) == (2, 1, None)


async def test_deletes_answer_deleted_also_for_a_missing_file() -> None:
    # given
    download_id = (await web_download_file(_URL))["download_id"]
    await web_download_keep(download_id)

    # when
    answers = [
        await web_download_delete(download_id),
        await web_download_delete(download_id),
        await web_download_kept_delete(download_id),
        await web_download_kept_delete(download_id),
    ]

    # then
    assert answers == [{"status": "deleted", "download_id": download_id}] * 4


@pytest.mark.parametrize(
    ("call", "code"),
    [
        (lambda: web_download_get("b" * 64), "download_not_found"),
        (lambda: web_download_kept_get("b" * 64), "download_not_found"),
        (lambda: web_download_keep("b" * 64), "download_not_found"),
        (lambda: web_download_keep("b" * 64, file_name="x.exe"), "invalid_file_name"),
        (lambda: web_download_list(limit=0), "validation"),
        (lambda: web_download_kept_list(cursor="!!"), "validation"),
        (lambda: web_download_get("b" * 64, ctx=_ctx("Bad Tenant")), "invalid_tenant"),
        (lambda: web_download_delete("b" * 64, ctx=_ctx("Bad Tenant")), "invalid_tenant"),
        (lambda: web_download_kept_delete("b" * 64, ctx=_ctx("Bad Tenant")), "invalid_tenant"),
        (lambda: web_download_file(_URL, expected_type=cast("Any", "movie")), "validation"),
    ],
)
async def test_a_refusal_is_a_tool_error_starting_with_its_code(call: Any, code: str) -> None:
    # when / then
    with pytest.raises(ToolError, match=rf"^{code}: "):
        await call()


@pytest.mark.parametrize(
    ("refusal", "code", "level", "has_traceback"),
    [
        (TooManyDownloadsError(2, 10), "too_many_downloads", logging.WARNING, False),
        (ScannerUnavailableError("it answered with an error"), "scanner_unavailable", logging.ERROR, True),
        (StorageUnavailableError("object store"), "storage_unavailable", logging.ERROR, True),
    ],
)
async def test_a_503_refusal_of_the_tool_is_logged_at_its_own_level(
    downloader: FakeDownloader,
    caplog: pytest.LogCaptureFixture,
    refusal: Exception,
    code: str,
    level: int,
    has_traceback: bool,
) -> None:
    # given
    downloader.refusal = refusal
    caplog.set_level(logging.WARNING, logger=_REFUSAL_LOGGER)

    async def call_next(_context: Any) -> Any:
        return await web_download_file(_URL)

    context = SimpleNamespace(message=SimpleNamespace(name="web_download_file"), fastmcp_context=None)

    # when
    with pytest.raises(ToolError, match=rf"^{code}: "):
        await McpRefusalMiddleware(error_registry).on_call_tool(context, call_next)  # type: ignore[arg-type]

    # then
    lines = [record for record in caplog.records if record.name == _REFUSAL_LOGGER]
    assert [(record.levelno, record.exc_info is not None) for record in lines] == [(level, has_traceback)]


async def test_a_registered_refusal_of_the_download_keeps_its_cause(downloader: FakeDownloader) -> None:
    # given
    downloader.refusal = TypeMismatchError("pdf", "image")

    # when
    with pytest.raises(ToolError, match=r"^type_mismatch: ") as refused:
        await web_download_file(_URL)

    # then
    assert isinstance(refused.value.__cause__, TypeMismatchError)


@pytest.mark.parametrize(
    "refusal",
    [
        HumanInterventionRequiredException(
            "http://vnc.example.test/vnc.html", "login", "f1", True, {"slot": 1}
        ),
        NoVNCFlowBusyException("https://other.example.test/", "default", 4, 4, [{"flow_id": "f0"}]),
    ],
)
async def test_human_help_answers_equal_the_web_read_shapes(
    downloader: FakeDownloader, monkeypatch: pytest.MonkeyPatch, refusal: Exception
) -> None:
    # given
    downloader.refusal = refusal
    monkeypatch.setattr(mcp_server, "_checked_url", AsyncMock(side_effect=lambda _operation, url: url))
    monkeypatch.setattr(mcp_server.web_reader, "read", AsyncMock(side_effect=refusal))

    # when
    downloaded = await web_download_file(_URL)
    read = await web_read(_URL)

    # then
    assert downloaded == read


async def test_an_expired_session_answers_the_web_read_shape(
    downloader: FakeDownloader, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    message = "Stored session for example.test (profile=work) is no longer valid."
    downloader.refusal = DownloadSessionExpiredError("work", message)
    expired = {"content": "", "status": "session_expired", "profile": "work", "message": message}
    monkeypatch.setattr(mcp_server, "_checked_url", AsyncMock(side_effect=lambda _operation, url: url))
    monkeypatch.setattr(mcp_server.web_reader, "read", AsyncMock(return_value=expired))

    # when
    downloaded = await web_download_file(_URL, profile="work")
    read = await web_read(_URL, profile="work")

    # then
    assert downloaded == read == expired


def test_no_download_tool_takes_a_tenant_argument() -> None:
    # when
    parameters = {name for tool in DOWNLOAD_TOOLS for name in inspect.signature(tool).parameters}

    # then
    assert not any("tenant" in name for name in parameters)


def test_the_download_tool_description_explains_finding_retention_links_keep_and_budget() -> None:
    # when
    description = " ".join((web_download_file.__doc__ or "").split())

    # then
    for phrase in (
        "web_search",
        "include_links",
        "deleted 24 hours after its last download",
        "starts the 24 hours again",
        "lasts at most 24 hours",
        "web_download_keep",
        "monthly download budget",
    ):
        assert phrase in description


async def test_a_keep_above_the_kept_bytes_limit_is_a_download_budget_exceeded_tool_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    download_id = (await web_download_file(_URL))["download_id"]
    monkeypatch.setattr(settings, "DOWNLOAD_KEPT_MAX_BYTES", 1)

    # when / then
    with pytest.raises(ToolError, match=r"^download_budget_exceeded: .*DOWNLOAD_KEPT_MAX_BYTES"):
        await web_download_keep(download_id)


def test_the_keep_tool_description_explains_the_kept_bytes_limit() -> None:
    # when
    description = " ".join((web_download_keep.__doc__ or "").split())

    # then
    assert "DOWNLOAD_KEPT_MAX_BYTES" in description
    assert "download_budget_exceeded" in description


def test_registration_hands_every_download_tool_to_the_server() -> None:
    # given
    server = MagicMock()

    # when
    register_download_tools(server)

    # then
    registered = [call.args[0] for call in server.tool.return_value.call_args_list]
    assert [tool.__name__ for tool in registered] == [
        "web_download_file",
        "web_download_get",
        "web_download_list",
        "web_download_delete",
        "web_download_keep",
        "web_download_kept_get",
        "web_download_kept_list",
        "web_download_kept_delete",
    ]


@pytest.mark.parametrize(("modules", "registered"), [((), 0), (("web-download",), 1)])
def test_the_tools_are_registered_only_with_the_module_on(
    monkeypatch: pytest.MonkeyPatch, modules: tuple[str, ...], registered: int
) -> None:
    # given
    monkeypatch.setattr(settings, "ASCEND_MODULES", modules)
    register = MagicMock()
    monkeypatch.setattr(main_module, "register_download_tools", register)

    # when
    main_module.create_app()

    # then
    assert register.call_count == registered


def test_mcp_request_id_is_read_from_the_meta() -> None:
    # when / then
    assert (mcp_request_id(_ctx(request_id="r-1")), mcp_request_id(_ctx()), mcp_request_id(None)) == (
        "r-1",
        None,
        None,
    )


@pytest.mark.parametrize(
    "request_id",
    ["A", "req.7_b:c-D", "r" * 128],
)
def test_a_request_id_of_allowed_characters_is_accepted(request_id: str) -> None:
    # when / then
    assert mcp_request_id(_ctx(request_id=request_id)) == request_id


@pytest.mark.parametrize(
    "request_id",
    ["r" * 129, "req 7", "req\nforged=1", "req/7", "zażółć", "req\x00"],
)
def test_a_request_id_outside_the_allowed_characters_is_ignored(request_id: str) -> None:
    # when / then
    assert mcp_request_id(_ctx(request_id=request_id)) is None


def test_a_request_id_that_is_not_text_is_ignored() -> None:
    # given
    ctx = SimpleNamespace(request_context=SimpleNamespace(meta={"ascend.ai/request_id": 7}))

    # when / then
    assert mcp_request_id(cast("Any", ctx)) is None


@pytest.mark.parametrize("download_id", ["../x", "../" + "a" * 64, "A" * 64, "a" * 63])
async def test_a_keep_of_an_id_that_is_no_download_id_is_not_found_without_an_object_store_call(
    downloader: FakeDownloader, download_id: str
) -> None:
    # given
    objects = cast("MemoryObjectStore", downloader.store.objects)

    # when
    with pytest.raises(ToolError, match=r"^download_not_found: "):
        await web_download_keep(download_id, file_name="board.pdf")

    # then
    assert objects.calls == []


@pytest.mark.parametrize("download_id", ["not-a-hash", "kept", "A" * 64, "a" * 63])
@pytest.mark.parametrize(
    "tool",
    [
        web_download_get,
        web_download_delete,
        web_download_keep,
        web_download_kept_get,
        web_download_kept_delete,
    ],
)
async def test_an_id_that_is_no_download_id_is_download_not_found_on_every_tool_without_an_object_store_call(
    downloader: FakeDownloader, tool: Callable[[str], Awaitable[dict[str, Any]]], download_id: str
) -> None:
    # given
    objects = cast("MemoryObjectStore", downloader.store.objects)

    # when
    with pytest.raises(ToolError, match=r"^download_not_found: "):
        await tool(download_id)

    # then
    assert objects.calls == []


async def test_one_caller_shares_one_download_budget_across_rest_and_mcp(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    monkeypatch.setattr(settings, "ASCEND_MODULES", ("web-download",))
    monkeypatch.setattr(settings, "RATE_LIMIT_DOWNLOAD", "2/minute")
    fresh = MemoryStorage()
    monkeypatch.setattr(download_endpoints.limiter, "_storage", fresh)
    monkeypatch.setattr(download_endpoints.limiter._limiter, "storage", fresh)
    inserted = MagicMock()
    monkeypatch.setattr(mcp_server.mcp, "middleware", inserted)
    app = main_module.create_app()
    shared = inserted.insert.call_args.args[1]
    assert isinstance(shared, McpRateLimitMiddleware)
    context = SimpleNamespace(message=SimpleNamespace(name="web_download_file"), fastmcp_context=None)

    async def call_next(_context: Any) -> dict[str, str]:
        return {"status": "ok"}

    # when
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as api:
        first = await api.post(_DOWNLOADS, json={"url": _URL}, headers=_TENANT)
        through_mcp = await shared.on_call_tool(context, call_next)  # type: ignore[arg-type]
        refused = await api.post(
            _DOWNLOADS, json={"url": "https://files.example.test/b.pdf"}, headers=_TENANT
        )

    # then
    assert (first.status_code, through_mcp, refused.status_code) == (201, {"status": "ok"}, 429)
