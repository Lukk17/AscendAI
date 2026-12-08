"""The temporary folder of downloads: the service's own subfolder of ``DOWNLOAD_TEMP_DIR``.

The subfolder ``ascend-web-hunter-downloads`` and the browser download folder in it are the only
places the service writes or cleans, so a shared ``DOWNLOAD_TEMP_DIR`` loses no other file.
"""

import logging
import time
from pathlib import Path
from typing import Final

from src.config.config import settings

logger = logging.getLogger(__name__)

BROWSER_DOWNLOAD_FOLDER: Final[str] = "browser"


def download_folder() -> Path:
    return settings.download_work_dir


def browser_downloads_folder() -> Path:
    return download_folder() / BROWSER_DOWNLOAD_FOLDER


def _old_files(folder: Path, cutoff: float) -> list[Path]:
    return [entry for entry in folder.rglob("*") if entry.is_file() and entry.stat().st_mtime < cutoff]


def prepare_temp_folder() -> int:
    """Create the download folders and delete files older than ``DOWNLOAD_TIMEOUT_SECONDS`` in them.

    Answers the count of deleted files.

    A file that old belongs to no running download, so it is a leftover of a process that ended.
    """
    folder = browser_downloads_folder()
    folder.mkdir(parents=True, exist_ok=True)
    stale = _old_files(download_folder(), time.time() - settings.DOWNLOAD_TIMEOUT_SECONDS)
    for path in stale:
        path.unlink(missing_ok=True)
    if stale:
        logger.info("download: removed %d leftover temporary files", len(stale))
    return len(stale)
