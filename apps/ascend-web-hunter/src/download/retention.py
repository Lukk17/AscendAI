"""The retention sweep: every download is deleted at most a sweep interval after its 24 hours end.

One asyncio task per process runs a round every ``DOWNLOAD_RETENTION_SWEEP_SECONDS``. A round
takes the Redis lock ``download_retention_lock`` for one interval, so with several processes
only one sweeps, lists the tenants from the download bucket and expires each one. A tenant
whose sweep fails is retried at the next round, and a round that fails as a whole is logged,
counted as failed and followed by the next one. While this process has not prepared the buckets,
each round tries again to create them and to set the expiry rule. Kept files are never touched.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Final, Literal

from redis.exceptions import RedisError

from src.config.config import settings
from src.download.download_store import DownloadStore, bucket_status, download_store, utc_now
from src.download.errors import StorageUnavailableError
from src.observability.metrics import DOWNLOAD_RETENTION_SWEEPS_TOTAL

logger = logging.getLogger(__name__)

RETENTION_LOCK_KEY: Final[str] = "download_retention_lock"

SweepOutcome = Literal["swept", "skipped_locked", "failed"]


class RetentionSweep:
    def __init__(
        self,
        store: DownloadStore,
        clock: Callable[[], datetime] = utc_now,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._store = store
        self._clock = clock
        self._sleep = sleep

    async def run_round(self) -> SweepOutcome:
        """One sweep of every tenant, or none while another process holds the lock."""
        await self._prepare_storage()
        outcome = await self._sweep()
        DOWNLOAD_RETENTION_SWEEPS_TOTAL.labels(outcome=outcome).inc()
        return outcome

    async def run_forever(self) -> None:
        while True:
            try:
                await self.run_round()
            except Exception as failure:
                logger.warning(
                    "download retention: the round failed, the next one runs: %s", type(failure).__name__
                )
                DOWNLOAD_RETENTION_SWEEPS_TOTAL.labels(outcome="failed").inc()
            await self._sleep(settings.DOWNLOAD_RETENTION_SWEEP_SECONDS)

    async def _prepare_storage(self) -> None:
        if bucket_status.ready is not True:
            try:
                await self._store.prepare()
            except StorageUnavailableError:
                logger.warning("download retention: the buckets could not be prepared, tried next round")
                return
        await self._store.apply_expiry_rule()

    async def _sweep(self) -> SweepOutcome:
        try:
            locked = await self._store.client.set(
                RETENTION_LOCK_KEY, uuid.uuid4().hex, nx=True, ex=settings.DOWNLOAD_RETENTION_SWEEP_SECONDS
            )
        except (RedisError, OSError) as failure:
            logger.warning("download retention: the lock could not be taken: %s", type(failure).__name__)
            return "failed"
        if not locked:
            return "skipped_locked"
        try:
            tenants = await self._store.tenants()
        except StorageUnavailableError as failure:
            logger.warning("download retention: the tenants could not be listed: %s", failure.message)
            return "failed"
        cutoff = self._clock() - timedelta(seconds=settings.DOWNLOAD_RETENTION_SECONDS)
        failed = False
        for tenant_id in tenants:
            try:
                deleted = await self._store.expire(tenant_id, cutoff)
            except StorageUnavailableError as failure:
                logger.warning(
                    "download retention: tenant %s failed, retried next round: %s", tenant_id, failure.message
                )
                failed = True
                continue
            logger.info("download retention: tenant %s, %d downloads deleted", tenant_id, deleted)
        return "failed" if failed else "swept"


def start_retention_sweep() -> asyncio.Task[None] | None:
    """Start the sweep task while the module ``web-download`` is on."""
    if not settings.downloads_enabled:
        return None
    return asyncio.create_task(RetentionSweep(download_store).run_forever(), name="download-retention-sweep")
