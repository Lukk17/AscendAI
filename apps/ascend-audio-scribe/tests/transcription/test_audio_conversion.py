import logging
import subprocess
import wave
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from src.api.exception_handlers import MediaToolError
from src.config.config import settings
from src.transcription import audio_conversion as ac


def test_safe_token_length() -> None:
    # when / then
    assert len(ac.safe_token()) == 8


def test_normalize_args_shape() -> None:
    # when / then
    assert ac.normalize_args()[:2] == ["-ar", "16000"]


def test_run_subprocess_records_success(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    fake = MagicMock(returncode=0)
    monkeypatch.setattr(subprocess, "run", MagicMock(return_value=fake))

    # when
    result = ac.run_subprocess("ffmpeg", ["-y"])

    # then
    assert result is fake


def test_run_subprocess_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(subprocess, "run", MagicMock(side_effect=subprocess.TimeoutExpired("ffmpeg", 1)))

    # when / then
    with pytest.raises(OSError, match="timed out"):
        ac.run_subprocess("ffmpeg", ["-y"])


def test_run_subprocess_called_process_error(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    err = subprocess.CalledProcessError(1, "ffmpeg", stderr=b"bad")
    monkeypatch.setattr(subprocess, "run", MagicMock(side_effect=err))

    # when / then
    with pytest.raises(OSError, match="exit code 1"):
        ac.run_subprocess("ffmpeg", ["-y"])


def test_run_subprocess_failure_logs_one_warning_with_the_binary_name_and_exit_code_only(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    secret_path = "/srv/upload/tracks_ab12/Anna.m4a"
    err = subprocess.CalledProcessError(
        1, ["/usr/local/bin/ffmpeg", "-i", secret_path], stderr=f"{secret_path}: Invalid data".encode()
    )
    monkeypatch.setattr(subprocess, "run", MagicMock(side_effect=err))
    caplog.set_level(logging.DEBUG, logger=ac.__name__)

    # when
    with pytest.raises(MediaToolError) as exc_info:
        ac.run_subprocess("/usr/local/bin/ffmpeg", ["-i", secret_path])

    # then
    assert [(r.levelno, r.getMessage(), r.exc_info) for r in caplog.records] == [
        (logging.WARNING, "ffmpeg failed with exit code 1", None)
    ]
    assert str(exc_info.value) == "ffmpeg command failed with exit code 1"
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__suppress_context__ is True


def test_run_subprocess_timeout_logs_one_warning_and_carries_no_inner_exception(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    monkeypatch.setattr(
        subprocess, "run", MagicMock(side_effect=subprocess.TimeoutExpired(["ffprobe", "/srv/x.wav"], 1))
    )
    caplog.set_level(logging.DEBUG, logger=ac.__name__)

    # when
    with pytest.raises(MediaToolError) as exc_info:
        ac.run_subprocess("ffprobe", ["/srv/x.wav"])

    # then
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [
        (logging.WARNING, f"ffprobe timed out after {settings.FFMPEG_TIMEOUT_SECONDS}s")
    ]
    assert "/srv" not in str(exc_info.value)
    assert exc_info.value.__suppress_context__ is True


def test_run_subprocess_called_process_error_no_stderr(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    err = subprocess.CalledProcessError(2, "ffmpeg", stderr=None)
    monkeypatch.setattr(subprocess, "run", MagicMock(side_effect=err))

    # when / then
    with pytest.raises(OSError, match="exit code 2"):
        ac.run_subprocess("ffmpeg", ["-y"])


def test_run_ffmpeg_wrapper(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    sub = MagicMock(return_value=MagicMock(returncode=0))
    monkeypatch.setattr(ac, "run_subprocess", sub)

    # when
    ac.run_ffmpeg(["-i", "x"])

    # then
    sub.assert_called_once_with(settings.FFMPEG_PATH, ["-i", "x"])


def test_convert_and_normalize_with_offset(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    fake_run = MagicMock()
    monkeypatch.setattr(ac, "run_ffmpeg", fake_run)

    # when
    ac.convert_and_normalize("in.wav", "out.wav", offset_ms=500)

    # then
    args = fake_run.call_args.args[0]
    assert "-af" in args
    assert any("adelay=500" in a for a in args)


def test_convert_and_normalize_without_offset(monkeypatch: pytest.MonkeyPatch) -> None:
    """offset_ms=0 → no -af adelay arg appears in the ffmpeg command."""

    # given
    fake_run = MagicMock()
    monkeypatch.setattr(ac, "run_ffmpeg", fake_run)

    # when
    ac.convert_and_normalize("in.wav", "out.wav", offset_ms=0)

    # then
    args = fake_run.call_args.args[0]
    assert "-af" not in args


def _write_silence_wav(path: Path, seconds: float = 1.0) -> None:
    frames = int(16000 * seconds)
    with wave.open(str(path), "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(16000)
        fh.writeframes(b"\x00\x00" * frames)


def test_read_audio_duration_seconds_parses_the_ffprobe_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    fake_result = MagicMock()
    fake_result.stdout = b"3.14\n"
    monkeypatch.setattr(ac, "run_subprocess", MagicMock(return_value=fake_result))

    # when / then
    assert ac.read_audio_duration_seconds("x.wav") == pytest.approx(3.14)


def test_probe_audio_duration_returns_none_for_missing_file(tmp_path: Path) -> None:
    # when / then
    assert ac.probe_audio_duration_seconds(str(tmp_path / "nope.wav")) is None


def test_probe_audio_duration_reads_wav_length(tmp_path: Path) -> None:
    # given
    wav = tmp_path / "tone.wav"
    _write_silence_wav(wav)

    # when
    duration = ac.probe_audio_duration_seconds(str(wav))

    # then
    assert duration == pytest.approx(1.0, abs=0.05)


def test_total_audio_duration_sums_known_and_skips_unknown(tmp_path: Path) -> None:
    # given
    wav = tmp_path / "tone.wav"
    _write_silence_wav(wav)
    missing = str(tmp_path / "nope.wav")

    # when / then
    assert ac.total_audio_duration_seconds([]) is None
    assert ac.total_audio_duration_seconds([missing]) is None
    assert ac.total_audio_duration_seconds([str(wav), missing]) == pytest.approx(1.0, abs=0.05)
