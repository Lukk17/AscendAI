import logging
import secrets
import subprocess
from pathlib import Path

from src.api.exception_handlers import MediaToolError
from src.config.config import settings
from src.observability.metrics import FFMPEG_INVOCATIONS_TOTAL

logger = logging.getLogger(__name__)

TARGET_SAMPLE_RATE = 16000
TARGET_CHANNELS = 1
TARGET_SAMPLE_FMT = "s16"

VALID_AUDIO_EXTS = frozenset({".au", ".flac", ".wav", ".ogg", ".mp3", ".m4a"})


def safe_token() -> str:
    """Cryptographically random short token for temp filename collision
    avoidance. Replaces the old os.urandom(4).hex() with the secrets' module."""

    return secrets.token_hex(4)


def run_subprocess(binary: str, args: list[str]) -> subprocess.CompletedProcess[bytes]:
    """ffmpeg / ffprobe wrapper. Adds timeout=, records the outcome in
    FFMPEG_INVOCATIONS_TOTAL, and never passes a path-arg that could be
    parsed as a flag (caller guarantees args are already sanitised).

    Raises:
        MediaToolError: when the binary fails or times out, logged here once as a warning.
    """

    binary_name = Path(binary).name
    cmd = [binary, *args]
    try:
        result = subprocess.run(  # noqa: S603 - binary is a configured path; args sanitised by caller
            cmd,
            check=True,
            capture_output=True,
            timeout=settings.FFMPEG_TIMEOUT_SECONDS,
        )
        FFMPEG_INVOCATIONS_TOTAL.labels(binary=binary_name, outcome="success").inc()
        return result
    except subprocess.TimeoutExpired:
        FFMPEG_INVOCATIONS_TOTAL.labels(binary=binary_name, outcome="timeout").inc()
        logger.warning(f"{binary_name} timed out after {settings.FFMPEG_TIMEOUT_SECONDS}s")
        raise MediaToolError(f"{binary_name} timed out after {settings.FFMPEG_TIMEOUT_SECONDS}s") from None
    except subprocess.CalledProcessError as exc:
        FFMPEG_INVOCATIONS_TOTAL.labels(binary=binary_name, outcome="error").inc()
        logger.warning(f"{binary_name} failed with exit code {exc.returncode}")
        raise MediaToolError(f"{binary_name} command failed with exit code {exc.returncode}") from None


def run_ffmpeg(args: list[str]) -> None:
    run_subprocess(settings.FFMPEG_PATH, args)


def normalize_args() -> list[str]:
    return ["-ar", str(TARGET_SAMPLE_RATE), "-ac", str(TARGET_CHANNELS), "-sample_fmt", TARGET_SAMPLE_FMT]


def convert_and_normalize(input_path: str, output_path: str, offset_ms: int = 0) -> None:
    args = ["-y", "-i", input_path]
    if offset_ms > 0:
        args += ["-af", f"adelay={offset_ms}|{offset_ms}"]
    args += [*normalize_args(), output_path]
    run_ffmpeg(args)


def read_audio_duration_seconds(file_path: str) -> float:
    args = [
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        file_path,
    ]
    result = run_subprocess(settings.FFPROBE_PATH, args)
    return float(result.stdout.decode().strip())


def probe_audio_duration_seconds(file_path: str) -> float | None:
    try:
        return read_audio_duration_seconds(file_path)
    except Exception:
        return None


def total_audio_duration_seconds(paths: list[str]) -> float | None:
    known = [duration for path in paths if (duration := probe_audio_duration_seconds(path)) is not None]
    return sum(known) if known else None
