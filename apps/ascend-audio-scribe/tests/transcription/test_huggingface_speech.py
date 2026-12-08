import threading
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from huggingface_hub.errors import HfHubHTTPError
from pydantic import SecretStr

from src.api.exception_handlers import UpstreamProviderError
from src.config.config import settings
from src.transcription import huggingface_api_speach_to_text as mod


def _make_hf_http_error(message: str) -> HfHubHTTPError:
    """huggingface_hub 1.x requires a real `httpx.Response` on
    `HfHubHTTPError`. Build a minimal one for tests."""

    response = httpx.Response(500, request=httpx.Request("POST", "https://hf.test"))
    return HfHubHTTPError(message, response=response)


@pytest.fixture
def hf_token(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(settings, "HF_TOKEN", SecretStr("test-token"))
    return "test-token"


def test_get_client_caches(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    sentinels = [MagicMock(name="a"), MagicMock(name="b")]
    monkeypatch.setattr(mod, "InferenceClient", MagicMock(side_effect=sentinels))
    first = mod._get_client("hf-inference", "tok")

    # when
    second = mod._get_client("hf-inference", "tok")

    # then
    assert first is second


def test_transcribe_single_chunk_returns_text() -> None:
    # given
    client = MagicMock()
    client.automatic_speech_recognition.return_value = {"text": "hello"}

    # when / then
    assert mod._transcribe_single_chunk(client, "x.wav", "model") == "hello"


def test_transcribe_single_chunk_http_error() -> None:
    # given
    client = MagicMock()
    client.automatic_speech_recognition.side_effect = _make_hf_http_error("boom")

    # when / then
    with pytest.raises(UpstreamProviderError, match="Hugging Face upstream call failed"):
        mod._transcribe_single_chunk(client, "x.wav", "model")


def test_hf_transcript_missing_token(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(settings, "HF_TOKEN", SecretStr(""))

    # when / then
    with pytest.raises(ValueError, match="HF_TOKEN is not configured"):
        mod.hf_transcript("x.wav", "model", "hf-inference")


class _FakeChunks:
    """Context manager returning a fixed list of chunk paths. Replaces
    `@contextmanager async def fake_chunks(...): yield [...]` to avoid the
    async-without-await + unreachable-yield pair the wrapper triggers."""

    def __init__(self, chunks: list[str]) -> None:
        self._chunks = chunks

    def __call__(self, _audio_path: str, _seconds: int) -> "_FakeChunks":
        return self

    def __enter__(self) -> list[str]:
        return self._chunks

    def __exit__(self, *_exc: Any) -> None:
        return None


class _FakeChunksRaises:
    """Context manager whose __enter__ raises before yielding anything."""

    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    def __call__(self, _audio_path: str, _seconds: int) -> "_FakeChunksRaises":
        return self

    def __enter__(self) -> list[str]:
        raise self._exc

    def __exit__(self, *_exc: Any) -> None:
        return None


def test_hf_transcript_text_path(hf_token: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # given
    del hf_token
    client = MagicMock()
    client.automatic_speech_recognition.return_value = {"text": "hi"}
    monkeypatch.setattr(mod, "_get_client", lambda *_a: client)

    chunk = tmp_path / "c.wav"
    chunk.write_bytes(b"x")
    monkeypatch.setattr(mod, "chunked_audio", _FakeChunks([str(chunk)]))
    progress: list[dict[str, Any]] = []

    # when
    result = mod.hf_transcript("a.wav", "m", "hf-inference", progress_callback=progress.append)

    # then
    assert result == "hi"
    assert progress


def test_hf_transcript_timestamps_path(
    hf_token: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    del hf_token
    client = MagicMock()
    client.automatic_speech_recognition.return_value = {"text": "frag"}
    monkeypatch.setattr(mod, "_get_client", lambda *_a: client)
    chunk = tmp_path / "c.wav"
    chunk.write_bytes(b"x")
    monkeypatch.setattr(mod, "chunked_audio", _FakeChunks([str(chunk), str(chunk)]))

    # when
    result = mod.hf_transcript("a.wav", "m", "hf-inference", with_timestamps=True)

    # then
    assert isinstance(result, list)
    assert len(result) == 2


def test_hf_transcript_oserror_passthrough(hf_token: str, monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    del hf_token
    monkeypatch.setattr(mod, "chunked_audio", _FakeChunksRaises(OSError("ffmpeg crashed")))

    # when / then
    with pytest.raises(OSError, match="ffmpeg crashed"):
        mod.hf_transcript("a.wav", "m", "hf-inference")


def test_hf_transcript_upstream_error_passthrough(
    hf_token: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A provider HTTP failure inside the per-chunk loop must surface as
    `UpstreamProviderError`, not get rewrapped into the generic
    `RuntimeError("unexpected error")` path."""

    # given
    del hf_token
    client = MagicMock()
    client.automatic_speech_recognition.side_effect = _make_hf_http_error("boom")
    monkeypatch.setattr(mod, "_get_client", lambda *_a: client)
    chunk = tmp_path / "c.wav"
    chunk.write_bytes(b"x")
    monkeypatch.setattr(mod, "chunked_audio", _FakeChunks([str(chunk)]))

    # when / then
    with pytest.raises(UpstreamProviderError, match="Hugging Face upstream call failed"):
        mod.hf_transcript("a.wav", "m", "hf-inference")


def test_hf_transcript_unexpected_error(hf_token: str, monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    del hf_token
    monkeypatch.setattr(mod, "chunked_audio", _FakeChunksRaises(RuntimeError("weird")))

    # when / then
    with pytest.raises(RuntimeError, match="unexpected error"):
        mod.hf_transcript("a.wav", "m", "hf-inference")


def test_hf_transcript_sends_no_further_chunk_once_the_stop_event_is_set(
    hf_token: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    del hf_token
    stop_event = threading.Event()

    def answer_and_stop(*_args: Any, **_kwargs: Any) -> dict[str, str]:
        stop_event.set()
        return {"text": "first"}

    client = MagicMock()
    client.automatic_speech_recognition.side_effect = answer_and_stop
    monkeypatch.setattr(mod, "_get_client", lambda *_a: client)
    chunk = tmp_path / "c.wav"
    chunk.write_bytes(b"x")
    monkeypatch.setattr(mod, "chunked_audio", _FakeChunks([str(chunk), str(chunk)]))

    # when
    result = mod.hf_transcript("a.wav", "m", "hf-inference", stop_event=stop_event)

    # then
    assert result == "first"
    assert client.automatic_speech_recognition.call_count == 1
