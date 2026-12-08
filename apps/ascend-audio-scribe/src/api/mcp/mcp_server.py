"""MCP surface. URI-only contract (no multipart uploads); every fetch goes
through `download_to_temp_async` which enforces the SSRF guard, file:// jail,
and streaming size cap."""

from __future__ import annotations

import asyncio
import logging
import time
from importlib.metadata import version as package_version
from typing import TYPE_CHECKING, Any, NoReturn

from ascend_python_common.errors import INTERNAL, INTERNAL_FIXED_DETAIL, resolve_detail
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from src.adapters.download_service import download_to_temp_async
from src.adapters.file_service import cleanup_temp_file
from src.adapters.temp_workspace import TempWorkspace
from src.api.exception_handlers import error_registry
from src.config.config import settings
from src.observability.metrics import record_transcription
from src.scribe import (
    hf_speech_transcription,
    local_speech_transcription,
    openai_speech_transcription,
)
from src.transcription.audio_conversion import probe_audio_duration_seconds, total_audio_duration_seconds
from src.transcription.conversation_merger import TRANSCRIPTION_PROVIDERS, transcribe_and_merge_tracks
from src.transcription.track_zip import AUDACITY_ZIP, TRACKS_ZIP

if TYPE_CHECKING:
    from src.transcription.track_zip import TrackZipKind

logger = logging.getLogger(__name__)

URI_NOT_PROVIDED = "URI not provided"
UNKNOWN_PROVIDER = f"Unknown provider. Use one of: {', '.join(TRANSCRIPTION_PROVIDERS)}."

mcp = FastMCP("ascend-audio-scribe", version=package_version("ascend-audio-scribe"))


def _resolve_language(language: str | None) -> str:
    """Narrow `str | None` to `str` for downstream calls. Explicit `if`
    branches let both pyright and PyCharm tighten the type."""

    if language is None or language == "":
        return settings.TRANSCRIPTION_LANGUAGE
    return language


def _success_envelope(payload: dict[str, Any]) -> dict[str, Any]:
    return {"status": "success", **payload}


def _raise_mapped_error(operation: str, exc: Exception) -> NoReturn:
    """Re-raise a failure as a tool error whose text starts with the registry code.

    The code and detail come from the service error registry, the same mapping
    the REST handlers apply to registered exceptions.
    """

    entry = error_registry.lookup(exc)
    if entry is not None:
        raise ToolError(f"{entry.code.code}: {resolve_detail(entry, exc)}") from exc

    logger.exception(f"MCP {operation} failed")
    raise ToolError(f"{INTERNAL.code}: {INTERNAL_FIXED_DETAIL}") from exc


async def _collect_local_segments(temp_file_path: str, model: str, lang: str) -> list[dict[str, Any]]:
    """Materialise the local async-iterator into a concrete `list[dict]`.
    Returning a list (not the iterator) gives downstream comprehensions a
    plainly-typed iterable so static analysers don't second-guess the
    `async for` expression."""

    return [
        segment
        async for segment in local_speech_transcription(
            audio_file_path=temp_file_path, model_path=model, language=lang
        )
    ]


def _format_local_transcription(
    segments: list[dict[str, Any]], with_timestamps: bool
) -> list[dict[str, Any]] | str:
    if with_timestamps:
        return [{"text": s["text"], "timestamp": (s["start"], s["end"])} for s in segments]
    return " ".join(s["text"] for s in segments)


@mcp.tool(
    name="transcribe_local",
    description=(
        "Transcribes audio from a URI using a local faster-whisper model. "
        "URI must be file:// (jailed to MCP_FILE_URI_ROOT) or http(s):// "
        "(SSRF-guarded). Returns segments with timestamps by default."
    ),
)
async def transcribe_local(
    audio_uri: str,
    model: str = "Systran/faster-whisper-large-v3",
    language: str | None = None,
    with_timestamps: bool = True,
) -> dict[str, Any]:
    if not audio_uri or not audio_uri.strip():
        _raise_mapped_error("transcribe_local", ValueError(URI_NOT_PROVIDED))

    # Empty-string sentinel rather than None so the variable's type stays
    # `str` for downstream call sites (no narrowing dance required).
    temp_file_path = ""
    audio_duration_s: float | None = None
    started = time.monotonic()
    try:
        temp_file_path = await download_to_temp_async(audio_uri)
        audio_duration_s = await asyncio.to_thread(probe_audio_duration_seconds, temp_file_path)
        lang = _resolve_language(language)

        segments = await _collect_local_segments(temp_file_path, model, lang)
        transcription = _format_local_transcription(segments, with_timestamps)

        payload = {"source": "local", "model": model, "language": lang, "transcription": transcription}
        record_transcription("local", "ok", time.monotonic() - started, audio_duration_s)
        return _success_envelope(payload)
    except ToolError:
        raise
    except Exception as exc:
        record_transcription("local", "error", time.monotonic() - started, audio_duration_s)
        _raise_mapped_error("transcribe_local", exc)
    finally:
        cleanup_temp_file(temp_file_path)


@mcp.tool(
    name="transcribe_openai",
    description="Transcribes audio from a URI via the OpenAI Whisper API.",
)
async def transcribe_openai(
    audio_uri: str,
    model: str = "whisper-1",
    language: str | None = None,
) -> dict[str, Any]:
    if not settings.OPENAI_API_KEY:
        _raise_mapped_error(
            "transcribe_openai", ValueError("OPENAI_API_KEY is not configured on the server.")
        )
    if not audio_uri or not audio_uri.strip():
        _raise_mapped_error("transcribe_openai", ValueError(URI_NOT_PROVIDED))

    temp_file_path = ""
    audio_duration_s: float | None = None
    started = time.monotonic()
    try:
        temp_file_path = await download_to_temp_async(audio_uri)
        audio_duration_s = await asyncio.to_thread(probe_audio_duration_seconds, temp_file_path)
        lang = _resolve_language(language)
        response_text = await asyncio.to_thread(
            openai_speech_transcription,
            audio_file_path=temp_file_path,
            model=model,
            language=lang,
        )
        payload = {"source": "openai", "model": model, "language": lang, "transcription": response_text}
        record_transcription("openai", "ok", time.monotonic() - started, audio_duration_s)
        return _success_envelope(payload)
    except ToolError:
        raise
    except Exception as exc:
        record_transcription("openai", "error", time.monotonic() - started, audio_duration_s)
        _raise_mapped_error("transcribe_openai", exc)
    finally:
        cleanup_temp_file(temp_file_path)


@mcp.tool(
    name="transcribe_hf",
    description="Transcribes audio from a URI via a Hugging Face provider.",
)
async def transcribe_hf(
    audio_uri: str,
    model: str = "openai/whisper-large-v3",
    hf_provider: str = "hf-inference",
) -> dict[str, Any]:
    if not settings.HF_TOKEN:
        _raise_mapped_error("transcribe_hf", ValueError("HF_TOKEN is not configured on the server."))
    if not audio_uri or not audio_uri.strip():
        _raise_mapped_error("transcribe_hf", ValueError(URI_NOT_PROVIDED))

    temp_file_path = ""
    audio_duration_s: float | None = None
    started = time.monotonic()
    try:
        temp_file_path = await download_to_temp_async(audio_uri)
        audio_duration_s = await asyncio.to_thread(probe_audio_duration_seconds, temp_file_path)
        response_text = await asyncio.to_thread(
            hf_speech_transcription,
            audio_file_path=temp_file_path,
            model=model,
            provider=hf_provider,
        )
        payload = {
            "source": "huggingface",
            "model": model,
            "provider": hf_provider,
            "transcription": response_text,
        }
        record_transcription("huggingface", "ok", time.monotonic() - started, audio_duration_s)
        return _success_envelope(payload)
    except ToolError:
        raise
    except Exception as exc:
        record_transcription("huggingface", "error", time.monotonic() - started, audio_duration_s)
        _raise_mapped_error("transcribe_hf", exc)
    finally:
        cleanup_temp_file(temp_file_path)


async def _transcribe_track_zip_uri(
    operation: str,
    kind: TrackZipKind,
    audio_uri: str,
    provider: str,
    model: str,
    language: str | None,
    hf_provider: str,
) -> dict[str, Any]:
    if provider not in TRANSCRIPTION_PROVIDERS:
        _raise_mapped_error(operation, ValueError(UNKNOWN_PROVIDER))
    if not audio_uri or not audio_uri.strip():
        _raise_mapped_error(operation, ValueError(URI_NOT_PROVIDED))

    audio_duration_s: float | None = None
    started = time.monotonic()
    workspace = TempWorkspace(kind.temp_dir_prefix)
    try:
        workspace.source_file = await download_to_temp_async(audio_uri)
        lang = _resolve_language(language)
        tracks = await workspace.run_in_worker(kind.extract_tracks, workspace.source_file, workspace.folder)
        if not tracks:
            _raise_mapped_error(operation, ValueError(kind.no_tracks_message))

        audio_duration_s = await workspace.run_in_worker(total_audio_duration_seconds, list(tracks.values()))
        transcription_text = await transcribe_and_merge_tracks(
            tracks=tracks, provider=provider, model=model, language=lang, hf_provider=hf_provider
        )
        payload = {
            "source": provider,
            "model": model,
            "language": lang,
            "transcription": transcription_text,
        }
        record_transcription(provider, "ok", time.monotonic() - started, audio_duration_s)
        return _success_envelope(payload)
    except ToolError:
        raise
    except Exception as exc:
        record_transcription(provider, "error", time.monotonic() - started, audio_duration_s)
        _raise_mapped_error(operation, exc)
    finally:
        workspace.close()


@mcp.tool(
    name="transcribe_audacity",
    description=(
        "Transcribes a multi-track Audacity project (.zip containing .aup + _data) from a URI. "
        "Supports provider=local|openai|huggingface."
    ),
)
async def transcribe_audacity(
    audio_uri: str,
    provider: str = "local",
    model: str = "Systran/faster-whisper-large-v3",
    language: str | None = None,
    hf_provider: str = "hf-inference",
) -> dict[str, Any]:
    return await _transcribe_track_zip_uri(
        operation="transcribe_audacity",
        kind=AUDACITY_ZIP,
        audio_uri=audio_uri,
        provider=provider,
        model=model,
        language=language,
        hf_provider=hf_provider,
    )


@mcp.tool(
    name="transcribe_tracks",
    description=(
        "Transcribes one meeting recorded as one audio file per speaker, all starting at the same moment, "
        "from a URI of a .zip (for example a Zoom recording with a separate audio file per participant, "
        "or a Craig per-person download). Each speaker is named after the audio file name without its "
        "extension, used as is. URI must be file:// (jailed to MCP_FILE_URI_ROOT) or http(s):// "
        "(SSRF-guarded). Supports provider=local|openai|huggingface."
    ),
)
async def transcribe_tracks(
    audio_uri: str,
    provider: str = "local",
    model: str = "Systran/faster-whisper-large-v3",
    language: str | None = None,
    hf_provider: str = "hf-inference",
) -> dict[str, Any]:
    return await _transcribe_track_zip_uri(
        operation="transcribe_tracks",
        kind=TRACKS_ZIP,
        audio_uri=audio_uri,
        provider=provider,
        model=model,
        language=language,
        hf_provider=hf_provider,
    )


@mcp.tool(name="health", description="Liveness check tool.")
def health() -> dict[str, Any]:
    return {"status": "ok"}
