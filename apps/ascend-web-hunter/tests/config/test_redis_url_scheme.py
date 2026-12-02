"""A REDIS_URL whose scheme is not redis or rediss refuses the settings before the rate limiter or any Redis
client is built, and neither the refusal, a log line nor the startup output shows any part of the address."""

import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.config.config import Settings

PROJECT_ROOT = Path(__file__).resolve().parents[2]
_PASSWORD = "s3cret"
_SOCKET_URL = f"unix:///run/redis.sock?password={_PASSWORD}"
_SCHEME_REFUSAL = "REDIS_URL must use the scheme redis or rediss"
_INTERPRETER_VARIABLES = ("PATH", "SYSTEMROOT")


def _run_python(
    working_directory: Path, *arguments: str, **environment: str
) -> subprocess.CompletedProcess[str]:
    interpreter = {name: os.environ[name] for name in _INTERPRETER_VARIABLES if name in os.environ}

    return subprocess.run(  # noqa: S603
        [sys.executable, *arguments],
        capture_output=True,
        text=True,
        check=False,
        cwd=working_directory,
        env={
            **interpreter,
            "HOME": str(working_directory),
            "PYTHONPATH": os.pathsep.join((str(PROJECT_ROOT), str(PROJECT_ROOT / "src"))),
            "NOVNC_DISPLAY": ":99",
            "AUTOMATIC_BROWSER_DISPLAY": ":98",
            **environment,
        },
    )


@pytest.mark.parametrize(
    "redis_url",
    [
        _SOCKET_URL,
        f"admin:{_PASSWORD}@redis.internal:6379/0",
        f"redis://:{_PASSWORD}@[::1:6379/0",
        f"redis://:{_PASSWORD}@redis\uff03internal:6379/0",
        f"REDIS://:{_PASSWORD}@redis.internal:6379/0",
        f" redis://:{_PASSWORD}@redis.internal:6379/0",
        f"redis://:{_PASSWORD[:3]}/{_PASSWORD[3:]}@redis.internal:6379/0",
    ],
    ids=[
        "unix-socket",
        "no-scheme",
        "unparsable",
        "netloc-refused-by-the-parser",
        "uppercase-scheme",
        "leading-space",
        "unencoded-slash-in-the-password",
    ],
)
def test_a_redis_url_without_the_redis_or_rediss_scheme_refuses_the_settings_without_showing_it(
    redis_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", redis_url)

    # when
    with caplog.at_level(logging.DEBUG), pytest.raises(ValidationError) as refused:
        Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert "REDIS_URL" in str(refused.value)
    assert _SCHEME_REFUSAL in str(refused.value)
    assert _PASSWORD[:3] not in str(refused.value)
    assert _PASSWORD[:3] not in caplog.text


@pytest.mark.parametrize(
    "redis_url",
    [f"redis://:{_PASSWORD}@redis.internal:6379/0", f"rediss://:{_PASSWORD}@redis.internal:6380/0", ""],
    ids=["redis", "rediss", "empty-keeps-sessions-in-memory"],
)
def test_a_redis_or_rediss_url_and_an_empty_one_are_accepted(
    redis_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", redis_url)

    # when
    loaded = Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert redis_url == loaded.REDIS_URL


def test_the_startup_check_refuses_a_unix_socket_url_without_showing_it(tmp_path: Path) -> None:
    # when
    answer = _run_python(tmp_path, "-m", "src.config.startup_check", REDIS_URL=_SOCKET_URL)

    # then
    assert answer.returncode == 1
    assert f"REDIS_URL: Value error, {_SCHEME_REFUSAL}" in answer.stderr
    assert _PASSWORD not in answer.stderr
    assert _PASSWORD not in answer.stdout


def test_the_service_refuses_a_unix_socket_url_before_building_the_rate_limiter(tmp_path: Path) -> None:
    # when
    answer = _run_python(PROJECT_ROOT, "-c", "import src.main", HOME=str(tmp_path), REDIS_URL=_SOCKET_URL)

    # then
    assert answer.returncode == 1
    assert "pydantic_core._pydantic_core.ValidationError" in answer.stderr
    assert _SCHEME_REFUSAL in answer.stderr
    assert "unknown storage scheme" not in answer.stderr
    assert _PASSWORD not in answer.stderr
    assert _PASSWORD not in answer.stdout


@pytest.mark.parametrize(
    "redis_url",
    ["redis://:pa55/word@redis.internal:6379/0", "REDIS://:pa55word@redis.internal:6379/0"],
    ids=["unencoded-slash-in-the-password", "uppercase-scheme"],
)
def test_the_service_refuses_a_url_redis_py_cannot_read_at_settings_load_without_showing_it(
    redis_url: str, tmp_path: Path
) -> None:
    # when
    answer = _run_python(PROJECT_ROOT, "-c", "import src.main", HOME=str(tmp_path), REDIS_URL=redis_url)

    # then
    assert answer.returncode == 1
    assert "pydantic_core._pydantic_core.ValidationError" in answer.stderr
    assert f"Value error, {_SCHEME_REFUSAL}" in answer.stderr
    assert "pa55" not in answer.stderr
    assert "pa55" not in answer.stdout
