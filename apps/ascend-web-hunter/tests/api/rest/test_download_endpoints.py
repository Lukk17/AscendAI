import logging
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock
from urllib.parse import urlsplit

import pytest
import pytest_asyncio
import redis.asyncio as redis
from ascend_python_common.uri_guard import UnsafeUriError
from httpx import ASGITransport, AsyncClient
from limits.storage import MemoryStorage
from prometheus_client import REGISTRY

from src import main as main_module
from src.api.exceptions import HumanInterventionRequiredException, NoVNCFlowBusyException
from src.api.rest import download_endpoints
from src.config.config import settings
from src.download.download_store import DownloadStore
from src.download.errors import (
    DownloadBudgetExceededError,
    DownloadFailedError,
    DownloadNotFoundError,
    DownloadSessionExpiredError,
    DownloadTimeoutError,
    DownloadTooLargeError,
    FileTypeNotAllowedError,
    InvalidFileNameError,
    MalwareDetectedError,
    NotAFileError,
    ScannerUnavailableError,
    StorageUnavailableError,
    TooManyDownloadsError,
    TypeMismatchError,
    UncheckedFileError,
)
from src.download.service import DownloadService
from src.main import create_app
from tests.download.conftest import FakeClock, FakeDownloader, MemoryObjectStore

DOWNLOADS = "/api/v2/web/downloads"
_REFUSAL_LOGGER = "ascend_python_common.errors.refusals"
TENANT = {"X-Ascend-Tenant": "default"}
_START = datetime(2026, 11, 11, 9, 0, 0, tzinfo=UTC)
_ALL_ROUTES = (
    ("POST", DOWNLOADS),
    ("GET", DOWNLOADS),
    ("GET", f"{DOWNLOADS}/{'a' * 64}"),
    ("DELETE", f"{DOWNLOADS}/{'a' * 64}"),
    ("POST", f"{DOWNLOADS}/{'a' * 64}/keep"),
    ("GET", f"{DOWNLOADS}/kept"),
    ("GET", f"{DOWNLOADS}/kept/{'a' * 64}"),
    ("DELETE", f"{DOWNLOADS}/kept/{'a' * 64}"),
)


@pytest.fixture
def downloads_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ASCEND_MODULES", ("web-download",))


@pytest.fixture
def downloader(tmp_path: Path) -> FakeDownloader:
    store = DownloadStore(
        MemoryObjectStore(),
        redis.Redis.from_url(settings.REDIS_URL.get_secret_value(), decode_responses=True),
        FakeClock(_START),
    )
    return FakeDownloader(store, tmp_path)


@pytest.fixture
def service(downloader: FakeDownloader, monkeypatch: pytest.MonkeyPatch) -> DownloadService:
    built = DownloadService(downloader.store, downloader)
    monkeypatch.setattr(download_endpoints, "download_service", built)
    monkeypatch.setattr("src.api.mcp.mcp_server.download_service", built)
    return built


@pytest.fixture(autouse=True)
def fresh_download_limiter(monkeypatch: pytest.MonkeyPatch) -> None:
    fresh = MemoryStorage()
    monkeypatch.setattr(download_endpoints.limiter, "_storage", fresh)
    monkeypatch.setattr(download_endpoints.limiter._limiter, "storage", fresh)


@pytest.fixture(autouse=True)
def tools_kept_off_the_shared_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main_module, "register_download_tools", MagicMock())


@pytest_asyncio.fixture
async def api(downloads_on: None, service: DownloadService) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=create_app(), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


async def _post(api: AsyncClient, url: str = "https://files.example.test/a.pdf", **fields: Any) -> Any:
    return await api.post(DOWNLOADS, json={"url": url, **fields}, headers=TENANT)


async def test_a_new_download_answers_201_with_its_location_and_record(api: AsyncClient) -> None:
    # when
    response = await _post(api, file_name="sheet.pdf")

    # then
    assert response.status_code == 201
    body = response.json()
    assert response.headers["location"] == f"{DOWNLOADS}/{body['download_id']}"
    assert body["file_name"] == "sheet.pdf"
    assert body["deduplicated"] is False
    assert "storage" not in body
    link = urlsplit(body["download_url"])
    assert (
        link.path == f"/{settings.DOWNLOAD_S3_BUCKET}/tenant/default/downloads/{body['download_id']}/content"
    )
    assert re.fullmatch(r"[0-9a-f]{64}", body["download_id"]) is not None


async def test_a_repeated_download_answers_200_deduplicated(api: AsyncClient) -> None:
    # given
    first = await _post(api)

    # when
    second = await _post(api)

    # then
    assert (first.status_code, second.status_code) == (201, 200)
    assert second.json()["deduplicated"] is True
    assert second.json()["fetch_count"] == 2
    assert "location" not in second.headers


async def test_get_answers_the_record_with_its_storage_location(api: AsyncClient) -> None:
    # given
    download_id = (await _post(api)).json()["download_id"]

    # when
    response = await api.get(f"{DOWNLOADS}/{download_id}", headers=TENANT)

    # then
    assert response.status_code == 200
    assert response.json()["storage"] == {
        "bucket": settings.DOWNLOAD_S3_BUCKET,
        "key": f"tenant/default/downloads/{download_id}/content",
    }


@pytest.mark.parametrize("download_id", ["b" * 64, "not-an-id"])
async def test_get_of_an_unknown_id_answers_404_download_not_found(
    api: AsyncClient, download_id: str
) -> None:
    # when
    response = await api.get(f"{DOWNLOADS}/{download_id}", headers=TENANT)

    # then
    assert response.status_code == 404
    assert response.json()["code"] == "download_not_found"


async def test_another_tenant_never_sees_a_download(api: AsyncClient) -> None:
    # given
    download_id = (await _post(api)).json()["download_id"]

    # when
    response = await api.get(f"{DOWNLOADS}/{download_id}", headers={"X-Ascend-Tenant": "other"})

    # then
    assert response.status_code == 404


async def test_the_list_pages_newest_first(api: AsyncClient, downloader: FakeDownloader) -> None:
    # given
    ids = []
    for index in range(3):
        ids.append((await _post(api, f"https://files.example.test/{index}.pdf")).json()["download_id"])
        assert isinstance(downloader.store.clock, FakeClock)
        downloader.store.clock.advance(seconds=1)

    # when
    first = await api.get(DOWNLOADS, params={"limit": 2}, headers=TENANT)
    second = await api.get(
        DOWNLOADS, params={"limit": 2, "cursor": first.json()["next_cursor"]}, headers=TENANT
    )

    # then
    assert [item["download_id"] for item in first.json()["items"]] == [ids[2], ids[1]]
    assert [item["download_id"] for item in second.json()["items"]] == [ids[0]]
    assert second.json()["next_cursor"] is None
    assert all("storage" not in item for item in first.json()["items"])


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"cursor": "not base64 at all"}])
async def test_a_bad_list_parameter_answers_400(api: AsyncClient, params: dict[str, Any]) -> None:
    # when
    response = await api.get(DOWNLOADS, params=params, headers=TENANT)

    # then
    assert response.status_code == 400
    assert response.json()["code"] == "validation"


async def test_delete_answers_204_twice(api: AsyncClient) -> None:
    # given
    download_id = (await _post(api)).json()["download_id"]

    # when
    first = await api.delete(f"{DOWNLOADS}/{download_id}", headers=TENANT)
    second = await api.delete(f"{DOWNLOADS}/{download_id}", headers=TENANT)

    # then
    assert (first.status_code, second.status_code) == (204, 204)
    assert (await api.get(f"{DOWNLOADS}/{download_id}", headers=TENANT)).status_code == 404


async def test_keep_answers_201_then_200_and_the_kept_file_lives_in_its_own_bucket(api: AsyncClient) -> None:
    # given
    download_id = (await _post(api)).json()["download_id"]

    # when
    first = await api.post(f"{DOWNLOADS}/{download_id}/keep", json={"file_name": "kept.pdf"}, headers=TENANT)
    second = await api.post(f"{DOWNLOADS}/{download_id}/keep", headers=TENANT)
    kept = await api.get(f"{DOWNLOADS}/kept/{download_id}", headers=TENANT)

    # then
    assert (first.status_code, second.status_code) == (201, 200)
    assert first.headers["location"] == f"{DOWNLOADS}/kept/{download_id}"
    assert first.json()["file_name"] == "kept.pdf"
    assert kept.status_code == 200
    assert kept.json()["storage"] == {
        "bucket": settings.DOWNLOAD_KEPT_S3_BUCKET,
        "key": f"tenant/default/files/{download_id}/content",
    }
    assert "kept_at" in kept.json()


def _keeps(outcome: str) -> float:
    return REGISTRY.get_sample_value("ascendwebhunter_download_keeps_total", {"outcome": outcome}) or 0.0


async def test_keeps_are_counted_as_kept_already_kept_and_not_found(api: AsyncClient) -> None:
    # given
    download_id = (await _post(api)).json()["download_id"]
    before = (_keeps("kept"), _keeps("already_kept"), _keeps("not_found"))

    # when
    await api.post(f"{DOWNLOADS}/{download_id}/keep", headers=TENANT)
    await api.post(f"{DOWNLOADS}/{download_id}/keep", headers=TENANT)
    await api.post(f"{DOWNLOADS}/{'d' * 64}/keep", headers=TENANT)

    # then
    assert (_keeps("kept"), _keeps("already_kept"), _keeps("not_found")) == (
        before[0] + 1,
        before[1] + 1,
        before[2] + 1,
    )


async def test_keep_of_an_unknown_download_answers_404(api: AsyncClient) -> None:
    # when
    response = await api.post(f"{DOWNLOADS}/{'c' * 64}/keep", headers=TENANT)

    # then
    assert response.status_code == 404
    assert response.json()["code"] == "download_not_found"


async def test_keep_with_a_bad_name_answers_400_invalid_file_name(api: AsyncClient) -> None:
    # given
    download_id = (await _post(api)).json()["download_id"]

    # when
    response = await api.post(
        f"{DOWNLOADS}/{download_id}/keep", json={"file_name": "run.exe"}, headers=TENANT
    )

    # then
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_file_name"


async def test_a_keep_above_the_kept_bytes_limit_answers_429_without_retry_after(
    api: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    download_id = (await _post(api)).json()["download_id"]
    monkeypatch.setattr(settings, "DOWNLOAD_KEPT_MAX_BYTES", 1)

    # when
    response = await api.post(f"{DOWNLOADS}/{download_id}/keep", headers=TENANT)

    # then
    assert response.status_code == 429
    assert response.json()["code"] == "download_budget_exceeded"
    assert "DOWNLOAD_KEPT_MAX_BYTES (1 bytes)" in response.json()["detail"]
    assert "retry-after" not in response.headers
    assert (await api.get(f"{DOWNLOADS}/kept/{download_id}", headers=TENANT)).status_code == 404


async def test_kept_files_are_listed_and_deleted_apart_from_downloads(api: AsyncClient) -> None:
    # given
    download_id = (await _post(api)).json()["download_id"]
    await api.post(f"{DOWNLOADS}/{download_id}/keep", headers=TENANT)
    await api.delete(f"{DOWNLOADS}/{download_id}", headers=TENANT)

    # when
    listed = await api.get(f"{DOWNLOADS}/kept", headers=TENANT)
    deleted = [
        (await api.delete(f"{DOWNLOADS}/kept/{download_id}", headers=TENANT)).status_code for _ in range(2)
    ]
    after = await api.get(f"{DOWNLOADS}/kept/{download_id}", headers=TENANT)

    # then
    assert [item["download_id"] for item in listed.json()["items"]] == [download_id]
    assert listed.json()["next_cursor"] is None
    assert deleted == [204, 204]
    assert after.status_code == 404


@pytest.mark.parametrize("download_id", ["not-a-hash", "A" * 64, "a" * 63, "a" * 65])
@pytest.mark.parametrize(
    ("method", "route"),
    [
        ("GET", "{}"),
        ("DELETE", "{}"),
        ("POST", "{}/keep"),
        ("GET", "kept/{}"),
        ("DELETE", "kept/{}"),
    ],
)
async def test_an_id_that_is_no_download_id_answers_404_download_not_found_on_every_route(
    api: AsyncClient, method: str, route: str, download_id: str
) -> None:
    # when
    response = await api.request(method, f"{DOWNLOADS}/{route.format(download_id)}", headers=TENANT)

    # then
    assert response.status_code == 404
    assert response.json()["code"] == "download_not_found"


@pytest.mark.parametrize("path", [f"{DOWNLOADS}/kept", f"{DOWNLOADS}/kept/"])
async def test_a_delete_of_the_kept_list_answers_404_download_not_found_and_deletes_nothing(
    api: AsyncClient, downloader: FakeDownloader, path: str
) -> None:
    # given
    download_id = (await _post(api)).json()["download_id"]
    await api.post(f"{DOWNLOADS}/{download_id}/keep", headers=TENANT)
    objects = cast("MemoryObjectStore", downloader.store.objects)
    stored_before = set(objects.objects)

    # when
    response = await api.delete(path, headers=TENANT, follow_redirects=True)

    # then
    assert response.status_code == 404
    assert response.json()["code"] == "download_not_found"
    assert set(objects.objects) == stored_before


async def test_an_invalid_tenant_answers_400(api: AsyncClient) -> None:
    # when
    response = await api.get(DOWNLOADS, headers={"X-Ascend-Tenant": "Not Valid"})

    # then
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_tenant"


async def test_no_tenant_header_runs_as_default(api: AsyncClient, downloader: FakeDownloader) -> None:
    # when
    response = await api.post(DOWNLOADS, json={"url": "https://files.example.test/a.pdf"})

    # then
    assert response.status_code == 201
    assert downloader.calls[0][0] == "default"


async def test_human_help_answers_the_428_problem_body(api: AsyncClient, downloader: FakeDownloader) -> None:
    # given
    downloader.refusal = HumanInterventionRequiredException("http://vnc.example.test/vnc.html", flow_id="f1")

    # when
    response = await _post(api)

    # then
    assert response.status_code == 428
    assert "application/problem+json" in response.headers["content-type"]
    body = response.json()
    assert (body["code"], body["vnc_url"], body["flow_id"]) == (
        "human_intervention_required",
        "http://vnc.example.test/vnc.html",
        "f1",
    )


async def test_every_window_taken_answers_the_409_novnc_busy_problem_body(
    api: AsyncClient, downloader: FakeDownloader
) -> None:
    # given
    downloader.refusal = NoVNCFlowBusyException("https://other.example.test/", "default", 4, 4)

    # when
    response = await _post(api)

    # then
    assert response.status_code == 409
    assert response.json()["code"] == "novnc_busy"
    assert response.json()["holder_url"] == "https://other.example.test/"
    assert response.headers["retry-after"] == str(settings.NOVNC_BUSY_RETRY_AFTER_SECONDS)


async def test_an_expired_session_answers_the_409_session_expired_problem_body(
    api: AsyncClient, downloader: FakeDownloader
) -> None:
    # given
    downloader.refusal = DownloadSessionExpiredError("work", "Stored session for example.test lapsed.")

    # when
    response = await _post(api, profile="work")

    # then
    assert response.status_code == 409
    body = response.json()
    assert (body["code"], body["profile"], body["message"]) == (
        "session_expired",
        "work",
        "Stored session for example.test lapsed.",
    )


_UNEXPECTED_SERVER_CODES = frozenset({"scanner_unavailable", "storage_unavailable"})


def _refusals() -> list[tuple[BaseException, str, int]]:
    return [
        (UnsafeUriError("refused"), "unsafe_uri", 400),
        (InvalidFileNameError("holds a path separator"), "invalid_file_name", 400),
        (NotAFileError(), "not_a_file", 422),
        (FileTypeNotAllowedError(), "file_type_not_allowed", 422),
        (TypeMismatchError("pdf", "image"), "type_mismatch", 422),
        (DownloadTooLargeError(104857600), "file_too_large", 422),
        (MalwareDetectedError(), "malware_detected", 422),
        (UncheckedFileError(), "malware_detected", 422),
        (DownloadNotFoundError(), "download_not_found", 404),
        (DownloadFailedError("the site answered HTTP 500"), "download_failed", 502),
        (DownloadTimeoutError(300), "download_timeout", 504),
        (TooManyDownloadsError(2, 10), "too_many_downloads", 503),
        (DownloadBudgetExceededError.monthly(100, 100, 3600), "download_budget_exceeded", 429),
        (
            ScannerUnavailableError("it could not be reached (ConnectionRefusedError)"),
            "scanner_unavailable",
            503,
        ),
        (StorageUnavailableError("object store"), "storage_unavailable", 503),
    ]


@pytest.mark.parametrize(("refusal", "code", "status"), _refusals())
async def test_every_refusal_is_its_problem_body(
    api: AsyncClient,
    downloader: FakeDownloader,
    caplog: pytest.LogCaptureFixture,
    refusal: BaseException,
    code: str,
    status: int,
) -> None:
    # given
    downloader.refusal = refusal
    labels = {"code": code, "surface": "rest", "operation": DOWNLOADS}
    before = REGISTRY.get_sample_value("ascend_service_errors_total", labels) or 0.0

    # when
    response = await _post(api)

    # then
    assert response.status_code == status
    assert "application/problem+json" in response.headers["content-type"]
    body = response.json()
    assert body["code"] == code
    assert body["type"] == f"https://ascend.ai/errors/{code.replace('_', '-')}"
    assert body["status"] == status
    assert body["detail"] == str(refusal)
    assert body["detail"] != "An unexpected error occurred."
    assert re.fullmatch(r"[0-9a-f]{32}", body["traceId"]) is not None
    assert REGISTRY.get_sample_value("ascend_service_errors_total", labels) == before + 1
    level = "ERROR" if code in _UNEXPECTED_SERVER_CODES else "WARNING"
    lines = [record for record in caplog.records if record.levelname == level and code in record.getMessage()]
    assert len(lines) == 1


@pytest.mark.parametrize(
    ("refusal", "level", "has_traceback"),
    [
        (TooManyDownloadsError(2, 10), logging.WARNING, False),
        (ScannerUnavailableError("it answered with an error"), logging.ERROR, True),
        (StorageUnavailableError("object store"), logging.ERROR, True),
    ],
)
async def test_a_503_refusal_is_logged_at_its_own_level(
    api: AsyncClient,
    downloader: FakeDownloader,
    caplog: pytest.LogCaptureFixture,
    refusal: BaseException,
    level: int,
    has_traceback: bool,
) -> None:
    # given
    downloader.refusal = refusal
    caplog.set_level(logging.WARNING, logger=_REFUSAL_LOGGER)

    # when
    response = await _post(api)

    # then
    assert response.status_code == 503
    lines = [record for record in caplog.records if record.name == _REFUSAL_LOGGER]
    assert [(record.levelno, record.exc_info is not None) for record in lines] == [(level, has_traceback)]


@pytest.mark.parametrize(
    ("refusal", "retry_after"),
    [(TooManyDownloadsError(2, 10), "10"), (DownloadBudgetExceededError.monthly(100, 100, 3600), "3600")],
)
async def test_busy_and_budget_refusals_carry_retry_after(
    api: AsyncClient, downloader: FakeDownloader, refusal: BaseException, retry_after: str
) -> None:
    # given
    downloader.refusal = refusal

    # when
    response = await _post(api)

    # then
    assert response.headers["retry-after"] == retry_after


async def test_the_download_route_is_rate_limited_while_reads_still_answer(
    downloads_on: None, service: DownloadService, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "RATE_LIMIT_DOWNLOAD", "2/minute")
    transport = ASGITransport(app=create_app(), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as api:
        statuses = [
            (await _post(api, f"https://files.example.test/{index}.pdf")).status_code for index in range(2)
        ]

        # when
        refused = await _post(api, "https://files.example.test/2.pdf")
        listed = await api.get(DOWNLOADS, headers=TENANT)

    # then
    assert statuses == [201, 201]
    assert refused.status_code == 429
    assert refused.json()["code"] == "rate_limited"
    assert listed.status_code == 200


@pytest.mark.parametrize(("method", "path"), _ALL_ROUTES)
async def test_every_route_answers_404_with_the_module_off(
    client: AsyncClient, method: str, path: str
) -> None:
    # when
    response = await client.request(method, path, json={"url": "https://files.example.test/a.pdf"})

    # then
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
