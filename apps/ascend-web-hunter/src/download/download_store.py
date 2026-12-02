"""Downloads and kept files on the shared object store, listed through Redis sorted sets.

A download lives under ``tenant/<tenantId>/downloads/<sha256>/`` of ``DOWNLOAD_S3_BUCKET`` as
``content`` and then ``meta.json``, so a ``meta.json`` always means the content exists. A kept
file lives under ``tenant/<tenantId>/files/<sha256>/`` of ``DOWNLOAD_KEPT_S3_BUCKET`` the same
way. ``download_index:{tenantId}`` and ``kept_index:{tenantId}`` order the files newest first.
They are derived data: a missing index is rebuilt from the bucket listing, and an entry whose
``meta.json`` is gone is dropped when it is met. A hash is never looked up under another
tenant. Every object store or index failure is answered as ``StorageUnavailableError``.
Both buckets are created on the first need of this process. One caller at a time finds and stores
one file of one tenant under the lock ``download_lock:{tenantId}:{sha256}``, and a store that
failed half way is deleted again only while that lock is still held. ``kept_sizes:{tenantId}``
holds the size of every kept file, derived data rebuilt from the kept records when missing, and
a keep that would pass ``DOWNLOAD_KEPT_MAX_BYTES`` is refused. Keeps and kept deletes of one
tenant run one at a time under the lock ``kept_lock:{tenantId}``.
"""

import asyncio
import base64
import binascii
import json
import logging
import re
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final, NoReturn
from urllib.parse import quote

import redis.asyncio as redis
from boto3.exceptions import Boto3Error
from botocore.exceptions import BotoCoreError, ClientError
from redis.asyncio.lock import Lock
from redis.exceptions import RedisError

from src.config.config import settings
from src.download.errors import DownloadBudgetExceededError, DownloadNotFoundError, StorageUnavailableError
from src.download.models import DOWNLOAD_ID_PATTERN, DownloadMeta, KeptMeta, StorageLocation, final_name
from src.download.sniffing import stored_type
from src.observability.metrics import DOWNLOAD_EXPIRY_RULE_APPLIED, DOWNLOADS_EXPIRED_TOTAL
from src.storage.object_store import ObjectStore
from src.storage.redis_url import redis_from_url

logger = logging.getLogger(__name__)

TENANT_ROOT: Final[str] = "tenant/"
DOWNLOAD_EXPIRY_RULE_ID: Final[str] = "ascend-web-hunter-download-expiry"
CONTENT_NAME: Final[str] = "content"
META_NAME: Final[str] = "meta.json"
OBJECT_STORE: Final[str] = "object store"
DOWNLOAD_INDEX: Final[str] = "download index"
FILE_LOCK: Final[str] = "download file lock"
KEPT_LOCK: Final[str] = "kept files lock"
KEPT_SIZES: Final[str] = "kept sizes"

_DOWNLOADS_FOLDER: Final[str] = "downloads"
_KEPT_FOLDER: Final[str] = "files"
_CURSOR_SEPARATOR: Final[str] = ":"
_INDEX_REBUILD_BATCH: Final[int] = 500
_META_READ_CONCURRENCY: Final[int] = 8
_LOCK_POLL_SECONDS: Final[float] = 0.1


def utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def is_download_id(value: str) -> bool:
    return re.fullmatch(DOWNLOAD_ID_PATTERN, value) is not None


def require_download_id(value: str) -> None:
    """Refuse an id that is not 64 lower case hex characters as unknown.

    Raises:
        DownloadNotFoundError: when *value* is no download id.
    """
    if not is_download_id(value):
        raise DownloadNotFoundError


def download_index_key(tenant_id: str) -> str:
    return f"download_index:{tenant_id}"


def kept_index_key(tenant_id: str) -> str:
    return f"kept_index:{tenant_id}"


def file_lock_key(tenant_id: str, file_id: str) -> str:
    return f"download_lock:{tenant_id}:{file_id}"


def kept_sizes_key(tenant_id: str) -> str:
    return f"kept_sizes:{tenant_id}"


def kept_lock_key(tenant_id: str) -> str:
    return f"kept_lock:{tenant_id}"


def _members(raw: Sequence[Any]) -> list[str]:
    return [str(member) for member in raw]


def _scored(raw: Sequence[Any]) -> list[tuple[str, float]]:
    return [(str(member), float(score)) for member, score in raw]


def _score(moment: datetime) -> float:
    return moment.timestamp()


def encode_cursor(score: float, item_id: str) -> str:
    return base64.urlsafe_b64encode(f"{score!r}{_CURSOR_SEPARATOR}{item_id}".encode()).decode()


def decode_cursor(cursor: str) -> tuple[float, str]:
    """The score and id a cursor carries.

    Raises:
        ValueError: when the cursor is not one this service wrote.
    """
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("ascii")
        score_text, _, item_id = raw.partition(_CURSOR_SEPARATOR)
        score = float(score_text)
    except (UnicodeError, binascii.Error, ValueError) as failure:
        raise ValueError("cursor is not a cursor this service returned") from failure
    if not is_download_id(item_id):
        raise ValueError("cursor is not a cursor this service returned")

    return score, item_id


@dataclass(frozen=True)
class _Area:
    """One of the two places a file lives: a bucket, a folder under the tenant and an index."""

    bucket: Callable[[], str]
    folder: str
    index_key: Callable[[str], str]
    model: type[DownloadMeta]
    score: Callable[[DownloadMeta], datetime]
    sizes_key: Callable[[str], str] | None = None

    def prefix(self, tenant_id: str) -> str:
        return f"{TENANT_ROOT}{tenant_id}/{self.folder}/"

    def key(self, tenant_id: str, file_id: str, name: str) -> str:
        return f"{self.prefix(tenant_id)}{file_id}/{name}"


def _last_fetched(meta: DownloadMeta) -> datetime:
    return meta.last_fetched_at


def _kept_at(meta: DownloadMeta) -> datetime:
    assert isinstance(meta, KeptMeta)
    return meta.kept_at


DOWNLOADS: Final[_Area] = _Area(
    lambda: settings.DOWNLOAD_S3_BUCKET, _DOWNLOADS_FOLDER, download_index_key, DownloadMeta, _last_fetched
)
KEPT: Final[_Area] = _Area(
    lambda: settings.DOWNLOAD_KEPT_S3_BUCKET, _KEPT_FOLDER, kept_index_key, KeptMeta, _kept_at, kept_sizes_key
)


@dataclass(slots=True)
class ExpiryRuleStatus:
    """Outcome of this process's download lifecycle rule attempt: ``applied`` is None until it ran."""

    applied: bool | None = None
    error: str | None = None


expiry_rule_status = ExpiryRuleStatus()


@dataclass(slots=True)
class BucketStatus:
    """Whether this process found or created both download buckets: ``ready`` is None until it tried."""

    ready: bool | None = None


bucket_status = BucketStatus()


def _named(file_name: str, meta: DownloadMeta) -> str:
    """*file_name* with the extension of the stored type, as a new download names its file."""
    return final_name(
        file_name, stored_type(meta.family, meta.content_type), settings.DOWNLOAD_FILE_NAME_MAX_LENGTH
    )


class FileLock:
    """The Redis lease one caller holds while it finds and stores one file of one tenant."""

    def __init__(self, lock: Lock) -> None:
        self._lock = lock

    async def renewed(self) -> bool:
        """Renew the lease to its full length, answering False when it is lost or Redis cannot confirm it."""
        try:
            await self._lock.reacquire()
        except (RedisError, OSError) as failure:
            logger.warning(
                "download store: the lease of %s could not be renewed: %s",
                self._lock.name,
                type(failure).__name__,
            )
            return False
        return True


async def _release(lock: Lock) -> None:
    """Release *lock* when this caller still holds it, warning instead of raising."""
    try:
        await lock.release()
    except (RedisError, OSError) as failure:
        logger.warning(
            "download store: the lock %s was not released, its lease ends it: %s",
            lock.name,
            type(failure).__name__,
        )


@contextmanager
def _guarded(what: str) -> Iterator[None]:
    failure_type: str | None = None
    try:
        yield
    except (ClientError, BotoCoreError, Boto3Error, RedisError, OSError) as failure:
        failure_type = type(failure).__name__
    if failure_type is None:
        return
    logger.warning("download store: the %s failed: %s", what, failure_type)
    _raise_unchained(StorageUnavailableError(what))


def _raise_unchained(error: StorageUnavailableError) -> NoReturn:
    """Raise *error* with no cause and no context, even from the exit of a ``with`` block."""
    try:
        raise error
    except StorageUnavailableError:
        error.__context__ = None
        raise


class DownloadStore:
    def __init__(
        self,
        objects: ObjectStore | None = None,
        client: redis.Redis | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._objects = objects
        self._client = client
        self.clock = clock

    @property
    def objects(self) -> ObjectStore:
        if self._objects is None:
            self._objects = ObjectStore()
        return self._objects

    @property
    def client(self) -> redis.Redis:
        if self._client is None:
            self._client = redis_from_url(settings.REDIS_URL)
        return self._client

    async def prepare(self) -> None:
        """Create both buckets once per process, a bucket another instance created first being no error.

        A process that failed before also lets the expiry rule be set once more.

        Raises:
            StorageUnavailableError: when the object store does not answer.
        """
        if bucket_status.ready:
            return
        try:
            with _guarded(OBJECT_STORE):
                await self.objects.ensure_bucket(settings.DOWNLOAD_S3_BUCKET)
                await self.objects.ensure_bucket(settings.DOWNLOAD_KEPT_S3_BUCKET)
        except StorageUnavailableError:
            bucket_status.ready = False
            raise
        if bucket_status.ready is False and expiry_rule_status.applied is False:
            expiry_rule_status.applied = None
        bucket_status.ready = True

    async def apply_expiry_rule(self) -> None:
        """Set the download bucket lifecycle rule once per process, warning instead of raising."""
        if expiry_rule_status.applied is not None:
            return
        bucket = settings.DOWNLOAD_S3_BUCKET
        try:
            await self.objects.set_expiry(
                bucket, TENANT_ROOT, settings.DOWNLOAD_EXPIRY_RULE_DAYS, DOWNLOAD_EXPIRY_RULE_ID
            )
        except (ClientError, BotoCoreError) as failure:
            logger.warning(
                "download: expiry rule for bucket %s was not set, only the retention sweep deletes files: %s",
                bucket,
                type(failure).__name__,
            )
            expiry_rule_status.applied = False
            expiry_rule_status.error = type(failure).__name__
            DOWNLOAD_EXPIRY_RULE_APPLIED.labels(bucket=bucket).set(0)
            return
        expiry_rule_status.applied = True
        expiry_rule_status.error = None
        DOWNLOAD_EXPIRY_RULE_APPLIED.labels(bucket=bucket).set(1)

    def location(self, tenant_id: str, file_id: str, *, kept: bool = False) -> StorageLocation:
        area = KEPT if kept else DOWNLOADS
        return StorageLocation(bucket=area.bucket(), key=area.key(tenant_id, file_id, CONTENT_NAME))

    def link(self, location: StorageLocation, file_name: str, content_type: str) -> tuple[str, datetime]:
        """A fresh presigned link that saves *location* as *file_name*, and the moment it expires."""
        url = self.objects.presign_get(
            location.bucket,
            location.key,
            settings.DOWNLOAD_LINK_TTL_SECONDS,
            content_disposition=f"attachment; filename*=UTF-8''{quote(file_name, safe='')}",
            content_type=content_type,
        )
        return url, self.clock() + timedelta(seconds=settings.DOWNLOAD_LINK_TTL_SECONDS)

    async def find(self, tenant_id: str, file_id: str) -> DownloadMeta | None:
        """The download record of *file_id* for this tenant, or None."""
        with _guarded(OBJECT_STORE):
            return await self._read_meta(DOWNLOADS, tenant_id, file_id)

    @asynccontextmanager
    async def file_lock(self, tenant_id: str, file_id: str) -> AsyncIterator[FileLock]:
        """Hold the lock of one file of one tenant, waiting at most one lease while another caller holds it.

        Raises:
            StorageUnavailableError: when Redis fails or the lock is still taken after the wait.
        """
        async with self._held(
            file_lock_key(tenant_id, file_id), FILE_LOCK, f"file lock of {file_id} for tenant {tenant_id}"
        ) as lock:
            yield FileLock(lock)

    @asynccontextmanager
    async def _held(self, key: str, what: str, holder: str) -> AsyncIterator[Lock]:
        lease = settings.DOWNLOAD_STORE_LOCK_SECONDS
        lock = self.client.lock(
            key,
            timeout=lease,
            sleep=_LOCK_POLL_SECONDS,
            blocking_timeout=lease + _LOCK_POLL_SECONDS,
            thread_local=False,
        )
        with _guarded(what):
            acquired = await lock.acquire()
        if not acquired:
            logger.warning("download store: the %s stayed taken for %s seconds", holder, lease)
            raise StorageUnavailableError(what)
        try:
            yield lock
        finally:
            await _release(lock)

    async def store_new(self, tenant_id: str, path: Path, meta: DownloadMeta) -> None:
        """Upload the content, then its record, then index it.

        Raises:
            StorageUnavailableError: when a step fails. The caller removes what was stored with ``discard``.
        """
        await self.prepare()
        with _guarded(OBJECT_STORE):
            await self.objects.upload_file(
                str(path),
                settings.DOWNLOAD_S3_BUCKET,
                DOWNLOADS.key(tenant_id, meta.download_id, CONTENT_NAME),
                content_type=meta.content_type,
            )
            await self._write_meta(DOWNLOADS, tenant_id, meta)
        await self._index(DOWNLOADS, tenant_id, meta)

    async def discard(self, tenant_id: str, file_id: str, lock: FileLock) -> None:
        """Delete a half stored download while *lock* is still held, warning instead of raising."""
        if not await lock.renewed():
            logger.warning(
                "download store: the half stored download %s of tenant %s is left in place, "
                "because its file lock is no longer held",
                file_id,
                tenant_id,
            )
            return
        bucket = settings.DOWNLOAD_S3_BUCKET
        try:
            await self.objects.delete(bucket, DOWNLOADS.key(tenant_id, file_id, CONTENT_NAME))
            await self.objects.delete(bucket, DOWNLOADS.key(tenant_id, file_id, META_NAME))
            await self.client.zrem(download_index_key(tenant_id), file_id)
        except (ClientError, BotoCoreError, RedisError, OSError) as failure:
            logger.warning(
                "download store: the half stored download %s of tenant %s was not fully removed: %s",
                file_id,
                tenant_id,
                type(failure).__name__,
            )

    async def refresh(self, tenant_id: str, meta: DownloadMeta) -> DownloadMeta:
        """Count a repeated download: rewrite the content's write time, then the record, then the index."""
        refreshed = meta.model_copy(
            update={"last_fetched_at": self.clock(), "fetch_count": meta.fetch_count + 1}
        )
        with _guarded(OBJECT_STORE):
            await self.objects.copy_onto_itself(
                settings.DOWNLOAD_S3_BUCKET,
                DOWNLOADS.key(tenant_id, meta.download_id, CONTENT_NAME),
                meta.content_type,
            )
            await self._write_meta(DOWNLOADS, tenant_id, refreshed)
        await self._index(DOWNLOADS, tenant_id, refreshed)
        return refreshed

    async def get(self, tenant_id: str, file_id: str) -> DownloadMeta:
        """The download record, or ``DownloadNotFoundError``."""
        return await self._get(DOWNLOADS, tenant_id, file_id)

    async def kept_get(self, tenant_id: str, file_id: str) -> KeptMeta:
        """The kept file record, or ``DownloadNotFoundError``."""
        found = await self._get(KEPT, tenant_id, file_id)
        assert isinstance(found, KeptMeta)
        return found

    async def page(
        self, tenant_id: str, limit: int, cursor: str | None
    ) -> tuple[list[DownloadMeta], str | None]:
        """One page of downloads, newest first, and the cursor of the next page."""
        return await self._list(DOWNLOADS, tenant_id, limit, cursor)

    async def kept_page(
        self, tenant_id: str, limit: int, cursor: str | None
    ) -> tuple[list[KeptMeta], str | None]:
        """One page of kept files, newest kept first, and the cursor of the next page."""
        items, next_cursor = await self._list(KEPT, tenant_id, limit, cursor)
        return [item for item in items if isinstance(item, KeptMeta)], next_cursor

    async def delete(self, tenant_id: str, file_id: str) -> bool:
        """Delete a download, its kept copy untouched. True when its record was there.

        Raises:
            DownloadNotFoundError: when *file_id* is no download id.
        """
        require_download_id(file_id)
        return await self._delete(DOWNLOADS, tenant_id, file_id)

    async def kept_delete(self, tenant_id: str, file_id: str) -> bool:
        """Delete a kept file, any download of it untouched. True when its record was there.

        Raises:
            DownloadNotFoundError: when *file_id* is no download id.
        """
        require_download_id(file_id)
        async with self._kept_lock(tenant_id):
            return await self._delete(KEPT, tenant_id, file_id)

    async def keep(self, tenant_id: str, file_id: str, file_name: str | None) -> tuple[KeptMeta, bool]:
        """Copy a download into the kept files bucket, or answer the kept file that exists.

        A caller's name takes the extension of the stored type, as a new download's name does.
        Returns the kept record and True when this call created it.

        Raises:
            DownloadNotFoundError: when *file_id* is no download id or no download of the tenant.
            DownloadBudgetExceededError: when the new kept file would pass ``DOWNLOAD_KEPT_MAX_BYTES``.
            StorageUnavailableError: when the object store, the index or the kept files lock fails.
        """
        require_download_id(file_id)
        async with self._kept_lock(tenant_id):
            with _guarded(OBJECT_STORE):
                existing = await self._read_meta(KEPT, tenant_id, file_id)
            if isinstance(existing, KeptMeta):
                return await self._renamed(tenant_id, existing, file_name), False
            return await self._kept_copy(tenant_id, await self.get(tenant_id, file_id), file_name), True

    async def _renamed(self, tenant_id: str, existing: KeptMeta, file_name: str | None) -> KeptMeta:
        renamed_to = _named(file_name, existing) if file_name is not None else existing.file_name
        if renamed_to == existing.file_name:
            return existing
        renamed = existing.model_copy(update={"file_name": renamed_to})
        with _guarded(OBJECT_STORE):
            await self._write_meta(KEPT, tenant_id, renamed)
        return renamed

    async def _kept_copy(self, tenant_id: str, download: DownloadMeta, file_name: str | None) -> KeptMeta:
        """Count, copy, record and index a new kept file, undoing all of it when any step does not finish."""
        file_id = download.download_id
        kept = KeptMeta(
            **download.model_dump(exclude={"file_name"}),
            file_name=_named(file_name, download) if file_name is not None else download.file_name,
            kept_at=self.clock(),
        )
        kept_bytes = await self._kept_bytes(tenant_id, excluding=file_id)
        if kept_bytes + kept.size_bytes > settings.DOWNLOAD_KEPT_MAX_BYTES:
            raise DownloadBudgetExceededError.kept(
                settings.DOWNLOAD_KEPT_MAX_BYTES, kept_bytes, kept.size_bytes
            )
        await self.prepare()
        try:
            with _guarded(KEPT_SIZES):
                await self.client.hset(kept_sizes_key(tenant_id), file_id, kept.size_bytes)
            with _guarded(OBJECT_STORE):
                await self.objects.copy_between_buckets(
                    settings.DOWNLOAD_S3_BUCKET,
                    DOWNLOADS.key(tenant_id, file_id, CONTENT_NAME),
                    settings.DOWNLOAD_KEPT_S3_BUCKET,
                    KEPT.key(tenant_id, file_id, CONTENT_NAME),
                )
                await self._write_meta(KEPT, tenant_id, kept)
            await self._index(KEPT, tenant_id, kept)
        except BaseException:
            await self._undo_keep(tenant_id, file_id)
            raise
        return kept

    async def _undo_keep(self, tenant_id: str, file_id: str) -> None:
        """Remove what an unfinished keep stored, then its counted size, warning instead of raising.

        The size stays counted when the removal fails.
        """
        bucket = settings.DOWNLOAD_KEPT_S3_BUCKET
        try:
            await self.objects.delete(bucket, KEPT.key(tenant_id, file_id, META_NAME))
            await self.objects.delete(bucket, KEPT.key(tenant_id, file_id, CONTENT_NAME))
            await self.client.zrem(kept_index_key(tenant_id), file_id)
        except (ClientError, BotoCoreError, Boto3Error, RedisError, OSError) as failure:
            logger.warning(
                "download store: the unfinished keep of %s for tenant %s was not fully removed: %s",
                file_id,
                tenant_id,
                type(failure).__name__,
            )
            return
        await self._free_kept_size(tenant_id, file_id)

    async def _free_kept_size(self, tenant_id: str, file_id: str) -> None:
        """Drop the counted size of a keep that stored nothing, warning instead of raising."""
        try:
            await self.client.hdel(kept_sizes_key(tenant_id), file_id)
        except (RedisError, OSError) as failure:
            logger.warning(
                "download store: the kept size of %s for tenant %s was not freed: %s",
                file_id,
                tenant_id,
                type(failure).__name__,
            )

    def _kept_lock(self, tenant_id: str) -> AbstractAsyncContextManager[Lock]:
        return self._held(kept_lock_key(tenant_id), KEPT_LOCK, f"kept files lock of tenant {tenant_id}")

    async def _kept_bytes(self, tenant_id: str, excluding: str) -> int:
        """The bytes the tenant keeps apart from *excluding*, missing sizes rebuilt from the kept records."""
        key = kept_sizes_key(tenant_id)
        with _guarded(KEPT_SIZES):
            stored = await self.client.hgetall(key)
        sizes = {str(file_id): int(size) for file_id, size in stored.items()}
        if not sizes:
            sizes = {meta.download_id: meta.size_bytes async for meta in self._records(KEPT, tenant_id)}
            if sizes:
                with _guarded(KEPT_SIZES):
                    await self.client.hset(key, items=[field for entry in sizes.items() for field in entry])
                logger.info("download store: rebuilt the kept sizes of tenant %s from the bucket", tenant_id)
        return sum(size for file_id, size in sizes.items() if file_id != excluding)

    async def expire(self, tenant_id: str, fetched_before: datetime) -> int:
        """Delete every download of the tenant last fetched at or before *fetched_before*. Kept files stay."""
        await self._ensure_index(DOWNLOADS, tenant_id)
        with _guarded(DOWNLOAD_INDEX):
            due = _members(
                await self.client.zrangebyscore(download_index_key(tenant_id), "-inf", _score(fetched_before))
            )
        deleted = 0
        for file_id in due:
            deleted += int(await self._delete(DOWNLOADS, tenant_id, file_id))
        DOWNLOADS_EXPIRED_TOTAL.inc(deleted)
        return deleted

    async def tenants(self) -> list[str]:
        """Every tenant with an object in the download bucket, read from the bucket itself."""
        with _guarded(OBJECT_STORE):
            prefixes = await self.objects.list_common_prefixes(settings.DOWNLOAD_S3_BUCKET, TENANT_ROOT)
        return [prefix.removeprefix(TENANT_ROOT).rstrip("/") for prefix in prefixes]

    async def records(self, tenant_id: str) -> AsyncIterator[DownloadMeta]:
        """Every download record of the tenant, read from the bucket."""
        async for meta in self._records(DOWNLOADS, tenant_id):
            yield meta

    async def _get(self, area: _Area, tenant_id: str, file_id: str) -> DownloadMeta:
        require_download_id(file_id)
        with _guarded(OBJECT_STORE):
            meta = await self._read_meta(area, tenant_id, file_id)
        if meta is None:
            await self._forget(area, tenant_id, file_id)
            raise DownloadNotFoundError
        return meta

    async def _list(
        self, area: _Area, tenant_id: str, limit: int, cursor: str | None
    ) -> tuple[list[DownloadMeta], str | None]:
        position = decode_cursor(cursor) if cursor is not None else None
        await self._ensure_index(area, tenant_id)
        items: list[DownloadMeta] = []
        while len(items) <= limit:
            batch = await self._index_after(area, tenant_id, position, limit + 1 - len(items))
            if not batch:
                break
            position = (batch[-1][1], batch[-1][0])
            metas = await self._read_metas(area, tenant_id, [file_id for file_id, _score in batch])
            gone = [file_id for (file_id, _score), meta in zip(batch, metas, strict=True) if meta is None]
            if gone:
                await self._forget(area, tenant_id, *gone)
            items.extend(meta for meta in metas if meta is not None)
        if len(items) <= limit:
            return items, None
        page = items[:limit]
        last = page[-1]
        return page, encode_cursor(_score(area.score(last)), last.download_id)

    async def _read_metas(
        self, area: _Area, tenant_id: str, file_ids: list[str]
    ) -> list[DownloadMeta | None]:
        """The records of *file_ids* in their order, at most ``_META_READ_CONCURRENCY`` read at once."""
        gate = asyncio.Semaphore(_META_READ_CONCURRENCY)

        async def read_one(file_id: str) -> DownloadMeta | None:
            async with gate:
                with _guarded(OBJECT_STORE):
                    return await self._read_meta(area, tenant_id, file_id)

        return list(await asyncio.gather(*(read_one(file_id) for file_id in file_ids)))

    async def _index_after(
        self, area: _Area, tenant_id: str, position: tuple[float, str] | None, count: int
    ) -> list[tuple[str, float]]:
        key = area.index_key(tenant_id)
        with _guarded(DOWNLOAD_INDEX):
            if position is None:
                return _scored(
                    await self.client.zrevrangebyscore(
                        key, "+inf", "-inf", start=0, num=count, withscores=True
                    )
                )
            score, file_id = position
            ties = _members(await self.client.zrangebyscore(key, score, score))
            skipped = sum(1 for member in ties if member >= file_id)
            window = _scored(
                await self.client.zrevrangebyscore(
                    key, score, "-inf", start=0, num=count + skipped, withscores=True
                )
            )
        return [
            (member, member_score)
            for member, member_score in window
            if member_score < score or (member_score == score and member < file_id)
        ][:count]

    async def _delete(self, area: _Area, tenant_id: str, file_id: str) -> bool:
        if not is_download_id(file_id):
            return False
        bucket = area.bucket()
        with _guarded(OBJECT_STORE):
            existed = await self.objects.head(bucket, area.key(tenant_id, file_id, META_NAME))
            await self.objects.delete(bucket, area.key(tenant_id, file_id, CONTENT_NAME))
            await self.objects.delete(bucket, area.key(tenant_id, file_id, META_NAME))
        await self._forget(area, tenant_id, file_id, drop_sizes=True)
        return existed

    async def _forget(self, area: _Area, tenant_id: str, *file_ids: str, drop_sizes: bool = False) -> None:
        """Drop index entries, and the counted sizes only for a caller that holds the kept files lock."""
        with _guarded(DOWNLOAD_INDEX):
            await self.client.zrem(area.index_key(tenant_id), *file_ids)
            if drop_sizes and area.sizes_key is not None:
                await self.client.hdel(area.sizes_key(tenant_id), *file_ids)

    async def _index(self, area: _Area, tenant_id: str, meta: DownloadMeta) -> None:
        with _guarded(DOWNLOAD_INDEX):
            await self.client.zadd(area.index_key(tenant_id), {meta.download_id: _score(area.score(meta))})

    async def _ensure_index(self, area: _Area, tenant_id: str) -> None:
        key = area.index_key(tenant_id)
        with _guarded(DOWNLOAD_INDEX):
            if await self.client.exists(key):
                return
        entries: dict[str, float] = {}
        async for meta in self._records(area, tenant_id):
            entries[meta.download_id] = _score(area.score(meta))
            if len(entries) >= _INDEX_REBUILD_BATCH:
                await self._add_entries(key, entries)
                entries = {}
        if entries:
            await self._add_entries(key, entries)
        logger.info(
            "download store: rebuilt %s for tenant %s from the bucket", key.partition(":")[0], tenant_id
        )

    async def _add_entries(self, key: str, entries: dict[str, float]) -> None:
        with _guarded(DOWNLOAD_INDEX):
            await self.client.zadd(key, entries)

    async def _records(self, area: _Area, tenant_id: str) -> AsyncIterator[DownloadMeta]:
        bucket = area.bucket()
        continuation: str | None = None
        while True:
            with _guarded(OBJECT_STORE):
                keys, continuation = await self.objects.list_prefix(
                    bucket, area.prefix(tenant_id), continuation
                )
            for key in keys:
                file_id, _, name = key.removeprefix(area.prefix(tenant_id)).partition("/")
                if name != META_NAME or not is_download_id(file_id):
                    continue
                with _guarded(OBJECT_STORE):
                    meta = await self._read_meta(area, tenant_id, file_id)
                if meta is not None:
                    yield meta
            if continuation is None:
                return

    async def _read_meta(self, area: _Area, tenant_id: str, file_id: str) -> DownloadMeta | None:
        if not is_download_id(file_id):
            return None
        text = await self.objects.get_text(area.bucket(), area.key(tenant_id, file_id, META_NAME))
        if text is None:
            return None
        try:
            return area.model.model_validate(json.loads(text))
        except ValueError:
            logger.warning("download store: the record of %s for tenant %s is unreadable", file_id, tenant_id)
            return None

    async def _write_meta(self, area: _Area, tenant_id: str, meta: DownloadMeta) -> None:
        await self.objects.put_text(
            area.bucket(), area.key(tenant_id, meta.download_id, META_NAME), meta.model_dump_json()
        )


download_store = DownloadStore()
