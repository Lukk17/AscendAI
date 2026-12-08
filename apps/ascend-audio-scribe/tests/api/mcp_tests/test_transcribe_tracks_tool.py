from __future__ import annotations

import asyncio
import contextlib
import json
import tempfile
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest
from fastmcp import Client

import src.api.mcp.mcp_server as mcp_module
from src import scribe
from src.api.exception_handlers import GPU_OUT_OF_MEMORY_DETAIL
from src.api.mcp.mcp_server import mcp
from src.config.config import settings
from src.transcription import conversation_merger, local_speech_to_text, tracks_parser
from tests.conftest import INVALID_ZIP_DETAIL, INVALID_ZIPS, SegmentsOfTrack, copy_source, write_zip

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

SEGMENTS_BY_SOURCE = {
    b"pioter": [{"text": "Second line", "start": 4.0, "end": 5.0}],
    b"zoomuser": [{"text": "First line", "start": 1.0, "end": 2.0}],
}


@pytest.fixture
def jail(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    jail_root = tmp_path / "jail"
    jail_root.mkdir()
    monkeypatch.setattr(settings, "MCP_FILE_URI_ROOT", str(jail_root))
    return jail_root


@pytest.fixture
def temp_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(work))
    monkeypatch.setattr(tracks_parser, "convert_and_normalize", MagicMock(side_effect=copy_source))
    monkeypatch.setattr(mcp_module, "total_audio_duration_seconds", MagicMock(return_value=None))
    monkeypatch.setattr(
        conversation_merger, "local_speech_transcription", SegmentsOfTrack(SEGMENTS_BY_SOURCE)
    )
    return work


def _zip_in(jail: Path, members: dict[str, bytes]) -> str:
    zip_path = jail / "meeting.zip"
    write_zip(zip_path, members)
    return zip_path.as_uri()


async def _call(arguments: dict[str, Any], tool_name: str = "transcribe_tracks") -> Any:
    async with Client(mcp) as client:
        return await client.call_tool(tool_name, arguments, raise_on_error=False)


def _leftovers(folder: Path) -> list[Path]:
    return list(folder.iterdir())


def _text_of(result: Any) -> str:
    return str(result.content[0].text)


async def test_transcribe_tracks_merges_every_speaker_line_in_time_order(jail: Path, temp_root: Path) -> None:
    # given
    uri = _zip_in(
        jail,
        {
            "audioZoomuser11138848889.m4a": b"zoomuser",
            "audioPioter31138848889.m4a": b"pioter",
            "info.txt": b"Zoom recording",
        },
    )

    # when
    result = await _call({"audio_uri": uri, "provider": "local", "language": "en"})

    # then
    assert result.is_error is False
    assert json.loads(_text_of(result)) == {
        "status": "success",
        "source": "local",
        "model": "Systran/faster-whisper-large-v3",
        "language": "en",
        "transcription": (
            "[00:00:01] [audioZoomuser11138848889] First line\n[00:00:04] [audioPioter31138848889] Second line"
        ),
    }
    assert _leftovers(temp_root) == []


async def test_transcribe_tracks_refuses_a_zip_with_no_audio_track(jail: Path, temp_root: Path) -> None:
    # given
    uri = _zip_in(jail, {"info.txt": b"Craig"})

    # when
    result = await _call({"audio_uri": uri})

    # then
    assert result.is_error is True
    assert _text_of(result) == "validation: The zip holds no audio track."
    assert _leftovers(temp_root) == []


async def test_transcribe_tracks_refuses_two_tracks_with_one_speaker_name(
    jail: Path, temp_root: Path
) -> None:
    # given
    uri = _zip_in(jail, {"LukkSarna.flac": b"pioter", "LukkSarna.m4a": b"zoomuser"})

    # when
    result = await _call({"audio_uri": uri})

    # then
    text = _text_of(result)
    assert result.is_error is True
    assert text.startswith("validation: Two tracks give the same speaker name 'LukkSarna'")
    assert "LukkSarna.flac" in text
    assert "LukkSarna.m4a" in text
    assert str(temp_root) not in text
    assert _leftovers(temp_root) == []


async def test_transcribe_tracks_refuses_a_zip_above_the_uncompressed_cap(
    jail: Path, temp_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    uri = _zip_in(jail, {"audioAnna1.m4a": b"x" * 100})
    monkeypatch.setattr(settings, "MAX_ZIP_UNCOMPRESSED_BYTES", 10)

    # when
    result = await _call({"audio_uri": uri})

    # then
    assert result.is_error is True
    assert _text_of(result).startswith("file_too_large: ")
    assert _leftovers(temp_root) == []


async def test_transcribe_tracks_cleans_up_and_hides_the_cause_of_an_unexpected_failure(
    jail: Path, temp_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    uri = _zip_in(jail, {"audioAnna1.m4a": b"zoomuser"})
    monkeypatch.setattr(
        tracks_parser,
        "convert_and_normalize",
        MagicMock(side_effect=OSError(f"ffmpeg failed in {temp_root}")),
    )

    # when
    result = await _call({"audio_uri": uri})

    # then
    assert result.is_error is True
    assert _text_of(result).startswith("internal: ")
    assert str(temp_root) not in _text_of(result)
    assert _leftovers(temp_root) == []


async def test_transcribe_tracks_refuses_an_empty_uri(temp_root: Path) -> None:
    # when
    result = await _call({"audio_uri": "  "})

    # then
    assert result.is_error is True
    assert _text_of(result) == "validation: URI not provided"
    assert _leftovers(temp_root) == []


async def test_transcribe_tracks_refuses_a_file_uri_outside_the_jail(
    jail: Path, temp_root: Path, tmp_path: Path
) -> None:
    # given
    outside = tmp_path / "outside.zip"
    outside.write_bytes(b"zip")

    # when
    result = await _call({"audio_uri": outside.as_uri()})

    # then
    assert result.is_error is True
    assert _text_of(result).startswith("validation: ")
    assert _leftovers(temp_root) == []


async def test_transcribe_tracks_refuses_a_zip_member_that_escapes_the_extraction_folder(
    jail: Path, temp_root: Path
) -> None:
    # given
    uri = _zip_in(jail, {"../escape.m4a": b"pioter", "audioZoomuser11138848889.m4a": b"zoomuser"})

    # when
    result = await _call({"audio_uri": uri})

    # then
    assert result.is_error is True
    assert _text_of(result) == "validation: Zip member escapes extraction root: ../escape.m4a"
    assert not (temp_root.parent / "escape.m4a").exists()
    assert _leftovers(temp_root) == []


@pytest.mark.parametrize("tool_name", ["transcribe_tracks", "transcribe_audacity"])
async def test_track_zip_tools_refuse_an_unknown_provider_before_any_download(
    jail: Path, temp_root: Path, monkeypatch: pytest.MonkeyPatch, tool_name: str
) -> None:
    # given
    uri = _zip_in(jail, {"audioAnna1.m4a": b"zoomuser"})
    download = MagicMock(side_effect=AssertionError("downloaded"))
    record = MagicMock()
    monkeypatch.setattr(mcp_module, "download_to_temp_async", download)
    monkeypatch.setattr(mcp_module, "record_transcription", record)

    # when
    async with Client(mcp) as client:
        result = await client.call_tool(
            tool_name, {"audio_uri": uri, "provider": "x" * 500}, raise_on_error=False
        )

    # then
    assert result.is_error is True
    assert _text_of(result) == "validation: Unknown provider. Use one of: local, openai, huggingface."
    download.assert_not_called()
    record.assert_not_called()
    assert _leftovers(temp_root) == []


async def test_transcribe_tracks_measures_the_audio_length_outside_the_event_loop(
    jail: Path, temp_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    uri = _zip_in(jail, {"audioAnna1.m4a": b"zoomuser"})
    outside_loop: list[bool] = []

    def measure(paths: list[str]) -> float:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            outside_loop.append(True)
        else:
            outside_loop.append(False)
        return 1.0

    monkeypatch.setattr(mcp_module, "total_audio_duration_seconds", measure)

    # when
    result = await _call({"audio_uri": uri})

    # then
    assert result.is_error is False
    assert outside_loop == [True]


TRACK_ZIP_TOOLS = ["transcribe_tracks", "transcribe_audacity"]


@pytest.mark.parametrize("raw", INVALID_ZIPS.values(), ids=INVALID_ZIPS.keys())
@pytest.mark.parametrize("tool_name", TRACK_ZIP_TOOLS)
async def test_track_zip_tools_refuse_an_invalid_zip_as_a_validation_error(
    jail: Path, temp_root: Path, tool_name: str, raw: bytes
) -> None:
    # given
    zip_path = jail / "meeting.zip"
    zip_path.write_bytes(raw)

    # when
    result = await _call({"audio_uri": zip_path.as_uri()}, tool_name)

    # then
    assert result.is_error is True
    assert _text_of(result) == f"validation: {INVALID_ZIP_DETAIL}"
    assert _leftovers(temp_root) == []


@pytest.mark.parametrize("tool_name", TRACK_ZIP_TOOLS)
async def test_track_zip_tools_refuse_more_entries_than_the_limit(
    jail: Path, temp_root: Path, monkeypatch: pytest.MonkeyPatch, tool_name: str
) -> None:
    # given
    uri = _zip_in(jail, {"Anna.m4a": b"zoomuser", "Bartek.m4a": b"pioter", "info.txt": b"i"})
    monkeypatch.setattr(settings, "MAX_ZIP_ENTRIES", 2)

    # when
    result = await _call({"audio_uri": uri}, tool_name)

    # then
    assert result.is_error is True
    assert _text_of(result) == "validation: The zip holds more than 2 entries."
    assert _leftovers(temp_root) == []


async def test_transcribe_tracks_refuses_more_speaker_tracks_than_the_limit(
    jail: Path, temp_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    uri = _zip_in(jail, {"Anna.m4a": b"zoomuser", "Bartek.m4a": b"pioter"})
    monkeypatch.setattr(settings, "MAX_SPEAKER_TRACKS", 1)

    # when
    result = await _call({"audio_uri": uri})

    # then
    assert result.is_error is True
    assert _text_of(result) == "validation: The zip holds more than 1 speaker tracks."
    assert _leftovers(temp_root) == []


async def test_transcribe_tracks_refuses_with_gpu_out_of_memory_when_the_retry_runs_out_of_memory_too(
    jail: Path, temp_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    uri = _zip_in(jail, {"Anna.m4a": b"zoomuser", "Bartek.m4a": b"pioter"})
    fake_model = MagicMock()
    fake_model.transcribe.side_effect = RuntimeError("CUDA failed with error out of memory")

    @contextlib.contextmanager
    def one_chunk(audio_path: str, _chunk_seconds: int) -> Generator[list[str], None, None]:
        yield [audio_path]

    monkeypatch.setattr(conversation_merger, "local_speech_transcription", scribe.local_speech_transcription)
    monkeypatch.setattr(local_speech_to_text, "chunked_audio", one_chunk)
    monkeypatch.setattr(local_speech_to_text, "_load_model", lambda _path: fake_model)

    # when
    result = await _call({"audio_uri": uri, "provider": "local"})

    # then
    assert result.is_error is True
    assert _text_of(result) == f"gpu_out_of_memory: {GPU_OUT_OF_MEMORY_DETAIL}"
    assert _leftovers(temp_root) == []
