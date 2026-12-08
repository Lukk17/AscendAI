"""Every crawl worker warning about a Redis failure names the failure type and never the Redis error text."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from fakeredis.aioredis import FakeRedis
from redis.exceptions import ConnectionError as RedisConnectionError

from src.crawl.keys import runnable_member
from src.crawl.models import JobRecord
from src.crawl.worker import PageWrite, Worker
from tests.crawl.test_worker import FakeReader, FakeResults, _make_worker, _submit

_REDIS_FAILURE_TEXT = "lost the connection to redis://:hunter2@redis.internal:6379"


async def _failing(*_args: Any, **_kwargs: Any) -> Any:
    raise RedisConnectionError(_REDIS_FAILURE_TEXT)


async def _malformed_members() -> list[str]:
    return ["malformed"]


async def _runnable_read(worker: Worker, _record: JobRecord, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker._frontier, "list_runnable", _failing)
    await worker.run_once()


async def _sweep_of_job(worker: Worker, _record: JobRecord, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker._frontier, "list_runnable", _malformed_members)
    monkeypatch.setattr(worker._frontier, "remove_runnable_member", _failing)
    await worker.run_once()


async def _job_read(worker: Worker, _record: JobRecord, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker, "_load_record", _failing)
    await worker.run_once()


async def _claim(worker: Worker, _record: JobRecord, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker._frontier, "claim", _failing)
    await worker.run_once()


async def _page_processing(worker: Worker, _record: JobRecord, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker._recrawl, "read", _failing)
    await worker.run_once()


async def _sitemap_seed_write(worker: Worker, record: JobRecord, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker._frontier, "add_urls", _failing)
    await worker._queue_new("acme", record.job_id, record, ["https://example.com/a"], 1)


async def _recrawl_write(worker: Worker, _record: JobRecord, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker._recrawl, "write", _failing)
    await worker.run_once()


async def _finish(worker: Worker, _record: JobRecord, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker._frontier, "finish", _failing)
    await worker.run_once()


async def _take_back(worker: Worker, _record: JobRecord, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker._recrawl, "revert", _failing)
    await worker._take_back("acme", PageWrite("page-key", "scope", "https://example.com/", "value", None))


async def _finalize(worker: Worker, record: JobRecord, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker._client, "get", _failing)
    await worker._finalize("acme", record.job_id, runnable_member("acme", record.job_id))


@pytest.mark.parametrize(
    ("warning_start", "failing_step"),
    [
        ("crawl: runnable read failed", _runnable_read),
        ("crawl: sweep of job malformed failed", _sweep_of_job),
        ("crawl: job read failed for", _job_read),
        ("crawl: claim failed for", _claim),
        ("crawl: page processing of https://example.com/ failed", _page_processing),
        ("crawl: sitemap seed write failed for", _sitemap_seed_write),
        ("crawl: recrawl write failed for https://example.com/", _recrawl_write),
        ("crawl: finish failed for", _finish),
        ("crawl: cleanup of cancelled page page-key failed", _take_back),
        ("crawl: finalize failed for", _finalize),
    ],
)
async def test_a_redis_failure_warning_names_the_failure_type_and_never_its_text(
    warning_start: str,
    failing_step: Callable[[Worker, JobRecord, pytest.MonkeyPatch], Awaitable[None]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    redis = FakeRedis(decode_responses=True)
    worker = _make_worker(redis, FakeReader(), FakeResults(), monkeypatch)
    _, record = await _submit(redis, ["https://example.com/"])

    # when
    with caplog.at_level("WARNING", logger="src.crawl.worker"):
        await failing_step(worker, record, monkeypatch)

    # then
    warnings = [message for message in caplog.messages if message.startswith(warning_start)]
    assert len(warnings) == 1
    assert warnings[0].endswith(": ConnectionError")
    assert "hunter2" not in caplog.text


async def test_a_failed_worker_sweep_warning_names_the_failure_type_and_never_its_text(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    redis = FakeRedis(decode_responses=True)
    worker = _make_worker(redis, FakeReader(), FakeResults(), monkeypatch)
    stop = asyncio.Event()

    async def failing_once() -> bool:
        stop.set()
        raise RedisConnectionError(_REDIS_FAILURE_TEXT)

    monkeypatch.setattr(worker, "run_once", failing_once)

    # when
    with caplog.at_level("WARNING", logger="src.crawl.worker"):
        await worker.run_forever(stop)

    # then
    assert "crawl: worker sweep failed: ConnectionError" in caplog.messages
    assert "hunter2" not in caplog.text


async def test_a_failed_page_read_warning_names_the_failure_type_and_never_its_text(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    redis = FakeRedis(decode_responses=True)
    worker = _make_worker(redis, FakeReader(), FakeResults(), monkeypatch)
    _, record = await _submit(redis, ["https://example.com/"])
    monkeypatch.setattr(worker, "_read", _failing)

    # when
    with caplog.at_level("WARNING", logger="src.crawl.worker"):
        await worker._extract(record, "https://example.com/?token=t0k3n")

    # then
    assert "crawl: read of https://example.com/ failed: ConnectionError" in caplog.messages
    assert "hunter2" not in caplog.text
