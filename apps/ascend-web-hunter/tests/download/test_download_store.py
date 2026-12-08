import asyncio
import hashlib
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
import redis.asyncio as redis
from boto3.exceptions import S3UploadFailedError
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import RedisError

from src.config.config import settings
from src.download import download_store as download_store_module
from src.download.download_store import (
    DOWNLOAD_EXPIRY_RULE_ID,
    DownloadStore,
    bucket_status,
    decode_cursor,
    download_index_key,
    encode_cursor,
    expiry_rule_status,
    file_lock_key,
    kept_index_key,
    kept_lock_key,
    kept_sizes_key,
    utc_now,
)
from src.download.errors import DownloadBudgetExceededError, DownloadNotFoundError, StorageUnavailableError
from src.download.models import DownloadMeta, ScanRecord
from src.observability.metrics import DOWNLOAD_EXPIRY_RULE_APPLIED, DOWNLOADS_EXPIRED_TOTAL
from tests.download.conftest import BrokenRedis, FakeClock, MemoryObjectStore

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from contextlib import AbstractAsyncContextManager

_START = datetime(2026, 11, 11, 9, 0, 0, tzinfo=UTC)
_BUCKET = settings.DOWNLOAD_S3_BUCKET
_KEPT_BUCKET = settings.DOWNLOAD_KEPT_S3_BUCKET


def _id(seed: str) -> str:
    return hashlib.sha256(seed.encode()).hexdigest()


def _meta(file_id: str, at: datetime, name: str = "a.pdf") -> DownloadMeta:
    return DownloadMeta(
        download_id=file_id,
        file_name=name,
        family="pdf",
        content_type="application/pdf",
        size_bytes=4,
        sha256=file_id,
        source_url="https://files.example.test/a.pdf",
        source_host="files.example.test",
        first_fetched_at=at,
        last_fetched_at=at,
        fetch_count=1,
        fetch_path="direct",
        scan=ScanRecord(status="skipped"),
    )


@pytest.fixture
def objects() -> MemoryObjectStore:
    return MemoryObjectStore()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(_START)


@pytest.fixture
def store(objects: MemoryObjectStore, clock: FakeClock) -> DownloadStore:
    return DownloadStore(
        objects, redis.Redis.from_url(settings.REDIS_URL.get_secret_value(), decode_responses=True), clock
    )


@pytest.fixture
def body(tmp_path: Path) -> Path:
    path = tmp_path / "body"
    path.write_bytes(b"%PDF")
    return path


async def _stored(store: DownloadStore, body: Path, tenant: str, seed: str, at: datetime) -> DownloadMeta:
    meta = _meta(_id(seed), at)
    await store.store_new(tenant, body, meta)
    return meta


async def test_both_buckets_are_created_and_an_existing_one_is_left_as_it_is(
    store: DownloadStore, objects: MemoryObjectStore
) -> None:
    # given
    objects.buckets.add(_BUCKET)

    # when
    await store.prepare()

    # then
    assert objects.buckets == {_BUCKET, _KEPT_BUCKET}
    assert [call[0] for call in objects.calls] == ["ensure_bucket", "ensure_bucket"]


async def test_a_new_file_writes_content_then_record_under_the_tenant_and_indexes_it(
    store: DownloadStore, objects: MemoryObjectStore, body: Path
) -> None:
    # given
    file_id = _id("a")

    # when
    await store.store_new("acme", body, _meta(file_id, _START))

    # then
    prefix = f"tenant/acme/downloads/{file_id}/"
    assert [(call[0], call[2]) for call in objects.calls] == [
        ("ensure_bucket", ""),
        ("ensure_bucket", ""),
        ("upload_file", prefix + "content"),
        ("put_text", prefix + "meta.json"),
    ]
    assert objects.objects[(_BUCKET, prefix + "content")].content_type == "application/pdf"
    assert await store.client.zscore(download_index_key("acme"), file_id) == _START.timestamp()


async def test_a_repeat_copies_the_content_onto_itself_and_updates_the_record_and_the_score(
    store: DownloadStore, objects: MemoryObjectStore, clock: FakeClock, body: Path
) -> None:
    # given
    meta = await _stored(store, body, "acme", "a", _START)
    content_key = f"tenant/acme/downloads/{meta.download_id}/content"
    written_before = objects.objects[(_BUCKET, content_key)].written_at
    clock.advance(hours=3)
    objects.calls.clear()

    # when
    refreshed = await store.refresh("acme", meta)

    # then
    assert "upload_file" not in [call[0] for call in objects.calls]
    assert refreshed.last_fetched_at == _START + timedelta(hours=3)
    assert refreshed.first_fetched_at == _START
    assert refreshed.fetch_count == 2
    assert objects.objects[(_BUCKET, content_key)].written_at > written_before
    assert (await store.get("acme", meta.download_id)).last_fetched_at == refreshed.last_fetched_at
    assert (
        await store.client.zscore(download_index_key("acme"), meta.download_id)
        == refreshed.last_fetched_at.timestamp()
    )


async def test_a_hash_is_never_looked_up_under_another_tenant(
    store: DownloadStore, objects: MemoryObjectStore, body: Path
) -> None:
    # given
    meta = await _stored(store, body, "acme", "a", _START)
    objects.calls.clear()

    # when
    found = await store.find("other", meta.download_id)

    # then
    assert found is None
    assert all("tenant/other/" in call[2] for call in objects.calls)
    with pytest.raises(DownloadNotFoundError):
        await store.get("other", meta.download_id)


async def test_a_repeated_delete_finishes_a_half_done_one(
    store: DownloadStore, objects: MemoryObjectStore, body: Path
) -> None:
    # given
    meta = await _stored(store, body, "acme", "a", _START)
    objects.objects.pop((_BUCKET, f"tenant/acme/downloads/{meta.download_id}/content"))

    # when
    first = await store.delete("acme", meta.download_id)
    second = await store.delete("acme", meta.download_id)

    # then
    assert (first, second) == (True, False)
    assert not [key for bucket, key in objects.objects if bucket == _BUCKET]
    assert await store.client.zscore(download_index_key("acme"), meta.download_id) is None


@pytest.mark.parametrize("operation", ["get", "kept_get", "delete", "kept_delete"])
@pytest.mark.parametrize("file_id", ["not-an-id", "../../etc", "kept", "A" * 64, ""])
async def test_a_malformed_id_is_not_found_and_touches_nothing(
    store: DownloadStore, objects: MemoryObjectStore, operation: str, file_id: str
) -> None:
    # when / then
    with pytest.raises(DownloadNotFoundError):
        await getattr(store, operation)("acme", file_id)
    assert objects.calls == []


async def test_the_list_is_newest_first_across_three_pages(store: DownloadStore, body: Path) -> None:
    # given
    stored = [await _stored(store, body, "acme", str(n), _START + timedelta(minutes=n)) for n in range(5)]
    newest_first = [meta.download_id for meta in reversed(stored)]

    # when
    first, cursor = await store.page("acme", 2, None)
    assert cursor is not None
    second, cursor = await store.page("acme", 2, cursor)
    assert cursor is not None
    third, last_cursor = await store.page("acme", 2, cursor)

    # then
    assert [meta.download_id for meta in first + second + third] == newest_first
    assert last_cursor is None


async def test_files_downloaded_in_the_same_second_page_without_loss(
    store: DownloadStore, body: Path
) -> None:
    # given
    stored = {(await _stored(store, body, "acme", str(n), _START)).download_id for n in range(5)}

    # when
    seen: list[str] = []
    cursor: str | None = None
    while True:
        page, cursor = await store.page("acme", 2, cursor)
        seen.extend(meta.download_id for meta in page)
        if cursor is None:
            break

    # then
    assert sorted(seen) == sorted(stored)
    assert len(seen) == len(stored)


async def test_a_flushed_index_is_rebuilt_on_the_next_list(store: DownloadStore, body: Path) -> None:
    # given
    stored = [await _stored(store, body, "acme", str(n), _START + timedelta(minutes=n)) for n in range(3)]
    await store.client.delete(download_index_key("acme"))

    # when
    page, _ = await store.page("acme", 10, None)

    # then
    assert [meta.download_id for meta in page] == [meta.download_id for meta in reversed(stored)]
    assert await store.client.zcard(download_index_key("acme")) == 3


async def test_an_entry_whose_objects_are_gone_is_left_out_and_not_found(
    store: DownloadStore, objects: MemoryObjectStore, body: Path
) -> None:
    # given
    gone = await _stored(store, body, "acme", "gone", _START + timedelta(minutes=5))
    kept = await _stored(store, body, "acme", "kept", _START)
    for name in ("content", "meta.json"):
        objects.objects.pop((_BUCKET, f"tenant/acme/downloads/{gone.download_id}/{name}"))

    # when
    page, cursor = await store.page("acme", 1, None)

    # then
    assert [meta.download_id for meta in page] == [kept.download_id]
    assert cursor is None
    assert await store.client.zscore(download_index_key("acme"), gone.download_id) is None
    with pytest.raises(DownloadNotFoundError):
        await store.get("acme", gone.download_id)


async def test_an_unreadable_record_counts_as_missing(
    store: DownloadStore, objects: MemoryObjectStore, body: Path
) -> None:
    # given
    meta = await _stored(store, body, "acme", "a", _START)
    await objects.put_text(_BUCKET, f"tenant/acme/downloads/{meta.download_id}/meta.json", "{not json")

    # when / then
    with pytest.raises(DownloadNotFoundError):
        await store.get("acme", meta.download_id)


@pytest.mark.parametrize("cursor", ["%%%", "bm90LWEtY3Vyc29y", encode_cursor(1.0, "short")])
async def test_a_malformed_cursor_is_refused(store: DownloadStore, cursor: str) -> None:
    # when / then
    with pytest.raises(ValueError, match="cursor"):
        await store.page("acme", 2, cursor)


def test_a_cursor_round_trips() -> None:
    # when
    decoded = decode_cursor(encode_cursor(1762851600.0, _id("a")))

    # then
    assert decoded == (1762851600.0, _id("a"))


async def test_a_signed_link_names_the_file_and_expires_after_the_link_lifetime(store: DownloadStore) -> None:
    # when
    url, expires_at = store.link(store.location("acme", _id("a")), "żółw a.pdf", "application/pdf")

    # then
    assert "filename*=UTF-8''%C5%BC%C3%B3%C5%82w%20a.pdf" in url
    assert expires_at == _START + timedelta(seconds=settings.DOWNLOAD_LINK_TTL_SECONDS)


@pytest.mark.parametrize(
    ("operation", "failing"),
    [
        ("prepare", "ensure_bucket"),
        ("find", "get_text"),
        ("store_new", "upload_file"),
        ("refresh", "copy_onto_itself"),
        ("get", "get_text"),
        ("page", "list_prefix"),
        ("delete", "delete"),
        ("keep", "copy_between_buckets"),
        ("kept_get", "get_text"),
        ("kept_page", "list_prefix"),
        ("kept_delete", "head"),
        ("tenants", "list_common_prefixes"),
        ("expire", "list_prefix"),
    ],
)
async def test_every_object_store_failure_is_storage_unavailable(
    operation: str, failing: str, store: DownloadStore, objects: MemoryObjectStore, body: Path
) -> None:
    # given
    meta = await _stored(store, body, "acme", "a", _START)
    await store.client.delete(download_index_key("acme"), kept_index_key("acme"))
    bucket_status.ready = None
    objects.failing.add(failing)
    calls: dict[str, Callable[[], Awaitable[object]]] = {
        "prepare": store.prepare,
        "find": lambda: store.find("acme", meta.download_id),
        "store_new": lambda: store.store_new("acme", body, meta),
        "refresh": lambda: store.refresh("acme", meta),
        "get": lambda: store.get("acme", meta.download_id),
        "page": lambda: store.page("acme", 5, None),
        "delete": lambda: store.delete("acme", meta.download_id),
        "keep": lambda: store.keep("acme", meta.download_id, None),
        "kept_get": lambda: store.kept_get("acme", meta.download_id),
        "kept_page": lambda: store.kept_page("acme", 5, None),
        "kept_delete": lambda: store.kept_delete("acme", meta.download_id),
        "tenants": store.tenants,
        "expire": lambda: store.expire("acme", _START),
    }

    # when / then
    with pytest.raises(StorageUnavailableError, match="object store"):
        await calls[operation]()


async def test_an_index_failure_is_storage_unavailable(objects: MemoryObjectStore, body: Path) -> None:
    # given
    unreachable: Any = BrokenRedis()
    broken = DownloadStore(objects, unreachable)

    # when / then
    with pytest.raises(StorageUnavailableError, match="download index"):
        await broken.store_new("acme", body, _meta(_id("a"), _START))


async def test_a_keep_copies_into_the_kept_bucket_without_a_download_and_writes_content_first(
    store: DownloadStore, objects: MemoryObjectStore, clock: FakeClock, body: Path
) -> None:
    # given
    meta = await _stored(store, body, "acme", "a", _START)
    clock.advance(hours=1)
    objects.calls.clear()

    # when
    kept, created = await store.keep("acme", meta.download_id, "kept.pdf")

    # then
    prefix = f"tenant/acme/files/{meta.download_id}/"
    writes = [
        (call[0], call[1], call[2]) for call in objects.calls if call[0] not in ("get_text", "list_prefix")
    ]
    assert writes == [
        ("copy_between_buckets", _KEPT_BUCKET, prefix + "content"),
        ("put_text", _KEPT_BUCKET, prefix + "meta.json"),
    ]
    assert created is True
    assert kept.file_name == "kept.pdf"
    assert kept.kept_at == _START + timedelta(hours=1)
    assert not [key for bucket, key in objects.objects if bucket == _BUCKET and "/files/" in key]
    assert await store.client.zscore(kept_index_key("acme"), meta.download_id) == kept.kept_at.timestamp()


async def test_keeping_again_answers_the_existing_record_and_only_renames(
    store: DownloadStore, objects: MemoryObjectStore, body: Path
) -> None:
    # given
    meta = await _stored(store, body, "acme", "a", _START)
    first, _ = await store.keep("acme", meta.download_id, None)
    objects.calls.clear()

    # when
    same, same_created = await store.keep("acme", meta.download_id, None)
    renamed, renamed_created = await store.keep("acme", meta.download_id, "new.pdf")

    # then
    assert (same, same_created) == (first, False)
    assert renamed_created is False
    assert renamed.file_name == "new.pdf"
    assert renamed.kept_at == first.kept_at
    assert "copy_between_buckets" not in [call[0] for call in objects.calls]


async def test_keeping_an_unknown_download_is_not_found(store: DownloadStore) -> None:
    # when / then
    with pytest.raises(DownloadNotFoundError):
        await store.keep("acme", _id("missing"), None)


async def test_deleting_a_download_leaves_its_kept_copy_and_the_other_way_round(
    store: DownloadStore, body: Path
) -> None:
    # given
    one = await _stored(store, body, "acme", "one", _START)
    two = await _stored(store, body, "acme", "two", _START)
    await store.keep("acme", one.download_id, None)
    await store.keep("acme", two.download_id, None)

    # when
    await store.delete("acme", one.download_id)
    await store.kept_delete("acme", two.download_id)

    # then
    assert (await store.kept_get("acme", one.download_id)).download_id == one.download_id
    assert (await store.get("acme", two.download_id)).download_id == two.download_id
    with pytest.raises(DownloadNotFoundError):
        await store.kept_get("acme", two.download_id)


async def test_kept_files_are_listed_newest_kept_first_and_the_index_is_rebuilt(
    store: DownloadStore, clock: FakeClock, body: Path
) -> None:
    # given
    first = await _stored(store, body, "acme", "one", _START)
    second = await _stored(store, body, "acme", "two", _START)
    await store.keep("acme", first.download_id, None)
    clock.advance(minutes=1)
    await store.keep("acme", second.download_id, None)
    await store.client.delete(kept_index_key("acme"))

    # when
    page, cursor = await store.kept_page("acme", 10, None)

    # then
    assert [item.download_id for item in page] == [second.download_id, first.download_id]
    assert cursor is None
    with pytest.raises(DownloadNotFoundError):
        await store.kept_get("other", first.download_id)


async def test_expire_deletes_downloads_at_or_before_the_cutoff_and_never_a_kept_file(
    store: DownloadStore, objects: MemoryObjectStore, clock: FakeClock, body: Path
) -> None:
    # given
    old = await _stored(store, body, "acme", "old", _START)
    renewed = await _stored(store, body, "acme", "renewed", _START)
    fresh = await _stored(store, body, "acme", "fresh", _START + timedelta(hours=23))
    clock.now = _START + timedelta(hours=20)
    await store.refresh("acme", renewed)
    await store.keep("acme", old.download_id, None)
    before = DOWNLOADS_EXPIRED_TOTAL._value.get()

    # when
    first = await store.expire("acme", _START + timedelta(hours=1))
    second = await store.expire("acme", _START + timedelta(hours=1))

    # then
    assert (first, second) == (1, 0)
    assert DOWNLOADS_EXPIRED_TOTAL._value.get() - before == 1
    remaining = {meta.download_id for meta in (await store.page("acme", 10, None))[0]}
    assert remaining == {renewed.download_id, fresh.download_id}
    assert (await store.kept_get("acme", old.download_id)).download_id == old.download_id


async def test_expire_rebuilds_a_missing_index_and_skips_an_entry_the_rule_removed(
    store: DownloadStore, objects: MemoryObjectStore, body: Path
) -> None:
    # given
    removed = await _stored(store, body, "acme", "removed", _START)
    old = await _stored(store, body, "acme", "old", _START)
    for name in ("content", "meta.json"):
        objects.objects.pop((_BUCKET, f"tenant/acme/downloads/{removed.download_id}/{name}"))
    await store.client.delete(download_index_key("acme"))
    await store.client.zadd(download_index_key("other"), {removed.download_id: 0})

    # when
    deleted = await store.expire("acme", _START + timedelta(hours=1))

    # then
    assert deleted == 1
    assert await store.find("acme", old.download_id) is None


async def test_expire_passes_over_a_malformed_member_of_the_index(
    store: DownloadStore, objects: MemoryObjectStore, body: Path
) -> None:
    # given
    old = await _stored(store, body, "acme", "old", _START)
    await store.client.zadd(download_index_key("acme"), {"../evil": 0})
    objects.calls.clear()

    # when
    deleted = await store.expire("acme", _START + timedelta(hours=1))

    # then
    assert deleted == 1
    assert await store.find("acme", old.download_id) is None
    assert all("evil" not in call[2] for call in objects.calls)


async def test_tenants_are_read_from_the_bucket(store: DownloadStore, body: Path) -> None:
    # given
    await _stored(store, body, "acme", "a", _START)
    await _stored(store, body, "default", "b", _START)
    await store.keep("acme", _id("a"), None)

    # when
    tenants = await store.tenants()

    # then
    assert tenants == ["acme", "default"]


async def test_the_download_rule_is_set_on_the_download_bucket_only_once_per_process(
    store: DownloadStore, objects: MemoryObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(expiry_rule_status, "applied", None)

    # when
    await store.apply_expiry_rule()
    await store.apply_expiry_rule()

    # then
    assert objects.rules == {
        _BUCKET: {DOWNLOAD_EXPIRY_RULE_ID: ("tenant/", settings.DOWNLOAD_EXPIRY_RULE_DAYS)}
    }
    assert [call[0] for call in objects.calls] == ["set_expiry"]
    assert DOWNLOAD_EXPIRY_RULE_APPLIED.labels(bucket=_BUCKET)._value.get() == 1


async def test_a_refused_rule_is_reported_and_downloads_keep_working(
    store: DownloadStore, objects: MemoryObjectStore, body: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(expiry_rule_status, "applied", None)
    objects.failing.add("set_expiry")

    # when
    await store.apply_expiry_rule()
    meta = await _stored(store, body, "acme", "a", _START)

    # then
    assert expiry_rule_status.applied is False
    assert expiry_rule_status.error == "ClientError"
    assert DOWNLOAD_EXPIRY_RULE_APPLIED.labels(bucket=_BUCKET)._value.get() == 0
    assert (await store.get("acme", meta.download_id)).download_id == meta.download_id
    monkeypatch.setattr(expiry_rule_status, "applied", None)


def test_the_clock_answers_utc_without_microseconds() -> None:
    # when
    now = utc_now()

    # then
    assert now.tzinfo is UTC
    assert now.microsecond == 0


def test_a_store_without_clients_builds_the_shared_ones_on_first_use() -> None:
    # given
    lazy = DownloadStore()

    # when
    objects = lazy.objects
    client = lazy.client

    # then
    assert lazy.objects is objects
    assert lazy.client is client


async def test_records_answers_every_readable_record_of_the_tenant(
    store: DownloadStore, objects: MemoryObjectStore, body: Path
) -> None:
    # given
    good = await _stored(store, body, "acme", "good", _START)
    bad = await _stored(store, body, "acme", "bad", _START)
    await objects.put_text(_BUCKET, f"tenant/acme/downloads/{bad.download_id}/meta.json", "[]")
    await objects.put_text(_BUCKET, "tenant/acme/downloads/stray.txt", "x")

    # when
    found = [meta.download_id async for meta in store.records("acme")]

    # then
    assert found == [good.download_id]


async def test_a_large_index_is_rebuilt_in_batches(
    store: DownloadStore, body: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(download_store_module, "_INDEX_REBUILD_BATCH", 2)
    for n in range(4):
        await _stored(store, body, "acme", str(n), _START + timedelta(minutes=n))
    await store.client.delete(download_index_key("acme"))

    # when
    page, _ = await store.page("acme", 10, None)

    # then
    assert len(page) == 4


async def test_a_store_that_failed_at_startup_creates_both_buckets_on_the_first_new_file(
    store: DownloadStore, objects: MemoryObjectStore, body: Path
) -> None:
    # given
    objects.failing.add("ensure_bucket")
    with pytest.raises(StorageUnavailableError):
        await store.prepare()
    objects.failing.clear()

    # when
    await store.store_new("acme", body, _meta(_id("a"), _START))
    await store.store_new("acme", body, _meta(_id("b"), _START))

    # then
    assert objects.buckets == {_BUCKET, _KEPT_BUCKET}
    assert [call[0] for call in objects.calls].count("ensure_bucket") == 2
    assert bucket_status.ready is True


async def test_buckets_ready_after_a_failure_let_the_refused_rule_be_set_again(
    store: DownloadStore, objects: MemoryObjectStore
) -> None:
    # given
    objects.failing.update({"ensure_bucket", "set_expiry"})
    with pytest.raises(StorageUnavailableError):
        await store.prepare()
    await store.apply_expiry_rule()
    objects.failing.clear()

    # when
    await store.prepare()
    await store.apply_expiry_rule()

    # then
    assert expiry_rule_status.applied is True
    assert objects.rules[_BUCKET][DOWNLOAD_EXPIRY_RULE_ID] == ("tenant/", settings.DOWNLOAD_EXPIRY_RULE_DAYS)


async def test_a_rule_refused_while_the_buckets_were_ready_is_not_set_again(
    store: DownloadStore, objects: MemoryObjectStore
) -> None:
    # given
    await store.prepare()
    objects.failing.add("set_expiry")
    await store.apply_expiry_rule()
    objects.failing.clear()

    # when
    await store.prepare()
    await store.apply_expiry_rule()

    # then
    assert expiry_rule_status.applied is False
    assert _BUCKET not in objects.rules


async def test_a_discard_while_the_file_lock_is_held_deletes_the_content_the_record_and_the_index_entry(
    store: DownloadStore, objects: MemoryObjectStore, body: Path
) -> None:
    # given
    meta = await _stored(store, body, "acme", "a", _START)

    # when
    async with store.file_lock("acme", meta.download_id) as lock:
        await store.discard("acme", meta.download_id, lock)

    # then
    assert not [key for bucket, key in objects.objects if bucket == _BUCKET]
    assert await store.find("acme", meta.download_id) is None
    assert await store.client.zscore(download_index_key("acme"), meta.download_id) is None


async def test_a_discard_after_the_file_lock_passed_to_another_caller_leaves_the_stored_file(
    store: DownloadStore, body: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    meta = await _stored(store, body, "acme", "a", _START)

    # when
    async with store.file_lock("acme", meta.download_id) as lock:
        await store.client.set(file_lock_key("acme", meta.download_id), "next-holder")
        await store.discard("acme", meta.download_id, lock)

    # then
    assert await store.find("acme", meta.download_id) == meta
    assert await store.client.get(file_lock_key("acme", meta.download_id)) == "next-holder"
    assert f"the half stored download {meta.download_id} of tenant acme is left in place" in caplog.text


async def test_a_discard_whose_lease_redis_cannot_confirm_leaves_the_stored_file(
    store: DownloadStore, body: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    meta = await _stored(store, body, "acme", "a", _START)

    # when
    async with store.file_lock("acme", meta.download_id) as lock:
        monkeypatch.setattr(store.client, "evalsha", AsyncMock(side_effect=RedisError("down")))
        await store.discard("acme", meta.download_id, lock)

    # then
    assert await store.find("acme", meta.download_id) == meta
    assert f"the lease of {file_lock_key('acme', meta.download_id)} could not be renewed" in caplog.text
    assert f"the lock {file_lock_key('acme', meta.download_id)} was not released" in caplog.text


async def test_a_discard_whose_cleanup_fails_is_logged_and_not_raised(
    store: DownloadStore,
    objects: MemoryObjectStore,
    body: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    meta = await _stored(store, body, "acme", "a", _START)
    real_delete = objects.delete

    async def refused_delete(bucket: str, key: str) -> None:
        objects.failing.add("delete")
        await real_delete(bucket, key)

    monkeypatch.setattr(objects, "delete", refused_delete)

    # when
    async with store.file_lock("acme", meta.download_id) as lock:
        await store.discard("acme", meta.download_id, lock)

    # then
    assert f"the half stored download {meta.download_id} of tenant acme was not fully removed" in caplog.text


async def test_the_file_lock_is_released_when_its_holder_finishes(store: DownloadStore) -> None:
    # given
    key = file_lock_key("acme", _id("a"))

    # when
    async with store.file_lock("acme", _id("a")):
        held = await store.client.exists(key)

    # then
    assert held == 1
    assert await store.client.exists(key) == 0


async def test_the_file_lock_is_released_when_its_holder_fails(store: DownloadStore) -> None:
    # when
    with pytest.raises(RuntimeError, match="store failed"):
        async with store.file_lock("acme", _id("a")):
            raise RuntimeError("store failed")

    # then
    assert await store.client.exists(file_lock_key("acme", _id("a"))) == 0


async def test_the_file_lock_lease_is_the_configured_store_lock_time(
    store: DownloadStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_STORE_LOCK_SECONDS", 120.0)

    # when
    async with store.file_lock("acme", _id("a")):
        lease_ms = await store.client.pttl(file_lock_key("acme", _id("a")))

    # then
    assert 119_000 < lease_ms <= 120_000


async def test_a_file_lock_left_by_a_dead_owner_expires_and_the_next_caller_takes_it(
    store: DownloadStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_STORE_LOCK_SECONDS", 5.0)
    key = file_lock_key("acme", _id("a"))
    await store.client.set(key, "dead-owner", nx=True, px=100)

    # when
    async with store.file_lock("acme", _id("a")):
        holder = await store.client.get(key)

    # then
    assert holder not in (None, "dead-owner")


async def test_a_file_lock_still_held_after_one_lease_of_waiting_is_storage_unavailable(
    store: DownloadStore, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_STORE_LOCK_SECONDS", 0.2)
    key = file_lock_key("acme", _id("a"))
    await store.client.set(key, "live-owner", px=60_000)

    # when
    with pytest.raises(StorageUnavailableError, match="file lock"):
        async with store.file_lock("acme", _id("a")):
            pass

    # then
    assert await store.client.get(key) == "live-owner"
    assert f"the file lock of {_id('a')} for tenant acme stayed taken" in caplog.text


async def test_a_redis_failure_taking_the_file_lock_is_storage_unavailable(
    store: DownloadStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(store.client, "set", AsyncMock(side_effect=RedisError("down")))

    # when / then
    with pytest.raises(StorageUnavailableError, match="file lock"):
        async with store.file_lock("acme", _id("a")):
            pass


async def test_a_lease_that_ran_out_leaves_the_next_holder_its_lock_on_release(
    store: DownloadStore, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    key = file_lock_key("acme", _id("a"))

    # when
    async with store.file_lock("acme", _id("a")):
        await store.client.set(key, "next-holder")

    # then
    assert await store.client.get(key) == "next-holder"
    assert f"the lock {key} was not released" in caplog.text


async def test_keeping_a_zip_under_a_pdf_name_keeps_it_with_the_zip_extension(
    store: DownloadStore, body: Path
) -> None:
    # given
    meta = _meta(_id("zip"), _START).model_copy(
        update={"family": "archive", "content_type": "application/zip", "file_name": "bundle.zip"}
    )
    await store.store_new("acme", body, meta)

    # when
    kept, created = await store.keep("acme", meta.download_id, "board.pdf")
    renamed, _ = await store.keep("acme", meta.download_id, "layout.pdf")

    # then
    assert created is True
    assert kept.file_name == "board.zip"
    assert renamed.file_name == "layout.zip"


async def test_keeping_a_pdf_under_a_name_outside_the_pdf_allow_list_keeps_it_as_a_pdf(
    store: DownloadStore, body: Path
) -> None:
    # given
    meta = _meta(_id("url"), _START)
    await store.store_new("acme", body, meta)

    # when
    kept, _ = await store.keep("acme", meta.download_id, "x.url")
    renamed, _ = await store.keep("acme", meta.download_id, "y.lnk.txt")

    # then
    assert kept.file_name == "x.pdf"
    assert renamed.file_name == "y.lnk.pdf"


async def test_keeping_again_under_a_name_that_names_the_same_file_changes_nothing(
    store: DownloadStore, objects: MemoryObjectStore, body: Path
) -> None:
    # given
    meta = _meta(_id("zip"), _START).model_copy(
        update={"family": "archive", "content_type": "application/zip"}
    )
    await store.store_new("acme", body, meta)
    first, _ = await store.keep("acme", meta.download_id, "board.zip")
    objects.calls.clear()

    # when
    again, created = await store.keep("acme", meta.download_id, "board.pdf")

    # then
    assert (again, created) == (first, False)
    assert "put_text" not in [call[0] for call in objects.calls]


async def test_a_keep_of_a_record_of_an_unknown_content_type_names_it_with_its_familys_extension(
    store: DownloadStore, body: Path
) -> None:
    # given
    meta = _meta(_id("odd"), _START).model_copy(update={"content_type": "application/x-unknown"})
    await store.store_new("acme", body, meta)

    # when
    kept, _ = await store.keep("acme", meta.download_id, "board.zip")

    # then
    assert kept.file_name == "board.pdf"


async def test_a_rename_of_a_kept_record_of_an_unknown_content_type_names_it_with_its_familys_extension(
    store: DownloadStore, body: Path
) -> None:
    # given
    meta = _meta(_id("odd"), _START).model_copy(update={"content_type": "application/x-unknown"})
    await store.store_new("acme", body, meta)
    await store.keep("acme", meta.download_id, None)

    # when
    renamed, created = await store.keep("acme", meta.download_id, "board.exe")

    # then
    assert created is False
    assert renamed.file_name == "board.pdf"


@pytest.mark.parametrize("file_id", ["../files", "../../etc/passwd", "A" * 64, ""])
async def test_a_keep_of_a_malformed_id_is_not_found_without_any_object_store_call(
    store: DownloadStore, objects: MemoryObjectStore, file_id: str
) -> None:
    # when / then
    with pytest.raises(DownloadNotFoundError):
        await store.keep("acme", file_id, None)
    assert objects.calls == []


async def test_a_record_lookup_of_a_malformed_id_makes_no_object_store_call(
    store: DownloadStore, objects: MemoryObjectStore
) -> None:
    # when
    found = await store.find("acme", "../kept")

    # then
    assert found is None
    assert objects.calls == []


async def test_a_malformed_member_of_the_index_is_dropped_from_the_list(
    store: DownloadStore, objects: MemoryObjectStore, body: Path
) -> None:
    # given
    meta = await _stored(store, body, "acme", "a", _START)
    await store.client.zadd(download_index_key("acme"), {"../evil": _START.timestamp() + 1})
    objects.calls.clear()

    # when
    page, _ = await store.page("acme", 10, None)

    # then
    assert [item.download_id for item in page] == [meta.download_id]
    assert await store.client.zscore(download_index_key("acme"), "../evil") is None
    assert all("evil" not in call[2] for call in objects.calls)


class _GatedObjectStore(MemoryObjectStore):
    """Holds every record read until the test opens the gate, counting how many wait at once."""

    def __init__(self) -> None:
        super().__init__()
        self.gate = asyncio.Event()
        self.waiting = 0
        self.most_waiting = 0

    async def get_text(self, bucket: str, key: str) -> str | None:
        self.waiting += 1
        self.most_waiting = max(self.most_waiting, self.waiting)
        if self.most_waiting >= _READS_AT_ONCE:
            self.gate.set()
        await self.gate.wait()
        self.waiting -= 1
        return await super().get_text(bucket, key)


_READS_AT_ONCE = 8
_GATE_WAIT_SECONDS = 5


async def test_a_list_reads_at_most_eight_records_at_once_and_keeps_the_order(
    clock: FakeClock, body: Path
) -> None:
    # given
    objects = _GatedObjectStore()
    objects.gate.set()
    store = DownloadStore(
        objects, redis.Redis.from_url(settings.REDIS_URL.get_secret_value(), decode_responses=True), clock
    )
    stored = [await _stored(store, body, "acme", str(n), _START + timedelta(minutes=n)) for n in range(20)]
    objects.gate.clear()

    # when
    async with asyncio.timeout(_GATE_WAIT_SECONDS):
        page, next_cursor = await store.page("acme", 20, None)

    # then
    assert objects.most_waiting == _READS_AT_ONCE
    assert [item.download_id for item in page] == [meta.download_id for meta in reversed(stored)]
    assert next_cursor is None


async def test_an_upload_that_boto3_reports_failed_is_storage_unavailable(
    store: DownloadStore, objects: MemoryObjectStore, body: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(
        objects, "upload_file", AsyncMock(side_effect=S3UploadFailedError("Failed to upload body: down"))
    )

    # when / then
    with pytest.raises(StorageUnavailableError, match="object store"):
        await store.store_new("acme", body, _meta(_id("a"), _START))


async def _stored_of_size(store: DownloadStore, body: Path, seed: str, size: int) -> str:
    meta = _meta(_id(seed), _START).model_copy(update={"size_bytes": size})
    await store.store_new("acme", body, meta)
    return meta.download_id


async def test_a_keep_that_would_pass_the_kept_bytes_limit_is_refused_and_copies_nothing(
    store: DownloadStore, objects: MemoryObjectStore, body: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_KEPT_MAX_BYTES", 100)
    await store.keep("acme", await _stored_of_size(store, body, "first", 60), None)
    second = await _stored_of_size(store, body, "second", 41)

    # when / then
    with pytest.raises(DownloadBudgetExceededError) as refused:
        await store.keep("acme", second, None)
    assert refused.value.retry_after_seconds is None
    assert "DOWNLOAD_KEPT_MAX_BYTES (100 bytes)" in refused.value.message
    assert "already keeps 60 bytes" in refused.value.message
    assert (_KEPT_BUCKET, f"tenant/acme/files/{second}/content") not in objects.objects
    assert await store.client.zscore(kept_index_key("acme"), second) is None


async def test_a_keep_that_reaches_the_kept_bytes_limit_exactly_is_kept(
    store: DownloadStore, body: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_KEPT_MAX_BYTES", 100)
    await store.keep("acme", await _stored_of_size(store, body, "first", 60), None)

    # when
    _kept, created = await store.keep("acme", await _stored_of_size(store, body, "second", 40), None)

    # then
    assert created is True


async def test_the_kept_bytes_limit_counts_each_tenant_apart(
    store: DownloadStore, body: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_KEPT_MAX_BYTES", 100)
    await store.keep("acme", await _stored_of_size(store, body, "first", 100), None)
    other = _meta(_id("other"), _START).model_copy(update={"size_bytes": 100})
    await store.store_new("globex", body, other)

    # when
    _kept, created = await store.keep("globex", other.download_id, None)

    # then
    assert created is True


async def test_keeping_a_kept_file_again_at_the_limit_renames_it_without_counting_it_twice(
    store: DownloadStore, body: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_KEPT_MAX_BYTES", 100)
    file_id = await _stored_of_size(store, body, "first", 100)
    await store.keep("acme", file_id, None)

    # when
    renamed, created = await store.keep("acme", file_id, "board.pdf")

    # then
    assert (renamed.file_name, created) == ("board.pdf", False)


async def test_deleting_a_kept_file_frees_its_bytes_for_the_next_keep(
    store: DownloadStore, body: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_KEPT_MAX_BYTES", 100)
    first = await _stored_of_size(store, body, "first", 100)
    await store.keep("acme", first, None)
    await store.kept_delete("acme", first)

    # when
    _kept, created = await store.keep("acme", await _stored_of_size(store, body, "second", 100), None)

    # then
    assert created is True


async def test_missing_kept_sizes_are_rebuilt_from_the_kept_records(
    store: DownloadStore, body: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_KEPT_MAX_BYTES", 100)
    await store.keep("acme", await _stored_of_size(store, body, "first", 60), None)
    await store.client.delete(kept_sizes_key("acme"))
    second = await _stored_of_size(store, body, "second", 41)

    # when / then
    with pytest.raises(DownloadBudgetExceededError, match="already keeps 60 bytes"):
        await store.keep("acme", second, None)
    assert await store.client.hgetall(kept_sizes_key("acme")) == {_id("first"): "60"}


@pytest.mark.parametrize("lookup", ["get", "list"])
async def test_a_kept_file_gone_from_the_bucket_leaves_the_index_and_keeps_its_bytes_until_it_is_deleted(
    store: DownloadStore,
    objects: MemoryObjectStore,
    body: Path,
    monkeypatch: pytest.MonkeyPatch,
    lookup: str,
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_KEPT_MAX_BYTES", 100)
    first = await _stored_of_size(store, body, "first", 100)
    await store.keep("acme", first, None)
    del objects.objects[(_KEPT_BUCKET, f"tenant/acme/files/{first}/meta.json")]

    # when
    if lookup == "get":
        with pytest.raises(DownloadNotFoundError):
            await store.kept_get("acme", first)
    else:
        await store.kept_page("acme", 10, None)
    counted_after_lookup = await store.client.hgetall(kept_sizes_key("acme"))
    await store.kept_delete("acme", first)

    # then
    assert await store.client.zscore(kept_index_key("acme"), first) is None
    assert counted_after_lookup == {first: "100"}
    assert await store.client.hgetall(kept_sizes_key("acme")) == {}


async def test_two_keeps_at_once_that_fit_only_one_at_a_time_keep_exactly_one(
    store: DownloadStore, body: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_KEPT_MAX_BYTES", 100)
    first = await _stored_of_size(store, body, "first", 60)
    second = await _stored_of_size(store, body, "second", 60)

    # when
    answers = await asyncio.gather(
        store.keep("acme", first, None), store.keep("acme", second, None), return_exceptions=True
    )

    # then
    assert sorted(type(answer).__name__ for answer in answers) == ["DownloadBudgetExceededError", "tuple"]


async def test_a_kept_files_lock_still_held_after_one_lease_of_waiting_is_storage_unavailable(
    store: DownloadStore, body: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_STORE_LOCK_SECONDS", 0.2)
    file_id = await _stored_of_size(store, body, "first", 10)
    await store.client.set(kept_lock_key("acme"), "live-owner", px=60_000)

    # when / then
    with pytest.raises(StorageUnavailableError, match="kept files lock"):
        await store.keep("acme", file_id, None)
    with pytest.raises(StorageUnavailableError, match="kept files lock"):
        await store.kept_delete("acme", file_id)
    assert await store.client.get(kept_lock_key("acme")) == "live-owner"
    assert "the kept files lock of tenant acme stayed taken" in caplog.text


async def test_a_redis_failure_reading_the_kept_sizes_is_storage_unavailable(
    store: DownloadStore, body: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    file_id = await _stored_of_size(store, body, "first", 10)
    monkeypatch.setattr(store.client, "hgetall", AsyncMock(side_effect=RedisError("down")))

    # when / then
    with pytest.raises(StorageUnavailableError, match="kept sizes"):
        await store.keep("acme", file_id, None)


async def test_a_keep_whose_size_cannot_be_counted_copies_nothing(
    store: DownloadStore, objects: MemoryObjectStore, body: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    file_id = await _stored_of_size(store, body, "first", 10)
    monkeypatch.setattr(store.client, "hset", AsyncMock(side_effect=RedisError("down")))

    # when / then
    with pytest.raises(StorageUnavailableError, match="kept sizes"):
        await store.keep("acme", file_id, None)
    assert (_KEPT_BUCKET, f"tenant/acme/files/{file_id}/content") not in objects.objects


async def test_a_keep_whose_copy_fails_frees_the_bytes_it_counted(
    store: DownloadStore, objects: MemoryObjectStore, body: Path
) -> None:
    # given
    file_id = await _stored_of_size(store, body, "first", 10)
    objects.failing.add("copy_between_buckets")

    # when / then
    with pytest.raises(StorageUnavailableError, match="object store"):
        await store.keep("acme", file_id, None)
    assert await store.client.hexists(kept_sizes_key("acme"), file_id) == 0


async def test_a_keep_whose_copy_fails_while_redis_fails_too_still_answers_the_copy_failure(
    store: DownloadStore,
    objects: MemoryObjectStore,
    body: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    file_id = await _stored_of_size(store, body, "first", 10)
    objects.failing.add("copy_between_buckets")
    monkeypatch.setattr(store.client, "hdel", AsyncMock(side_effect=RedisError("down")))

    # when / then
    with pytest.raises(StorageUnavailableError, match="object store"):
        await store.keep("acme", file_id, None)
    assert f"the kept size of {file_id} for tenant acme was not freed" in caplog.text


class _PausingObjectStore(MemoryObjectStore):
    """Stops the first call of one operation on one key until the test resumes it."""

    def __init__(self) -> None:
        super().__init__()
        self.pause_on: tuple[str, str] | None = None
        self.paused = asyncio.Event()
        self.resume = asyncio.Event()

    async def _pause_if_armed(self, operation: str, key: str) -> None:
        if self.pause_on != (operation, key):
            return
        self.pause_on = None
        self.paused.set()
        await self.resume.wait()

    async def get_text(self, bucket: str, key: str) -> str | None:
        await self._pause_if_armed("get_text", key)
        return await super().get_text(bucket, key)

    async def put_text(self, bucket: str, key: str, text: str) -> None:
        await self._pause_if_armed("put_text", key)
        await super().put_text(bucket, key, text)

    async def copy_between_buckets(
        self, source_bucket: str, source_key: str, dest_bucket: str, dest_key: str
    ) -> None:
        await self._pause_if_armed("copy_between_buckets", dest_key)
        await super().copy_between_buckets(source_bucket, source_key, dest_bucket, dest_key)


_RACE_WAIT_SECONDS = 5
_SECOND_CALLER_HEAD_START_SECONDS = 0.5


@pytest.fixture
def pausing() -> _PausingObjectStore:
    return _PausingObjectStore()


@pytest.fixture
def paused_store(pausing: _PausingObjectStore, clock: FakeClock) -> DownloadStore:
    return DownloadStore(
        pausing, redis.Redis.from_url(settings.REDIS_URL.get_secret_value(), decode_responses=True), clock
    )


def _kept_key(file_id: str, name: str) -> str:
    return f"tenant/acme/files/{file_id}/{name}"


@pytest.mark.parametrize("lookup", ["get", "list"])
async def test_a_kept_file_read_while_its_keep_copies_leaves_the_bytes_the_keep_counted(
    paused_store: DownloadStore,
    pausing: _PausingObjectStore,
    body: Path,
    monkeypatch: pytest.MonkeyPatch,
    lookup: str,
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_KEPT_MAX_BYTES", 100)
    file_id = await _stored_of_size(paused_store, body, "first", 100)
    await paused_store.client.zadd(kept_index_key("acme"), {file_id: _START.timestamp()})
    pausing.pause_on = ("copy_between_buckets", _kept_key(file_id, "content"))
    keeping = asyncio.create_task(paused_store.keep("acme", file_id, None))
    async with asyncio.timeout(_RACE_WAIT_SECONDS):
        await pausing.paused.wait()

    # when
    if lookup == "get":
        with pytest.raises(DownloadNotFoundError):
            await paused_store.kept_get("acme", file_id)
    else:
        await paused_store.kept_page("acme", 10, None)
    pausing.resume.set()
    async with asyncio.timeout(_RACE_WAIT_SECONDS):
        await keeping

    # then
    assert await paused_store.client.hgetall(kept_sizes_key("acme")) == {file_id: "100"}


async def test_a_rename_racing_a_kept_delete_leaves_no_kept_record_behind(
    paused_store: DownloadStore, pausing: _PausingObjectStore, body: Path
) -> None:
    # given
    file_id = await _stored_of_size(paused_store, body, "first", 10)
    await paused_store.keep("acme", file_id, None)
    pausing.pause_on = ("get_text", _kept_key(file_id, "meta.json"))
    renaming = asyncio.create_task(paused_store.keep("acme", file_id, "board.pdf"))
    async with asyncio.timeout(_RACE_WAIT_SECONDS):
        await pausing.paused.wait()

    # when
    deleting = asyncio.create_task(paused_store.kept_delete("acme", file_id))
    await asyncio.wait({deleting}, timeout=_SECOND_CALLER_HEAD_START_SECONDS)
    pausing.resume.set()
    async with asyncio.timeout(_RACE_WAIT_SECONDS):
        await asyncio.gather(renaming, deleting)

    # then
    assert (_KEPT_BUCKET, _kept_key(file_id, "meta.json")) not in pausing.objects
    assert await paused_store.client.hgetall(kept_sizes_key("acme")) == {}


@pytest.mark.parametrize(
    ("operation", "name"), [("copy_between_buckets", "content"), ("put_text", "meta.json")]
)
async def test_a_keep_cancelled_half_way_frees_its_bytes_and_removes_what_it_copied(
    paused_store: DownloadStore, pausing: _PausingObjectStore, body: Path, operation: str, name: str
) -> None:
    # given
    file_id = await _stored_of_size(paused_store, body, "first", 10)
    pausing.pause_on = (operation, _kept_key(file_id, name))
    keeping = asyncio.create_task(paused_store.keep("acme", file_id, None))
    async with asyncio.timeout(_RACE_WAIT_SECONDS):
        await pausing.paused.wait()

    # when
    keeping.cancel()
    with pytest.raises(asyncio.CancelledError):
        await keeping

    # then
    assert not [key for bucket, key in pausing.objects if bucket == _KEPT_BUCKET]
    assert await paused_store.client.hgetall(kept_sizes_key("acme")) == {}
    assert await paused_store.client.get(kept_lock_key("acme")) is None


async def test_a_keep_whose_record_write_fails_removes_the_copied_content_and_frees_its_bytes(
    store: DownloadStore, objects: MemoryObjectStore, body: Path
) -> None:
    # given
    file_id = await _stored_of_size(store, body, "first", 10)
    objects.failing.add("put_text")

    # when / then
    with pytest.raises(StorageUnavailableError, match="object store"):
        await store.keep("acme", file_id, None)
    assert not [key for bucket, key in objects.objects if bucket == _KEPT_BUCKET]
    assert await store.client.hgetall(kept_sizes_key("acme")) == {}


async def test_a_keep_whose_index_write_fails_removes_the_kept_file_and_frees_its_bytes(
    store: DownloadStore, objects: MemoryObjectStore, body: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    file_id = await _stored_of_size(store, body, "first", 10)
    monkeypatch.setattr(store.client, "zadd", AsyncMock(side_effect=RedisError("down")))

    # when / then
    with pytest.raises(StorageUnavailableError, match="download index"):
        await store.keep("acme", file_id, None)
    assert not [key for bucket, key in objects.objects if bucket == _KEPT_BUCKET]
    assert await store.client.hgetall(kept_sizes_key("acme")) == {}


async def test_a_failed_keep_whose_copy_cannot_be_removed_keeps_its_bytes_counted(
    store: DownloadStore, objects: MemoryObjectStore, body: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    file_id = await _stored_of_size(store, body, "first", 10)
    objects.failing.update({"put_text", "delete"})

    # when / then
    with pytest.raises(StorageUnavailableError, match="object store"):
        await store.keep("acme", file_id, None)
    assert await store.client.hgetall(kept_sizes_key("acme")) == {file_id: "10"}
    assert f"the unfinished keep of {file_id} for tenant acme was not fully removed" in caplog.text


_LOST = "lost the connection to redis://:hunter2@redis.internal:6379"


@pytest.mark.parametrize(
    ("what", "failing_call"),
    [("download index", "zadd"), ("download file lock", "set"), ("object store", "upload_file")],
)
async def test_a_store_failure_is_storage_unavailable_with_no_cause_no_context_and_a_type_name_log_line(
    store: DownloadStore,
    objects: MemoryObjectStore,
    body: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    what: str,
    failing_call: str,
) -> None:
    # given
    if failing_call == "upload_file":
        objects.failing.add(failing_call)
    else:
        monkeypatch.setattr(store.client, failing_call, AsyncMock(side_effect=RedisConnectionError(_LOST)))
    calls: dict[str, Callable[[], Awaitable[object]]] = {
        "download index": lambda: store.store_new("acme", body, _meta(_id("a"), _START)),
        "download file lock": lambda: _hold(store.file_lock("acme", _id("a"))),
        "object store": lambda: store.store_new("acme", body, _meta(_id("a"), _START)),
    }

    # when
    with caplog.at_level(logging.DEBUG), pytest.raises(StorageUnavailableError) as raised:
        await calls[what]()

    # then
    assert str(raised.value) == f"The {what} could not be reached."
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    assert "hunter2" not in caplog.text
    assert [message for message in caplog.messages if message.startswith("download store: the ")][
        -1
    ].startswith(f"download store: the {what} failed: ")


async def _hold(lock: "AbstractAsyncContextManager[object]") -> None:
    async with lock:
        pass
