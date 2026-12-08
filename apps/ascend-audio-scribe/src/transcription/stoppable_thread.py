"""Blocking transcription work in a worker thread that a cancelled caller stops and waits for."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
from typing import TYPE_CHECKING, Protocol, TypeVar

import anyio

logger = logging.getLogger(__name__)

ResultT = TypeVar("ResultT")

if TYPE_CHECKING:
    ResultT_co = TypeVar("ResultT_co", covariant=True)

    class StoppableWork(Protocol[ResultT_co]):
        def __call__(self, *, stop_event: threading.Event) -> ResultT_co: ...


def is_stop_requested(stop_event: threading.Event | None) -> bool:
    return stop_event is not None and stop_event.is_set()


async def run_stoppable_in_thread(work: StoppableWork[ResultT]) -> ResultT:
    """Run `work` in a worker thread and answer its result.

    A cancelled caller sets the stop event `work` receives, waits until the thread has ended,
    also when it is cancelled again while it waits, and then the cancellation goes on.
    """

    stop_event = threading.Event()
    worker = asyncio.create_task(asyncio.to_thread(work, stop_event=stop_event))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        stop_event.set()
        await _wait_for_thread_end(worker)
        raise


async def _wait_for_thread_end(worker: asyncio.Task[ResultT]) -> None:
    with anyio.CancelScope(shield=True):
        while not worker.done():
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.wait({worker})
    worker_error = worker.exception()
    if worker_error is not None:
        logger.warning(f"The stopped worker thread ended with {type(worker_error).__name__}.")
