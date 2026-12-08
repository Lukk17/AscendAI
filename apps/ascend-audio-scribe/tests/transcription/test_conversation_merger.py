import asyncio
import threading
from typing import Any
from unittest.mock import AsyncMock

import pytest

from src.api.exception_handlers import GpuOutOfMemoryError, UpstreamProviderError
from src.transcription import conversation_merger as cm


def test_format_elapsed_time() -> None:
    # when / then
    assert cm.format_elapsed_time(0) == "[00:00:00]"
    assert cm.format_elapsed_time(3661) == "[01:01:01]"
    assert cm.format_elapsed_time(59.4) == "[00:00:59]"


class _AsyncIterOver:
    """Async iterator yielding pre-built items."""

    def __init__(self, items: list[Any]) -> None:
        self._iter = iter(items)

    def __call__(self, *_args: Any, **_kwargs: Any) -> "_AsyncIterOver":
        return self

    def __aiter__(self) -> "_AsyncIterOver":
        return self

    async def __anext__(self) -> Any:
        try:
            return next(self._iter)
        except StopIteration as exc:
            raise StopAsyncIteration from exc


@pytest.mark.asyncio
async def test_transcribe_one_track_local(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(
        cm,
        "local_speech_transcription",
        _AsyncIterOver(
            [
                {"text": "a", "start": 0.0, "end": 1.0},
                {"text": "b", "start": 1.0, "end": 2.0},
            ]
        ),
    )
    progress: list[dict[str, Any]] = []

    # when
    segments = await cm._transcribe_one_track(
        track_name="t1",
        track_wav="a.wav",
        track_num=1,
        total_tracks=1,
        provider="local",
        model="m",
        language="en",
        hf_provider="hf-inference",
        progress_callback=progress.append,
    )

    # then
    assert len(segments) == 2
    assert all(s["speaker"] == "t1" for s in segments)
    assert progress


@pytest.mark.asyncio
async def test_transcribe_one_track_openai(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(
        asyncio,
        "to_thread",
        AsyncMock(return_value=[{"text": "a", "start": 0.0, "end": 1.0}]),
    )

    # when
    segments = await cm._transcribe_one_track(
        track_name="t",
        track_wav="x.wav",
        track_num=1,
        total_tracks=1,
        provider="openai",
        model="whisper-1",
        language="en",
        hf_provider="hf-inference",
        progress_callback=None,
    )

    # then
    assert segments[0]["speaker"] == "t"


@pytest.mark.asyncio
async def test_transcribe_one_track_hf(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(
        asyncio,
        "to_thread",
        AsyncMock(return_value=[{"text": "h", "start": 0.0, "end": 1.0}]),
    )

    # when
    segments = await cm._transcribe_one_track(
        track_name="t",
        track_wav="x.wav",
        track_num=1,
        total_tracks=1,
        provider="huggingface",
        model="m",
        language="en",
        hf_provider="hf-inference",
        progress_callback=None,
    )

    # then
    assert segments[0]["speaker"] == "t"


@pytest.mark.asyncio
async def test_transcribe_one_track_unknown_provider() -> None:
    # when / then
    with pytest.raises(ValueError, match="Unknown provider"):
        await cm._transcribe_one_track(
            track_name="t",
            track_wav="x.wav",
            track_num=1,
            total_tracks=1,
            provider="alien",
            model="m",
            language="en",
            hf_provider="hf-inference",
            progress_callback=None,
        )


@pytest.mark.asyncio
async def test_transcribe_one_track_hf_handles_str(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(asyncio, "to_thread", AsyncMock(return_value="plain"))

    # when
    segments = await cm._transcribe_one_track(
        track_name="t",
        track_wav="x.wav",
        track_num=1,
        total_tracks=1,
        provider="huggingface",
        model="m",
        language="en",
        hf_provider="hf-inference",
        progress_callback=None,
    )

    # then
    assert segments == []


@pytest.mark.asyncio
async def test_transcribe_one_track_openai_handles_str(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(asyncio, "to_thread", AsyncMock(return_value="plain text result"))

    # when
    segments = await cm._transcribe_one_track(
        track_name="t",
        track_wav="x.wav",
        track_num=1,
        total_tracks=1,
        provider="openai",
        model="m",
        language="en",
        hf_provider="hf-inference",
        progress_callback=None,
    )

    # then
    assert segments == []


async def _stub_track(**kw: Any) -> list[dict[str, Any]]:
    import asyncio as _aio

    await _aio.sleep(0)
    offset = float(kw["track_num"])
    return [
        {
            "text": f"line-{kw['track_name']}",
            "start": offset,
            "end": offset + 1,
            "speaker": kw["track_name"],
        }
    ]


@pytest.mark.asyncio
async def test_transcribe_and_merge_tracks_combines(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(cm, "_transcribe_one_track", _stub_track)

    # when
    out = await cm.transcribe_and_merge_tracks(
        {"alice": "a.wav", "bob": "b.wav"}, provider="local", model="m", language="en"
    )

    # then
    assert "alice" in out
    assert "bob" in out


async def _empty_track(**kw: Any) -> list[dict[str, Any]]:
    import asyncio as _aio

    await _aio.sleep(0)
    return [{"text": "", "start": 0.0, "end": 1.0, "speaker": kw["track_name"]}]


@pytest.mark.asyncio
async def test_transcribe_and_merge_tracks_strips_blank(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(cm, "_transcribe_one_track", _empty_track)

    # when
    out = await cm.transcribe_and_merge_tracks({"t1": "x.wav"}, provider="local", model="m", language="en")

    # then
    assert out == ""


@pytest.mark.asyncio
async def test_transcribe_and_merge_tracks_logs_the_track_number_and_never_the_speaker_name(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    monkeypatch.setattr(
        cm, "local_speech_transcription", _AsyncIterOver([{"text": "a", "start": 0.0, "end": 1.0}])
    )
    caplog.set_level("DEBUG", logger=cm.__name__)

    # when
    await cm.transcribe_and_merge_tracks(
        tracks={"Anna Nowak": "a.wav"}, provider="local", model="m", language="en"
    )

    # then
    assert "Anna Nowak" not in caplog.text
    assert caplog.messages == ["Transcribing track 1/1...", "Track 1/1 complete with 1 segments."]


def test_transcription_providers_are_the_ones_the_merger_dispatches() -> None:
    # when / then
    assert cm.TRANSCRIPTION_PROVIDERS == ("local", "openai", "huggingface")


async def test_transcribe_and_merge_tracks_cancels_the_other_tracks_and_raises_the_track_error_unwrapped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    failure = UpstreamProviderError("OpenAI upstream call failed for model 'whisper-1'.")
    sibling_started = asyncio.Event()
    cancelled: list[str] = []

    async def one_track(**kw: Any) -> list[dict[str, Any]]:
        if kw["track_name"] == "anna":
            await sibling_started.wait()
            raise failure
        sibling_started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(kw["track_name"])
            raise
        return []

    monkeypatch.setattr(cm, "_transcribe_one_track", one_track)

    # when
    with pytest.raises(UpstreamProviderError) as exc_info:
        await cm.transcribe_and_merge_tracks(
            {"anna": "a.wav", "bartek": "b.wav", "celina": "c.wav"},
            provider="openai",
            model="whisper-1",
            language="pl",
        )

    # then
    assert exc_info.value is failure
    assert sorted(cancelled) == ["bartek", "celina"]


async def test_transcribe_and_merge_tracks_lets_no_waiting_track_finish_after_a_track_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    finished: list[str] = []

    async def one_track(**kw: Any) -> list[dict[str, Any]]:
        await asyncio.sleep(0)
        if kw["track_name"] == "anna":
            raise GpuOutOfMemoryError()
        finished.append(kw["track_name"])
        return []

    monkeypatch.setattr(cm, "_transcribe_one_track", one_track)

    # when
    with pytest.raises(GpuOutOfMemoryError):
        await cm.transcribe_and_merge_tracks(
            {"anna": "a.wav", "bartek": "b.wav", "celina": "c.wav"},
            provider="local",
            model="m",
            language="pl",
        )
    for _ in range(5):
        await asyncio.sleep(0)

    # then
    assert finished == []


async def test_transcribe_and_merge_tracks_merges_the_tracks_in_time_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    monkeypatch.setattr(cm, "_transcribe_one_track", _stub_track)

    # when
    out = await cm.transcribe_and_merge_tracks(
        {"celina": "c.wav", "anna": "a.wav", "bartek": "b.wav"}, provider="openai", model="m", language="pl"
    )

    # then
    assert (
        out == "[00:00:01] [celina] line-celina\n[00:00:02] [anna] line-anna\n[00:00:03] [bartek] line-bartek"
    )


async def test_transcribe_and_merge_tracks_starts_no_waiting_track_after_a_track_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    started: list[str] = []

    async def one_track(**kw: Any) -> list[dict[str, Any]]:
        started.append(kw["track_name"])
        await asyncio.sleep(0)
        raise GpuOutOfMemoryError()

    monkeypatch.setattr(cm, "_transcribe_one_track", one_track)

    # when
    with pytest.raises(GpuOutOfMemoryError):
        await cm.transcribe_and_merge_tracks(
            {"anna": "a.wav", "bartek": "b.wav", "celina": "c.wav"},
            provider="local",
            model="m",
            language="pl",
        )
    for _ in range(5):
        await asyncio.sleep(0)

    # then
    assert started == ["anna"]


async def test_transcribe_and_merge_tracks_stops_the_openai_thread_of_another_track_and_waits_for_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    failure = UpstreamProviderError("OpenAI upstream call failed for model 'whisper-1'.")
    other_track_started = threading.Event()
    other_track_stop_seen = threading.Event()
    release = threading.Event()
    other_track_ended = threading.Event()

    def blocking_openai(
        *, audio_file_path: str, stop_event: threading.Event, **_kwargs: Any
    ) -> list[dict[str, Any]]:
        if audio_file_path == "a.wav":
            other_track_started.wait(5)
            raise failure
        other_track_started.set()
        if stop_event.wait(5):
            other_track_stop_seen.set()
        release.wait(5)
        other_track_ended.set()
        return []

    monkeypatch.setattr(cm, "openai_speech_transcription", blocking_openai)
    merger = asyncio.create_task(
        cm.transcribe_and_merge_tracks(
            {"anna": "a.wav", "bartek": "b.wav"}, provider="openai", model="whisper-1", language="pl"
        )
    )

    # when
    assert await asyncio.to_thread(other_track_stop_seen.wait, 5)
    merger_done_while_the_thread_ran = merger.done()
    release.set()
    with pytest.raises(UpstreamProviderError) as exc_info:
        await merger

    # then
    assert exc_info.value is failure
    assert merger_done_while_the_thread_ran is False
    assert other_track_ended.is_set()
