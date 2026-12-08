from __future__ import annotations

import asyncio
import io
import tempfile
import threading
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import UploadFile

import src.api.mcp.mcp_server as mcp_module
import src.api.rest.rest_endpoints as rest
from src.config.config import settings
from src.transcription.track_zip import AUDACITY_ZIP, TRACKS_ZIP, TrackZipKind
from tests.conftest import zip_bytes

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

WORKER_WAIT_SECONDS = 5
KINDS = [
    pytest.param(
        "AUDACITY_ZIP", AUDACITY_ZIP, rest._audacity_route, mcp_module.transcribe_audacity, id="audacity"
    ),
    pytest.param("TRACKS_ZIP", TRACKS_ZIP, rest._tracks_route, mcp_module.transcribe_tracks, id="tracks"),
]


class _ExtractorThatOutlivesItsRequest:
    """Writes into the folder, waits until the request is cancelled, then writes again as a careless worker would."""

    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()

    def __call__(self, zip_path: str, extraction_dir: str) -> dict[str, str]:
        (Path(extraction_dir) / "first.wav").write_bytes(b"first")
        self.started.set()
        self.release.wait(WORKER_WAIT_SECONDS)
        Path(extraction_dir).mkdir(parents=True, exist_ok=True)
        late = Path(extraction_dir) / "late.wav"
        late.write_bytes(b"late")
        return {"Anna": str(late)}


@pytest.fixture
def temp_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(work))
    return work


@pytest.fixture
def jail(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    jail_root = tmp_path / "jail"
    jail_root.mkdir()
    monkeypatch.setattr(settings, "MCP_FILE_URI_ROOT", str(jail_root))
    return jail_root


def _left_files(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir())


def _zip_in(jail: Path) -> str:
    zip_path = jail / "meeting.zip"
    zip_path.write_bytes(zip_bytes({"Anna.m4a": b"anna"}))
    return zip_path.as_uri()


def _upload() -> UploadFile:
    return UploadFile(file=io.BytesIO(zip_bytes({"Anna.m4a": b"anna"})), filename="meeting.zip")


async def _cancel_while_extracting(
    start_request: Callable[[], Coroutine[Any, Any, object]], extractor: _ExtractorThatOutlivesItsRequest
) -> None:
    request = asyncio.create_task(start_request())
    assert await asyncio.to_thread(extractor.started.wait, WORKER_WAIT_SECONDS)
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request
    extractor.release.set()
    await asyncio.get_running_loop().shutdown_default_executor()


def _with_extractor(kind: TrackZipKind, extractor: _ExtractorThatOutlivesItsRequest) -> TrackZipKind:
    return replace(kind, extract_tracks=extractor)


@pytest.mark.parametrize(("kind_name", "kind", "route_of", "tool"), KINDS)
async def test_cancelled_stream_leaves_no_temporary_file(
    temp_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind_name: str,
    kind: TrackZipKind,
    route_of: Any,
    tool: Any,
) -> None:
    # given
    extractor = _ExtractorThatOutlivesItsRequest()
    monkeypatch.setattr(rest, kind_name, _with_extractor(kind, extractor))

    async def stream() -> None:
        async for _event in rest._stream_track_zip(
            route_of(), _upload(), "local", "model", "en", "hf-inference"
        ):
            pass

    # when
    await _cancel_while_extracting(stream, extractor)

    # then
    assert _left_files(temp_root) == []


@pytest.mark.parametrize(("kind_name", "kind", "route_of", "tool"), KINDS)
async def test_cancelled_direct_answer_leaves_no_temporary_file(
    temp_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind_name: str,
    kind: TrackZipKind,
    route_of: Any,
    tool: Any,
) -> None:
    # given
    extractor = _ExtractorThatOutlivesItsRequest()
    monkeypatch.setattr(rest, kind_name, _with_extractor(kind, extractor))

    async def answer() -> object:
        return await rest._transcribe_track_zip(
            route_of(), _upload(), "local", "model", "en", "hf-inference", False
        )

    # when
    await _cancel_while_extracting(answer, extractor)

    # then
    assert _left_files(temp_root) == []


@pytest.mark.parametrize(("kind_name", "kind", "route_of", "tool"), KINDS)
async def test_cancelled_tool_call_leaves_no_temporary_file(
    temp_root: Path,
    jail: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind_name: str,
    kind: TrackZipKind,
    route_of: Any,
    tool: Any,
) -> None:
    # given
    extractor = _ExtractorThatOutlivesItsRequest()
    monkeypatch.setattr(mcp_module, kind_name, _with_extractor(kind, extractor))
    uri = _zip_in(jail)

    async def call() -> object:
        return await tool(audio_uri=uri)

    # when
    await _cancel_while_extracting(call, extractor)

    # then
    assert _left_files(temp_root) == []
