import os
import stat
from collections.abc import Callable
from pathlib import Path
from typing import ClassVar

import pytest
from pydantic import SecretStr, ValidationError

from ascend_python_common.secret_files import SECRET_FILE_MAX_BYTES, file_setting
from ascend_python_common.settings import CsvTuple, RateLimit, ServiceSettings

REDIS_URL = "redis://:hunter2@redis.internal:6379/0"


class _Settings(ServiceSettings):
    secret_settings: ClassVar[tuple[str, ...]] = ("REDIS_URL", "API_KEY")

    API_PORT: int = 9917
    RATE_LIMIT_DEFAULT: RateLimit = "100/minute"
    MCP_ALLOWED_HOST_HEADERS: CsvTuple = ("localhost",)
    API_KEY: SecretStr = SecretStr("")
    API_KEY_FILE: str = ""


@pytest.fixture(autouse=True)
def _no_secret_in_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _Settings.secret_settings:
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(file_setting(name), raising=False)


def _secret_file(folder: Path, content: bytes) -> Path:
    path = folder / "secret"
    path.write_bytes(content)

    return path


def _refused(setting: str, path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv(file_setting(setting), str(path))
    with pytest.raises(ValidationError) as refused:
        _Settings()
    inner = refused.value.errors()[0]["ctx"]["error"]
    assert inner.__cause__ is None
    assert inner.__context__ is None
    assert "hunter2" not in str(refused.value)
    assert str(path) not in str(refused.value)

    return str(inner)


@pytest.mark.parametrize("ending", [b"", b"\n"], ids=["as-written", "final-line-feed"])
def test_each_secret_setting_is_read_from_its_file(
    ending: bytes, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    (tmp_path / "key").write_bytes(b"hunter2-key" + ending)
    monkeypatch.setenv("REDIS_URL_FILE", str(_secret_file(tmp_path, REDIS_URL.encode() + ending)))
    monkeypatch.setenv("API_KEY_FILE", str(tmp_path / "key"))
    # when
    settings = _Settings()
    # then
    assert settings.REDIS_URL.get_secret_value() == REDIS_URL
    assert settings.API_KEY.get_secret_value() == "hunter2-key"
    assert "REDIS_URL" not in os.environ


def test_a_plain_variable_is_read_while_its_file_setting_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", REDIS_URL)
    monkeypatch.setenv("REDIS_URL_FILE", "")
    # when
    settings = _Settings()
    # then
    assert settings.REDIS_URL.get_secret_value() == REDIS_URL


def test_a_secret_set_as_a_variable_and_as_a_file_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", REDIS_URL)
    # when
    refusal = _refused("REDIS_URL", _secret_file(tmp_path, REDIS_URL.encode()), monkeypatch)
    # then
    assert refusal == "REDIS_URL and REDIS_URL_FILE are both set, set only one of them"


def _missing(folder: Path) -> Path:
    return folder / "missing"


def _folder(folder: Path) -> Path:
    return folder


def _too_large(folder: Path) -> Path:
    return _secret_file(folder, b"k" * (SECRET_FILE_MAX_BYTES + 1))


def _fifo(folder: Path) -> Path:
    path = folder / "fifo"
    os.mkfifo(path)

    return path


@pytest.mark.parametrize("unreadable", [_missing, _folder, _too_large, _fifo])
def test_a_file_the_service_cannot_read_is_refused(
    unreadable: Callable[[Path], Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # when
    refusal = _refused("API_KEY", unreadable(tmp_path), monkeypatch)
    # then
    assert refusal == "API_KEY_FILE names no file the service can read"


def test_a_file_swapped_for_a_fifo_after_its_check_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    real_is_regular = stat.S_ISREG
    answers = iter([True])
    monkeypatch.setattr(stat, "S_ISREG", lambda mode: next(answers, real_is_regular(mode)))
    # when
    refusal = _refused("API_KEY", _fifo(tmp_path), monkeypatch)
    # then
    assert refusal == "API_KEY_FILE names no file the service can read"


def test_a_file_that_holds_no_utf_8_text_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # when
    refusal = _refused("API_KEY", _secret_file(tmp_path, b"hunter2-\xff\xfe"), monkeypatch)
    # then
    assert refusal == "API_KEY_FILE holds no UTF-8 text"
