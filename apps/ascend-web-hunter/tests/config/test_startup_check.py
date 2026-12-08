import os
import subprocess
import sys
from collections.abc import Iterator
from importlib import import_module
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from src.config.config import Settings, settings
from src.config.startup_check import main
from src.runtime.browser_sandbox import BrowserSandboxError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
_REFUSED = "[ascend-web-hunter] The settings are refused, nothing is started:"
_INPUT_MARKER = "input-value-marker-4711"
_INTERPRETER_VARIABLES = ("PATH", "SYSTEMROOT")
_BOTH_SCREENS = {"NOVNC_DISPLAY": ":99", "AUTOMATIC_BROWSER_DISPLAY": ":98"}


def _run_the_check(working_directory: Path, **environment: str) -> subprocess.CompletedProcess[str]:
    interpreter = {name: os.environ[name] for name in _INTERPRETER_VARIABLES if name in os.environ}

    return subprocess.run(
        [sys.executable, "-m", "src.config.startup_check"],
        capture_output=True,
        text=True,
        check=False,
        cwd=working_directory,
        env={
            **interpreter,
            "HOME": str(working_directory),
            "PYTHONPATH": os.pathsep.join((str(PROJECT_ROOT), str(PROJECT_ROOT / "src"))),
            **environment,
        },
    )


def _refusal(**environment: str) -> ValidationError:
    with patch.dict(os.environ, environment), pytest.raises(ValidationError) as refusal:
        Settings()

    return refusal.value


@pytest.fixture
def _both_screens_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "NOVNC_DISPLAY", ":99")
    monkeypatch.setattr(settings, "AUTOMATIC_BROWSER_DISPLAY", ":98")


@pytest.fixture(autouse=True)
def sandbox_check() -> Iterator[MagicMock]:
    with patch("src.config.startup_check.require_browser_sandbox") as check:
        yield check


@pytest.mark.usefixtures("_both_screens_set")
def test_accepted_settings_pass_the_check_after_building_the_settings_module() -> None:
    # when
    with patch("src.config.startup_check.import_module", wraps=import_module) as importer:
        exit_code = main()

    # then
    assert exit_code == 0
    importer.assert_called_once_with("src.config.config")


@pytest.mark.usefixtures("_both_screens_set")
def test_a_container_whose_chromium_cannot_start_its_sandbox_fails_the_check(
    sandbox_check: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    # given
    sandbox_check.side_effect = BrowserSandboxError("BROWSER_SANDBOX_ENABLED is true")

    # when
    exit_code = main()

    # then
    assert exit_code == 1
    assert capsys.readouterr().err == f"{_REFUSED} BROWSER_SANDBOX_ENABLED is true\n"


@pytest.mark.usefixtures("_both_screens_set")
def test_the_check_starts_no_chromium_while_the_sandbox_is_off(
    sandbox_check: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(settings, "BROWSER_SANDBOX_ENABLED", False)

    # when
    exit_code = main()

    # then
    assert exit_code == 0
    sandbox_check.assert_not_called()


def test_both_screens_empty_fail_the_check_and_name_both_settings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # given
    monkeypatch.setattr(settings, "NOVNC_DISPLAY", "")
    monkeypatch.setattr(settings, "AUTOMATIC_BROWSER_DISPLAY", "")

    # when
    exit_code = main()

    # then
    assert exit_code == 1
    error_output = capsys.readouterr().err
    assert error_output.startswith(_REFUSED)
    assert "NOVNC_DISPLAY and AUTOMATIC_BROWSER_DISPLAY are both empty" in error_output


def test_refused_settings_fail_the_check_and_name_the_setting(capsys: pytest.CaptureFixture[str]) -> None:
    # given
    refusal = _refusal(NOVNC_DISPLAY=":99", AUTOMATIC_BROWSER_DISPLAY=":99")

    # when
    with patch("src.config.startup_check.import_module", side_effect=refusal):
        exit_code = main()

    # then
    assert exit_code == 1
    error_output = capsys.readouterr().err
    assert "NOVNC_DISPLAY and AUTOMATIC_BROWSER_DISPLAY both name one screen" in error_output
    assert ":99" not in error_output


def test_a_refused_field_is_named_without_its_input_value(capsys: pytest.CaptureFixture[str]) -> None:
    # given
    refusal = _refusal(NOVNC_MAX_CONCURRENT_FLOWS=_INPUT_MARKER)

    # when
    with patch("src.config.startup_check.import_module", side_effect=refusal):
        exit_code = main()

    # then
    assert exit_code == 1
    error_output = capsys.readouterr().err
    assert "NOVNC_MAX_CONCURRENT_FLOWS: " in error_output
    assert _INPUT_MARKER not in error_output


def test_an_unexpected_failure_fails_the_check_with_its_type_name_only(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # given
    failure = RuntimeError(f"cannot read {_INPUT_MARKER}")

    # when
    with patch("src.config.startup_check.import_module", side_effect=failure):
        exit_code = main()

    # then
    assert exit_code == 1
    error_output = capsys.readouterr().err
    assert error_output == f"{_REFUSED} RuntimeError\n"


def test_the_module_run_as_a_program_exits_zero_on_accepted_settings(tmp_path: Path) -> None:
    # when
    answer = _run_the_check(tmp_path, **_BOTH_SCREENS, BROWSER_SANDBOX_ENABLED="false")

    # then
    assert answer.returncode == 0, answer.stderr


def test_the_module_run_as_a_program_exits_one_on_refused_settings(tmp_path: Path) -> None:
    # when
    answer = _run_the_check(tmp_path, NOVNC_DISPLAY=":99", AUTOMATIC_BROWSER_DISPLAY=":99")

    # then
    assert answer.returncode == 1
    assert answer.stderr.startswith(_REFUSED)
    assert "NOVNC_DISPLAY and AUTOMATIC_BROWSER_DISPLAY both name one screen" in answer.stderr
    assert ":99" not in answer.stderr


def test_the_module_run_as_a_program_exits_one_when_both_screens_are_empty(tmp_path: Path) -> None:
    # when
    answer = _run_the_check(tmp_path, NOVNC_DISPLAY="", AUTOMATIC_BROWSER_DISPLAY="")

    # then
    assert answer.returncode == 1
    assert answer.stderr.startswith(_REFUSED)
    assert "NOVNC_DISPLAY" in answer.stderr
    assert "AUTOMATIC_BROWSER_DISPLAY" in answer.stderr


def test_the_module_run_as_a_program_never_prints_an_input_value(tmp_path: Path) -> None:
    # when
    answer = _run_the_check(tmp_path, **_BOTH_SCREENS, NOVNC_MAX_CONCURRENT_FLOWS=_INPUT_MARKER)

    # then
    assert answer.returncode == 1
    assert "NOVNC_MAX_CONCURRENT_FLOWS" in answer.stderr
    assert _INPUT_MARKER not in answer.stderr


def test_the_module_run_as_a_program_never_prints_the_user_part_of_a_refused_address(tmp_path: Path) -> None:
    # when
    answer = _run_the_check(
        tmp_path, **_BOTH_SCREENS, NOVNC_PUBLIC_URL=f"https://user:{_INPUT_MARKER}@edge.example/path"
    )

    # then
    assert answer.returncode == 1
    assert "NOVNC_PUBLIC_URL" in answer.stderr
    assert _INPUT_MARKER not in answer.stderr


def test_the_module_run_as_a_program_names_an_unparsable_setting_without_its_value(tmp_path: Path) -> None:
    # when
    answer = _run_the_check(tmp_path, **_BOTH_SCREENS, ERROR_KEYWORDS=_INPUT_MARKER)

    # then
    assert answer.returncode == 1
    assert answer.stderr.startswith(_REFUSED)
    assert "ERROR_KEYWORDS" in answer.stderr
    assert _INPUT_MARKER not in answer.stderr


def test_the_module_run_as_a_program_never_prints_a_secret_beside_another_refusal(tmp_path: Path) -> None:
    # when
    answer = _run_the_check(
        tmp_path,
        NOVNC_DISPLAY=":99",
        AUTOMATIC_BROWSER_DISPLAY=":99",
        EXTRACTION_LLM_API_KEY=_INPUT_MARKER,
        OBJECT_STORE_S3_SECRET_KEY=_INPUT_MARKER,
        OBJECT_STORE_S3_ACCESS_KEY=_INPUT_MARKER,
        REDIS_URL=f"redis://:{_INPUT_MARKER}@redis:6379/0",
    )

    # then
    assert answer.returncode == 1
    assert "NOVNC_DISPLAY and AUTOMATIC_BROWSER_DISPLAY both name one screen" in answer.stderr
    assert ":99" not in answer.stderr
    assert _INPUT_MARKER not in answer.stderr


def test_the_module_run_as_a_program_refuses_a_secret_set_both_ways_without_showing_it(
    tmp_path: Path,
) -> None:
    # given
    secret_file = tmp_path / "redis_url"
    secret_file.write_text(f"redis://:{_INPUT_MARKER}@redis:6379/0", encoding="utf-8")

    # when
    answer = _run_the_check(
        tmp_path,
        **_BOTH_SCREENS,
        REDIS_URL=f"redis://:{_INPUT_MARKER}@redis:6379/0",
        REDIS_URL_FILE=str(secret_file),
    )

    # then
    assert answer.returncode == 1
    assert answer.stderr.startswith(_REFUSED)
    assert "REDIS_URL and REDIS_URL_FILE are both set, set only one of them" in answer.stderr
    assert _INPUT_MARKER not in answer.stderr
    assert str(tmp_path) not in answer.stderr


def test_the_module_run_as_a_program_refuses_a_missing_secret_file_naming_only_the_setting(
    tmp_path: Path,
) -> None:
    # when
    answer = _run_the_check(
        tmp_path, **_BOTH_SCREENS, OBJECT_STORE_S3_SECRET_KEY_FILE=str(tmp_path / "absent")
    )

    # then
    assert answer.returncode == 1
    assert "OBJECT_STORE_S3_SECRET_KEY_FILE names no file the service can read" in answer.stderr
    assert str(tmp_path) not in answer.stderr


def test_the_module_run_as_a_program_refuses_an_aws_key_in_its_environment_without_showing_it(
    tmp_path: Path,
) -> None:
    # when
    answer = _run_the_check(tmp_path, **_BOTH_SCREENS, AWS_SECRET_ACCESS_KEY=_INPUT_MARKER)

    # then
    assert answer.returncode == 1
    assert answer.stderr.startswith(_REFUSED)
    assert "AWS_SECRET_ACCESS_KEY is set, remove it" in answer.stderr
    assert _INPUT_MARKER not in answer.stderr


@pytest.mark.parametrize(
    ("environment", "setting", "refused"),
    [
        ({"NOVNC_DISPLAY": ":4711x", "AUTOMATIC_BROWSER_DISPLAY": ":98"}, "NOVNC_DISPLAY", ":4711x"),
        (
            {"NOVNC_DISPLAY": ":99", "AUTOMATIC_BROWSER_DISPLAY": ":4711x"},
            "AUTOMATIC_BROWSER_DISPLAY",
            ":4711x",
        ),
        (
            {"NOVNC_DISPLAY": ":4711", "AUTOMATIC_BROWSER_DISPLAY": ":4711"},
            "AUTOMATIC_BROWSER_DISPLAY",
            ":4711",
        ),
        ({"NOVNC_DISPLAY_SIZE": "4711xwide"}, "NOVNC_DISPLAY_SIZE", "4711xwide"),
        ({"NOVNC_DISPLAY_SIZE": "640x4711"}, "NOVNC_DISPLAY_SIZE", "640x4711"),
        ({"NOVNC_DISPLAY_SIZE": "4711x400"}, "NOVNC_DISPLAY_SIZE", "4711x400"),
        ({"AUTOMATIC_BROWSER_DISPLAY_SIZE": "4711xwide"}, "AUTOMATIC_BROWSER_DISPLAY_SIZE", "4711xwide"),
    ],
    ids=[
        "malformed-novnc-display",
        "malformed-automatic-display",
        "same-screen",
        "malformed-novnc-size",
        "novnc-size-narrower-than-a-window",
        "novnc-size-lower-than-a-window",
        "malformed-automatic-size",
    ],
)
def test_a_refused_screen_or_size_setting_is_named_without_its_value(
    environment: dict[str, str], setting: str, refused: str, capsys: pytest.CaptureFixture[str]
) -> None:
    # given
    refusal = _refusal(**environment)

    # when
    with patch("src.config.startup_check.import_module", side_effect=refusal):
        exit_code = main()

    # then
    assert exit_code == 1
    error_output = capsys.readouterr().err
    assert setting in error_output
    assert refused not in error_output
