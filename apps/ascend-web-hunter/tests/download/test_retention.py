import asyncio
import hashlib
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import redis.asyncio as redis

from src.config.config import settings
from src.download.download_store import DownloadStore, bucket_status, expiry_rule_status
from src.download.models import DownloadMeta, ScanRecord
from src.download.retention import RETENTION_LOCK_KEY, RetentionSweep, start_retention_sweep
from src.observability.metrics import DOWNLOAD_RETENTION_SWEEPS_TOTAL
from tests.download.conftest import BrokenRedis, FakeClock, MemoryObjectStore

_NOW = datetime(2026, 11, 11, 12, 0, 0, tzinfo=UTC)


def _meta(seed: str, fetched: datetime) -> DownloadMeta:
    file_id = hashlib.sha256(seed.encode()).hexdigest()
    return DownloadMeta(
        download_id=file_id,
        file_name="a.pdf",
        family="pdf",
        content_type="application/pdf",
        size_bytes=1,
        sha256=file_id,
        source_url="https://files.example.test/a.pdf",
        source_host="files.example.test",
        first_fetched_at=fetched,
        last_fetched_at=fetched,
        fetch_count=1,
        fetch_path="direct",
        scan=ScanRecord(status="skipped"),
    )


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(_NOW)


@pytest.fixture
def objects() -> MemoryObjectStore:
    return MemoryObjectStore()


@pytest.fixture
def store(objects: MemoryObjectStore, clock: FakeClock) -> DownloadStore:
    return DownloadStore(
        objects, redis.Redis.from_url(settings.REDIS_URL.get_secret_value(), decode_responses=True), clock
    )


@pytest.fixture
def body(tmp_path: Path) -> Path:
    path = tmp_path / "body"
    path.write_bytes(b"x")
    return path


def _sweeps(outcome: str) -> float:
    return float(DOWNLOAD_RETENTION_SWEEPS_TOTAL.labels(outcome=outcome)._value.get())


async def test_a_round_deletes_a_file_fetched_25_hours_ago_and_keeps_one_fetched_2_hours_ago(
    store: DownloadStore, clock: FakeClock, body: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    old = _meta("old", _NOW - timedelta(hours=25))
    recent = _meta("recent", _NOW - timedelta(hours=2))
    other_tenant = _meta("other", _NOW - timedelta(hours=26))
    for tenant, meta in (("acme", old), ("acme", recent), ("default", other_tenant)):
        await store.store_new(tenant, body, meta)
    await store.keep("acme", old.download_id, None)
    caplog.set_level(logging.INFO, logger="src.download.retention")
    before = _sweeps("swept")

    # when
    outcome = await RetentionSweep(store, clock).run_round()

    # then
    assert outcome == "swept"
    assert _sweeps("swept") - before == 1
    assert await store.find("acme", old.download_id) is None
    assert await store.find("acme", recent.download_id) is not None
    assert await store.find("default", other_tenant.download_id) is None
    assert (await store.kept_get("acme", old.download_id)).download_id == old.download_id
    assert "tenant acme, 1 downloads deleted" in caplog.text
    assert "tenant default, 1 downloads deleted" in caplog.text


async def test_a_round_is_skipped_while_another_process_holds_the_lock(
    store: DownloadStore, body: Path
) -> None:
    # given
    old = _meta("old", _NOW - timedelta(hours=25))
    await store.store_new("acme", body, old)
    await store.client.set(RETENTION_LOCK_KEY, "elsewhere")
    before = _sweeps("skipped_locked")

    # when
    outcome = await RetentionSweep(store).run_round()

    # then
    assert outcome == "skipped_locked"
    assert _sweeps("skipped_locked") - before == 1
    assert await store.find("acme", old.download_id) is not None


async def test_the_lock_lasts_one_interval(store: DownloadStore) -> None:
    # when
    await RetentionSweep(store).run_round()

    # then
    ttl = await store.client.ttl(RETENTION_LOCK_KEY)
    assert 0 < ttl <= settings.DOWNLOAD_RETENTION_SWEEP_SECONDS


async def test_a_failed_tenant_is_retried_at_the_next_round(
    store: DownloadStore, objects: MemoryObjectStore, body: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    old = _meta("old", _NOW - timedelta(hours=25))
    await store.store_new("acme", body, old)
    sweep = RetentionSweep(store)
    objects.failing.add("delete")
    caplog.set_level(logging.WARNING, logger="src.download.retention")

    # when
    first = await sweep.run_round()
    objects.failing.clear()
    await store.client.delete(RETENTION_LOCK_KEY)
    second = await sweep.run_round()

    # then
    assert (first, second) == ("failed", "swept")
    assert "tenant acme failed, retried next round" in caplog.text
    assert await store.find("acme", old.download_id) is None


async def test_a_failed_tenant_listing_fails_the_round(
    store: DownloadStore, objects: MemoryObjectStore
) -> None:
    # given
    objects.failing.add("list_common_prefixes")

    # when
    outcome = await RetentionSweep(store).run_round()

    # then
    assert outcome == "failed"


async def test_an_unreachable_lock_fails_the_round(objects: MemoryObjectStore) -> None:
    # given
    unreachable: Any = BrokenRedis()

    # when
    outcome = await RetentionSweep(DownloadStore(objects, unreachable)).run_round()

    # then
    assert outcome == "failed"


async def test_rounds_run_one_interval_apart(store: DownloadStore) -> None:
    # given
    waits: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        waits.append(seconds)
        await store.client.delete(RETENTION_LOCK_KEY)
        if len(waits) == 3:
            raise asyncio.CancelledError

    # when
    with pytest.raises(asyncio.CancelledError):
        await RetentionSweep(store, sleep=fake_sleep).run_forever()

    # then
    assert waits == [settings.DOWNLOAD_RETENTION_SWEEP_SECONDS] * 3


async def test_no_task_starts_while_the_module_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(settings, "ASCEND_MODULES", ())

    # when
    task = start_retention_sweep()

    # then
    assert task is None


async def test_the_task_starts_while_the_module_is_on(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(settings, "ASCEND_MODULES", ("web-download",))
    monkeypatch.setattr(RetentionSweep, "run_forever", lambda _self: asyncio.sleep(0))

    # when
    task = start_retention_sweep()

    # then
    assert task is not None
    assert task.get_name() == "download-retention-sweep"
    await task


async def test_a_round_that_raises_is_counted_as_failed_and_the_next_round_still_runs(
    store: DownloadStore, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    rounds: list[int] = []

    async def failing_once(_self: RetentionSweep) -> str:
        rounds.append(len(rounds))
        if len(rounds) == 1:
            raise RuntimeError("an unexpected failure")
        return "swept"

    async def fake_sleep(_seconds: float) -> None:
        if len(rounds) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(RetentionSweep, "run_round", failing_once)
    caplog.set_level(logging.WARNING, logger="src.download.retention")
    before = _sweeps("failed")

    # when
    with pytest.raises(asyncio.CancelledError):
        await RetentionSweep(store, sleep=fake_sleep).run_forever()

    # then
    assert rounds == [0, 1]
    assert _sweeps("failed") == before + 1
    assert "the round failed, the next one runs: RuntimeError" in caplog.text


async def test_a_round_creates_the_buckets_and_sets_the_expiry_rule_again_after_a_failed_start(
    store: DownloadStore, objects: MemoryObjectStore
) -> None:
    # given
    bucket_status.ready = False
    expiry_rule_status.applied = False

    # when
    await RetentionSweep(store).run_round()

    # then
    assert bucket_status.ready is True
    assert expiry_rule_status.applied is True
    assert ("ensure_bucket", settings.DOWNLOAD_S3_BUCKET, "") in objects.calls
    assert ("ensure_bucket", settings.DOWNLOAD_KEPT_S3_BUCKET, "") in objects.calls
    assert settings.DOWNLOAD_S3_BUCKET in objects.rules


async def test_a_round_whose_buckets_still_fail_skips_the_expiry_rule_and_still_sweeps(
    store: DownloadStore, objects: MemoryObjectStore, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    bucket_status.ready = False
    expiry_rule_status.applied = False
    objects.failing.add("ensure_bucket")
    caplog.set_level(logging.WARNING, logger="src.download.retention")

    # when
    outcome = await RetentionSweep(store).run_round()

    # then
    assert outcome == "swept"
    assert bucket_status.ready is False
    assert expiry_rule_status.applied is False
    assert not any(call[0] == "set_expiry" for call in objects.calls)
    assert "the buckets could not be prepared, tried next round" in caplog.text


async def test_a_round_with_ready_buckets_does_not_create_them_again(
    store: DownloadStore, objects: MemoryObjectStore
) -> None:
    # given
    bucket_status.ready = True
    expiry_rule_status.applied = True

    # when
    await RetentionSweep(store).run_round()

    # then
    assert not any(call[0] in {"ensure_bucket", "set_expiry"} for call in objects.calls)
