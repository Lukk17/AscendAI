"""Startup and shutdown of the module ``web-download``: nothing here runs while the module is off."""

import asyncio
import logging

from src.config.config import settings
from src.download.download_store import download_store
from src.download.errors import StorageUnavailableError
from src.download.retention import start_retention_sweep
from src.download.temp_files import prepare_temp_folder

logger = logging.getLogger(__name__)


async def prepare_storage() -> None:
    """Create both buckets and set the lifecycle rule, warning instead of raising when the store fails.

    A failed attempt is repeated by the first download that stores a file and by every retention round.
    """
    try:
        await download_store.prepare()
    except StorageUnavailableError:
        logger.warning("download: the buckets could not be prepared, downloads and the sweep try again")
    await download_store.apply_expiry_rule()


class DownloadModule:
    """The background work of downloads: bucket preparation and the retention sweep."""

    def __init__(self) -> None:
        self._storage: asyncio.Task[None] | None = None
        self._sweep: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if not settings.downloads_enabled:
            return
        prepare_temp_folder()
        self._storage = asyncio.create_task(prepare_storage(), name="download-storage-preparation")
        await asyncio.wait({self._storage}, timeout=settings.STARTUP_PROBE_TIMEOUT_SECONDS)
        self._sweep = start_retention_sweep()

    async def stop(self) -> None:
        tasks = [task for task in (self._storage, self._sweep) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._storage = None
        self._sweep = None
