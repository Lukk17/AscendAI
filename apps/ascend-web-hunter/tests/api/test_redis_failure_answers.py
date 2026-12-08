"""A Redis failure on a crawl job route or tool, and while closing the intervention window of another
container, answers 503 `storage_unavailable` on REST and the `storage_unavailable: ` tool error on MCP,
and no Redis error text reaches the answer or a log line."""

import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastmcp.exceptions import ToolError
from httpx import AsyncClient
from redis.exceptions import ConnectionError as RedisConnectionError

from src.api.mcp.mcp_server import (
    crawl_cancel_job,
    crawl_job_status,
    crawl_list_jobs,
    crawl_submit,
    session_cancel_intervention,
)
from src.crawl import job_service as job_service_module
from src.crawl.job_service import job_service
from src.reader.novnc.flow_registry import NoVNCFlow, flow_key_for, novnc_flow_registry
from tests.reader.novnc.test_flow_registry import FakeRedis as FlowRedis

_SECRET = "redis://:hunter2@redis.internal:6379"
_JOB_ID = "0123456789abcdef0123456789abcdef"
_FLOW_ID = "0123456789ab"
_SITE = "https://other-copy.example.com/login"
_CRAWL_DETAIL = "The crawl job store could not be reached."
_FLOW_DETAIL = "The intervention window store could not be reached."


class _LostRedis:
    """A Redis client whose every command fails with a text that holds the REDIS_URL password."""

    def __getattr__(self, _name: str) -> Any:
        async def refuse(*_args: Any, **_kwargs: Any) -> Any:
            raise RedisConnectionError(f"lost the connection to {_SECRET}")

        return refuse

    async def scan_iter(self, **_options: Any) -> AsyncIterator[str]:
        for key in await self.keys():
            yield key


@pytest.fixture
def lost_crawl_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(job_service, "_client", _LostRedis())
    monkeypatch.setattr(job_service_module, "check_fetch_uri", AsyncMock())


@pytest.fixture
def remote_flow_with_lost_writes(monkeypatch: pytest.MonkeyPatch) -> FlowRedis:
    fake = FlowRedis()
    remote = NoVNCFlow.from_record(
        {
            "flow_id": _FLOW_ID,
            "key": flow_key_for(_SITE, "default"),
            "url": _SITE,
            "profile": "default",
            "intervention_type": "login",
            "window": {"slot": 0, "x": 0, "y": 0, "width": 1280, "height": 800},
            "vnc_url": "http://other-copy/vnc.html",
            "started_at": time.time(),
            "request_id": "other",
        }
    )
    fake._data[f"novnc_flow:{remote.key}"] = (json.dumps(remote.to_record()), None)
    monkeypatch.setattr(novnc_flow_registry, "_redis", fake)
    monkeypatch.setattr(fake, "set", AsyncMock(side_effect=RedisConnectionError(f"lost {_SECRET}")))
    return fake


def _assert_storage_unavailable(status: int, body: dict[str, Any], instance: str, detail: str) -> None:
    assert status == 503
    assert body["code"] == "storage_unavailable"
    assert body["status"] == 503
    assert body["detail"] == detail
    assert body["instance"] == instance


def _assert_no_redis_text(caplog: pytest.LogCaptureFixture) -> None:
    assert "hunter2" not in caplog.text
    assert "lost the connection" not in caplog.text
    for record in caplog.records:
        if record.exc_info is None or record.exc_info[1] is None:
            continue
        assert record.exc_info[1].__cause__ is None
        assert record.exc_info[1].__context__ is None


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/v1/crawl/jobs"),
        ("GET", f"/api/v1/crawl/jobs/{_JOB_ID}"),
        ("GET", "/api/v1/crawl/jobs"),
        ("DELETE", f"/api/v1/crawl/jobs/{_JOB_ID}"),
    ],
)
@pytest.mark.usefixtures("lost_crawl_redis")
async def test_a_crawl_route_whose_redis_fails_answers_503_storage_unavailable_with_no_redis_text(
    client: AsyncClient, caplog: pytest.LogCaptureFixture, method: str, path: str
) -> None:
    # given
    body = {"seeds": ["https://example.com/"]} if method == "POST" else None

    # when
    with caplog.at_level(logging.DEBUG):
        response = await client.request(method, path, json=body)

    # then
    _assert_storage_unavailable(response.status_code, response.json(), path, _CRAWL_DETAIL)
    assert "hunter2" not in response.text
    _assert_no_redis_text(caplog)


_CRAWL_TOOLS: dict[str, Callable[[], Awaitable[object]]] = {
    "crawl_submit": lambda: crawl_submit(seeds=["https://example.com/"]),
    "crawl_job_status": lambda: crawl_job_status(_JOB_ID),
    "crawl_list_jobs": crawl_list_jobs,
    "crawl_cancel_job": lambda: crawl_cancel_job(_JOB_ID),
}


@pytest.mark.parametrize("tool", sorted(_CRAWL_TOOLS))
@pytest.mark.usefixtures("lost_crawl_redis")
async def test_a_crawl_tool_whose_redis_fails_is_the_storage_unavailable_tool_error_with_no_redis_text(
    caplog: pytest.LogCaptureFixture, tool: str
) -> None:
    # when
    with caplog.at_level(logging.DEBUG), pytest.raises(ToolError) as raised:
        await _CRAWL_TOOLS[tool]()

    # then
    assert str(raised.value) == f"storage_unavailable: {_CRAWL_DETAIL}"
    assert raised.value.__cause__ is not None
    assert raised.value.__cause__.__cause__ is None
    assert raised.value.__cause__.__context__ is None
    _assert_no_redis_text(caplog)


async def test_closing_the_window_of_another_container_while_redis_fails_answers_503_and_keeps_its_record(
    client: AsyncClient, caplog: pytest.LogCaptureFixture, remote_flow_with_lost_writes: FlowRedis
) -> None:
    # given
    path = f"/api/v2/session/interventions/{_FLOW_ID}"

    # when
    with caplog.at_level(logging.DEBUG):
        response = await client.delete(path)

    # then
    _assert_storage_unavailable(response.status_code, response.json(), path, _FLOW_DETAIL)
    assert "hunter2" not in response.text
    assert await remote_flow_with_lost_writes.get(f"novnc_flow:{flow_key_for(_SITE, 'default')}") is not None
    _assert_no_redis_text(caplog)


@pytest.mark.usefixtures("remote_flow_with_lost_writes")
async def test_the_mcp_close_of_another_containers_window_while_redis_fails_is_storage_unavailable(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # when
    with caplog.at_level(logging.DEBUG), pytest.raises(ToolError) as raised:
        await session_cancel_intervention(_FLOW_ID)

    # then
    assert str(raised.value) == f"storage_unavailable: {_FLOW_DETAIL}"
    _assert_no_redis_text(caplog)


async def test_a_lost_redis_command_names_the_password_so_the_tests_above_prove_it_never_leaks() -> None:
    # when
    with pytest.raises(RedisConnectionError) as raised:
        await _LostRedis().get("any")

    # then
    assert "hunter2" in str(raised.value)
