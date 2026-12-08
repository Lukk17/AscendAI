import asyncio
import functools
import shutil
import tempfile
import threading
from collections.abc import Callable
from typing import ParamSpec, TypeVar

from src.adapters.file_service import cleanup_temp_file

P = ParamSpec("P")
T = TypeVar("T")

WORKSPACE_CLOSED_MESSAGE = "The temporary workspace is closed."


class TempWorkspace:
    """A temporary folder plus one source file of a request, removed when the request ends and again
    when the last worker thread that used them ends, so a cancelled request leaves nothing behind."""

    def __init__(self, folder_prefix: str) -> None:
        self.folder = tempfile.mkdtemp(prefix=folder_prefix)
        self.source_file = ""
        self._lock = threading.Lock()
        self._running_workers = 0
        self._closed = False

    async def run_in_worker(self, work: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
        """Run blocking work in a worker thread that the workspace tracks until it ends.

        Raises:
            RuntimeError: when the workspace was closed before the work started.
        """

        return await asyncio.to_thread(self._run_tracked, functools.partial(work, *args, **kwargs))

    def close(self) -> None:
        with self._lock:
            self._closed = True
        self._remove_files()

    def _run_tracked(self, work: Callable[[], T]) -> T:
        self._enter_worker()
        try:
            return work()
        finally:
            self._leave_worker()

    def _enter_worker(self) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError(WORKSPACE_CLOSED_MESSAGE)
            self._running_workers += 1

    def _leave_worker(self) -> None:
        with self._lock:
            self._running_workers -= 1
            is_last_worker_after_close = self._closed and self._running_workers == 0
        if is_last_worker_after_close:
            self._remove_files()

    def _remove_files(self) -> None:
        cleanup_temp_file(self.source_file)
        shutil.rmtree(self.folder, ignore_errors=True)
