import asyncio
import logging
import struct
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import pytest

from src.config.config import settings
from src.download.errors import MalwareDetectedError, ScannerUnavailableError, UncheckedFileError
from src.download.scanner import scan
from src.observability.metrics import DOWNLOAD_SCANS_TOTAL

_Handler = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


async def _read_instream(reader: asyncio.StreamReader) -> bytes:
    assert await reader.readuntil(b"\0") == b"zINSTREAM\0"
    received = b""
    while True:
        size = struct.unpack("!I", await reader.readexactly(4))[0]
        if size == 0:
            return received
        received += await reader.readexactly(size)


def _answering(answer: bytes, seen: list[bytes] | None = None) -> _Handler:
    async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        body = await _read_instream(reader)
        if seen is not None:
            seen.append(body)
        writer.write(answer)
        await writer.drain()
        writer.close()

    return handler


@pytest.fixture
async def clamd(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Callable[[_Handler], Awaitable[None]]]:
    servers: list[asyncio.Server] = []

    async def start(handler: _Handler) -> None:
        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        servers.append(server)
        monkeypatch.setattr(settings, "CLAMAV_HOST", "127.0.0.1")
        monkeypatch.setattr(settings, "CLAMAV_PORT", server.sockets[0].getsockname()[1])

    monkeypatch.setattr(settings, "DOWNLOAD_SCAN_MODE", "clamav")
    yield start
    for server in servers:
        server.close()
        await server.wait_closed()


@pytest.fixture
def sample(tmp_path: Path) -> Path:
    path = tmp_path / "sample"
    path.write_bytes(b"%PDF-1.7\n" + b"x" * 200_000)
    return path


def _bytes_of(path: Path) -> bytes:
    return path.read_bytes()


def _scans(result: str) -> float:
    return float(DOWNLOAD_SCANS_TOTAL.labels(result=result)._value.get())


async def test_the_scan_mode_off_scans_nothing(sample: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_SCAN_MODE", "off")

    # when
    status = await scan(sample, "https://files.example.test/a.pdf")

    # then
    assert status == "skipped"


async def test_an_ok_answer_is_clean_and_clamd_received_the_whole_file(
    clamd: Callable[[_Handler], Awaitable[None]], sample: Path
) -> None:
    # given
    seen: list[bytes] = []
    await clamd(_answering(b"stream: OK\0", seen))
    before = _scans("clean")

    # when
    status = await scan(sample, "https://files.example.test/a.pdf")

    # then
    assert status == "clean"
    assert seen == [_bytes_of(sample)]
    assert _scans("clean") - before == 1


async def test_a_found_answer_refuses_the_file_and_names_the_signature_in_a_warning(
    clamd: Callable[[_Handler], Awaitable[None]], sample: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    await clamd(_answering(b"stream: Eicar-Test-Signature FOUND\0"))
    caplog.set_level(logging.WARNING, logger="src.download.scanner")
    before = _scans("infected")

    # when / then
    with pytest.raises(MalwareDetectedError):
        await scan(sample, "https://files.example.test/eicar.com")
    assert "found Eicar-Test-Signature" in caplog.text
    assert _scans("infected") - before == 1


@pytest.mark.parametrize(
    "signature",
    [
        "Heuristics.Limits.Exceeded.MaxScanSize",
        "Heuristics.Limits.Exceeded.MaxFileSize",
        "Heuristics.Encrypted.Zip",
        "Heuristics.Encrypted.PDF",
    ],
)
async def test_a_file_clamd_could_not_check_in_full_is_refused_as_unchecked(
    clamd: Callable[[_Handler], Awaitable[None]],
    sample: Path,
    caplog: pytest.LogCaptureFixture,
    signature: str,
) -> None:
    # given
    await clamd(_answering(f"stream: {signature} FOUND\0".encode()))
    caplog.set_level(logging.WARNING, logger="src.download.scanner")

    # when
    with pytest.raises(UncheckedFileError) as refused:
        await scan(sample, "https://files.example.test/locked.zip")

    # then
    assert isinstance(refused.value, MalwareDetectedError)
    assert "could not check the whole file" in str(refused.value)
    assert f"found {signature}" in caplog.text


async def test_a_signature_that_only_resembles_a_limit_heuristic_is_malware(
    clamd: Callable[[_Handler], Awaitable[None]], sample: Path
) -> None:
    # given
    await clamd(_answering(b"stream: Win.Heuristics.Encrypted-1 FOUND\0"))

    # when
    with pytest.raises(MalwareDetectedError) as refused:
        await scan(sample, "https://files.example.test/a.zip")

    # then
    assert not isinstance(refused.value, UncheckedFileError)
    assert "found a known signature" in str(refused.value)


async def test_an_error_answer_is_scanner_unavailable(
    clamd: Callable[[_Handler], Awaitable[None]], sample: Path
) -> None:
    # given
    await clamd(_answering(b"INSTREAM size limit exceeded. ERROR\0"))
    before = _scans("error")

    # when / then
    with pytest.raises(ScannerUnavailableError, match="answered with an error"):
        await scan(sample, "https://files.example.test/a.pdf")
    assert _scans("error") - before == 1


async def test_a_closed_socket_is_scanner_unavailable(
    clamd: Callable[[_Handler], Awaitable[None]], sample: Path
) -> None:
    # given
    async def close_at_once(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _read_instream(reader)
        writer.close()

    await clamd(close_at_once)

    # when / then
    with pytest.raises(ScannerUnavailableError, match="could not be reached"):
        await scan(sample, "https://files.example.test/a.pdf")


async def test_an_unreachable_scanner_is_scanner_unavailable(
    sample: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "DOWNLOAD_SCAN_MODE", "clamav")
    monkeypatch.setattr(settings, "CLAMAV_HOST", "127.0.0.1")
    monkeypatch.setattr(settings, "CLAMAV_PORT", 1)

    # when / then
    with pytest.raises(ScannerUnavailableError, match="could not be reached"):
        await scan(sample, "https://files.example.test/a.pdf")


async def test_a_slow_scanner_is_scanner_unavailable(
    clamd: Callable[[_Handler], Awaitable[None]], sample: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    async def never_answers(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _read_instream(reader)
        await reader.read()
        writer.close()

    await clamd(never_answers)
    monkeypatch.setattr(settings, "CLAMAV_TIMEOUT_SECONDS", 0.2)

    # when / then
    with pytest.raises(ScannerUnavailableError, match="CLAMAV_TIMEOUT_SECONDS"):
        await scan(sample, "https://files.example.test/a.pdf")


@pytest.mark.parametrize("failure", [None, ConnectionResetError("reset while closing")])
async def test_the_connection_to_clamd_is_waited_closed_and_a_close_error_does_not_change_the_answer(
    clamd: Callable[[_Handler], Awaitable[None]],
    sample: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: OSError | None,
) -> None:
    # given
    await clamd(_answering(b"stream: OK\0"))
    waited: list[bool] = []
    original = asyncio.StreamWriter.wait_closed

    async def recording_wait_closed(writer: asyncio.StreamWriter) -> None:
        waited.append(writer.is_closing())
        await original(writer)
        if failure is not None:
            raise failure

    monkeypatch.setattr(asyncio.StreamWriter, "wait_closed", recording_wait_closed)

    # when
    status = await scan(sample, "https://files.example.test/a.pdf")

    # then
    assert status == "clean"
    assert waited == [True]
