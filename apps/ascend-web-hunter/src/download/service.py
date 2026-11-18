"""The download operations both surfaces call: every answer carries a freshly signed link."""

from typing import Protocol

from src.config.config import settings
from src.download.download_store import DownloadStore, download_store
from src.download.downloader import Downloader, DownloadOutcome
from src.download.errors import DownloadNotFoundError
from src.download.models import (
    DownloadMeta,
    DownloadPage,
    DownloadRequest,
    DownloadView,
    KeptMeta,
    KeptPage,
    KeptView,
    check_caller_name,
)
from src.observability.metrics import DOWNLOAD_KEEPS_TOTAL


class FileDownloader(Protocol):
    async def download(
        self, tenant_id: str, request: DownloadRequest, request_id: str | None = None
    ) -> DownloadOutcome: ...


def list_limit(limit: int | None) -> int:
    """The page size of a list call, ``DOWNLOAD_LIST_DEFAULT_LIMIT`` when none is named.

    Raises:
        ValueError: when *limit* is below 1 or above ``DOWNLOAD_LIST_MAX_LIMIT``.
    """
    if limit is None:
        return settings.DOWNLOAD_LIST_DEFAULT_LIMIT
    if not 1 <= limit <= settings.DOWNLOAD_LIST_MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {settings.DOWNLOAD_LIST_MAX_LIMIT}")
    return limit


class DownloadService:
    def __init__(
        self, store: DownloadStore = download_store, downloader: FileDownloader | None = None
    ) -> None:
        self._store = store
        self._downloader = downloader or Downloader(store)

    async def download(
        self, tenant_id: str, request: DownloadRequest, request_id: str | None = None
    ) -> DownloadView:
        outcome = await self._downloader.download(tenant_id, request, request_id)
        view = self._view(tenant_id, outcome.meta, with_storage=False)
        return view.model_copy(update={"deduplicated": outcome.deduplicated})

    async def get(self, tenant_id: str, download_id: str) -> DownloadView:
        return self._view(tenant_id, await self._store.get(tenant_id, download_id), with_storage=True)

    async def page(self, tenant_id: str, limit: int | None, cursor: str | None) -> DownloadPage:
        items, next_cursor = await self._store.page(tenant_id, list_limit(limit), cursor)
        return DownloadPage(
            items=[self._view(tenant_id, meta, with_storage=False) for meta in items], next_cursor=next_cursor
        )

    async def delete(self, tenant_id: str, download_id: str) -> None:
        await self._store.delete(tenant_id, download_id)

    async def keep(self, tenant_id: str, download_id: str, file_name: str | None) -> tuple[KeptView, bool]:
        """Keep a download as a kept file, answering its record and True when this call created it."""
        if file_name is not None:
            check_caller_name(file_name, settings.DOWNLOAD_FILE_NAME_MAX_LENGTH)
        try:
            kept, created = await self._store.keep(tenant_id, download_id, file_name)
        except DownloadNotFoundError:
            DOWNLOAD_KEEPS_TOTAL.labels(outcome="not_found").inc()
            raise
        DOWNLOAD_KEEPS_TOTAL.labels(outcome="kept" if created else "already_kept").inc()
        return self._kept_view(tenant_id, kept, with_storage=False), created

    async def kept_get(self, tenant_id: str, download_id: str) -> KeptView:
        kept = await self._store.kept_get(tenant_id, download_id)
        return self._kept_view(tenant_id, kept, with_storage=True)

    async def kept_page(self, tenant_id: str, limit: int | None, cursor: str | None) -> KeptPage:
        items, next_cursor = await self._store.kept_page(tenant_id, list_limit(limit), cursor)
        return KeptPage(
            items=[self._kept_view(tenant_id, meta, with_storage=False) for meta in items],
            next_cursor=next_cursor,
        )

    async def kept_delete(self, tenant_id: str, download_id: str) -> None:
        await self._store.kept_delete(tenant_id, download_id)

    def _view(self, tenant_id: str, meta: DownloadMeta, *, with_storage: bool) -> DownloadView:
        location = self._store.location(tenant_id, meta.download_id)
        url, expires_at = self._store.link(location, meta.file_name, meta.content_type)
        return DownloadView(
            **meta.model_dump(),
            download_url=url,
            link_expires_at=expires_at,
            storage=location if with_storage else None,
        )

    def _kept_view(self, tenant_id: str, meta: KeptMeta, *, with_storage: bool) -> KeptView:
        location = self._store.location(tenant_id, meta.download_id, kept=True)
        url, expires_at = self._store.link(location, meta.file_name, meta.content_type)
        return KeptView(
            **meta.model_dump(),
            download_url=url,
            link_expires_at=expires_at,
            storage=location if with_storage else None,
        )


download_service = DownloadService()
