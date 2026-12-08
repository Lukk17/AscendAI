"""REST surface.

Single source of truth for `/api/v1/transcribe/*` endpoints. Errors raise
typed exceptions (ValueError, FileSizeExceededError) which the global
RFC 7807 handlers in `src.api.exception_handlers` translate to
problem-document responses. SSE streams use the typed events in
`src.api.rest.sse_models`.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from dataclasses import dataclass
from email.utils import formatdate
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse

from src.adapters.download_file_manager import (
    cleanup_expired,
    get_transcript_path,
    remove_transcript,
    store_transcript,
)
from src.adapters.file_service import cleanup_temp_file, save_upload_to_temp_async
from src.adapters.temp_workspace import TempWorkspace
from src.api.exception_handlers import GpuOutOfMemoryError, UpstreamProviderError, error_registry
from src.api.middleware.rate_limit import limiter
from src.config.config import settings
from src.observability.metrics import record_transcription
from src.scribe import (
    hf_speech_transcription,
    local_speech_transcription,
    openai_speech_transcription,
)
from src.transcription.audio_conversion import probe_audio_duration_seconds, total_audio_duration_seconds
from src.transcription.conversation_merger import TRANSCRIPTION_PROVIDERS, transcribe_and_merge_tracks
from src.transcription.track_zip import AUDACITY_ZIP, TRACKS_ZIP, TrackZipKind

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

logger = logging.getLogger(__name__)

rest_router = APIRouter(prefix="/api/v1/transcribe", tags=["transcribe"])

# --- Constants for duplicated literals ------------------------------------

SSE_MEDIA_TYPE = "text/event-stream"
MARKDOWN_MEDIA_TYPE = "text/markdown"

TRANSCRIPT_LOCAL_FILENAME = "transcript_local.md"
TRANSCRIPT_OPENAI_FILENAME = "transcript_openai.md"
TRANSCRIPT_HF_FILENAME = "transcript_hf.md"
TRANSCRIPT_AUDACITY_FILENAME = "transcript_audacity.md"
TRANSCRIPT_TRACKS_FILENAME = "transcript_tracks.md"

PROVIDER_LOCAL = "local"
PROVIDER_OPENAI = "openai"
PROVIDER_HF = "huggingface"

SSE_PROGRESS = "progress"
SSE_COMPLETE = "complete"
SSE_ERROR = "error"

DOWNLOAD_URL_PREFIX = "/api/v1/transcribe/download"
INTERNAL_ERROR_MESSAGE = "Internal transcription error"
ZIP_SUFFIX = ".zip"

SSE_POLL_TIMEOUT_SECONDS = 0.5
SSE_QUEUE_MAXSIZE = 200
AUDACITY_SSE_QUEUE_MAXSIZE = 400

# --- Annotated query/form aliases -----------------------------------------
# Defaults belong on the `= ...` part per FastAPI rule.

LanguageForm = Annotated[
    str | None,
    Form(
        max_length=16,
        pattern=settings.LANGUAGE_PATTERN,
        description="ISO 639-1/2 language code; falls back to TRANSCRIPTION_LANGUAGE",
    ),
]
ModelForm = Annotated[str, Form(max_length=128, pattern=settings.MODEL_PATTERN)]
StreamForm = Annotated[bool, Form(description="True returns an SSE stream; False returns the file")]
HfProviderForm = Annotated[str, Form(max_length=32, pattern=settings.PROVIDER_PATTERN)]
ProviderForm = Annotated[str, Form(max_length=16, pattern=rf"^({'|'.join(TRANSCRIPTION_PROVIDERS)})$")]
WithTimestampsForm = Annotated[bool, Form(description="Include per-segment timestamps in output")]


# --- Pure helpers ---------------------------------------------------------


def _sse_event(data: dict[str, Any]) -> str:
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


def _build_transcript_text(segments: list[dict[str, Any]], with_timestamps: bool) -> str:
    if with_timestamps:
        return "\n".join(f"[{s['start']:.2f} - {s['end']:.2f}] {s['text']}" for s in segments)
    return " ".join(s["text"] for s in segments)


def _resolve_language(language: str | None) -> str:
    """Narrow `str | None` to `str` for downstream call sites - explicit
    `if` so static analysers tighten the type."""

    if language is None or language == "":
        return settings.TRANSCRIPTION_LANGUAGE
    return language


def _file_response(file_path: str, filename: str) -> FileResponse:
    return FileResponse(
        path=file_path,
        media_type=MARKDOWN_MEDIA_TYPE,
        filename=filename,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _transcript_response(transcript_text: str, filename: str) -> Response:
    """Answer with the transcript as a file download, without writing it to disk."""

    body = transcript_text.encode("utf-8")
    return Response(
        content=body,
        media_type=MARKDOWN_MEDIA_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Accept-Ranges": "bytes",
            "Last-Modified": formatdate(usegmt=True),
            "ETag": f'"{hashlib.md5(body, usedforsecurity=False).hexdigest()}"',
        },
    )


def _coerce_response_text(response_text: Any) -> str:
    """Backend functions return either `str` (text mode) or `list[dict]`
    (with-timestamps mode). For the transcript file we always need a
    string - JSON-serialise the list when needed."""

    if isinstance(response_text, str):
        return response_text
    return json.dumps(response_text, ensure_ascii=False)


def _complete_event(file_id: str, source: str, model: str, language: str) -> dict[str, Any]:
    return {
        "type": SSE_COMPLETE,
        "download_url": f"{DOWNLOAD_URL_PREFIX}/{file_id}",
        "source": source,
        "model": model,
        "language": language,
    }


def _error_event(exc: Exception) -> dict[str, Any]:
    """`ValueError`, `UpstreamProviderError` and `GpuOutOfMemoryError` messages
    are service-authored and safe to surface verbatim. Anything else falls back to the generic
    message so an unexpected exception's own text never reaches the client."""

    if isinstance(exc, (ValueError, UpstreamProviderError, GpuOutOfMemoryError)):
        return {"type": SSE_ERROR, "message": str(exc)}
    return {"type": SSE_ERROR, "message": INTERNAL_ERROR_MESSAGE}


async def _drain_progress_queue(
    progress_queue: asyncio.Queue[dict[str, Any]],
    task: asyncio.Task[Any],
) -> AsyncIterator[str]:
    """Shared SSE polling loop used by every threaded backend (openai, hf,
    audacity). Poll the progress queue while the background task runs, then
    drain any tail events. CancelledError propagates to the caller after
    cancelling the task - client mid-stream disconnect path."""

    try:
        while not task.done():
            try:
                event = await asyncio.wait_for(progress_queue.get(), timeout=SSE_POLL_TIMEOUT_SECONDS)
                yield _sse_event(event)
            except TimeoutError:
                continue
        while not progress_queue.empty():
            yield _sse_event(progress_queue.get_nowait())
    except asyncio.CancelledError:
        task.cancel()
        raise


# --- /download/{file_id} -------------------------------------------------


@rest_router.get("/download/{file_id}", summary="Download transcript file")
def download_transcript(file_id: str) -> FileResponse:
    """Sync `def` - every call inside is sync (registry lookup, FileResponse
    construction); no awaitable work exists."""

    cleanup_expired()
    file_path = get_transcript_path(file_id)
    if not file_path:
        raise HTTPException(status_code=404, detail="Transcript not found or expired.")
    return _file_response(file_path, Path(file_path).name)


# --- /local --------------------------------------------------------------


@rest_router.post("/local", summary="Transcription with a local model", response_model=None)
@limiter.limit(settings.RATE_LIMIT_TRANSCRIBE)
async def transcribe_local_endpoint(
    request: Request,
    file: Annotated[UploadFile, File(...)],
    model: ModelForm = "Systran/faster-whisper-large-v3",
    language: LanguageForm = None,
    with_timestamps: WithTimestampsForm = False,
    stream: StreamForm = False,
) -> Response:
    _ = request
    lang = _resolve_language(language)

    if stream:
        return StreamingResponse(
            _stream_local(file, model, lang, with_timestamps),
            media_type=SSE_MEDIA_TYPE,
        )

    started = time.monotonic()
    temp_file_path = ""
    audio_duration_s: float | None = None
    try:
        temp_file_path = await save_upload_to_temp_async(file)
        audio_duration_s = await asyncio.to_thread(probe_audio_duration_seconds, temp_file_path)
        all_segments: list[dict[str, Any]] = [
            segment
            async for segment in local_speech_transcription(
                audio_file_path=temp_file_path, model_path=model, language=lang
            )
        ]
        transcript_text = _build_transcript_text(all_segments, with_timestamps)
        response = _transcript_response(transcript_text, TRANSCRIPT_LOCAL_FILENAME)
        record_transcription(PROVIDER_LOCAL, "ok", time.monotonic() - started, audio_duration_s)
        return response
    except Exception:
        record_transcription(PROVIDER_LOCAL, "error", time.monotonic() - started, audio_duration_s)
        raise
    finally:
        # cleanup_temp_file is a no-op on empty/None; no outer guard needed.
        cleanup_temp_file(temp_file_path)


async def _stream_local(file: UploadFile, model: str, lang: str, with_timestamps: bool) -> AsyncIterator[str]:
    temp_file_path = ""
    started = time.monotonic()
    audio_duration_s: float | None = None
    try:
        temp_file_path = await save_upload_to_temp_async(file)
        audio_duration_s = await asyncio.to_thread(probe_audio_duration_seconds, temp_file_path)
        yield _sse_event({"type": SSE_PROGRESS, "message": "File uploaded, starting local transcription"})

        all_segments: list[dict[str, Any]] = []
        segment_count = 0
        async for segment in local_speech_transcription(
            audio_file_path=temp_file_path, model_path=model, language=lang
        ):
            all_segments.append(segment)
            segment_count += 1
            yield _sse_event(
                {
                    "type": SSE_PROGRESS,
                    "message": f"Segment {segment_count}: {segment.get('text', '')[:60]}",
                    "data": {"segments": segment_count, "start": segment["start"], "end": segment["end"]},
                }
            )

        transcript_text = _build_transcript_text(all_segments, with_timestamps)
        file_id, _ = store_transcript(transcript_text, TRANSCRIPT_LOCAL_FILENAME)
        record_transcription(PROVIDER_LOCAL, "ok", time.monotonic() - started, audio_duration_s)
        yield _sse_event(_complete_event(file_id, PROVIDER_LOCAL, model, lang))
    except Exception as exc:
        record_transcription(PROVIDER_LOCAL, "error", time.monotonic() - started, audio_duration_s)
        _log_stream_failure("SSE local transcription failed", exc)
        yield _sse_event(_error_event(exc))
    finally:
        # cleanup_temp_file is a no-op on empty/None; no outer guard needed.
        cleanup_temp_file(temp_file_path)


# --- /openai -------------------------------------------------------------


@rest_router.post("/openai", summary="Transcription with OpenAI API", response_model=None)
@limiter.limit(settings.RATE_LIMIT_TRANSCRIBE)
async def transcribe_openai_endpoint(
    request: Request,
    file: Annotated[UploadFile, File(...)],
    model: ModelForm = "whisper-1",
    language: LanguageForm = None,
    stream: StreamForm = False,
) -> Response:
    _ = request
    if not settings.OPENAI_API_KEY:
        raise ValueError("OPENAI_API_KEY is not configured on the server.")

    lang = _resolve_language(language)
    if stream:
        return StreamingResponse(
            _stream_openai(file, model, lang),
            media_type=SSE_MEDIA_TYPE,
        )

    started = time.monotonic()
    temp_file_path = ""
    audio_duration_s: float | None = None
    try:
        temp_file_path = await save_upload_to_temp_async(file)
        audio_duration_s = await asyncio.to_thread(probe_audio_duration_seconds, temp_file_path)
        response_text = await asyncio.to_thread(
            openai_speech_transcription,
            audio_file_path=temp_file_path,
            model=model,
            language=lang,
        )
        transcript_text = _coerce_response_text(response_text)
        response = _transcript_response(transcript_text, TRANSCRIPT_OPENAI_FILENAME)
        record_transcription(PROVIDER_OPENAI, "ok", time.monotonic() - started, audio_duration_s)
        return response
    except Exception:
        record_transcription(PROVIDER_OPENAI, "error", time.monotonic() - started, audio_duration_s)
        raise
    finally:
        # cleanup_temp_file is a no-op on empty/None; no outer guard needed.
        cleanup_temp_file(temp_file_path)
        await file.close()


def _make_progress_queue(maxsize: int = SSE_QUEUE_MAXSIZE) -> asyncio.Queue[dict[str, Any]]:
    return asyncio.Queue(maxsize=maxsize)


def _spawn_threaded_transcription(
    fn: Callable[..., Any],
    progress_queue: asyncio.Queue[dict[str, Any]],
    **kwargs: Any,
) -> asyncio.Task[Any]:
    return asyncio.create_task(asyncio.to_thread(fn, progress_callback=progress_queue.put_nowait, **kwargs))


async def _stream_openai(file: UploadFile, model: str, lang: str) -> AsyncIterator[str]:
    temp_file_path = ""
    started = time.monotonic()
    audio_duration_s: float | None = None
    try:
        temp_file_path = await save_upload_to_temp_async(file)
        audio_duration_s = await asyncio.to_thread(probe_audio_duration_seconds, temp_file_path)
        yield _sse_event({"type": SSE_PROGRESS, "message": "File uploaded, starting OpenAI transcription"})

        progress_queue = _make_progress_queue()
        task = _spawn_threaded_transcription(
            openai_speech_transcription,
            progress_queue,
            audio_file_path=temp_file_path,
            model=model,
            language=lang,
        )
        async for event in _drain_progress_queue(progress_queue, task):
            yield event

        response_text = await task
        transcript_text = _coerce_response_text(response_text)
        file_id, _ = store_transcript(transcript_text, TRANSCRIPT_OPENAI_FILENAME)
        record_transcription(PROVIDER_OPENAI, "ok", time.monotonic() - started, audio_duration_s)
        yield _sse_event(_complete_event(file_id, PROVIDER_OPENAI, model, lang))
    except Exception as exc:
        record_transcription(PROVIDER_OPENAI, "error", time.monotonic() - started, audio_duration_s)
        logger.exception("SSE OpenAI transcription failed")
        yield _sse_event(_error_event(exc))
    finally:
        # cleanup_temp_file is a no-op on empty/None; no outer guard needed.
        cleanup_temp_file(temp_file_path)
        await file.close()


# --- /hf -----------------------------------------------------------------


@rest_router.post("/hf", summary="Transcription with Hugging Face provider", response_model=None)
@limiter.limit(settings.RATE_LIMIT_TRANSCRIBE)
async def transcribe_hf_endpoint(
    request: Request,
    file: Annotated[UploadFile, File(...)],
    model: ModelForm = "openai/whisper-large-v3",
    hf_provider: HfProviderForm = "hf-inference",
    stream: StreamForm = False,
) -> Response:
    _ = request
    if not settings.HF_TOKEN:
        raise ValueError("HF_TOKEN is not configured on the server.")

    if stream:
        return StreamingResponse(
            _stream_hf(file, model, hf_provider),
            media_type=SSE_MEDIA_TYPE,
        )

    started = time.monotonic()
    temp_file_path = ""
    audio_duration_s: float | None = None
    try:
        temp_file_path = await save_upload_to_temp_async(file)
        audio_duration_s = await asyncio.to_thread(probe_audio_duration_seconds, temp_file_path)
        response_text = await asyncio.to_thread(
            hf_speech_transcription,
            audio_file_path=temp_file_path,
            model=model,
            provider=hf_provider,
        )
        transcript_text = _coerce_response_text(response_text)
        response = _transcript_response(transcript_text, TRANSCRIPT_HF_FILENAME)
        record_transcription(PROVIDER_HF, "ok", time.monotonic() - started, audio_duration_s)
        return response
    except Exception:
        record_transcription(PROVIDER_HF, "error", time.monotonic() - started, audio_duration_s)
        raise
    finally:
        # cleanup_temp_file is a no-op on empty/None; no outer guard needed.
        cleanup_temp_file(temp_file_path)
        await file.close()


async def _stream_hf(file: UploadFile, model: str, hf_provider: str) -> AsyncIterator[str]:
    temp_file_path = ""
    started = time.monotonic()
    audio_duration_s: float | None = None
    try:
        temp_file_path = await save_upload_to_temp_async(file)
        audio_duration_s = await asyncio.to_thread(probe_audio_duration_seconds, temp_file_path)
        yield _sse_event(
            {
                "type": SSE_PROGRESS,
                "message": "File uploaded, starting Hugging Face transcription",
            }
        )

        progress_queue = _make_progress_queue()
        task = _spawn_threaded_transcription(
            hf_speech_transcription,
            progress_queue,
            audio_file_path=temp_file_path,
            model=model,
            provider=hf_provider,
        )
        async for event in _drain_progress_queue(progress_queue, task):
            yield event

        response_text = await task
        transcript_text = _coerce_response_text(response_text)
        file_id, _ = store_transcript(transcript_text, TRANSCRIPT_HF_FILENAME)
        record_transcription(PROVIDER_HF, "ok", time.monotonic() - started, audio_duration_s)
        yield _sse_event(_complete_event(file_id, PROVIDER_HF, model, "auto"))
    except Exception as exc:
        record_transcription(PROVIDER_HF, "error", time.monotonic() - started, audio_duration_s)
        logger.exception("SSE HF transcription failed")
        yield _sse_event(_error_event(exc))
    finally:
        # cleanup_temp_file is a no-op on empty/None; no outer guard needed.
        cleanup_temp_file(temp_file_path)
        await file.close()


# --- /audacity and /tracks ------------------------------------------------


@dataclass(frozen=True, slots=True)
class _TrackZipRoute:
    kind: TrackZipKind
    transcript_filename: str
    not_a_zip_message: str
    extracting_message: str
    stream_failure_log: str


def _audacity_route() -> _TrackZipRoute:
    return _TrackZipRoute(
        kind=AUDACITY_ZIP,
        transcript_filename=TRANSCRIPT_AUDACITY_FILENAME,
        not_a_zip_message="File must be a .zip containing an Audacity project.",
        extracting_message="ZIP uploaded, extracting Audacity project",
        stream_failure_log="SSE Audacity transcription failed",
    )


def _tracks_route() -> _TrackZipRoute:
    return _TrackZipRoute(
        kind=TRACKS_ZIP,
        transcript_filename=TRANSCRIPT_TRACKS_FILENAME,
        not_a_zip_message="File must be a .zip holding one audio file per speaker.",
        extracting_message="ZIP uploaded, extracting the audio tracks",
        stream_failure_log="SSE tracks transcription failed",
    )


def _log_stream_failure(stream_failure_log: str, exc: Exception) -> None:
    entry = error_registry.lookup(exc)
    if entry is None:
        logger.exception(stream_failure_log)
        return
    logger.warning(f"{stream_failure_log}: refused with {entry.code.code}")


@rest_router.post("/audacity", summary="Transcription of Audacity project (.zip)", response_model=None)
@limiter.limit(settings.RATE_LIMIT_TRANSCRIBE)
async def transcribe_audacity_endpoint(
    request: Request,
    file: Annotated[UploadFile, File(...)],
    provider: ProviderForm = "local",
    model: ModelForm = "Systran/faster-whisper-large-v3",
    language: LanguageForm = None,
    hf_provider: HfProviderForm = "hf-inference",
    stream: StreamForm = False,
) -> Response:
    _ = request
    return await _transcribe_track_zip(
        _audacity_route(), file, provider, model, language, hf_provider, stream
    )


@rest_router.post(
    "/tracks",
    summary="Transcription of one meeting recorded as one audio file per speaker (.zip)",
    response_model=None,
)
@limiter.limit(settings.RATE_LIMIT_TRANSCRIBE)
async def transcribe_tracks_endpoint(
    request: Request,
    file: Annotated[UploadFile, File(...)],
    provider: ProviderForm = "local",
    model: ModelForm = "Systran/faster-whisper-large-v3",
    language: LanguageForm = None,
    hf_provider: HfProviderForm = "hf-inference",
    stream: StreamForm = False,
) -> Response:
    _ = request
    return await _transcribe_track_zip(_tracks_route(), file, provider, model, language, hf_provider, stream)


async def _transcribe_track_zip(
    route: _TrackZipRoute,
    file: UploadFile,
    provider: str,
    model: str,
    language: str | None,
    hf_provider: str,
    stream: bool,
) -> Response:
    if not file.filename or not file.filename.lower().endswith(ZIP_SUFFIX):
        raise ValueError(route.not_a_zip_message)

    lang = _resolve_language(language)
    if stream:
        return StreamingResponse(
            _stream_track_zip(route, file, provider, model, lang, hf_provider),
            media_type=SSE_MEDIA_TYPE,
        )

    started = time.monotonic()
    audio_duration_s: float | None = None
    workspace = TempWorkspace(route.kind.temp_dir_prefix)
    try:
        workspace.source_file = await save_upload_to_temp_async(file)
        tracks = await workspace.run_in_worker(
            route.kind.extract_tracks, workspace.source_file, workspace.folder
        )
        if not tracks:
            raise ValueError(route.kind.no_tracks_message)
        audio_duration_s = await workspace.run_in_worker(total_audio_duration_seconds, list(tracks.values()))

        transcription_text = await transcribe_and_merge_tracks(
            tracks=tracks, provider=provider, model=model, language=lang, hf_provider=hf_provider
        )
        response = _transcript_response(transcription_text, route.transcript_filename)
        record_transcription(provider, "ok", time.monotonic() - started, audio_duration_s)
        return response
    except Exception:
        record_transcription(provider, "error", time.monotonic() - started, audio_duration_s)
        raise
    finally:
        workspace.close()
        await file.close()


async def _stream_track_zip(
    route: _TrackZipRoute, file: UploadFile, provider: str, model: str, lang: str, hf_provider: str
) -> AsyncIterator[str]:
    workspace = TempWorkspace(route.kind.temp_dir_prefix)
    started = time.monotonic()
    audio_duration_s: float | None = None
    try:
        workspace.source_file = await save_upload_to_temp_async(file)
        yield _sse_event({"type": SSE_PROGRESS, "message": route.extracting_message})

        tracks = await workspace.run_in_worker(
            route.kind.extract_tracks, workspace.source_file, workspace.folder
        )
        if not tracks:
            yield _sse_event({"type": SSE_ERROR, "message": route.kind.no_tracks_message})
            return
        audio_duration_s = await workspace.run_in_worker(total_audio_duration_seconds, list(tracks.values()))

        yield _sse_event(
            {
                "type": SSE_PROGRESS,
                "message": f"Extracted {len(tracks)} tracks, starting transcription",
                "data": {"tracks": list(tracks.keys())},
            }
        )

        progress_queue = _make_progress_queue(AUDACITY_SSE_QUEUE_MAXSIZE)
        task = asyncio.create_task(
            transcribe_and_merge_tracks(
                tracks=tracks,
                provider=provider,
                model=model,
                language=lang,
                hf_provider=hf_provider,
                progress_callback=progress_queue.put_nowait,
            )
        )
        async for event in _drain_progress_queue(progress_queue, task):
            yield event

        transcription_text = await task
        file_id, _ = store_transcript(transcription_text, route.transcript_filename)
        record_transcription(provider, "ok", time.monotonic() - started, audio_duration_s)
        yield _sse_event(_complete_event(file_id, provider, model, lang))
    except Exception as exc:
        record_transcription(provider, "error", time.monotonic() - started, audio_duration_s)
        _log_stream_failure(route.stream_failure_log, exc)
        yield _sse_event(_error_event(exc))
    finally:
        workspace.close()
        await file.close()


# Re-export to keep import side-effects from old tests working.
__all__ = [
    "remove_transcript",
    "rest_router",
]
