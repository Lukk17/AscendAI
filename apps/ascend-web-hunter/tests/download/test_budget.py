import hashlib
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import redis.asyncio as redis
from redis.exceptions import ConnectionError as RedisConnectionError

from src.config.config import settings
from src.download.budget import DownloadBudget, budget_key, month_of, total_budget_key
from src.download.download_store import DownloadStore
from src.download.errors import DownloadBudgetExceededError, StorageUnavailableError
from src.download.models import DownloadMeta, ScanRecord
from tests.download.conftest import BrokenRedis, FakeClock, MemoryObjectStore

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

_NOW = datetime(2026, 11, 11, 9, 0, 0, tzinfo=UTC)
_BUDGET = 1000
_TOTAL_BUDGET = 5000


@pytest.fixture(autouse=True)
def small_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "DOWNLOAD_MONTHLY_BUDGET_BYTES", _BUDGET)
    monkeypatch.setattr(settings, "DOWNLOAD_MONTHLY_TOTAL_BUDGET_BYTES", _TOTAL_BUDGET)
    monkeypatch.setattr(settings, "DOWNLOAD_MAX_BYTES", 600)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(_NOW)


@pytest.fixture
def store(clock: FakeClock) -> DownloadStore:
    return DownloadStore(
        MemoryObjectStore(),
        redis.Redis.from_url(settings.REDIS_URL.get_secret_value(), decode_responses=True),
        clock,
    )


@pytest.fixture
def budget(store: DownloadStore, clock: FakeClock) -> DownloadBudget:
    return DownloadBudget(store, clock)


def _meta(seed: str, size: int, first: datetime) -> DownloadMeta:
    file_id = hashlib.sha256(seed.encode()).hexdigest()
    return DownloadMeta(
        download_id=file_id,
        file_name="a.pdf",
        family="pdf",
        content_type="application/pdf",
        size_bytes=size,
        sha256=file_id,
        source_url="https://files.example.test/a.pdf",
        source_host="files.example.test",
        first_fetched_at=first,
        last_fetched_at=first,
        fetch_count=1,
        fetch_path="direct",
        scan=ScanRecord(status="skipped"),
    )


async def test_a_fresh_tenant_may_download_up_to_the_size_limit(budget: DownloadBudget) -> None:
    # when
    allowance = await budget.allowance("acme")

    # then
    assert allowance.max_bytes == 600
    assert allowance.budget_bound is False
    assert allowance.used_bytes == 0


async def test_a_tenant_near_the_budget_gets_the_budget_left_as_its_limit(budget: DownloadBudget) -> None:
    # given
    await budget.record("acme", 700)

    # when
    allowance = await budget.allowance("acme")

    # then
    assert allowance.max_bytes == 300
    assert allowance.budget_bound is True


async def test_a_tenant_at_the_budget_is_refused_before_any_fetch_with_the_time_to_next_month(
    budget: DownloadBudget,
) -> None:
    # given
    await budget.record("acme", _BUDGET)

    # when / then
    with pytest.raises(DownloadBudgetExceededError) as refused:
        await budget.allowance("acme")
    next_month = datetime(2026, 11, 30, 23, 0, 0, tzinfo=UTC)
    assert refused.value.retry_after_seconds == int((next_month - _NOW).total_seconds())
    assert f"{_BUDGET} bytes" in refused.value.message
    assert f"{_BUDGET} bytes are used" in refused.value.message


async def test_the_counter_expires_after_its_month_starts_plus_the_expiry_days(
    budget: DownloadBudget, store: DownloadStore
) -> None:
    # when
    await budget.record("acme", 10)

    # then
    month_start = datetime(2026, 10, 31, 23, 0, 0, tzinfo=UTC)
    expected = month_start + timedelta(days=settings.DOWNLOAD_BUDGET_COUNTER_EXPIRY_DAYS)
    assert await store.client.expiretime(budget_key("acme", "2026-11")) == int(expected.timestamp())


@pytest.mark.parametrize(
    ("moment", "label"),
    [
        (datetime(2026, 3, 31, 21, 59, 59, tzinfo=UTC), "2026-03"),
        (datetime(2026, 3, 31, 22, 0, 0, tzinfo=UTC), "2026-04"),
        (datetime(2026, 10, 31, 22, 59, 59, tzinfo=UTC), "2026-10"),
        (datetime(2026, 10, 31, 23, 0, 0, tzinfo=UTC), "2026-11"),
    ],
)
def test_the_month_turns_at_midnight_warsaw_in_summer_and_winter_time(moment: datetime, label: str) -> None:
    # when
    month = month_of(moment)

    # then
    assert month.label == label
    assert month.start.hour == 0
    assert month.start.day == 1


async def test_a_missing_counter_is_rebuilt_from_this_months_records_with_a_warning(
    budget: DownloadBudget, store: DownloadStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    body = tmp_path / "body"
    body.write_bytes(b"x")
    await store.store_new("acme", body, _meta("this", 300, _NOW - timedelta(days=2)))
    await store.store_new("acme", body, _meta("last", 400, datetime(2026, 10, 31, 22, 0, tzinfo=UTC)))
    caplog.set_level(logging.WARNING, logger="src.download.budget")

    # when
    allowance = await budget.allowance("acme")

    # then
    assert allowance.used_bytes == 300
    assert await store.client.get(budget_key("acme", "2026-11")) == "300"
    assert "can be lower than the real count" in caplog.text


async def test_a_redis_failure_is_storage_unavailable() -> None:
    # given
    unreachable: Any = BrokenRedis()
    broken = DownloadBudget(DownloadStore(MemoryObjectStore(), unreachable))

    # when / then
    with pytest.raises(StorageUnavailableError, match="budget counter"):
        await broken.allowance("acme")
    with pytest.raises(StorageUnavailableError, match="budget counter"):
        await broken.record("acme", 1)


async def test_a_redis_failure_after_the_rebuild_is_storage_unavailable(
    budget: DownloadBudget, store: DownloadStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    async def refuse(*_args: object, **_kwargs: object) -> None:
        raise ConnectionError("down")

    monkeypatch.setattr(store.client, "set", refuse)

    # when / then
    with pytest.raises(StorageUnavailableError, match="budget counter"):
        await budget.allowance("acme")


async def test_recording_sets_the_count_and_its_expiry_in_one_atomic_step(
    budget: DownloadBudget, store: DownloadStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    async def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the count and its expiry must not be two separate commands")

    monkeypatch.setattr(store.client, "incrby", refuse)
    monkeypatch.setattr(store.client, "expireat", refuse)

    # when
    await budget.record("acme", 10)

    # then
    month_start = datetime(2026, 10, 31, 23, 0, 0, tzinfo=UTC)
    expected = int((month_start + timedelta(days=settings.DOWNLOAD_BUDGET_COUNTER_EXPIRY_DAYS)).timestamp())
    assert await store.client.get(budget_key("acme", "2026-11")) == "10"
    assert await store.client.expiretime(budget_key("acme", "2026-11")) == expected


async def test_recording_counts_the_bytes_against_the_total_of_all_tenants_too(
    budget: DownloadBudget, store: DownloadStore
) -> None:
    # when
    await budget.record("acme", 10)
    await budget.record("globex", 20)

    # then
    month_start = datetime(2026, 10, 31, 23, 0, 0, tzinfo=UTC)
    expected = int((month_start + timedelta(days=settings.DOWNLOAD_BUDGET_COUNTER_EXPIRY_DAYS)).timestamp())
    assert await store.client.get(total_budget_key("2026-11")) == "30"
    assert await store.client.expiretime(total_budget_key("2026-11")) == expected


async def test_a_reached_total_budget_refuses_every_tenant_with_the_time_to_next_month(
    budget: DownloadBudget, store: DownloadStore
) -> None:
    # given
    await store.client.set(total_budget_key("2026-11"), _TOTAL_BUDGET)

    # when / then
    with pytest.raises(DownloadBudgetExceededError) as refused:
        await budget.allowance("acme")
    next_month = datetime(2026, 11, 30, 23, 0, 0, tzinfo=UTC)
    assert refused.value.retry_after_seconds == int((next_month - _NOW).total_seconds())
    assert f"all tenants together, {_TOTAL_BUDGET} bytes" in refused.value.message
    assert f"{_TOTAL_BUDGET} bytes are used" in refused.value.message


async def test_a_total_budget_with_less_left_than_the_tenant_budget_sets_the_limit(
    budget: DownloadBudget, store: DownloadStore
) -> None:
    # given
    await store.client.set(total_budget_key("2026-11"), _TOTAL_BUDGET - 200)
    await budget.record("acme", 100)

    # when
    allowance = await budget.allowance("acme")

    # then
    assert allowance.max_bytes == 100
    assert allowance.budget_bound is True
    assert "all tenants together" in allowance.exceeded().message


async def test_a_tenant_budget_with_less_left_than_the_total_budget_sets_the_limit(
    budget: DownloadBudget, store: DownloadStore
) -> None:
    # given
    await store.client.set(total_budget_key("2026-11"), _TOTAL_BUDGET - 1500)
    await budget.record("acme", 700)

    # when
    allowance = await budget.allowance("acme")

    # then
    assert allowance.max_bytes == 300
    assert allowance.used_bytes == 700
    assert "all tenants together" not in allowance.exceeded().message


async def test_a_missing_total_counter_is_rebuilt_from_this_months_records_of_every_tenant(
    budget: DownloadBudget, store: DownloadStore, tmp_path: Path
) -> None:
    # given
    body = tmp_path / "body"
    body.write_bytes(b"x")
    await store.store_new("acme", body, _meta("acme", 300, _NOW - timedelta(days=2)))
    await store.store_new("globex", body, _meta("globex", 200, _NOW - timedelta(days=1)))
    await store.store_new("globex", body, _meta("old", 400, datetime(2026, 10, 31, 22, 0, tzinfo=UTC)))

    # when
    await budget.allowance("acme")

    # then
    assert await store.client.get(total_budget_key("2026-11")) == "500"


_LOST = "lost the connection to redis://:hunter2@redis.internal:6379"


@pytest.mark.parametrize(
    ("failing_call", "operation"),
    [("get", "allowance"), ("set", "allowance"), ("eval", "record")],
)
async def test_a_redis_failure_of_the_budget_counter_is_storage_unavailable_with_no_redis_text(
    budget: DownloadBudget,
    store: DownloadStore,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failing_call: str,
    operation: str,
) -> None:
    # given
    async def lose(*_args: object, **_kwargs: object) -> None:
        raise RedisConnectionError(_LOST)

    monkeypatch.setattr(store.client, failing_call, lose)
    calls: dict[str, Callable[[], Awaitable[object]]] = {
        "allowance": lambda: budget.allowance("acme"),
        "record": lambda: budget.record("acme", 1),
    }

    # when
    with caplog.at_level(logging.DEBUG), pytest.raises(StorageUnavailableError) as raised:
        await calls[operation]()

    # then
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    assert "hunter2" not in caplog.text
    assert "download budget: the download budget counter failed: ConnectionError" in caplog.messages
