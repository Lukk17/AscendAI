import logging
import os
import time
from pathlib import Path

import pytest

from src.config.config import settings
from src.download.temp_files import browser_downloads_folder, download_folder, prepare_temp_folder


def _aged(path: Path, seconds: float) -> Path:
    path.write_bytes(b"left over")
    moment = time.time() - seconds
    os.utime(path, (moment, moment))
    return path


def test_the_download_folder_is_the_service_subfolder_of_the_configured_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_TEMP_DIR", str(tmp_path / "shared"))

    # when / then
    assert download_folder() == tmp_path / "shared" / "ascend-web-hunter-downloads"
    assert browser_downloads_folder() == download_folder() / "browser"


def test_startup_removes_files_older_than_the_download_timeout_and_keeps_newer_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_TEMP_DIR", str(tmp_path / "shared"))
    browser_downloads_folder().mkdir(parents=True)
    old = _aged(download_folder() / "old.part", settings.DOWNLOAD_TIMEOUT_SECONDS + 60)
    old_partial = _aged(browser_downloads_folder() / "guid", settings.DOWNLOAD_TIMEOUT_SECONDS + 60)
    running = _aged(download_folder() / "running.part", 1)
    caplog.set_level(logging.INFO)

    # when
    removed = prepare_temp_folder()

    # then
    assert removed == 2
    assert (old.exists(), old_partial.exists(), running.exists()) == (False, False, True)
    assert "removed 2 leftover temporary files" in caplog.text


def test_startup_never_touches_a_file_outside_the_service_subfolder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    shared = tmp_path / "shared"
    (shared / "other-program").mkdir(parents=True)
    monkeypatch.setattr(settings, "DOWNLOAD_TEMP_DIR", str(shared))
    foreign = _aged(shared / "notes.txt", settings.DOWNLOAD_TIMEOUT_SECONDS + 60)
    nested = _aged(shared / "other-program" / "cache.bin", settings.DOWNLOAD_TIMEOUT_SECONDS + 60)

    # when
    removed = prepare_temp_folder()

    # then
    assert removed == 0
    assert (foreign.exists(), nested.exists()) == (True, True)


def test_startup_creates_the_browser_download_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_TEMP_DIR", str(tmp_path / "fresh"))

    # when
    removed = prepare_temp_folder()

    # then
    assert removed == 0
    assert (tmp_path / "fresh" / "ascend-web-hunter-downloads" / "browser").is_dir()
