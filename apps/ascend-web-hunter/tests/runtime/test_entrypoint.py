import os
import re
import stat
import subprocess
from pathlib import Path

import pytest

_ENTRYPOINT = Path(__file__).resolve().parents[2] / "docker-entrypoint.sh"
_SETTINGS_CHECK = "python -m src.config.startup_check"
_HAND_OFF = 'exec "$@"'


def _lines() -> list[str]:
    return [line.strip() for line in _ENTRYPOINT.read_text(encoding="utf-8").splitlines()]


def test_the_entrypoint_checks_the_settings_before_it_hands_off_to_supervisord() -> None:
    # when
    lines = _lines()

    # then
    assert lines.index(_SETTINGS_CHECK) < lines.index(_HAND_OFF)


def test_a_refused_settings_check_stops_the_entrypoint() -> None:
    # when
    lines = _lines()

    # then
    assert lines.index("set -eu") < lines.index(_SETTINGS_CHECK)


_WRITE_PASSWORD_FILE = """(umask 077 && printf '%s\\n' "${VNC_PASSWORD}" > "${X11VNC_PASSWORD_FILE}")"""
_FORGET_PASSWORD = "unset VNC_PASSWORD VNC_PASSWORD_FILE"
_PASSWORD_REFERENCE = re.compile(r"\$\{VNC_PASSWORD[}:%]")


def test_the_password_reaches_x11vnc_through_a_file_only_the_service_user_reads() -> None:
    # when
    lines = _lines()

    # then
    assert _WRITE_PASSWORD_FILE in lines
    assert 'X11VNC_AUTH_FLAG="-passwdfile ${X11VNC_PASSWORD_FILE}"' in lines


def test_the_password_is_never_an_argument_of_a_program() -> None:
    # given
    test_and_builtin_lines = {
        'if [ -n "${VNC_PASSWORD:-}" ]; then',
        'VNC_PASSWORD="${VNC_PASSWORD%x}"',
        'VNC_PASSWORD="${VNC_PASSWORD%"${LINE_FEED}"}"',
        """if [ "$(printf '%s' "${VNC_PASSWORD}" | wc -c)" -ne "${VNC_PASSWORD_FILE_BYTES}" ]; then""",
        """if [ "$(printf '%s' "${VNC_PASSWORD}" | wc -c)" -gt "${VNC_PASSWORD_MAX_BYTES}" ]; then""",
        'case "${VNC_PASSWORD}" in',
        _WRITE_PASSWORD_FILE,
    }

    # when
    password_lines = {line for line in _lines() if _PASSWORD_REFERENCE.search(line)}

    # then
    assert password_lines == test_and_builtin_lines


def test_the_password_leaves_the_environment_before_anything_else_starts() -> None:
    # when
    lines = _lines()

    # then
    assert lines.index(_WRITE_PASSWORD_FILE) < lines.index(_FORGET_PASSWORD)
    assert lines.index(_FORGET_PASSWORD) < lines.index(_SETTINGS_CHECK) < lines.index(_HAND_OFF)


def test_without_a_password_x11vnc_runs_open_with_a_warning() -> None:
    # when
    lines = _lines()

    # then
    assert 'X11VNC_AUTH_FLAG="-nopw"' in lines
    assert any(line.startswith('echo "[AscendWebHunter] WARNING: VNC_PASSWORD is unset.') for line in lines)


_SHELL = Path("/bin/sh")
_PASSWORD_REFUSAL = "[AscendWebHunter] VNC_PASSWORD is refused, nothing is started:"
_REFUSED_PASSWORDS = [
    pytest.param("#x", id="starts with a hash"),
    pytest.param("a__SKIP__b", id="holds the skip keyword"),
    pytest.param("a__COMM__", id="holds the comment keyword"),
    pytest.param("__EMPTY__", id="is the empty keyword"),
    pytest.param("x__BEGIN_VIEWONLY__", id="holds the view only keyword"),
    pytest.param("carriage\rreturn", id="holds a carriage return"),
    pytest.param("line\nfeed", id="holds a line feed"),
    pytest.param("     ", id="is only spaces"),
    pytest.param(" leading-space-secret", id="starts with a space"),
    pytest.param("\ttab-start-secret", id="starts with a tab"),
    pytest.param("tab-end-secret\t", id="ends with a tab"),
    pytest.param("space-end-secret ", id="ends with a space"),
    pytest.param("b" * 1001, id="is 1001 bytes long"),
]
_needs_a_shell = pytest.mark.skipif(not _SHELL.exists(), reason="the entrypoint needs /bin/sh")
_X11VNC_PASSWORD_FILE_LINE = "X11VNC_PASSWORD_FILE=/run/vnc/passwd"
_SETTINGS_CHECK_ENVIRONMENT = "settings-check-environment"
_OPEN_DESKTOP_WARNING = "[AscendWebHunter] WARNING: VNC_PASSWORD is unset."


def _run_the_entrypoint(working_directory: Path, **environment: str) -> subprocess.CompletedProcess[str]:
    fake_programs = working_directory / "bin"
    fake_programs.mkdir()
    fake_python = fake_programs / "python"
    fake_python.write_text(
        f'#!/bin/sh\nenv > "{working_directory / _SETTINGS_CHECK_ENVIRONMENT}"\n', encoding="utf-8"
    )
    fake_python.chmod(0o700)
    script = _ENTRYPOINT.read_text(encoding="utf-8")
    assert script.count(_X11VNC_PASSWORD_FILE_LINE) == 1
    sandboxed_password_file = f'X11VNC_PASSWORD_FILE="{working_directory / "vnc" / "passwd"}"'
    sandboxed_entrypoint = working_directory / "docker-entrypoint.sh"
    sandboxed_entrypoint.write_text(
        script.replace(_X11VNC_PASSWORD_FILE_LINE, sandboxed_password_file), encoding="utf-8"
    )
    search_path = f"{fake_programs}{os.pathsep}{os.environ.get('PATH', '')}"

    return subprocess.run(  # noqa: S603
        [str(_SHELL), str(sandboxed_entrypoint), "true"],
        env={"PATH": search_path, "HOME": str(working_directory), **environment},
        cwd=working_directory,
        capture_output=True,
        text=True,
        check=False,
    )


def _settings_check_environment(working_directory: Path) -> list[str]:
    return (working_directory / _SETTINGS_CHECK_ENVIRONMENT).read_text(encoding="utf-8").splitlines()


def _assert_refused_without_the_value(
    result: subprocess.CompletedProcess[str], refusal: str, value: str, working_directory: Path
) -> None:
    assert result.returncode == 1
    assert refusal in result.stderr
    assert value not in result.stdout
    assert value not in result.stderr
    assert result.stdout == ""
    assert not (working_directory / "vnc").exists()
    assert not (working_directory / _SETTINGS_CHECK_ENVIRONMENT).exists()


@_needs_a_shell
@pytest.mark.parametrize("password", _REFUSED_PASSWORDS)
def test_a_refused_password_in_the_environment_stops_before_anything_starts(
    tmp_path: Path, password: str
) -> None:
    # when
    result = _run_the_entrypoint(tmp_path, VNC_PASSWORD=password)

    # then
    _assert_refused_without_the_value(result, _PASSWORD_REFUSAL, password, tmp_path)


@_needs_a_shell
@pytest.mark.parametrize("password", _REFUSED_PASSWORDS)
def test_a_refused_password_in_a_file_stops_before_anything_starts(tmp_path: Path, password: str) -> None:
    # given
    password_file = tmp_path / "passwd"
    password_file.write_bytes(password.encode())

    # when
    result = _run_the_entrypoint(tmp_path, VNC_PASSWORD_FILE=str(password_file))

    # then
    _assert_refused_without_the_value(result, _PASSWORD_REFUSAL, password, tmp_path)


@_needs_a_shell
def test_a_password_file_with_a_null_byte_is_refused(tmp_path: Path) -> None:
    # given
    password_file = tmp_path / "passwd"
    password_file.write_bytes(b"null-secret\x00value")

    # when
    result = _run_the_entrypoint(tmp_path, VNC_PASSWORD_FILE=str(password_file))

    # then
    _assert_refused_without_the_value(result, _PASSWORD_REFUSAL, "null-secret", tmp_path)


@_needs_a_shell
def test_a_password_file_that_does_not_exist_is_refused(tmp_path: Path) -> None:
    # when
    result = _run_the_entrypoint(tmp_path, VNC_PASSWORD_FILE=str(tmp_path / "missing"))

    # then
    _assert_refused_without_the_value(
        result,
        "VNC_PASSWORD_FILE is refused, nothing is started: it does not name a file.",
        "missing",
        tmp_path,
    )


@_needs_a_shell
def test_a_password_in_the_environment_and_a_password_file_together_are_refused(tmp_path: Path) -> None:
    # given
    password_file = tmp_path / "passwd"
    password_file.write_bytes(b"file-secret")

    # when
    result = _run_the_entrypoint(
        tmp_path, VNC_PASSWORD="environment-secret", VNC_PASSWORD_FILE=str(password_file)
    )

    # then
    _assert_refused_without_the_value(
        result, "VNC_PASSWORD and VNC_PASSWORD_FILE are both set", "environment-secret", tmp_path
    )
    assert "file-secret" not in result.stderr


@_needs_a_shell
def test_a_password_file_with_two_final_line_feeds_is_refused(tmp_path: Path) -> None:
    # given
    password_file = tmp_path / "passwd"
    password_file.write_bytes(b"two-feeds-secret\n\n")

    # when
    result = _run_the_entrypoint(tmp_path, VNC_PASSWORD_FILE=str(password_file))

    # then
    _assert_refused_without_the_value(result, _PASSWORD_REFUSAL, "two-feeds-secret", tmp_path)


@_needs_a_shell
@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads any file")
def test_a_password_file_the_service_user_cannot_read_is_refused(tmp_path: Path) -> None:
    # given
    password_file = tmp_path / "passwd"
    password_file.write_bytes(b"unreadable-secret")
    password_file.chmod(0)

    # when
    result = _run_the_entrypoint(tmp_path, VNC_PASSWORD_FILE=str(password_file))

    # then
    _assert_refused_without_the_value(
        result,
        "VNC_PASSWORD_FILE is refused, nothing is started: the service user cannot read the file.",
        "unreadable-secret",
        tmp_path,
    )


@_needs_a_shell
def test_a_password_file_with_one_final_line_feed_reaches_x11vnc_without_it(tmp_path: Path) -> None:
    # given
    password_file = tmp_path / "secret-input"
    password_file.write_bytes(b"one-feed-secret\n")

    # when
    result = _run_the_entrypoint(tmp_path, VNC_PASSWORD_FILE=str(password_file))

    # then
    written = tmp_path / "vnc" / "passwd"
    assert result.returncode == 0
    assert "VNC authentication enabled" in result.stdout
    assert written.read_bytes() == b"one-feed-secret\n"
    assert stat.S_IMODE(written.stat().st_mode) == 0o600
    assert "one-feed-secret" not in result.stdout
    assert "one-feed-secret" not in result.stderr


@_needs_a_shell
def test_a_password_leaves_the_environment_before_the_settings_check(tmp_path: Path) -> None:
    # when
    result = _run_the_entrypoint(tmp_path, VNC_PASSWORD="environment-secret")

    # then
    assert result.returncode == 0
    assert (tmp_path / "vnc" / "passwd").read_bytes() == b"environment-secret\n"
    settings_check_environment = _settings_check_environment(tmp_path)
    assert "X11VNC_AUTH_FLAG=-passwdfile " + str(tmp_path / "vnc" / "passwd") in settings_check_environment
    assert not [line for line in settings_check_environment if line.startswith("VNC_PASSWORD")]


@_needs_a_shell
def test_an_empty_password_file_runs_the_desktop_open_with_a_warning(tmp_path: Path) -> None:
    # given
    password_file = tmp_path / "secret-input"
    password_file.write_bytes(b"")

    # when
    result = _run_the_entrypoint(tmp_path, VNC_PASSWORD_FILE=str(password_file))

    # then
    assert result.returncode == 0
    assert _OPEN_DESKTOP_WARNING in result.stdout
    assert "X11VNC_AUTH_FLAG=-nopw" in _settings_check_environment(tmp_path)
    assert not (tmp_path / "vnc").exists()
