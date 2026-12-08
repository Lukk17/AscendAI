"""The optional malware scan through clamd's INSTREAM command over TCP.

``DOWNLOAD_SCAN_MODE=off`` scans nothing and records ``skipped``. With ``clamav`` every new
file is streamed to clamd at ``CLAMAV_HOST``:``CLAMAV_PORT`` in length-prefixed chunks. A
``FOUND`` answer refuses the file, a ``Heuristics.Limits.Exceeded`` or ``Heuristics.Encrypted``
signature as a file clamd could not check in full, and a scanner that cannot answer refuses it
too, because an operator who turned scanning on asked for it.
"""

import asyncio
import logging
import struct
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO, Final

from src.config.config import settings
from src.download.errors import MalwareDetectedError, ScannerUnavailableError, UncheckedFileError
from src.download.models import ScanStatus
from src.observability.metrics import DOWNLOAD_SCANS_TOTAL

logger = logging.getLogger(__name__)

SCAN_MODE_OFF: Final[str] = "off"
_INSTREAM: Final[bytes] = b"zINSTREAM\0"
_PING: Final[bytes] = b"zPING\0"
_PONG: Final[str] = "PONG"
_CHUNK_BYTES: Final[int] = 64 * 1024
_END_OF_STREAM: Final[bytes] = struct.pack("!I", 0)
_ANSWER_END: Final[bytes] = b"\0"
_CLEAN: Final[str] = "OK"
_FOUND_SUFFIX: Final[str] = " FOUND"
_ANSWER_PREFIX: Final[str] = "stream: "
_UNCHECKED_SIGNATURES: Final[tuple[str, ...]] = ("Heuristics.Limits.Exceeded", "Heuristics.Encrypted")


def _read_chunk(stream: BinaryIO) -> bytes:
    return stream.read(_CHUNK_BYTES)


async def _stream_file(path: Path, writer: asyncio.StreamWriter) -> None:
    with path.open("rb") as stream:
        while chunk := await asyncio.to_thread(_read_chunk, stream):
            writer.write(struct.pack("!I", len(chunk)) + chunk)
            await writer.drain()
    writer.write(_END_OF_STREAM)
    await writer.drain()


async def _talk_to_clamd(command: bytes, body: Path | None = None) -> str:
    reader, writer = await asyncio.open_connection(settings.CLAMAV_HOST, settings.CLAMAV_PORT)
    try:
        writer.write(command)
        await writer.drain()
        if body is not None:
            await _stream_file(body, writer)
        answer = await reader.readuntil(_ANSWER_END)
    finally:
        writer.close()
        with suppress(OSError):
            await writer.wait_closed()
    return answer.rstrip(_ANSWER_END).decode("utf-8", errors="replace").strip()


async def answers_ping() -> bool:
    """Send clamd ``PING`` and tell whether it answered ``PONG``.

    Raises:
        OSError: when clamd cannot be reached or drops the connection.
        asyncio.IncompleteReadError: when clamd closes before its answer ends.
    """
    return await _talk_to_clamd(_PING) == _PONG


async def scan(path: Path, safe_url: str) -> ScanStatus:
    """Scan a new file, answering ``skipped`` or ``clean``.

    Raises:
        UncheckedFileError: when clamd could not check the whole file, encrypted or over its limits.
        MalwareDetectedError: when clamd finds a signature.
        ScannerUnavailableError: when clamd cannot be reached, fails or takes too long.
    """
    if settings.DOWNLOAD_SCAN_MODE == SCAN_MODE_OFF:
        return "skipped"
    try:
        async with asyncio.timeout(settings.CLAMAV_TIMEOUT_SECONDS):
            answer = await _talk_to_clamd(_INSTREAM, path)
    except TimeoutError as failure:
        DOWNLOAD_SCANS_TOTAL.labels(result="error").inc()
        raise ScannerUnavailableError("it took longer than CLAMAV_TIMEOUT_SECONDS") from failure
    except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError) as failure:
        DOWNLOAD_SCANS_TOTAL.labels(result="error").inc()
        raise ScannerUnavailableError(f"it could not be reached ({type(failure).__name__})") from failure
    verdict = answer.removeprefix(_ANSWER_PREFIX)
    if verdict.endswith(_FOUND_SUFFIX):
        signature = verdict.removesuffix(_FOUND_SUFFIX)
        DOWNLOAD_SCANS_TOTAL.labels(result="infected").inc()
        logger.warning("download: malware scan of %s found %s, nothing stored", safe_url, signature)
        if signature.startswith(_UNCHECKED_SIGNATURES):
            raise UncheckedFileError
        raise MalwareDetectedError
    if verdict != _CLEAN:
        DOWNLOAD_SCANS_TOTAL.labels(result="error").inc()
        raise ScannerUnavailableError("it answered with an error")
    DOWNLOAD_SCANS_TOTAL.labels(result="clean").inc()
    return "clean"
