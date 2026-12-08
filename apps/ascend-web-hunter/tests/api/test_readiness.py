import asyncio
import inspect
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import boto3
import pytest
from ascend_python_common.readiness import ProbeResult
from botocore.stub import Stubber
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from src.circuit_breaker.breaker import BreakerState
from src.config.config import settings
from src.storage.object_store import ObjectStore


def _ok() -> ProbeResult:
    return ProbeResult(status="ok")


def _patch_all_ok() -> tuple[Any, ...]:
    return (
        patch("src.api.readiness.probe_redis", new=AsyncMock(return_value=ProbeResult(status="ok"))),
        patch("src.api.readiness.probe_searxng", new=AsyncMock(return_value=_ok())),
        patch(
            "src.api.readiness.probe_searxng_breaker",
            return_value=ProbeResult(status="ok", details={"breaker": "closed"}),
        ),
    )


@pytest.mark.asyncio
async def test_ready_all_ok_returns_200(client: AsyncClient) -> None:
    # given
    patches = _patch_all_ok()
    # when
    with patches[0], patches[1], patches[2]:
        resp = await client.get("/ready")
    # then
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ready"
    assert body["service"] == "ascend-web-hunter"
    assert body["checks"]["redis"]["status"] == "ok"


@pytest.mark.asyncio
async def test_ready_not_ready_when_any_check_fails(client: AsyncClient) -> None:
    # given
    patches = _patch_all_ok()
    down = patch(
        "src.api.readiness.probe_searxng",
        new=AsyncMock(return_value=ProbeResult(status="error")),
    )
    # when
    with patches[0], patches[1], down, patches[2]:
        resp = await client.get("/ready")
    # then
    assert resp.status_code == 503
    assert resp.json()["status"] == "not-ready"


@pytest.mark.asyncio
async def test_ready_response_does_not_leak_exception_detail(client: AsyncClient) -> None:
    # given
    patches = _patch_all_ok()
    down = patch("src.api.readiness.probe_redis", new=AsyncMock(return_value=ProbeResult(status="error")))
    # when
    with down, patches[1], patches[2]:
        resp = await client.get("/ready")
    # then
    body = resp.text
    assert "redis://" not in body
    assert "password" not in body.lower()


@pytest.mark.asyncio
async def test_ready_not_ready_when_searxng_breaker_open(client: AsyncClient) -> None:
    # given
    patches = _patch_all_ok()
    open_breaker = patch(
        "src.api.readiness.probe_searxng_breaker",
        return_value=ProbeResult(status="degraded", details={"breaker": "open"}),
    )
    # when
    with patches[0], patches[1], open_breaker:
        resp = await client.get("/ready")
    # then
    assert resp.status_code == 503
    body = resp.json()
    assert body["checks"]["searxng_breaker"]["breaker"] == "open"


@pytest.mark.asyncio
async def test_ready_not_ready_when_breaker_is_half_open(client: AsyncClient) -> None:
    # given
    patches = _patch_all_ok()
    half_open = patch(
        "src.api.readiness.probe_searxng_breaker",
        return_value=ProbeResult(status="degraded", details={"breaker": "half_open"}),
    )
    # when
    with patches[0], patches[1], half_open:
        resp = await client.get("/ready")
    # then
    assert resp.status_code == 503
    body = resp.json()
    assert body["checks"]["searxng_breaker"]["breaker"] == "half_open"


@pytest.mark.asyncio
async def test_probe_redis_pings_the_shared_client_and_builds_no_client_of_its_own() -> None:
    # given
    from src.api.readiness import probe_redis
    from src.reader.cloudflare.cookie_manager import cookie_manager

    ping = AsyncMock(return_value=True)

    # when
    with (
        patch.object(cookie_manager.redis_client, "ping", new=ping),
        patch("redis.asyncio.Redis.from_url", side_effect=AssertionError("client built")) as built,
        patch("redis.asyncio.ConnectionPool.from_url", side_effect=AssertionError("pool built")) as pool,
    ):
        results = [await probe_redis() for _ in range(3)]

    # then
    assert results == [ProbeResult(status="ok")] * 3
    assert ping.await_count == 3
    built.assert_not_called()
    pool.assert_not_called()


@pytest.mark.asyncio
async def test_probe_redis_error_path_logs_only_the_failure_type(caplog: pytest.LogCaptureFixture) -> None:
    # given
    from redis.exceptions import ConnectionError as RedisConnectionError

    from src.api.readiness import probe_redis
    from src.reader.cloudflare.cookie_manager import cookie_manager

    failing = AsyncMock(side_effect=RedisConnectionError("redis://user:pw-hunter2@host/0 down"))

    # when
    with caplog.at_level("DEBUG"), patch.object(cookie_manager.redis_client, "ping", new=failing):
        result = await probe_redis()

    # then
    assert result == ProbeResult(status="error")
    assert "/ready: redis probe failed: ConnectionError" in caplog.text
    assert "hunter2" not in caplog.text


@pytest.mark.asyncio
async def test_probe_searxng_ok() -> None:
    # given
    from src.api.readiness import probe_searxng

    response = MagicMock()
    response.status_code = 200
    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.get = AsyncMock(return_value=response)
    # when
    with patch("src.api.readiness.httpx.AsyncClient", return_value=mock_client):
        result = await probe_searxng()
    # then
    assert result.status == "ok"


@pytest.mark.asyncio
async def test_probe_searxng_non_200_is_error() -> None:
    # given
    from src.api.readiness import probe_searxng

    response = MagicMock()
    response.status_code = 503
    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.get = AsyncMock(return_value=response)
    # when
    with patch("src.api.readiness.httpx.AsyncClient", return_value=mock_client):
        result = await probe_searxng()
    # then
    assert result == ProbeResult(status="error")


@pytest.mark.asyncio
async def test_probe_searxng_exception_redacted() -> None:
    # given
    from src.api.readiness import probe_searxng

    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.get = AsyncMock(side_effect=RuntimeError("dns nope"))
    # when
    with patch("src.api.readiness.httpx.AsyncClient", return_value=mock_client):
        result = await probe_searxng()
    # then
    assert result == ProbeResult(status="error")


def test_probe_searxng_breaker_closed() -> None:
    # given
    from src.api import readiness as readiness_module

    # when
    with patch("src.api.readiness.searxng_breaker") as mock_breaker:
        mock_breaker.state = BreakerState.CLOSED
        result = readiness_module.probe_searxng_breaker()
    # then
    assert result == ProbeResult(status="ok", details={"breaker": "closed"})


def test_probe_searxng_breaker_open() -> None:
    # given
    from src.api import readiness as readiness_module

    # when
    with patch("src.api.readiness.searxng_breaker") as mock_breaker:
        mock_breaker.state = BreakerState.OPEN
        result = readiness_module.probe_searxng_breaker()
    # then
    assert result == ProbeResult(status="degraded", details={"breaker": "open"})


def test_probe_searxng_breaker_half_open() -> None:
    # given
    from src.api import readiness as readiness_module

    # when
    with patch("src.api.readiness.searxng_breaker") as mock_breaker:
        mock_breaker.state = BreakerState.HALF_OPEN
        result = readiness_module.probe_searxng_breaker()
    # then
    assert result == ProbeResult(status="degraded", details={"breaker": "half_open"})


@pytest.fixture
def downloads_app(monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    import src.main as main_module

    monkeypatch.setattr(main_module, "register_download_tools", MagicMock())

    def build(scan_mode: str = "off") -> Any:
        monkeypatch.setattr(settings, "ASCEND_MODULES", ("web-download",))
        monkeypatch.setattr(settings, "DOWNLOAD_SCAN_MODE", scan_mode)
        return main_module.create_app()

    return build


async def _ready_body(
    app: Any, object_store: ProbeResult, scanner: ProbeResult
) -> tuple[int, dict[str, Any]]:
    patches = _patch_all_ok()
    advisory = (
        patch("src.api.readiness.probe_object_store", new=AsyncMock(return_value=object_store)),
        patch("src.api.readiness.probe_download_scanner", new=AsyncMock(return_value=scanner)),
    )
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    with patches[0], patches[1], patches[2], advisory[0], advisory[1]:
        async with AsyncClient(transport=transport, base_url="http://testserver") as api:
            response = await api.get("/ready")
    return response.status_code, response.json()


async def test_ready_stays_ready_with_the_object_store_down(downloads_app: Callable[..., Any]) -> None:
    # given
    app = downloads_app()

    # when
    status_code, body = await _ready_body(app, ProbeResult(status="error"), _ok())

    # then
    assert status_code == 200
    assert body["status"] == "ready"
    assert body["advisory"] == {"object_store": {"status": "error"}}


async def test_ready_stays_ready_with_object_store_and_scanner_down_in_clamav_mode(
    downloads_app: Callable[..., Any],
) -> None:
    # given
    app = downloads_app("clamav")

    # when
    status_code, body = await _ready_body(app, ProbeResult(status="error"), ProbeResult(status="error"))

    # then
    assert status_code == 200
    assert set(body) == {"status", "service", "version", "checks", "advisory"}
    assert body["status"] == "ready"
    assert set(body["checks"]) == {"redis", "searxng", "searxng_breaker"}
    assert body["advisory"] == {"object_store": {"status": "error"}, "download_scanner": {"status": "error"}}


async def test_ready_shows_ok_advisory_components_when_the_stores_answer(
    downloads_app: Callable[..., Any],
) -> None:
    # given
    app = downloads_app("clamav")

    # when
    status_code, body = await _ready_body(app, _ok(), _ok())

    # then
    assert status_code == 200
    assert body["advisory"] == {"object_store": {"status": "ok"}, "download_scanner": {"status": "ok"}}


async def test_ready_has_no_advisory_section_while_downloads_are_off(client: AsyncClient) -> None:
    # given
    patches = _patch_all_ok()

    # when
    with patches[0], patches[1], patches[2]:
        response = await client.get("/ready")

    # then
    assert response.status_code == 200
    assert "advisory" not in response.json()


@pytest.mark.parametrize(
    ("modules", "scan_mode", "expected"),
    [
        ((), "off", set()),
        ((), "clamav", set()),
        (("web-download",), "off", {"object_store"}),
        (("web-download",), "clamav", {"object_store", "download_scanner"}),
    ],
)
def test_advisory_probes_follow_the_download_module_and_the_scan_mode(
    modules: tuple[str, ...], scan_mode: str, expected: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    from src.main import advisory_probes

    monkeypatch.setattr(settings, "ASCEND_MODULES", modules)
    monkeypatch.setattr(settings, "DOWNLOAD_SCAN_MODE", scan_mode)

    # when
    probes = advisory_probes()

    # then
    assert set(probes) == expected


async def test_the_registered_advisory_probes_call_the_readiness_probes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    from src.main import advisory_probes

    monkeypatch.setattr(settings, "ASCEND_MODULES", ("web-download",))
    monkeypatch.setattr(settings, "DOWNLOAD_SCAN_MODE", "clamav")
    probes = advisory_probes()
    object_store = AsyncMock(return_value=_ok())
    scanner = AsyncMock(return_value=ProbeResult(status="error"))

    # when
    with (
        patch("src.api.readiness.probe_object_store", new=object_store),
        patch("src.api.readiness.probe_download_scanner", new=scanner),
    ):
        results = [await probe() for probe in probes.values()]  # type: ignore[misc]

    # then
    assert results == [_ok(), ProbeResult(status="error")]


def _stubbed_store() -> tuple[ObjectStore, Stubber]:
    client = boto3.client(
        "s3", region_name="us-east-1", aws_access_key_id="test", aws_secret_access_key=secrets.token_hex(8)
    )
    stubber = Stubber(client)
    stubber.activate()
    return ObjectStore(client), stubber


async def test_probe_object_store_is_ok_when_both_download_buckets_answer() -> None:
    # given
    from src.api import readiness as readiness_module

    store, stubber = _stubbed_store()
    stubber.add_response("head_bucket", {}, {"Bucket": settings.DOWNLOAD_S3_BUCKET})
    stubber.add_response("head_bucket", {}, {"Bucket": settings.DOWNLOAD_KEPT_S3_BUCKET})

    # when
    with patch("src.api.readiness._probe_object_store", return_value=store):
        result = await readiness_module.probe_object_store()

    # then
    assert result == _ok()
    stubber.assert_no_pending_responses()


async def test_probe_object_store_is_error_when_a_bucket_is_missing(caplog: pytest.LogCaptureFixture) -> None:
    # given
    from src.api import readiness as readiness_module

    store, stubber = _stubbed_store()
    stubber.add_response("head_bucket", {}, {"Bucket": settings.DOWNLOAD_S3_BUCKET})
    stubber.add_client_error("head_bucket", service_error_code="404", http_status_code=404)

    # when
    with patch("src.api.readiness._probe_object_store", return_value=store):
        result = await readiness_module.probe_object_store()

    # then
    assert result == ProbeResult(status="error")
    assert "object_store probe failed: ClientError" in caplog.text
    stubber.assert_no_pending_responses()


def test_the_object_store_probe_uses_the_readiness_timeout_and_one_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    from src.api import readiness as readiness_module

    monkeypatch.setattr(settings, "READINESS_PROBE_TIMEOUT_SECONDS", 1.5)
    monkeypatch.setattr(settings, "OBJECT_STORE_S3_ENDPOINT", "http://floci.test:4566")
    readiness_module._probe_object_store.cache_clear()

    # when
    store = readiness_module._probe_object_store()

    # then
    config: Any = store._client.meta.config
    assert store._client.meta.endpoint_url == "http://floci.test:4566"
    assert (config.connect_timeout, config.read_timeout) == (1.5, 1.5)
    assert config.retries["total_max_attempts"] == 1
    assert readiness_module._probe_object_store() is store
    readiness_module._probe_object_store.cache_clear()


@pytest.fixture
async def clamd(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Callable[[bytes], Awaitable[None]]]:
    servers: list[asyncio.Server] = []

    async def start(answer: bytes) -> None:
        async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            assert await reader.readuntil(b"\0") == b"zPING\0"
            writer.write(answer)
            await writer.drain()
            writer.close()

        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        servers.append(server)
        monkeypatch.setattr(settings, "CLAMAV_HOST", "127.0.0.1")
        monkeypatch.setattr(settings, "CLAMAV_PORT", server.sockets[0].getsockname()[1])

    yield start
    for server in servers:
        server.close()
        await server.wait_closed()


async def test_probe_download_scanner_is_ok_when_clamd_answers_pong(
    clamd: Callable[[bytes], Awaitable[None]],
) -> None:
    # given
    from src.api.readiness import probe_download_scanner

    await clamd(b"PONG\0")

    # when
    result = await probe_download_scanner()

    # then
    assert result == _ok()


async def test_probe_download_scanner_is_error_when_clamd_answers_something_else(
    clamd: Callable[[bytes], Awaitable[None]],
) -> None:
    # given
    from src.api.readiness import probe_download_scanner

    await clamd(b"UNKNOWN COMMAND\0")

    # when
    result = await probe_download_scanner()

    # then
    assert result == ProbeResult(status="error")


async def test_probe_download_scanner_is_error_when_clamd_closes_before_answering(
    clamd: Callable[[bytes], Awaitable[None]],
) -> None:
    # given
    from src.api.readiness import probe_download_scanner

    await clamd(b"")

    # when
    result = await probe_download_scanner()

    # then
    assert result == ProbeResult(status="error")


async def test_probe_download_scanner_is_error_when_clamd_is_unreachable(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    from src.api.readiness import probe_download_scanner

    server = await asyncio.start_server(lambda _reader, _writer: None, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    monkeypatch.setattr(settings, "CLAMAV_HOST", "127.0.0.1")
    monkeypatch.setattr(settings, "CLAMAV_PORT", port)

    # when
    result = await probe_download_scanner()

    # then
    assert result == ProbeResult(status="error")
    assert "download_scanner probe failed: ConnectionRefusedError" in caplog.text


async def test_probe_download_scanner_is_error_when_clamd_takes_longer_than_the_readiness_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    from src.api.readiness import probe_download_scanner

    release = asyncio.Event()

    async def silent(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await release.wait()
        writer.close()

    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    monkeypatch.setattr(settings, "CLAMAV_HOST", "127.0.0.1")
    monkeypatch.setattr(settings, "CLAMAV_PORT", server.sockets[0].getsockname()[1])
    monkeypatch.setattr(settings, "READINESS_PROBE_TIMEOUT_SECONDS", 0.05)

    # when
    result = await probe_download_scanner()

    # then
    assert result == ProbeResult(status="error")
    release.set()
    server.close()
    await server.wait_closed()


async def test_probe_object_store_is_error_when_the_store_cannot_be_reached(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    from src.api import readiness as readiness_module

    server = await asyncio.start_server(lambda _reader, _writer: None, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    monkeypatch.setattr(settings, "OBJECT_STORE_S3_ENDPOINT", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(settings, "OBJECT_STORE_S3_ACCESS_KEY", SecretStr("test"))
    monkeypatch.setattr(settings, "OBJECT_STORE_S3_SECRET_KEY", SecretStr(secrets.token_hex(8)))
    readiness_module._probe_object_store.cache_clear()

    # when
    result = await readiness_module.probe_object_store()

    # then
    assert result == ProbeResult(status="error")
    assert "object_store probe failed: EndpointConnectionError" in caplog.text
    readiness_module._probe_object_store.cache_clear()


class _FakeMonotonic:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def test_an_advisory_probe_result_is_reused_until_the_cache_time_has_passed() -> None:
    # given
    from src.api.readiness import ADVISORY_PROBE_CACHE_SECONDS, AdvisoryProbeCache

    clock = _FakeMonotonic()
    cache = AdvisoryProbeCache(clock)
    probe = AsyncMock(side_effect=[ProbeResult(status="error"), _ok()])

    # when
    first = await cache.result("object_store", probe)
    clock.now += ADVISORY_PROBE_CACHE_SECONDS - 0.1
    reused = await cache.result("object_store", probe)
    clock.now += 0.1
    renewed = await cache.result("object_store", probe)

    # then
    assert (first, reused, renewed) == (ProbeResult(status="error"), ProbeResult(status="error"), _ok())
    assert probe.await_count == 2


async def test_each_advisory_probe_keeps_its_own_cached_result() -> None:
    # given
    from src.api.readiness import AdvisoryProbeCache

    cache = AdvisoryProbeCache(_FakeMonotonic())

    # when
    stored = await cache.result("object_store", AsyncMock(return_value=_ok()))
    scanned = await cache.result("download_scanner", AsyncMock(return_value=ProbeResult(status="error")))

    # then
    assert (stored, scanned) == (_ok(), ProbeResult(status="error"))


def test_the_advisory_probe_cache_time_is_a_few_seconds() -> None:
    # when
    from src.api.readiness import ADVISORY_PROBE_CACHE_SECONDS

    # then
    assert 0 < ADVISORY_PROBE_CACHE_SECONDS <= 10


async def test_the_registered_advisory_probes_answer_from_the_cache_on_a_quick_second_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    from src.main import advisory_probes

    monkeypatch.setattr(settings, "ASCEND_MODULES", ("web-download",))
    monkeypatch.setattr(settings, "DOWNLOAD_SCAN_MODE", "clamav")
    probes = advisory_probes()
    object_store = AsyncMock(return_value=_ok())
    scanner = AsyncMock(return_value=_ok())

    # when
    with (
        patch("src.api.readiness.probe_object_store", new=object_store),
        patch("src.api.readiness.probe_download_scanner", new=scanner),
    ):
        for _ in range(2):
            for probe in probes.values():
                answer = probe()
                assert inspect.isawaitable(answer)
                await answer

    # then
    assert (object_store.await_count, scanner.await_count) == (1, 1)
