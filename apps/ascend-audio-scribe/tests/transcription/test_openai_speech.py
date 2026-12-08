import threading
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from openai import APIError
from pydantic import SecretStr

from src.api.exception_handlers import UpstreamProviderError
from src.config.config import settings
from src.transcription import openai_api_speach_to_text as mod


@pytest.fixture
def fake_openai_client() -> MagicMock:
    client = MagicMock()
    mod._client_instance = client
    return client


class _FakeChunks:
    """Context manager returning fixed chunk paths. Replaces the
    `@contextmanager` wrapper to avoid an async-without-await complaint
    on the helper function."""

    def __init__(self, chunks: list[str]) -> None:
        self._chunks = chunks

    def __call__(self, _audio_path: str, _seconds: int) -> "_FakeChunks":
        return self

    def __enter__(self) -> list[str]:
        return self._chunks

    def __exit__(self, *_exc: Any) -> None:
        return None


def test_get_client_lazy_init(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    mod._client_instance = None
    sentinel = MagicMock()
    monkeypatch.setattr(mod, "OpenAI", lambda **_kw: sentinel)
    first = mod._get_client()

    # when
    second = mod._get_client()

    # then
    assert first is sentinel
    assert first is second


def test_the_client_gets_the_key_of_the_settings_and_not_of_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    monkeypatch.setattr(mod, "_client_instance", None)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", SecretStr("sk-from-the-settings"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    # when
    client = mod._get_client()
    # then
    assert client.api_key == "sk-from-the-settings"
    client.close()


def test_transcribe_single_chunk_without_timestamps(fake_openai_client: MagicMock, tmp_path: Path) -> None:
    # given
    chunk = tmp_path / "c.wav"
    chunk.write_bytes(b"x")
    response = MagicMock()
    response.text = "hello"
    fake_openai_client.audio.transcriptions.create.return_value = response

    # when
    result = mod._transcribe_single_chunk(str(chunk), "whisper-1", "en", with_timestamps=False)

    # then
    assert result == "hello"


def test_transcribe_single_chunk_no_language(fake_openai_client: MagicMock, tmp_path: Path) -> None:
    # given
    chunk = tmp_path / "c.wav"
    chunk.write_bytes(b"x")
    fake_openai_client.audio.transcriptions.create.return_value = MagicMock(text="x")

    # when
    mod._transcribe_single_chunk(str(chunk), "whisper-1", "", with_timestamps=False)

    # then
    kwargs = fake_openai_client.audio.transcriptions.create.call_args.kwargs
    assert "language" not in kwargs


def test_transcribe_single_chunk_with_timestamps(fake_openai_client: MagicMock, tmp_path: Path) -> None:
    # given
    chunk = tmp_path / "c.wav"
    chunk.write_bytes(b"x")
    seg = MagicMock(text="hi", start=0.0, end=1.0)
    response = MagicMock(segments=[seg])
    fake_openai_client.audio.transcriptions.create.return_value = response

    # when
    result = mod._transcribe_single_chunk(str(chunk), "whisper-1", "en", with_timestamps=True)

    # then
    assert isinstance(result, list)
    assert result[0]["text"] == "hi"


def test_transcribe_single_chunk_with_timestamps_none_segments(
    fake_openai_client: MagicMock, tmp_path: Path
) -> None:
    """OpenAI verbose_json can return `segments=None` for an empty audio
    chunk; `_segments_from_response` must early-return `[]` rather than
    iterate None."""

    # given
    chunk = tmp_path / "c.wav"
    chunk.write_bytes(b"x")
    response = MagicMock(segments=None)
    fake_openai_client.audio.transcriptions.create.return_value = response

    # when
    result = mod._transcribe_single_chunk(str(chunk), "whisper-1", "en", with_timestamps=True)

    # then
    assert result == []


def test_transcribe_single_chunk_api_error(fake_openai_client: MagicMock, tmp_path: Path) -> None:
    # given
    chunk = tmp_path / "c.wav"
    chunk.write_bytes(b"x")
    api_err = APIError("boom", request=MagicMock(), body=None)
    fake_openai_client.audio.transcriptions.create.side_effect = api_err

    # when / then
    with pytest.raises(UpstreamProviderError, match="OpenAI upstream call failed"):
        mod._transcribe_single_chunk(str(chunk), "whisper-1", "en", with_timestamps=False)


def test_openai_transcript_under_limit_uses_direct_call(
    fake_openai_client: MagicMock, tmp_path: Path
) -> None:
    # given
    f = tmp_path / "small.wav"
    f.write_bytes(b"x" * 100)
    response = MagicMock(text="direct")
    fake_openai_client.audio.transcriptions.create.return_value = response

    # when
    result = mod.openai_transcript(str(f), "whisper-1", "en")

    # then
    assert result == "direct"


def test_openai_transcript_upstream_error_propagates(fake_openai_client: MagicMock, tmp_path: Path) -> None:
    # given
    f = tmp_path / "small.wav"
    f.write_bytes(b"x" * 100)
    api_err = APIError("boom", request=MagicMock(), body=None)
    fake_openai_client.audio.transcriptions.create.side_effect = api_err

    # when / then
    with pytest.raises(UpstreamProviderError, match="OpenAI upstream call failed"):
        mod.openai_transcript(str(f), "whisper-1", "en")


def test_openai_transcript_with_chunking_text(
    fake_openai_client: MagicMock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    big = tmp_path / "big.wav"
    big.write_bytes(b"x" * (settings.OPENAI_API_LIMIT_BYTES + 1))

    chunk_a = tmp_path / "a.wav"
    chunk_b = tmp_path / "b.wav"
    chunk_a.write_bytes(b"a")
    chunk_b.write_bytes(b"b")
    monkeypatch.setattr(mod, "chunked_audio", _FakeChunks([str(chunk_a), str(chunk_b)]))

    response_a = MagicMock(text="part1")
    response_b = MagicMock(text="part2")
    fake_openai_client.audio.transcriptions.create.side_effect = [response_a, response_b]

    progress: list[dict[str, Any]] = []

    # when
    result = mod.openai_transcript(str(big), "whisper-1", "en", progress_callback=progress.append)

    # then
    assert result == "part1 part2"
    assert progress, "progress callback should have been invoked"


def test_openai_transcript_with_chunking_timestamps(
    fake_openai_client: MagicMock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    big = tmp_path / "big.wav"
    big.write_bytes(b"x" * (settings.OPENAI_API_LIMIT_BYTES + 1))
    chunk = tmp_path / "c.wav"
    chunk.write_bytes(b"x")
    monkeypatch.setattr(mod, "chunked_audio", _FakeChunks([str(chunk)]))

    seg = MagicMock(text="t0", start=0.0, end=1.0)
    response = MagicMock(segments=[seg])
    fake_openai_client.audio.transcriptions.create.return_value = response

    # when
    result = mod.openai_transcript(str(big), "whisper-1", "en", with_timestamps=True)

    # then
    assert isinstance(result, list)
    assert result[0]["text"] == "t0"


def test_openai_transcript_chunk_exceeds_limit(
    fake_openai_client: MagicMock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    del fake_openai_client
    big = tmp_path / "big.wav"
    big.write_bytes(b"x" * (settings.OPENAI_API_LIMIT_BYTES + 1))
    huge_chunk = tmp_path / "huge.wav"
    huge_chunk.write_bytes(b"x" * (settings.OPENAI_API_LIMIT_BYTES + 1))
    monkeypatch.setattr(mod, "chunked_audio", _FakeChunks([str(huge_chunk)]))

    # when / then
    with pytest.raises(ValueError, match="exceeded OpenAI size limit"):
        mod.openai_transcript(str(big), "whisper-1", "en")


def test_openai_transcript_sends_nothing_once_the_stop_event_is_set(
    fake_openai_client: MagicMock, tmp_path: Path
) -> None:
    # given
    f = tmp_path / "small.wav"
    f.write_bytes(b"x" * 100)
    stop_event = threading.Event()
    stop_event.set()

    # when
    text = mod.openai_transcript(str(f), "whisper-1", "pl", stop_event=stop_event)
    segments = mod.openai_transcript(str(f), "whisper-1", "pl", with_timestamps=True, stop_event=stop_event)

    # then
    assert (text, segments) == ("", [])
    fake_openai_client.audio.transcriptions.create.assert_not_called()


def test_openai_transcript_sends_no_further_chunk_once_the_stop_event_is_set(
    fake_openai_client: MagicMock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    big = tmp_path / "big.wav"
    big.write_bytes(b"x" * (settings.OPENAI_API_LIMIT_BYTES + 1))
    chunk_a = tmp_path / "a.wav"
    chunk_b = tmp_path / "b.wav"
    chunk_a.write_bytes(b"a")
    chunk_b.write_bytes(b"b")
    monkeypatch.setattr(mod, "chunked_audio", _FakeChunks([str(chunk_a), str(chunk_b)]))
    stop_event = threading.Event()

    def answer_and_stop(**_kwargs: Any) -> MagicMock:
        stop_event.set()
        return MagicMock(text="part1")

    fake_openai_client.audio.transcriptions.create.side_effect = answer_and_stop

    # when
    result = mod.openai_transcript(str(big), "whisper-1", "pl", stop_event=stop_event)

    # then
    assert result == "part1"
    assert fake_openai_client.audio.transcriptions.create.call_count == 1
