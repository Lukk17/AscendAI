import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from src.config.config import settings
from src.download import startup
from src.download.download_store import DownloadStore, bucket_status, expiry_rule_status
from src.download.startup import DownloadModule, prepare_storage
from tests.download.conftest import MemoryObjectStore


def _is_folder(path: Path) -> bool:
    return path.is_dir()


@pytest.fixture(autouse=True)
def fresh_status(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(bucket_status, "ready", None)
    monkeypatch.setattr(expiry_rule_status, "applied", None)
    monkeypatch.setattr(settings, "DOWNLOAD_TEMP_DIR", str(tmp_path / "downloads"))


@pytest.fixture
def objects(monkeypatch: pytest.MonkeyPatch) -> MemoryObjectStore:
    memory = MemoryObjectStore()
    monkeypatch.setattr(startup, "download_store", DownloadStore(memory, AsyncMock()))
    return memory


async def test_preparation_records_ready_buckets_and_sets_the_rule(objects: MemoryObjectStore) -> None:
    # when
    await prepare_storage()

    # then
    assert bucket_status.ready is True
    assert objects.buckets == {settings.DOWNLOAD_S3_BUCKET, settings.DOWNLOAD_KEPT_S3_BUCKET}
    assert expiry_rule_status.applied is True


async def test_a_failing_store_is_recorded_and_the_rule_still_tried(
    objects: MemoryObjectStore, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    objects.failing = {"ensure_bucket", "set_expiry"}

    # when
    await prepare_storage()

    # then
    assert bucket_status.ready is False
    assert expiry_rule_status.applied is False
    assert "the buckets could not be prepared" in caplog.text


async def test_nothing_starts_with_the_module_off(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(settings, "ASCEND_MODULES", ())
    prepare = AsyncMock()
    monkeypatch.setattr(startup, "prepare_storage", prepare)
    module = DownloadModule()

    # when
    await module.start()
    await module.stop()

    # then
    prepare.assert_not_called()
    assert not _is_folder(Path(settings.DOWNLOAD_TEMP_DIR))


async def test_the_module_prepares_storage_and_runs_the_sweep_until_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    monkeypatch.setattr(settings, "ASCEND_MODULES", ("web-download",))
    monkeypatch.setattr(startup, "prepare_storage", AsyncMock())
    sweeping = asyncio.Event()

    async def sweep_forever() -> None:
        sweeping.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(startup, "start_retention_sweep", lambda: asyncio.create_task(sweep_forever()))
    module = DownloadModule()

    # when
    await module.start()
    await sweeping.wait()
    await module.stop()

    # then
    assert _is_folder(settings.download_work_dir / "browser")
    assert module._sweep is None
    assert module._storage is None
