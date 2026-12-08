import asyncio
import logging
import sys
import threading
from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import anyio
import pytest
from pydantic import SecretStr

from src.api.exception_handlers import GpuOutOfMemoryError
from src.config.config import settings
from src.transcription import local_speech_to_text as mod
from src.transcription import stoppable_thread


class _Segment:
    def __init__(self, text: str, start: float, end: float) -> None:
        self.text = text
        self.start = start
        self.end = end


def test_load_model_caches_and_returns_same_instance(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    fake_torch = MagicMock()
    fake_torch.cuda.is_available.return_value = False
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    fake_whisper = MagicMock()
    fake_whisper.WhisperModel = MagicMock(return_value=MagicMock(name="model"))
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_whisper)

    first = mod._load_model("path-a")

    # when
    second = mod._load_model("path-a")

    # then
    assert first is second


@pytest.mark.parametrize(
    ("token", "handed_over"), [("hf-from-the-settings", "hf-from-the-settings"), ("", None)]
)
def test_load_model_downloads_with_the_token_of_the_settings(
    monkeypatch: pytest.MonkeyPatch, token: str, handed_over: str | None
) -> None:
    # given
    fake_torch = MagicMock()
    fake_torch.cuda.is_available.return_value = False
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    fake_whisper = MagicMock()
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_whisper)
    monkeypatch.setattr(mod, "_model_instance", None)
    monkeypatch.setattr(mod, "_model_path_loaded", None)
    monkeypatch.setattr(settings, "HF_TOKEN", SecretStr(token))
    # when
    mod._load_model("path-token")
    # then
    assert fake_whisper.WhisperModel.call_args.kwargs["use_auth_token"] == handed_over


def test_load_model_reloads_on_path_change(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    fake_torch = MagicMock()
    fake_torch.cuda.is_available.return_value = True
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    fake_whisper = MagicMock()
    fake_whisper.WhisperModel = MagicMock(side_effect=[MagicMock(name="a"), MagicMock(name="b")])
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_whisper)

    first = mod._load_model("path-a")

    # when
    second = mod._load_model("path-b")

    # then
    assert first is not second


def test_transcribe_chunk_sync_returns_offset_segments(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    fake_model = MagicMock()
    fake_model.transcribe.return_value = (
        [_Segment("hello", 0.0, 1.0), _Segment("world", 1.0, 2.0)],
        MagicMock(),
    )
    monkeypatch.setattr(mod, "_load_model", lambda _path: fake_model)

    # when
    out = mod._transcribe_chunk_sync("model", "chunk.wav", "en", 10.0, threading.Event())

    # then
    assert out == [
        {"text": "hello", "start": 10.0, "end": 11.0},
        {"text": "world", "start": 11.0, "end": 12.0},
    ]


class _FakeChunks:
    """Context manager yielding pre-defined chunk paths. Replaces the
    ad-hoc `@contextmanager` wrapper to keep the test surface tight."""

    def __init__(self, chunks: list[str]) -> None:
        self._chunks = chunks

    def __call__(self, _audio_path: str, _seconds: int) -> "_FakeChunks":
        return self

    def __enter__(self) -> list[str]:
        return self._chunks

    def __exit__(self, *_exc: Any) -> None:
        return None


@pytest.mark.asyncio
async def test_local_speech_transcription_stream_yields_segments(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(mod, "chunked_audio", _FakeChunks(["chunk0.wav", "chunk1.wav"]))
    monkeypatch.setattr(
        asyncio,
        "to_thread",
        AsyncMock(return_value=[{"text": "hi", "start": 0.0, "end": 1.0}]),
    )

    # when
    results = [seg async for seg in mod.local_speech_transcription_stream("m", "a.wav", "en")]

    # then
    assert len(results) == 2
    assert results[0]["text"] == "hi"


CUDA_OUT_OF_MEMORY = "CUDA failed with error out of memory"


def _segments_then_out_of_memory(segments: list[_Segment]) -> Iterator[_Segment]:
    yield from segments
    raise RuntimeError(CUDA_OUT_OF_MEMORY)


def _fake_model(*transcribe_results: object) -> MagicMock:
    fake_model = MagicMock()
    fake_model.transcribe.side_effect = [
        result if isinstance(result, BaseException) else (result, MagicMock())
        for result in transcribe_results
    ]
    return fake_model


def _decode_settings(call: Any) -> tuple[int, int]:
    return call.kwargs["beam_size"], call.kwargs["best_of"]


def test_transcribe_chunk_sync_decodes_with_the_beam_and_best_of_of_the_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    fake_model = _fake_model([_Segment("hello", 0.0, 1.0)])
    monkeypatch.setattr(mod, "_load_model", lambda _path: fake_model)
    monkeypatch.setattr(settings, "BEAM_SIZE", 7)
    monkeypatch.setattr(settings, "BEST_OF", 3)

    # when
    mod._transcribe_chunk_sync("model", "chunk.wav", "pl", 0.0, threading.Event())

    # then
    assert [_decode_settings(call) for call in fake_model.transcribe.call_args_list] == [(7, 3)]


@pytest.mark.parametrize(
    "first_attempt",
    [RuntimeError(CUDA_OUT_OF_MEMORY), _segments_then_out_of_memory([_Segment("lost", 0.0, 1.0)])],
    ids=["before-the-first-segment", "after-a-segment"],
)
def test_transcribe_chunk_sync_retries_once_with_the_retry_settings_when_the_card_runs_out_of_memory(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, first_attempt: object
) -> None:
    # given
    fake_model = _fake_model(first_attempt, [_Segment("kept", 0.0, 1.0), _Segment("too", 1.0, 2.0)])
    monkeypatch.setattr(mod, "_load_model", lambda _path: fake_model)
    monkeypatch.setattr(settings, "BEAM_SIZE", 5)
    monkeypatch.setattr(settings, "BEST_OF", 2)
    monkeypatch.setattr(settings, "LOCAL_OOM_RETRY_BEAM_SIZE", 1)
    monkeypatch.setattr(settings, "LOCAL_OOM_RETRY_BEST_OF", 1)
    caplog.set_level(logging.DEBUG, logger=mod.__name__)

    # when
    out = mod._transcribe_chunk_sync("model", "/tmp/Anna Nowak.wav", "pl", 0.0, threading.Event())

    # then
    warnings = [record for record in caplog.records if record.levelno == logging.WARNING]
    assert out == [{"text": "kept", "start": 0.0, "end": 1.0}, {"text": "too", "start": 1.0, "end": 2.0}]
    assert [_decode_settings(call) for call in fake_model.transcribe.call_args_list] == [(5, 2), (1, 1)]
    assert len(warnings) == 1
    assert "Anna Nowak" not in caplog.text
    assert "lost" not in caplog.text
    assert "kept" not in caplog.text


def test_transcribe_chunk_sync_raises_gpu_out_of_memory_without_the_engine_error_when_the_retry_runs_out_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    fake_model = _fake_model(RuntimeError(CUDA_OUT_OF_MEMORY), RuntimeError(CUDA_OUT_OF_MEMORY))
    monkeypatch.setattr(mod, "_load_model", lambda _path: fake_model)

    # when
    with pytest.raises(GpuOutOfMemoryError) as exc_info:
        mod._transcribe_chunk_sync("model", "chunk.wav", "pl", 0.0, threading.Event())

    # then
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert fake_model.transcribe.call_count == 2


@pytest.mark.parametrize(
    "results",
    [(RuntimeError("cuDNN error"),), (RuntimeError(CUDA_OUT_OF_MEMORY), RuntimeError("cuDNN error"))],
    ids=["first-attempt", "retry"],
)
def test_transcribe_chunk_sync_raises_any_other_engine_error_as_it_is(
    monkeypatch: pytest.MonkeyPatch, results: tuple[RuntimeError, ...]
) -> None:
    # given
    fake_model = _fake_model(*results)
    monkeypatch.setattr(mod, "_load_model", lambda _path: fake_model)

    # when / then
    with pytest.raises(RuntimeError, match="cuDNN error"):
        mod._transcribe_chunk_sync("model", "chunk.wav", "pl", 0.0, threading.Event())
    assert fake_model.transcribe.call_count == len(results)


def test_transcribe_chunk_sync_stops_decoding_between_segments_once_the_stop_event_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    stop_event = threading.Event()
    pulled: list[str] = []

    def windows() -> Iterator[_Segment]:
        pulled.append("first window")
        stop_event.set()
        yield _Segment("first", 0.0, 1.0)
        pulled.append("second window")
        yield _Segment("second", 30.0, 31.0)

    fake_model = _fake_model(windows())
    monkeypatch.setattr(mod, "_load_model", lambda _path: fake_model)

    # when
    out = mod._transcribe_chunk_sync("model", "chunk.wav", "pl", 0.0, stop_event)

    # then
    assert out == [{"text": "first", "start": 0.0, "end": 1.0}]
    assert pulled == ["first window"]


def test_transcribe_chunk_sync_starts_no_decode_and_no_retry_once_the_stop_event_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    stop_event = threading.Event()

    def out_of_memory_after_a_stop(*_args: Any, **_kwargs: Any) -> Any:
        stop_event.set()
        raise RuntimeError(CUDA_OUT_OF_MEMORY)

    fake_model = MagicMock()
    fake_model.transcribe.side_effect = out_of_memory_after_a_stop
    monkeypatch.setattr(mod, "_load_model", lambda _path: fake_model)

    # when
    out = mod._transcribe_chunk_sync("model", "chunk.wav", "pl", 0.0, stop_event)

    # then
    assert out == []
    assert fake_model.transcribe.call_count == 1


class _BlockingDecode:
    """Stands in for the chunk decode thread, blocking until the test releases it."""

    def __init__(self, error: Exception | None = None) -> None:
        self.started = threading.Event()
        self.stop_seen = threading.Event()
        self.release = threading.Event()
        self._error = error

    def __call__(
        self,
        model_path: str,
        chunk_path: str,
        language: str,
        time_offset_s: float,
        stop_event: threading.Event,
    ) -> list[dict[str, Any]]:
        self.started.set()
        if stop_event.wait(5):
            self.stop_seen.set()
        self.release.wait(5)
        if self._error is not None:
            raise self._error
        return [{"text": "late", "start": 0.0, "end": 1.0}]


async def _consume(stream: Any) -> list[dict[str, Any]]:
    return [segment async for segment in stream]


async def _start_decode(monkeypatch: pytest.MonkeyPatch, decode: _BlockingDecode) -> asyncio.Task[Any]:
    monkeypatch.setattr(mod, "_gpu_semaphore", asyncio.Semaphore(1))
    monkeypatch.setattr(mod, "chunked_audio", _FakeChunks(["chunk0.wav"]))
    monkeypatch.setattr(mod, "_transcribe_chunk_sync", decode)
    consumer = asyncio.create_task(_consume(mod.local_speech_transcription_stream("m", "a.wav", "pl")))
    assert await asyncio.to_thread(decode.started.wait, 5)
    return consumer


@pytest.mark.parametrize("cancellations", [1, 2])
async def test_a_cancelled_transcription_stops_the_decode_and_keeps_the_gpu_slot_until_the_thread_ends(
    monkeypatch: pytest.MonkeyPatch, cancellations: int
) -> None:
    # given
    decode = _BlockingDecode()
    consumer = await _start_decode(monkeypatch, decode)

    # when
    consumer.cancel()
    assert await asyncio.to_thread(decode.stop_seen.wait, 5)
    for _ in range(cancellations - 1):
        consumer.cancel()
        await asyncio.sleep(0)

    # then
    assert mod._gpu_semaphore.locked()
    assert not consumer.done()
    decode.release.set()
    with pytest.raises(asyncio.CancelledError):
        await consumer
    assert not mod._gpu_semaphore.locked()


async def test_a_cancelled_transcription_logs_the_error_type_of_a_decode_that_fails_while_stopping(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    decode = _BlockingDecode(error=GpuOutOfMemoryError())
    consumer = await _start_decode(monkeypatch, decode)
    caplog.set_level(logging.DEBUG, logger=stoppable_thread.__name__)

    # when
    consumer.cancel()
    decode.release.set()
    with pytest.raises(asyncio.CancelledError):
        await consumer

    # then
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING] == [
        "The stopped worker thread ended with GpuOutOfMemoryError."
    ]
    assert not mod._gpu_semaphore.locked()


async def test_a_gpu_out_of_memory_of_the_decode_reaches_the_caller(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    def run_out_of_memory(*_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        raise GpuOutOfMemoryError()

    monkeypatch.setattr(mod, "_gpu_semaphore", asyncio.Semaphore(1))
    monkeypatch.setattr(mod, "chunked_audio", _FakeChunks(["chunk0.wav"]))
    monkeypatch.setattr(mod, "_transcribe_chunk_sync", run_out_of_memory)

    # when / then
    with pytest.raises(GpuOutOfMemoryError):
        await _consume(mod.local_speech_transcription_stream("m", "a.wav", "pl"))
    assert not mod._gpu_semaphore.locked()


async def test_a_transcription_cancelled_by_an_anyio_scope_waits_for_the_decode_without_spinning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    decode = _BlockingDecode()
    wait_calls: list[tuple[Any, ...]] = []
    real_wait = asyncio.wait

    async def counting_wait(*args: Any, **kwargs: Any) -> Any:
        wait_calls.append(args)
        return await real_wait(*args, **kwargs)

    monkeypatch.setattr(mod, "_gpu_semaphore", asyncio.Semaphore(1))
    monkeypatch.setattr(mod, "chunked_audio", _FakeChunks(["chunk0.wav"]))
    monkeypatch.setattr(mod, "_transcribe_chunk_sync", decode)
    monkeypatch.setattr(asyncio, "wait", counting_wait)
    scopes: list[anyio.CancelScope] = []

    async def consume_under_an_anyio_scope() -> None:
        async with anyio.create_task_group() as group:
            scopes.append(group.cancel_scope)
            group.start_soon(_consume, mod.local_speech_transcription_stream("m", "a.wav", "pl"))

    runner = asyncio.create_task(consume_under_an_anyio_scope())
    assert await asyncio.to_thread(decode.started.wait, 5)

    # when
    scopes[0].cancel()
    assert await asyncio.to_thread(decode.stop_seen.wait, 5)
    await asyncio.sleep(0.1)
    waits_while_the_decode_held = len(wait_calls)
    decode.release.set()
    await runner

    # then
    assert waits_while_the_decode_held <= 2
    assert not mod._gpu_semaphore.locked()
