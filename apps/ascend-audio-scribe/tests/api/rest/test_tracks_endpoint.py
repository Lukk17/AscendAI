from __future__ import annotations

import asyncio
import contextlib
import io
import json
import logging
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

import src.api.rest.rest_endpoints as rest
from src import scribe
from src.adapters import download_file_manager
from src.api.exception_handlers import GPU_OUT_OF_MEMORY_DETAIL
from src.config.config import settings
from src.main import app
from src.transcription import audio_conversion, conversation_merger, local_speech_to_text, tracks_parser
from tests.conftest import INVALID_ZIP_DETAIL, INVALID_ZIPS, SegmentsOfTrack, copy_source, zip_bytes

if TYPE_CHECKING:
    from collections.abc import Generator

TRACKS_ROUTE = "/api/v1/transcribe/tracks"
TRACK_ZIP_ROUTES = [TRACKS_ROUTE, "/api/v1/transcribe/audacity"]
ZOOM_TRACKS = {
    "audioPioter31138848889.m4a": b"pioter",
    "audioZoomuser11138848889.m4a": b"zoomuser",
    "info.txt": b"Zoom recording",
}
SEGMENTS_BY_SOURCE = {
    b"pioter": [{"text": "Second line", "start": 4.0, "end": 5.0}],
    b"zoomuser": [
        {"text": "First line", "start": 1.0, "end": 2.0},
        {"text": "Third line", "start": 7.0, "end": 8.0},
    ],
}


def _upload(members: dict[str, bytes], filename: str = "meeting.zip") -> dict[str, Any]:
    return {"file": (filename, io.BytesIO(zip_bytes(members)), "application/zip")}


def _raw_upload(raw: bytes) -> dict[str, Any]:
    return {"file": ("meeting.zip", io.BytesIO(raw), "application/zip")}


def _runs_outside_the_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return True
    return False


@pytest.fixture
def temp_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(download_file_manager, "_file_registry", {})
    monkeypatch.setattr(tracks_parser, "convert_and_normalize", MagicMock(side_effect=copy_source))
    monkeypatch.setattr(rest, "total_audio_duration_seconds", MagicMock(return_value=None))
    monkeypatch.setattr(
        conversation_merger, "local_speech_transcription", SegmentsOfTrack(SEGMENTS_BY_SOURCE)
    )
    return tmp_path


@pytest.fixture
def client() -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


def _sse_events(body: str) -> list[dict[str, Any]]:
    return [
        json.loads(line.removeprefix("data: ")) for line in body.splitlines() if line.startswith("data: ")
    ]


def test_tracks_merges_every_speaker_line_in_time_order(client: TestClient, temp_root: Path) -> None:
    # when
    response = client.post(TRACKS_ROUTE, files=_upload(ZOOM_TRACKS), data={"provider": "local"})

    # then
    assert response.status_code == 200
    assert response.text == (
        "[00:00:01] [audioZoomuser11138848889] First line\n"
        "[00:00:04] [audioPioter31138848889] Second line\n"
        "[00:00:07] [audioZoomuser11138848889] Third line"
    )
    assert response.headers["content-type"] == "text/markdown; charset=utf-8"
    assert response.headers["content-disposition"] == 'attachment; filename="transcript_tracks.md"'


def test_tracks_leaves_no_temporary_file_after_success(client: TestClient, temp_root: Path) -> None:
    # when
    response = client.post(TRACKS_ROUTE, files=_upload(ZOOM_TRACKS))

    # then
    assert response.status_code == 200
    assert list(temp_root.iterdir()) == []
    assert download_file_manager._file_registry == {}


def test_tracks_refuses_a_file_that_is_not_a_zip(client: TestClient, temp_root: Path) -> None:
    # when
    response = client.post(TRACKS_ROUTE, files=_upload(ZOOM_TRACKS, filename="meeting.m4a"))

    # then
    assert response.status_code == 400
    assert response.json()["code"] == "validation"
    assert response.json()["detail"] == "File must be a .zip holding one audio file per speaker."


def test_tracks_refuses_a_zip_with_no_audio_track(client: TestClient, temp_root: Path) -> None:
    # when
    response = client.post(TRACKS_ROUTE, files=_upload({"info.txt": b"Craig", "folder/": b""}))

    # then
    assert response.status_code == 400
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == "validation"
    assert response.json()["detail"] == "The zip holds no audio track."
    assert list(temp_root.iterdir()) == []


def test_tracks_refuses_two_tracks_with_one_speaker_name_and_cleans_up(
    client: TestClient, temp_root: Path
) -> None:
    # given
    members = {"day1/LukkSarna.m4a": b"pioter", "day2/LukkSarna.m4a": b"zoomuser"}

    # when
    response = client.post(TRACKS_ROUTE, files=_upload(members))

    # then
    detail = response.json()["detail"]
    assert response.status_code == 400
    assert response.json()["code"] == "validation"
    assert "day1/LukkSarna.m4a" in detail
    assert "day2/LukkSarna.m4a" in detail
    assert str(temp_root) not in detail
    assert list(temp_root.iterdir()) == []


def test_tracks_refuses_an_upload_above_the_size_limit(
    client: TestClient, temp_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "MAX_UPLOAD_BYTES", 10)

    # when
    response = client.post(TRACKS_ROUTE, files=_upload(ZOOM_TRACKS))

    # then
    assert response.status_code == 413
    assert response.json()["code"] == "file_too_large"
    assert list(temp_root.iterdir()) == []


def test_tracks_refuses_a_zip_above_the_uncompressed_cap(
    client: TestClient, temp_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "MAX_ZIP_UNCOMPRESSED_BYTES", 4)

    # when
    response = client.post(TRACKS_ROUTE, files=_upload(ZOOM_TRACKS))

    # then
    assert response.status_code == 413
    assert response.json()["code"] == "file_too_large"
    assert response.json()["detail"] == "Zip uncompressed size exceeds 4 bytes"
    assert list(temp_root.iterdir()) == []


def test_tracks_cleans_up_when_the_conversion_fails(
    client: TestClient, temp_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(
        tracks_parser,
        "convert_and_normalize",
        MagicMock(side_effect=OSError(f"ffmpeg failed on {temp_root}")),
    )

    # when
    response = client.post(TRACKS_ROUTE, files=_upload(ZOOM_TRACKS))

    # then
    assert response.status_code == 500
    assert response.json()["code"] == "internal"
    assert str(temp_root) not in response.text
    assert list(temp_root.iterdir()) == []


def test_tracks_stream_reports_progress_and_stores_the_transcript(
    client: TestClient, temp_root: Path
) -> None:
    # when
    with client.stream(
        "POST", TRACKS_ROUTE, files=_upload(ZOOM_TRACKS), data={"stream": "true", "language": "pl"}
    ) as response:
        events = _sse_events(response.read().decode())

    # then
    complete = events[-1]
    file_id = complete["download_url"].rsplit("/", 1)[-1]
    stored = Path(download_file_manager._file_registry[file_id][0])
    assert events[0] == {"type": "progress", "message": "ZIP uploaded, extracting the audio tracks"}
    assert events[1]["data"] == {"tracks": ["audioPioter31138848889", "audioZoomuser11138848889"]}
    assert complete["type"] == "complete"
    assert complete["source"] == "local"
    assert complete["language"] == "pl"
    assert stored.name.endswith("_transcript_tracks.md")
    assert stored.read_text(encoding="utf-8").startswith("[00:00:01] [audioZoomuser11138848889] First line")
    assert sorted(path.name for path in temp_root.iterdir()) == [stored.name]


def test_tracks_stream_reports_a_zip_with_no_audio_track(client: TestClient, temp_root: Path) -> None:
    # when
    with client.stream(
        "POST", TRACKS_ROUTE, files=_upload({"info.txt": b"Craig"}), data={"stream": "true"}
    ) as response:
        events = _sse_events(response.read().decode())

    # then
    assert events[-1] == {"type": "error", "message": "The zip holds no audio track."}
    assert list(temp_root.iterdir()) == []


def test_tracks_stream_reports_two_tracks_with_one_speaker_name(client: TestClient, temp_root: Path) -> None:
    # given
    members = {"LukkSarna.flac": b"pioter", "LukkSarna.m4a": b"zoomuser"}

    # when
    with client.stream("POST", TRACKS_ROUTE, files=_upload(members), data={"stream": "true"}) as response:
        events = _sse_events(response.read().decode())

    # then
    message = events[-1]["message"]
    assert events[-1]["type"] == "error"
    assert "LukkSarna.flac" in message
    assert "LukkSarna.m4a" in message
    assert list(temp_root.iterdir()) == []


def test_tracks_refuses_a_zip_member_that_escapes_the_extraction_folder(
    client: TestClient, temp_root: Path
) -> None:
    # given
    members = {"../escape.m4a": b"pioter", "audioZoomuser11138848889.m4a": b"zoomuser"}

    # when
    response = client.post(TRACKS_ROUTE, files=_upload(members))

    # then
    assert response.status_code == 400
    assert response.json()["code"] == "validation"
    assert response.json()["detail"] == "Zip member escapes extraction root: ../escape.m4a"
    assert not (temp_root.parent / "escape.m4a").exists()
    assert list(temp_root.iterdir()) == []


def test_tracks_refuses_two_tracks_with_one_speaker_name_in_backslash_folders(
    client: TestClient, temp_root: Path
) -> None:
    # given
    members = {"day1\\Anna.m4a": b"pioter", "day2\\Anna.m4a": b"zoomuser"}

    # when
    response = client.post(TRACKS_ROUTE, files=_upload(members))

    # then
    assert response.status_code == 400
    assert response.json()["detail"].startswith("Two tracks give the same speaker name 'Anna'")
    assert list(temp_root.iterdir()) == []


def test_tracks_refuses_an_unknown_provider(client: TestClient, temp_root: Path) -> None:
    # when
    response = client.post(TRACKS_ROUTE, files=_upload(ZOOM_TRACKS), data={"provider": "whisper"})

    # then
    assert response.status_code == 400
    assert response.json()["errors"][0]["field"] == "provider"


def test_tracks_measures_the_audio_length_outside_the_event_loop(
    client: TestClient, temp_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    outside_loop: list[bool] = []

    def measure(paths: list[str]) -> float:
        outside_loop.append(_runs_outside_the_event_loop())
        return 1.0

    monkeypatch.setattr(rest, "total_audio_duration_seconds", measure)

    # when
    client.post(TRACKS_ROUTE, files=_upload(ZOOM_TRACKS))
    with client.stream("POST", TRACKS_ROUTE, files=_upload(ZOOM_TRACKS), data={"stream": "true"}) as response:
        response.read()

    # then
    assert outside_loop == [True, True]


def test_tracks_logs_one_warning_without_a_path_when_ffmpeg_fails(
    client: TestClient, temp_root: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    def failing_ffmpeg(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.CalledProcessError(1, cmd, stderr=f"{cmd[-1]}: Invalid data".encode())

    monkeypatch.setattr(tracks_parser, "convert_and_normalize", audio_conversion.convert_and_normalize)
    monkeypatch.setattr(subprocess, "run", failing_ffmpeg)
    caplog.set_level(logging.DEBUG)

    # when
    response = client.post(TRACKS_ROUTE, files=_upload(ZOOM_TRACKS))

    # then
    ffmpeg_lines = [record for record in caplog.records if "exit code" in record.getMessage()]
    assert response.status_code == 500
    assert response.json()["code"] == "internal"
    assert [(r.levelno, r.getMessage()) for r in ffmpeg_lines] == [
        (logging.WARNING, "ffmpeg failed with exit code 1")
    ]
    assert all(record.exc_info is None for record in caplog.records)
    assert str(temp_root) not in caplog.text
    assert list(temp_root.iterdir()) == []


def test_tracks_stream_logs_the_code_but_not_the_speaker_names_of_a_refusal(
    client: TestClient, temp_root: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    members = {"LukkSarna.flac": b"pioter", "LukkSarna.m4a": b"zoomuser"}
    caplog.set_level(logging.DEBUG)

    # when
    with client.stream("POST", TRACKS_ROUTE, files=_upload(members), data={"stream": "true"}) as response:
        response.read()

    # then
    assert "LukkSarna" not in caplog.text
    assert "SSE tracks transcription failed: refused with validation" in caplog.messages


def test_tracks_logs_no_speaker_name_while_transcribing(
    client: TestClient, temp_root: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    caplog.set_level(logging.DEBUG)

    # when
    response = client.post(TRACKS_ROUTE, files=_upload(ZOOM_TRACKS))

    # then
    assert response.status_code == 200
    assert "Zoomuser" not in caplog.text
    assert "Pioter" not in caplog.text


@pytest.mark.parametrize("raw", INVALID_ZIPS.values(), ids=INVALID_ZIPS.keys())
@pytest.mark.parametrize("route", TRACK_ZIP_ROUTES)
def test_track_zip_route_refuses_an_invalid_zip_as_a_validation_error(
    client: TestClient, temp_root: Path, route: str, raw: bytes
) -> None:
    # when
    response = client.post(route, files=_raw_upload(raw))

    # then
    assert response.status_code == 400
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == "validation"
    assert response.json()["detail"] == INVALID_ZIP_DETAIL
    assert list(temp_root.iterdir()) == []


@pytest.mark.parametrize("raw", INVALID_ZIPS.values(), ids=INVALID_ZIPS.keys())
@pytest.mark.parametrize("route", TRACK_ZIP_ROUTES)
def test_track_zip_stream_reports_an_invalid_zip_as_a_validation_refusal(
    client: TestClient, temp_root: Path, caplog: pytest.LogCaptureFixture, route: str, raw: bytes
) -> None:
    # given
    caplog.set_level(logging.DEBUG)

    # when
    with client.stream("POST", route, files=_raw_upload(raw), data={"stream": "true"}) as response:
        events = _sse_events(response.read().decode())

    # then
    assert events[-1] == {"type": "error", "message": INVALID_ZIP_DETAIL}
    assert any(message.endswith(": refused with validation") for message in caplog.messages)
    assert all(record.exc_info is None for record in caplog.records)
    assert list(temp_root.iterdir()) == []


@pytest.mark.parametrize("route", TRACK_ZIP_ROUTES)
def test_track_zip_route_refuses_more_entries_than_the_limit(
    client: TestClient, temp_root: Path, monkeypatch: pytest.MonkeyPatch, route: str
) -> None:
    # given
    monkeypatch.setattr(settings, "MAX_ZIP_ENTRIES", 2)

    # when
    response = client.post(route, files=_upload(ZOOM_TRACKS))

    # then
    assert response.status_code == 400
    assert response.json()["code"] == "validation"
    assert response.json()["detail"] == "The zip holds more than 2 entries."
    assert list(temp_root.iterdir()) == []


def test_tracks_refuses_more_speaker_tracks_than_the_limit(
    client: TestClient, temp_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "MAX_SPEAKER_TRACKS", 1)

    # when
    response = client.post(TRACKS_ROUTE, files=_upload(ZOOM_TRACKS))

    # then
    assert response.status_code == 400
    assert response.json()["code"] == "validation"
    assert response.json()["detail"] == "The zip holds more than 1 speaker tracks."
    assert list(temp_root.iterdir()) == []


def test_tracks_transcribes_aac_and_opus_tracks(client: TestClient, temp_root: Path) -> None:
    # given
    members = {"Anna.aac": b"zoomuser", "Bartek.opus": b"pioter"}

    # when
    response = client.post(TRACKS_ROUTE, files=_upload(members))

    # then
    assert response.status_code == 200
    assert response.text == (
        "[00:00:01] [Anna] First line\n[00:00:04] [Bartek] Second line\n[00:00:07] [Anna] Third line"
    )


@contextlib.contextmanager
def _one_chunk(audio_path: str, _chunk_seconds: int) -> Generator[list[str], None, None]:
    yield [audio_path]


@pytest.fixture
def card_out_of_memory(temp_root: Path, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    fake_model = MagicMock()
    fake_model.transcribe.side_effect = RuntimeError("CUDA failed with error out of memory")
    monkeypatch.setattr(conversation_merger, "local_speech_transcription", scribe.local_speech_transcription)
    monkeypatch.setattr(local_speech_to_text, "chunked_audio", _one_chunk)
    monkeypatch.setattr(local_speech_to_text, "_load_model", lambda _path: fake_model)
    return fake_model


def test_tracks_answers_503_gpu_out_of_memory_when_the_retry_runs_out_of_memory_too(
    client: TestClient, temp_root: Path, card_out_of_memory: MagicMock
) -> None:
    # when
    response = client.post(TRACKS_ROUTE, files=_upload(ZOOM_TRACKS), data={"provider": "local"})

    # then
    assert response.status_code == 503
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == "gpu_out_of_memory"
    assert response.json()["detail"] == GPU_OUT_OF_MEMORY_DETAIL
    assert [
        (call.kwargs["beam_size"], call.kwargs["best_of"])
        for call in card_out_of_memory.transcribe.call_args_list
    ] == [
        (settings.BEAM_SIZE, settings.BEST_OF),
        (settings.LOCAL_OOM_RETRY_BEAM_SIZE, settings.LOCAL_OOM_RETRY_BEST_OF),
    ]
    assert list(temp_root.iterdir()) == []


def test_tracks_stream_reports_gpu_out_of_memory_with_the_fixed_detail(
    client: TestClient, temp_root: Path, card_out_of_memory: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    caplog.set_level(logging.DEBUG)

    # when
    with client.stream(
        "POST", TRACKS_ROUTE, files=_upload(ZOOM_TRACKS), data={"stream": "true", "provider": "local"}
    ) as response:
        events = _sse_events(response.read().decode())

    # then
    assert events[-1] == {"type": "error", "message": GPU_OUT_OF_MEMORY_DETAIL}
    assert "SSE tracks transcription failed: refused with gpu_out_of_memory" in caplog.messages
    assert "Zoomuser" not in caplog.text
    assert "Pioter" not in caplog.text
    assert list(temp_root.iterdir()) == []
