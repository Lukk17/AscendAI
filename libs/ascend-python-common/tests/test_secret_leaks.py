import json
import logging
import time
from collections.abc import Iterator, Sequence
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.testclient import TestClient
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from limits import parse
from limits.storage import MemoryStorage
from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.util._once import Once
from pydantic import SecretStr, ValidationError
from redis.exceptions import ConnectionError as RedisConnectionError
from slowapi.errors import RateLimitExceeded
from starlette.responses import StreamingResponse
from starlette.types import Message

from ascend_python_common.app import ServiceDefinition, create_service_app
from ascend_python_common.errors import ErrorRegistry, install_error_handlers
from ascend_python_common.log_config import configure_logging
from ascend_python_common.rate_limit import build_limiter, install_rate_limiting
from ascend_python_common.secret_masking import secret_masker
from ascend_python_common.settings import (
    CsvTuple,
    RateLimit,
    ServiceSettings,
    require_http_url,
    url_origin,
)
from ascend_python_common.tracing import build_tracer_provider

PASSWORD = "hunter2"
FULLWIDTH_NUMBER_SIGN = "\N{FULLWIDTH NUMBER SIGN}"
REDIS_URL = f"redis://:{PASSWORD}@redis.internal:6379/0"
OTEL_ENDPOINT = "http://otel-collector:4317"
LIMIT = "1/minute"


class _Settings(ServiceSettings):
    REDIS_URL: SecretStr = SecretStr(REDIS_URL)
    API_PORT: int = 9917
    RATE_LIMIT_DEFAULT: RateLimit = "100/minute"
    MCP_ALLOWED_HOST_HEADERS: CsvTuple = ("testserver",)


def _raise_with_secret() -> None:
    try:
        raise RedisConnectionError(f"cannot reach {REDIS_URL}")
    except RedisConnectionError as exc:
        raise LookupError(f"lost {PASSWORD}") from exc


def _definition(**overrides: Any) -> ServiceDefinition:
    router = APIRouter()

    @router.get("/boom")
    def boom() -> None:
        _raise_with_secret()

    @router.get("/broken-stream")
    def broken_stream() -> StreamingResponse:
        def lines() -> Iterator[str]:
            yield "first"
            _raise_with_secret()

        return StreamingResponse(lines())

    server = FastMCP("leak-probe")

    @server.tool
    def explode() -> str:
        _raise_with_secret()
        return "never"

    values: dict[str, Any] = {
        "name": "leak-probe",
        "distribution": "ascend-python-common",
        "settings": _Settings(),
        "mcp": server,
        "routers": (router,),
        **overrides,
    }
    return ServiceDefinition(**values)


@pytest.fixture
def exported(monkeypatch: pytest.MonkeyPatch) -> InMemorySpanExporter:
    spans = InMemorySpanExporter()
    monkeypatch.setattr(trace, "_TRACER_PROVIDER", None)
    monkeypatch.setattr(trace, "_TRACER_PROVIDER_SET_ONCE", Once())
    monkeypatch.setattr("ascend_python_common.tracing.OTLPSpanExporter", lambda endpoint: spans)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", OTEL_ENDPOINT)
    return spans


def _finished(exported: InMemorySpanExporter) -> Sequence[ReadableSpan]:
    provider = trace.get_tracer_provider()
    assert isinstance(provider, TracerProvider)
    provider.force_flush()

    return exported.get_finished_spans()


@pytest.mark.parametrize("path", ["/boom", "/broken-stream"])
@pytest.mark.parametrize("log_format", ["json", "color"])
def test_an_unexpected_rest_error_reaches_the_log_and_the_spans_with_its_secrets_masked(
    log_format: str,
    path: str,
    exported: InMemorySpanExporter,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # given
    monkeypatch.setenv("LOG_FORMAT", log_format)
    client = TestClient(create_service_app(_definition()))
    # when: the error escapes the app, and uvicorn logs it as it does here
    with pytest.raises(LookupError) as escaped:
        client.get(path)
    logging.getLogger("uvicorn.error").error("Exception in ASGI application\n", exc_info=escaped.value)
    # then
    logged = capsys.readouterr().err
    assert PASSWORD not in logged
    assert "in _raise_with_secret" in logged
    assert "LookupError: lost ****" in logged
    assert "redis.exceptions.ConnectionError: cannot reach redis://redis.internal:6379" in logged
    spans = _finished(exported)
    assert spans
    assert all(PASSWORD not in span.to_json() for span in spans)


async def test_an_unexpected_tool_error_reaches_the_log_and_the_spans_with_its_secrets_masked(
    exported: InMemorySpanExporter, capsys: pytest.CaptureFixture[str]
) -> None:
    # given
    definition = _definition()
    create_service_app(definition)
    # when
    async with Client(definition.mcp) as client:
        with pytest.raises(ToolError, match=r"^internal: ") as refused:
            await client.call_tool("explode", {})
    # then
    assert PASSWORD not in str(refused.value)
    logged = capsys.readouterr().err
    assert "Error calling tool 'explode'" in logged
    assert "LookupError: lost ****" in logged
    assert PASSWORD not in logged
    spans = _finished(exported)
    assert any(span.name == "tools/call explode" for span in spans)
    assert all(PASSWORD not in span.to_json() for span in spans)


async def test_a_failed_startup_is_logged_with_its_secrets_masked(capsys: pytest.CaptureFixture[str]) -> None:
    # given
    @asynccontextmanager
    async def failing_lifespan() -> Any:
        _raise_with_secret()
        yield

    app = create_service_app(_definition(lifespan=failing_lifespan()))

    async def receive() -> Message:
        return {"type": "lifespan.startup"}

    async def send(message: Message) -> None:
        logging.getLogger("uvicorn.error").error(message["message"])

    # when: uvicorn logs the message of the failure as it does here
    with pytest.raises(ExceptionGroup):
        await app({"type": "lifespan", "asgi": {"version": "3.0"}, "state": {}}, receive, send)
    # then
    logged = capsys.readouterr().err
    assert "LookupError: lost ****" in logged
    assert PASSWORD not in logged


@pytest.mark.parametrize("log_format", ["json", "color"])
def test_a_log_line_masks_the_secrets_in_its_arguments_its_exception_group_and_its_extra_fields(
    log_format: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # given
    monkeypatch.setenv("LOG_FORMAT", log_format)
    configure_logging("leak-probe", _Settings())
    group = ExceptionGroup("2 failures", [LookupError(f"first {PASSWORD}"), KeyError(f"second '{PASSWORD}'")])
    # when
    logging.getLogger("leak-probe").error(
        "sent %s to %r",
        PASSWORD,
        {"url": REDIS_URL},
        exc_info=group,
        stack_info=True,
        extra={"target": REDIS_URL, "tried": [PASSWORD]},
    )
    # then
    logged = capsys.readouterr().err
    assert PASSWORD not in logged
    assert "sent **** to {'url': 'redis://redis.internal:6379'}" in logged
    assert "LookupError: first ****" in logged
    assert "KeyError" in logged
    if log_format == "json":
        fields = json.loads(logged)
        assert fields["target"] == "redis://redis.internal:6379"
        assert fields["tried"] == ["****"]


@pytest.mark.parametrize("log_format", ["json", "color"])
def test_a_line_that_cannot_be_masked_is_kept_without_its_text(
    log_format: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # given
    def fail(text: str) -> str:
        raise RecursionError(text)

    monkeypatch.setenv("LOG_FORMAT", log_format)
    configure_logging("leak-probe", _Settings())
    monkeypatch.setattr(secret_masker, "mask", fail)
    # when
    logging.getLogger("leak-probe").error("lost %s", PASSWORD)
    # then
    logged = capsys.readouterr().err
    assert PASSWORD not in logged
    assert "ERROR" in logged
    assert "text withheld" in logged
    assert "RecursionError at test_secret_leaks:" in logged


def test_a_line_with_arguments_that_do_not_fit_is_kept_without_its_text(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # given
    configure_logging("leak-probe", _Settings())
    # when
    logging.getLogger("leak-probe").error("lost %d", PASSWORD)
    # then
    logged = capsys.readouterr().err
    assert PASSWORD not in logged
    assert "TypeError at test_secret_leaks:" in json.loads(logged)["message"]


def _exported_span() -> ReadableSpan:
    exported = InMemorySpanExporter()
    provider = build_tracer_provider("leak-probe", otel_endpoint=OTEL_ENDPOINT, exporter=exported)
    tracer = provider.get_tracer("leak-probe")

    @tracer.start_as_current_span(
        "work", attributes={"target": REDIS_URL, "tried": ["x", PASSWORD], "page": 1}
    )
    def work() -> None:
        trace.get_current_span().add_event("step", {"page": 1, "sizes": [1, 2]})
        _raise_with_secret()

    with pytest.raises(LookupError):
        work()
    provider.shutdown()
    [finished] = exported.get_finished_spans()

    return finished


def test_an_exported_span_masks_the_secrets_in_its_attributes_events_and_status() -> None:
    # given
    _Settings()
    # when
    finished = _exported_span()
    # then
    assert PASSWORD not in finished.to_json()
    assert dict(finished.attributes or {}) == {
        "target": "redis://redis.internal:6379",
        "tried": ["x", "****"],
        "page": 1,
    }
    assert finished.status.status_code is trace.StatusCode.ERROR
    assert finished.status.description == "LookupError: lost ****"
    step, failure = finished.events
    assert (step.name, dict(step.attributes or {})) == ("step", {"page": 1, "sizes": [1, 2]})
    assert (failure.attributes or {})["exception.message"] == "lost ****"
    assert "in _raise_with_secret" in str((failure.attributes or {})["exception.stacktrace"])


def test_a_span_whose_texts_cannot_be_masked_is_exported_without_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    def fail(text: str) -> str:
        raise RecursionError(text)

    monkeypatch.setattr(secret_masker, "mask", fail)
    # when
    finished = _exported_span()
    # then
    assert PASSWORD not in finished.to_json()
    assert (
        finished.status.description
        == "text withheld, it could not be shown with its secrets masked (RecursionError)"
    )


def test_the_span_exporter_gets_no_user_info(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    endpoints: list[str] = []

    def record(endpoint: str) -> InMemorySpanExporter:
        endpoints.append(endpoint)
        return InMemorySpanExporter()

    monkeypatch.setattr("ascend_python_common.tracing.OTLPSpanExporter", record)
    # when
    build_tracer_provider("leak-probe", otel_endpoint=f"http://user:{PASSWORD}@collector:4317").shutdown()
    # then
    assert endpoints == ["http://collector:4317"]


@pytest.mark.parametrize(
    "storage_uri",
    [
        f"rediss+unknown://:{PASSWORD}@redis.internal:6379/0",
        f"redis://:{PASSWORD}@redis.internal:port{PASSWORD}/0",
        SecretStr(f"redis://:{PASSWORD}@redis.internal:6379/0?socket_timeout={PASSWORD}"),
    ],
    ids=["unknown-scheme", "unreadable-port", "unreadable-option"],
)
def test_a_rate_limit_storage_that_cannot_be_built_is_refused_without_its_address(
    storage_uri: SecretStr | str,
) -> None:
    # when
    with pytest.raises(ValueError, match="rate limit storage cannot be built") as refused:
        build_limiter(LIMIT, storage_uri)
    # then
    assert PASSWORD not in str(refused.value)
    assert refused.value.__cause__ is None
    assert refused.value.__context__ is None


@pytest.mark.parametrize(
    "url",
    [
        f"http://bob%3A{PASSWORD}%40collector:4317/",
        f"http://bob:4711%2F{PASSWORD}%40collector:4317",
        f"http://bob:4711/{PASSWORD}%40collector:4317",
        f"http://bob:4711?{PASSWORD}%40collector:4317",
        f"http://bob:4711#{PASSWORD}%40collector:4317",
        f"http://bob:{PASSWORD}@collector{FULLWIDTH_NUMBER_SIGN}internal:4317",
        f"http://bob:{PASSWORD}@[::1:4317",
    ],
    ids=["host", "port", "path", "query", "fragment", "normalization", "unparsable"],
)
def test_url_origin_shows_nothing_of_a_url_whose_user_info_it_cannot_tell_from_the_host(url: str) -> None:
    # when
    shown = url_origin(url)
    # then
    assert shown == ""


def test_url_origin_keeps_an_ipv6_zone() -> None:
    # when
    shown = url_origin(f"redis://:{PASSWORD}@[fe80::1%25eth0]:6379/0")
    # then
    assert shown == "redis://[fe80::1%25eth0]:6379"


@pytest.mark.parametrize(
    "url",
    [
        f"http://bob:{PASSWORD}@collector{FULLWIDTH_NUMBER_SIGN}internal:4317",
        f"http://bob:{PASSWORD}@[::1:4317",
    ],
    ids=["normalization", "unparsable"],
)
@pytest.mark.parametrize("base_only", [True, False])
def test_an_unparsable_http_url_is_refused_without_its_text(url: str, base_only: bool) -> None:
    # when
    with pytest.raises(ValueError, match="COLLECTOR_URL must be an absolute http or https URL") as refused:
        require_http_url("COLLECTOR_URL", url, base_only=base_only)
    # then
    assert PASSWORD not in str(refused.value)
    assert "internal" not in str(refused.value)
    assert refused.value.__cause__ is None
    assert refused.value.__context__ is None


@pytest.mark.parametrize(
    "endpoint",
    [f"http://bob:4711/{PASSWORD}@collector:4317", f"http://bob%3A{PASSWORD}%40collector:4317"],
    ids=["slash-in-the-password", "encoded-user-part"],
)
def test_a_collector_address_whose_host_holds_a_user_part_is_refused_without_its_text(
    endpoint: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", endpoint)
    # when
    with pytest.raises(ValidationError, match="its host cannot be told from a user part") as refused:
        _Settings()
    # then
    assert PASSWORD not in str(refused.value)
    assert "bob" not in str(refused.value)


def test_a_refused_rate_limit_carries_no_inner_error(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setenv("RATE_LIMIT_DEFAULT", "often")
    # when
    with pytest.raises(ValidationError) as refused_setting:
        _Settings()
    with pytest.raises(ValueError, match="invalid rate limit 'often'") as refused_limit:
        build_limiter("often")
    # then
    inner = refused_setting.value.errors()[0]["ctx"]["error"]
    assert inner.__cause__ is None
    assert inner.__context__ is None
    assert refused_limit.value.__cause__ is None
    assert refused_limit.value.__context__ is None


class _FailingStorage(MemoryStorage):
    def __init__(self, *, hits_fail: bool = False, reads_fail: bool = False) -> None:
        super().__init__()
        self.hits_fail = hits_fail
        self.reads_fail = reads_fail

    def incr(self, key: str, expiry: float, amount: int = 1) -> int:
        if self.hits_fail:
            raise RedisConnectionError(f"cannot reach {REDIS_URL}")
        return super().incr(key, expiry, amount)

    def get_expiry(self, key: str) -> float:
        if self.reads_fail:
            raise RedisConnectionError(f"cannot reach {REDIS_URL}")
        return super().get_expiry(key)


def _limiter_on(storage: MemoryStorage) -> Any:
    limiter = cast("Any", build_limiter(LIMIT))
    limiter._storage = storage
    limiter._limiter.storage = storage

    return limiter


def _app_with(limiter: Any) -> TestClient:
    app = FastAPI()
    install_rate_limiting(app, limiter)
    install_error_handlers(app, ErrorRegistry())

    @app.get("/plain")
    def plain() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/decorated")
    @limiter.limit(LIMIT)  # type: ignore[untyped-decorator]
    def decorated(request: Request, response: Response) -> dict[str, str]:
        return {"status": "ok"}

    return TestClient(app)


@pytest.mark.parametrize("path", ["/plain", "/decorated"])
def test_a_storage_failure_while_the_headers_are_built_leaves_the_answer_and_its_headers(path: str) -> None:
    # given
    client = _app_with(_limiter_on(_FailingStorage(reads_fail=True)))
    # when
    answered = client.get(path)
    # then
    assert answered.status_code == 200
    assert answered.json() == {"status": "ok"}
    assert answered.headers["X-RateLimit-Limit"] == "1"


@pytest.mark.parametrize("path", ["/plain", "/decorated"])
def test_a_storage_failure_while_a_refusal_is_built_still_answers_429_with_its_headers(path: str) -> None:
    # given: the window is used up before the storage stops answering
    storage = _FailingStorage()
    client = _app_with(_limiter_on(storage))
    assert client.get(path).status_code == 200
    storage.reads_fail = True
    # when
    refused = client.get(path)
    # then
    assert refused.status_code == 429
    assert refused.json()["code"] == "rate_limited"
    assert refused.headers["X-RateLimit-Remaining"] == "0"
    assert 1 <= int(refused.headers["Retry-After"]) <= 60
    assert int(refused.headers["X-RateLimit-Reset"]) >= int(time.time())


def test_a_refusal_after_a_storage_failure_carries_no_storage_error() -> None:
    # given: the in-memory fallback window is used up, then the storage fails
    limiter = _limiter_on(_FailingStorage(hits_fail=True))

    def endpoint() -> None:
        return None

    scope = {"type": "http", "path": "/plain", "method": "GET", "headers": [], "client": ("10.0.0.1", 1)}
    request = Request(scope)
    limiter._fallback_limiter.hit(parse(LIMIT), "10.0.0.1", "/plain")
    # when
    with pytest.raises(RateLimitExceeded) as refused:
        limiter._check_request_limit(request, endpoint)
    # then
    assert refused.value.__cause__ is None
    assert refused.value.__context__ is None


async def test_a_tool_error_after_a_storage_failure_carries_no_storage_error() -> None:
    # given
    from ascend_python_common.rate_limit import McpRateLimitMiddleware

    limiter = _limiter_on(_FailingStorage(hits_fail=True))
    middleware = McpRateLimitMiddleware(limiter, LIMIT)
    context = cast("Any", SimpleNamespace(message=SimpleNamespace(name="echo"), fastmcp_context=None))

    async def fail(context: Any) -> Any:
        raise LookupError("no such page")

    # when
    with pytest.raises(LookupError) as raised:
        await middleware.on_call_tool(context, fail)
    # then
    assert raised.value.__context__ is None


def test_a_service_definition_shows_no_secret() -> None:
    # given
    class _Keyed(_Settings):
        API_KEY: str = PASSWORD

    # when
    definition = _definition(settings=_Keyed(), rate_limit_storage_uri=REDIS_URL)
    # then
    assert PASSWORD not in repr(definition)
    assert definition.rate_limit_storage_uri == SecretStr(REDIS_URL)
