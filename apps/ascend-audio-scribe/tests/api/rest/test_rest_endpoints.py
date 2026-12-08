"""REST endpoint integration tests via FastAPI TestClient.

We patch out every heavy upstream (scribe.* functions, audacity_parser,
conversation_merger) and the transcript registry so the full HTTP pipeline
(middleware, RFC 7807 handlers, SSE generators, file-response wiring) runs
end-to-end with predictable bodies.

Async generators that should raise on first `__anext__` are built as
classes implementing the async-iterator protocol - that lets the test
express "yields nothing, raises immediately" without a stylistically
unreachable `yield` after `raise`.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import tempfile
from dataclasses import replace
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from src.adapters import download_file_manager
from src.api.exception_handlers import GPU_OUT_OF_MEMORY_DETAIL, GpuOutOfMemoryError, UpstreamProviderError
from src.config.config import settings
from src.main import app
from src.transcription.track_zip import AUDACITY_ZIP, TRACKS_ZIP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Coroutine
    from pathlib import Path

    from starlette.types import Message, Receive, Scope, Send


def _multipart(content: bytes = b"audio", filename: str = "clip.wav") -> dict[str, Any]:
    return {"file": (filename, io.BytesIO(content), "audio/wav")}


def _sse_events(body: str) -> list[dict[str, Any]]:
    return [
        json.loads(line.removeprefix("data: ")) for line in body.splitlines() if line.startswith("data: ")
    ]


@pytest.fixture
def client() -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


class _AsyncIterOver:
    """Async iterator yielding from a pre-built list. Used in place of a
    `async def gen(): for x in items: yield x` helper to avoid the
    async-without-await stylistic complaint on the wrapper."""

    def __init__(self, items: list[Any]) -> None:
        self._iter = iter(items)

    def __call__(self, *_args: Any, **_kwargs: Any) -> _AsyncIterOver:
        return self

    def __aiter__(self) -> _AsyncIterOver:
        return self

    async def __anext__(self) -> Any:
        try:
            return next(self._iter)
        except StopIteration as exc:
            raise StopAsyncIteration from exc


class _AsyncIterRaises:
    """Async iterator that raises on the first `__anext__`. The RFC 7807
    handler / SSE error path treats this as a fatal stream error. Using a
    class-based iterator avoids `async def fn(): raise; yield` (where the
    `yield` is statically unreachable)."""

    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    def __call__(self, *_args: Any, **_kwargs: Any) -> _AsyncIterRaises:
        return self

    def __aiter__(self) -> _AsyncIterRaises:
        return self

    async def __anext__(self) -> Any:
        raise self._exc


# --- /local ---------------------------------------------------------------


def test_resolve_language_helper_returns_provided_value() -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    # when / then
    assert rest._resolve_language("pl") == "pl"


def test_resolve_language_helper_falls_back_on_none() -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    # when / then
    assert rest._resolve_language(None) == settings.TRANSCRIPTION_LANGUAGE


def test_resolve_language_helper_falls_back_on_empty() -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    # when / then
    assert rest._resolve_language("") == settings.TRANSCRIPTION_LANGUAGE


def test_local_endpoint_success(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(
        rest,
        "local_speech_transcription",
        _AsyncIterOver([{"text": "hi", "start": 0.0, "end": 1.0}]),
    )

    # when
    response = client.post("/api/v1/transcribe/local", files=_multipart(), data={"stream": "false"})

    # then
    assert response.status_code == 200
    assert "hi" in response.text


def test_local_endpoint_with_timestamps(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(
        rest,
        "local_speech_transcription",
        _AsyncIterOver([{"text": "ts", "start": 0.0, "end": 0.5}]),
    )

    # when
    response = client.post(
        "/api/v1/transcribe/local",
        files=_multipart(),
        data={"stream": "false", "with_timestamps": "true"},
    )

    # then
    assert response.status_code == 200
    assert "[0.00 - 0.50]" in response.text


def test_local_endpoint_stream(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(
        rest,
        "local_speech_transcription",
        _AsyncIterOver([{"text": "x", "start": 0.0, "end": 1.0}]),
    )

    # when
    with client.stream(
        "POST", "/api/v1/transcribe/local", files=_multipart(), data={"stream": "true"}
    ) as response:
        body = response.read().decode()

    # then
    assert "data:" in body
    assert "complete" in body


def test_local_endpoint_stream_error(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(rest, "local_speech_transcription", _AsyncIterRaises(RuntimeError("boom")))

    # when
    with client.stream(
        "POST", "/api/v1/transcribe/local", files=_multipart(), data={"stream": "true"}
    ) as response:
        body = response.read().decode()

    # then
    assert "error" in body


def test_local_endpoint_stream_logs_gpu_out_of_memory_as_one_warning_without_a_traceback(
    monkeypatch: pytest.MonkeyPatch, client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(rest, "local_speech_transcription", _AsyncIterRaises(GpuOutOfMemoryError()))
    caplog.set_level(logging.DEBUG, logger=rest.__name__)

    # when
    with client.stream(
        "POST", "/api/v1/transcribe/local", files=_multipart(), data={"stream": "true"}
    ) as response:
        events = _sse_events(response.read().decode())

    # then
    stream_records = [record for record in caplog.records if record.name == rest.__name__]
    assert events[-1] == {"type": "error", "message": GPU_OUT_OF_MEMORY_DETAIL}
    assert [(record.levelno, record.getMessage()) for record in stream_records] == [
        (logging.WARNING, "SSE local transcription failed: refused with gpu_out_of_memory")
    ]
    assert all(record.exc_info is None for record in stream_records)


def test_local_endpoint_error_path(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(rest, "local_speech_transcription", _AsyncIterRaises(RuntimeError("boom")))

    # when
    response = client.post("/api/v1/transcribe/local", files=_multipart(), data={"stream": "false"})

    # then
    assert response.status_code == 500
    body = response.json()
    assert body["type"].endswith("/internal")


# --- /openai --------------------------------------------------------------


def test_openai_endpoint_missing_key(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:

    # given
    monkeypatch.setattr(settings, "OPENAI_API_KEY", None)

    # when
    response = client.post("/api/v1/transcribe/openai", files=_multipart(), data={"stream": "false"})

    # then
    assert response.status_code == 400
    assert response.json()["type"].endswith("/validation")


def test_openai_endpoint_success(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-x")
    monkeypatch.setattr(rest, "openai_speech_transcription", MagicMock(return_value="transcript text"))

    # when
    response = client.post("/api/v1/transcribe/openai", files=_multipart(), data={"stream": "false"})

    # then
    assert response.status_code == 200
    assert "transcript text" in response.text


def test_openai_endpoint_dict_response(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-x")
    monkeypatch.setattr(
        rest,
        "openai_speech_transcription",
        MagicMock(return_value=[{"text": "x", "start": 0.0, "end": 1.0}]),
    )

    # when
    response = client.post("/api/v1/transcribe/openai", files=_multipart(), data={"stream": "false"})

    # then
    assert response.status_code == 200


def test_openai_endpoint_stream(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-x")

    def call_with_callback(*_a: Any, **kw: Any) -> str:
        cb = kw.get("progress_callback")
        if cb:
            cb({"type": "progress", "message": "hi"})
        return "done"

    monkeypatch.setattr(rest, "openai_speech_transcription", MagicMock(side_effect=call_with_callback))

    # when
    with client.stream(
        "POST", "/api/v1/transcribe/openai", files=_multipart(), data={"stream": "true"}
    ) as response:
        body = response.read().decode()

    # then
    assert "complete" in body


def test_openai_endpoint_stream_error(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-x")
    monkeypatch.setattr(rest, "openai_speech_transcription", MagicMock(side_effect=RuntimeError("boom")))

    # when
    with client.stream(
        "POST", "/api/v1/transcribe/openai", files=_multipart(), data={"stream": "true"}
    ) as response:
        body = response.read().decode()

    # then
    assert "error" in body


def test_openai_endpoint_stream_upstream_error(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-x")
    monkeypatch.setattr(
        rest,
        "openai_speech_transcription",
        MagicMock(side_effect=UpstreamProviderError("OpenAI upstream call failed for model 'whisper-1'.")),
    )

    # when
    with client.stream(
        "POST", "/api/v1/transcribe/openai", files=_multipart(), data={"stream": "true"}
    ) as response:
        body = response.read().decode()

    # then
    assert "OpenAI upstream call failed for model 'whisper-1'." in body


def test_openai_endpoint_error_path(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-x")
    monkeypatch.setattr(rest, "openai_speech_transcription", MagicMock(side_effect=ValueError("bad input")))

    # when
    response = client.post("/api/v1/transcribe/openai", files=_multipart(), data={"stream": "false"})

    # then
    assert response.status_code == 400


def test_openai_endpoint_upstream_error_path(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-x")
    monkeypatch.setattr(
        rest,
        "openai_speech_transcription",
        MagicMock(side_effect=UpstreamProviderError("OpenAI upstream call failed for model 'whisper-1'.")),
    )

    # when
    response = client.post("/api/v1/transcribe/openai", files=_multipart(), data={"stream": "false"})

    # then
    assert response.status_code == 502
    assert response.json()["type"].endswith("/upstream-provider")


# --- /hf -----------------------------------------------------------------


def test_hf_endpoint_missing_token(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:

    # given
    monkeypatch.setattr(settings, "HF_TOKEN", None)

    # when
    response = client.post("/api/v1/transcribe/hf", files=_multipart(), data={"stream": "false"})

    # then
    assert response.status_code == 400


def test_hf_endpoint_success(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(settings, "HF_TOKEN", "tok")
    monkeypatch.setattr(rest, "hf_speech_transcription", MagicMock(return_value="hf-result"))

    # when
    response = client.post("/api/v1/transcribe/hf", files=_multipart(), data={"stream": "false"})

    # then
    assert response.status_code == 200


def test_hf_endpoint_dict_response(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(settings, "HF_TOKEN", "tok")
    monkeypatch.setattr(rest, "hf_speech_transcription", MagicMock(return_value=[{"text": "x"}]))

    # when
    response = client.post("/api/v1/transcribe/hf", files=_multipart(), data={"stream": "false"})

    # then
    assert response.status_code == 200


def test_hf_endpoint_stream(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(settings, "HF_TOKEN", "tok")

    def cb_call(*_a: Any, **kw: Any) -> str:
        cb = kw.get("progress_callback")
        if cb:
            cb({"type": "progress", "message": "ok"})
        return "done"

    monkeypatch.setattr(rest, "hf_speech_transcription", MagicMock(side_effect=cb_call))

    # when
    with client.stream(
        "POST", "/api/v1/transcribe/hf", files=_multipart(), data={"stream": "true"}
    ) as response:
        body = response.read().decode()

    # then
    assert "complete" in body


def test_hf_endpoint_stream_error(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(settings, "HF_TOKEN", "tok")
    monkeypatch.setattr(rest, "hf_speech_transcription", MagicMock(side_effect=RuntimeError("boom")))

    # when
    with client.stream(
        "POST", "/api/v1/transcribe/hf", files=_multipart(), data={"stream": "true"}
    ) as response:
        body = response.read().decode()

    # then
    assert "error" in body


def test_hf_endpoint_stream_upstream_error(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(settings, "HF_TOKEN", "tok")
    monkeypatch.setattr(
        rest,
        "hf_speech_transcription",
        MagicMock(
            side_effect=UpstreamProviderError(
                "Hugging Face upstream call failed for model 'openai/whisper-large-v3'."
            )
        ),
    )

    # when
    with client.stream(
        "POST", "/api/v1/transcribe/hf", files=_multipart(), data={"stream": "true"}
    ) as response:
        body = response.read().decode()

    # then
    assert "Hugging Face upstream call failed for model 'openai/whisper-large-v3'." in body


def test_hf_endpoint_error_path(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(settings, "HF_TOKEN", "tok")
    monkeypatch.setattr(rest, "hf_speech_transcription", MagicMock(side_effect=RuntimeError("boom")))

    # when
    response = client.post("/api/v1/transcribe/hf", files=_multipart(), data={"stream": "false"})

    # then
    assert response.status_code == 500


def test_hf_endpoint_upstream_error_path(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(settings, "HF_TOKEN", "tok")
    monkeypatch.setattr(
        rest,
        "hf_speech_transcription",
        MagicMock(side_effect=UpstreamProviderError("Hugging Face upstream call failed for model 'x'.")),
    )

    # when
    response = client.post("/api/v1/transcribe/hf", files=_multipart(), data={"stream": "false"})

    # then
    assert response.status_code == 502
    assert response.json()["type"].endswith("/upstream-provider")


# --- /audacity -----------------------------------------------------------


def test_audacity_rejects_non_zip(client: TestClient) -> None:
    # when
    response = client.post(
        "/api/v1/transcribe/audacity",
        files=_multipart(filename="x.wav"),
        data={"stream": "false"},
    )

    # then
    assert response.status_code == 400
    assert response.json()["code"] == "validation"
    assert response.json()["detail"] == "File must be a .zip containing an Audacity project."


async def _ok_merge(**_kw: Any) -> str:
    import asyncio as _aio

    await _aio.sleep(0)
    return "[00:00:00] [speaker] hi"


def test_audacity_success(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(
        rest,
        "AUDACITY_ZIP",
        replace(AUDACITY_ZIP, extract_tracks=MagicMock(return_value={"speaker": "/tmp/x.wav"})),
    )
    monkeypatch.setattr(rest, "transcribe_and_merge_tracks", _ok_merge)

    # when
    response = client.post(
        "/api/v1/transcribe/audacity",
        files=_multipart(filename="proj.zip"),
        data={"stream": "false", "provider": "local"},
    )

    # then
    assert response.status_code == 200
    assert response.text == "[00:00:00] [speaker] hi"
    assert response.headers["content-disposition"] == 'attachment; filename="transcript_audacity.md"'


def test_audacity_no_tracks(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(
        rest, "AUDACITY_ZIP", replace(AUDACITY_ZIP, extract_tracks=MagicMock(return_value={}))
    )

    # when
    response = client.post(
        "/api/v1/transcribe/audacity",
        files=_multipart(filename="proj.zip"),
        data={"stream": "false", "provider": "local"},
    )

    # then
    assert response.status_code == 400
    assert response.json()["code"] == "validation"
    assert response.json()["detail"] == "No usable audio tracks found in the uploaded Audacity project."


async def _progress_then_done(**kw: Any) -> str:
    import asyncio as _aio

    cb = kw.get("progress_callback")
    if cb:
        cb({"type": "progress", "message": "ok"})
    await _aio.sleep(0)
    return "out"


def test_audacity_stream(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(
        rest,
        "AUDACITY_ZIP",
        replace(AUDACITY_ZIP, extract_tracks=MagicMock(return_value={"sp": "/tmp/x.wav"})),
    )
    monkeypatch.setattr(rest, "transcribe_and_merge_tracks", _progress_then_done)

    # when
    with client.stream(
        "POST",
        "/api/v1/transcribe/audacity",
        files=_multipart(filename="proj.zip"),
        data={"stream": "true", "provider": "local"},
    ) as response:
        events = _sse_events(response.read().decode())

    # then
    assert events[:3] == [
        {"type": "progress", "message": "ZIP uploaded, extracting Audacity project"},
        {
            "type": "progress",
            "message": "Extracted 1 tracks, starting transcription",
            "data": {"tracks": ["sp"]},
        },
        {"type": "progress", "message": "ok"},
    ]
    assert events[3]["type"] == "complete"
    assert events[3]["source"] == "local"
    assert events[3]["download_url"].startswith("/api/v1/transcribe/download/")
    assert len(events) == 4


def test_audacity_stream_no_tracks(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(
        rest, "AUDACITY_ZIP", replace(AUDACITY_ZIP, extract_tracks=MagicMock(return_value={}))
    )

    # when
    with client.stream(
        "POST",
        "/api/v1/transcribe/audacity",
        files=_multipart(filename="proj.zip"),
        data={"stream": "true", "provider": "local"},
    ) as response:
        events = _sse_events(response.read().decode())

    # then
    assert events == [
        {"type": "progress", "message": "ZIP uploaded, extracting Audacity project"},
        {"type": "error", "message": "No usable audio tracks found in the uploaded Audacity project."},
    ]


def test_audacity_stream_error(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(
        rest,
        "AUDACITY_ZIP",
        replace(AUDACITY_ZIP, extract_tracks=MagicMock(side_effect=RuntimeError("boom"))),
    )

    # when
    with client.stream(
        "POST",
        "/api/v1/transcribe/audacity",
        files=_multipart(filename="proj.zip"),
        data={"stream": "true", "provider": "local"},
    ) as response:
        events = _sse_events(response.read().decode())

    # then
    assert events == [
        {"type": "progress", "message": "ZIP uploaded, extracting Audacity project"},
        {"type": "error", "message": "Internal transcription error"},
    ]


def test_audacity_endpoint_error_path(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(
        rest,
        "AUDACITY_ZIP",
        replace(AUDACITY_ZIP, extract_tracks=MagicMock(side_effect=RuntimeError("boom"))),
    )

    # when
    response = client.post(
        "/api/v1/transcribe/audacity",
        files=_multipart(filename="proj.zip"),
        data={"stream": "false", "provider": "local"},
    )

    # then
    assert response.status_code == 500
    assert response.json()["code"] == "internal"
    assert "boom" not in response.text


# --- stream=false leaves no transcript behind ------------------------------

DIRECT_TRANSCRIPT = "zażółć"

DIRECT_ROUTES = [
    pytest.param("local", "clip.wav", id="local"),
    pytest.param("openai", "clip.wav", id="openai"),
    pytest.param("hf", "clip.wav", id="hf"),
    pytest.param("audacity", "project.zip", id="audacity"),
    pytest.param("tracks", "meeting.zip", id="tracks"),
]


@pytest.fixture
def transcript_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    import src.api.rest.rest_endpoints as rest

    async def merged(*_a: Any, **_k: Any) -> str:
        return DIRECT_TRANSCRIPT

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(download_file_manager, "_file_registry", {})
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-x")
    monkeypatch.setattr(settings, "HF_TOKEN", "hf-x")
    segments = [{"text": DIRECT_TRANSCRIPT, "start": 0.0, "end": 1.0}]
    monkeypatch.setattr(rest, "local_speech_transcription", _AsyncIterOver(segments))
    monkeypatch.setattr(rest, "openai_speech_transcription", MagicMock(return_value=DIRECT_TRANSCRIPT))
    monkeypatch.setattr(rest, "hf_speech_transcription", MagicMock(return_value=DIRECT_TRANSCRIPT))
    monkeypatch.setattr(
        rest, "AUDACITY_ZIP", replace(AUDACITY_ZIP, extract_tracks=MagicMock(return_value={"s1": "x.wav"}))
    )
    monkeypatch.setattr(
        rest, "TRACKS_ZIP", replace(TRACKS_ZIP, extract_tracks=MagicMock(return_value={"s1": "x.wav"}))
    )
    monkeypatch.setattr(rest, "transcribe_and_merge_tracks", merged)
    return tmp_path


@pytest.mark.parametrize(("route", "upload_name"), DIRECT_ROUTES)
def test_direct_answer_is_a_markdown_attachment(
    client: TestClient, transcript_dir: Path, route: str, upload_name: str
) -> None:
    # when
    response = client.post(f"/api/v1/transcribe/{route}", files=_multipart(filename=upload_name))

    # then
    body = DIRECT_TRANSCRIPT.encode()
    assert response.status_code == 200
    assert response.content == body
    assert response.headers["content-type"] == "text/markdown; charset=utf-8"
    assert response.headers["content-disposition"] == f'attachment; filename="transcript_{route}.md"'
    assert response.headers["content-length"] == str(len(body))
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["last-modified"].endswith(" GMT")
    assert re.fullmatch(r'"[0-9a-f]{32}"', response.headers["etag"])


@pytest.mark.parametrize(("route", "upload_name"), DIRECT_ROUTES)
def test_direct_answer_leaves_no_transcript_behind(
    client: TestClient, transcript_dir: Path, route: str, upload_name: str
) -> None:
    # when
    response = client.post(f"/api/v1/transcribe/{route}", files=_multipart(filename=upload_name))

    # then
    assert response.status_code == 200
    assert list(transcript_dir.iterdir()) == []
    assert download_file_manager._file_registry == {}


@pytest.mark.parametrize(("route", "upload_name"), DIRECT_ROUTES)
def test_direct_answer_that_fails_while_sending_leaves_no_transcript_behind(
    transcript_dir: Path, route: str, upload_name: str
) -> None:
    # given
    async def app_with_lost_client(scope: Scope, receive: Receive, send: Send) -> None:
        async def send_until_body(message: Message) -> None:
            if message["type"] == "http.response.body":
                raise OSError("client disconnected")
            await send(message)

        await app(scope, receive, send_until_body)

    # when
    with pytest.raises(OSError, match="client disconnected"):
        TestClient(app_with_lost_client).post(
            f"/api/v1/transcribe/{route}", files=_multipart(filename=upload_name)
        )

    # then
    assert list(transcript_dir.iterdir()) == []
    assert download_file_manager._file_registry == {}


# --- /download/{file_id} -------------------------------------------------


def test_download_transcript_404(client: TestClient) -> None:
    # when
    response = client.get("/api/v1/transcribe/download/missing")

    # then
    assert response.status_code == 404


def test_download_transcript_success(
    monkeypatch: pytest.MonkeyPatch, client: TestClient, tmp_path: Path
) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    transcript_file = tmp_path / "out.md"
    transcript_file.write_text("body", encoding="utf-8")
    monkeypatch.setattr(rest, "get_transcript_path", MagicMock(return_value=str(transcript_file)))
    monkeypatch.setattr(rest, "cleanup_expired", MagicMock())

    # when
    response = client.get("/api/v1/transcribe/download/abc")

    # then
    assert response.status_code == 200
    assert response.text == "body"


# Tail-drain branches in each SSE stream: progress arrives between the
# wait_for timeout and the `task.done()` check; the post-loop drain must
# flush it.


def test_openai_stream_drains_queue_tail(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-x")

    def call_with_late_event(*_a: Any, **kw: Any) -> str:
        cb = kw.get("progress_callback")
        if cb:
            cb({"type": "progress", "message": "first"})
            cb({"type": "progress", "message": "tail"})
        return "done"

    monkeypatch.setattr(rest, "openai_speech_transcription", MagicMock(side_effect=call_with_late_event))

    # when
    with client.stream(
        "POST", "/api/v1/transcribe/openai", files=_multipart(), data={"stream": "true"}
    ) as response:
        body = response.read().decode()

    # then
    assert "tail" in body


def test_hf_stream_drains_queue_tail(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(settings, "HF_TOKEN", "tok")

    def call_with_late(*_a: Any, **kw: Any) -> str:
        cb = kw.get("progress_callback")
        if cb:
            cb({"type": "progress", "message": "first"})
            cb({"type": "progress", "message": "tail"})
        return "done"

    monkeypatch.setattr(rest, "hf_speech_transcription", MagicMock(side_effect=call_with_late))

    # when
    with client.stream(
        "POST", "/api/v1/transcribe/hf", files=_multipart(), data={"stream": "true"}
    ) as response:
        body = response.read().decode()

    # then
    assert "tail" in body


async def _two_progress_then_done(**kw: Any) -> str:
    import asyncio as _aio

    cb = kw.get("progress_callback")
    if cb:
        cb({"type": "progress", "message": "first"})
        cb({"type": "progress", "message": "tail"})
    await _aio.sleep(0)
    return "out"


def test_audacity_stream_drains_queue_tail(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(
        rest,
        "AUDACITY_ZIP",
        replace(AUDACITY_ZIP, extract_tracks=MagicMock(return_value={"sp": "/tmp/x.wav"})),
    )
    monkeypatch.setattr(rest, "transcribe_and_merge_tracks", _two_progress_then_done)

    # when
    with client.stream(
        "POST",
        "/api/v1/transcribe/audacity",
        files=_multipart(filename="proj.zip"),
        data={"stream": "true", "provider": "local"},
    ) as response:
        body = response.read().decode()

    # then
    assert "tail" in body


async def _slow_merge(**_kw: Any) -> str:
    import asyncio as aio

    # >0.5s SSE poll timeout - exercises the wait_for TimeoutError continue.
    await aio.sleep(0.7)
    return "out"


def test_audacity_stream_timeout_branch(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    """When the merge task takes time and the progress queue is empty, the
    wait_for path raises TimeoutError and the `continue` branch fires."""

    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(
        rest,
        "AUDACITY_ZIP",
        replace(AUDACITY_ZIP, extract_tracks=MagicMock(return_value={"sp": "/tmp/x.wav"})),
    )
    monkeypatch.setattr(rest, "transcribe_and_merge_tracks", _slow_merge)

    # when
    with client.stream(
        "POST",
        "/api/v1/transcribe/audacity",
        files=_multipart(filename="proj.zip"),
        data={"stream": "true", "provider": "local"},
    ) as response:
        body = response.read().decode()

    # then
    assert "complete" in body


# --- CancelledError handling on SSE streams ------------------------------
#
# Direct-call the generators to exercise the CancelledError branch on the
# SSE poll loop. asyncio.Queue.get raises CancelledError when its task is
# cancelled; we simulate that by patching asyncio.wait_for and asserting
# the generator re-raises after cancelling its background task.


def _assert_generator_propagates_cancel(generator: AsyncIterator[str]) -> bool:
    """Drive an async generator until CancelledError surfaces from the
    poll loop. Each backend yields a slightly different number of preamble
    SSE events (1 for openai/hf, 2 for audacity) before entering wait_for,
    so we drain up to 8 events looking for the patched CancelledError."""

    import asyncio as aio

    async def drive() -> bool:
        for _ in range(8):
            try:
                await generator.__anext__()
            except aio.CancelledError:
                return True
            except StopAsyncIteration:
                return False
        return False

    loop = aio.new_event_loop()
    try:
        return loop.run_until_complete(drive())
    finally:
        loop.close()


async def _cancelling_wait_for(awaitable: Coroutine[Any, Any, Any], *_a: object, **_kw: object) -> object:
    """Stub for `asyncio.wait_for` that raises CancelledError. Used to drive
    the SSE poll loop into its CancelledError branch. Like the real
    `wait_for` on cancellation, it disposes of the awaitable it was handed
    (the poll loop's `queue.get()` coroutine), so that coroutine is closed
    rather than left never awaited."""

    import asyncio as aio

    awaitable.close()
    await aio.sleep(0)
    raise aio.CancelledError


def test_openai_stream_propagates_cancellation(monkeypatch: pytest.MonkeyPatch) -> None:
    """When the SSE consumer disconnects, `wait_for` raises CancelledError
    which the generator's `except asyncio.CancelledError` clause must catch
    long enough to cancel the background task, then re-raise."""

    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-x")
    monkeypatch.setattr(
        rest,
        "openai_speech_transcription",
        MagicMock(side_effect=_blocking_transcription_side_effect()),
    )
    monkeypatch.setattr(rest, "save_upload_to_temp_async", _async_return("/tmp/x.wav"))
    monkeypatch.setattr(asyncio, "wait_for", _cancelling_wait_for)

    upload = MagicMock()
    upload.close = _async_close_noop()

    # when
    gen = rest._stream_openai(upload, "whisper-1", "en")

    # then
    assert _assert_generator_propagates_cancel(gen)


def test_hf_stream_propagates_cancellation(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(settings, "HF_TOKEN", "tok")
    monkeypatch.setattr(
        rest,
        "hf_speech_transcription",
        MagicMock(side_effect=_blocking_transcription_side_effect()),
    )
    monkeypatch.setattr(rest, "save_upload_to_temp_async", _async_return("/tmp/x.wav"))
    monkeypatch.setattr(asyncio, "wait_for", _cancelling_wait_for)

    upload = MagicMock()
    upload.close = _async_close_noop()

    # when
    gen = rest._stream_hf(upload, "openai/whisper-large-v3", "hf-inference")

    # then
    assert _assert_generator_propagates_cancel(gen)


async def _slow_merge_for_cancel(**_kw: object) -> str:
    import asyncio as aio

    await aio.sleep(0.5)
    return "done"


def test_audacity_stream_propagates_cancellation(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    monkeypatch.setattr(
        rest,
        "AUDACITY_ZIP",
        replace(AUDACITY_ZIP, extract_tracks=MagicMock(return_value={"sp": "/tmp/x.wav"})),
    )
    monkeypatch.setattr(rest, "transcribe_and_merge_tracks", _slow_merge_for_cancel)
    monkeypatch.setattr(rest, "save_upload_to_temp_async", _async_return("/tmp/p.zip"))
    monkeypatch.setattr(asyncio, "wait_for", _cancelling_wait_for)

    upload = MagicMock()
    upload.close = _async_close_noop()

    # when
    gen = rest._stream_track_zip(rest._audacity_route(), upload, "local", "model", "en", "hf-inference")

    # then
    assert _assert_generator_propagates_cancel(gen)


def _async_return(value: object) -> object:
    """Build a sync callable that returns a coroutine resolving to `value`.
    Used to patch `await save_upload_to_temp_async(...)` call sites without
    introducing an `async def` test helper that has no `await` of its own."""

    async def _inner(*_a: object, **_kw: object) -> object:
        import asyncio as aio

        await aio.sleep(0)  # cooperative yield so the surrounding flow remains awaitable
        return value

    return _inner


def _async_close_noop() -> object:
    """Awaitable no-op used to satisfy `await upload.close()` in finally
    blocks."""

    async def _inner() -> None:
        import asyncio as aio

        await aio.sleep(0)

    return _inner


def _blocking_transcription_side_effect() -> object:
    """Sync function used as `MagicMock(side_effect=...)` for the
    transcription stubs. Blocks long enough that the SSE poll loop
    actually reaches `asyncio.wait_for` before the task completes - which
    is what triggers the CancelledError path under test."""

    import time as _time

    def _inner(*_a: object, **_kw: object) -> str:
        _time.sleep(0.5)
        return "done"

    return _inner


def test_successful_local_transcription_increments_duration_count(
    monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    # given
    import re

    from prometheus_client import generate_latest

    import src.api.rest.rest_endpoints as rest

    def _ok_count() -> float:
        payload = generate_latest().decode()
        match = re.search(
            r'^transcription_duration_seconds_count\{outcome="ok",provider="local"\} (\S+)$',
            payload,
            re.MULTILINE,
        )
        if match is None:
            return 0.0
        return float(match.group(1))

    before = _ok_count()
    monkeypatch.setattr(
        rest,
        "local_speech_transcription",
        _AsyncIterOver([{"text": "hi", "start": 0.0, "end": 1.0}]),
    )

    # when
    response = client.post("/api/v1/transcribe/local", files=_multipart(), data={"stream": "false"})

    # then
    assert response.status_code == 200
    assert _ok_count() - before == 1.0


# --- the audio length is measured outside the event loop -------------------

SINGLE_FILE_ROUTES = ["local", "openai", "hf"]


def _runs_outside_the_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return True
    return False


@pytest.mark.parametrize("stream", ["false", "true"])
@pytest.mark.parametrize("route", SINGLE_FILE_ROUTES)
def test_single_file_route_measures_the_audio_length_outside_the_event_loop(
    client: TestClient, transcript_dir: Path, monkeypatch: pytest.MonkeyPatch, route: str, stream: str
) -> None:
    # given
    import src.api.rest.rest_endpoints as rest

    outside_loop: list[bool] = []

    def measure(_path: str) -> float:
        outside_loop.append(_runs_outside_the_event_loop())
        return 1.0

    monkeypatch.setattr(rest, "probe_audio_duration_seconds", measure)

    # when
    response = client.post(f"/api/v1/transcribe/{route}", files=_multipart(), data={"stream": stream})

    # then
    assert response.status_code == 200
    assert outside_loop == [True]
