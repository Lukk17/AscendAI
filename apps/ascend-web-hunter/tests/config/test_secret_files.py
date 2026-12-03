"""Each secret setting is read from the file its `<NAME>_FILE` setting names, the way a container receives a
compose secret, with the same rules as the plain variable, and loading the settings puts no secret into the
process environment."""

import os
import stat
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Final

import pytest
from pydantic import SecretStr, ValidationError

from src.config.config import Settings

_SECRET_VALUES: Final[dict[str, str]] = {
    "REDIS_URL": "redis://:hunter2-redis@redis.internal:6379/0",
    "OBJECT_STORE_S3_ACCESS_KEY": "hunter2-access-key",
    "OBJECT_STORE_S3_SECRET_KEY": "hunter2-secret-key",
    "EXTRACTION_LLM_API_KEY": "hunter2-llm-key",
    "PROXY_URL": "http://proxy-user:hunter2-proxy@proxy.internal:8080",
    "CRAWL_PROXY_URL": "socks5://crawl-user:hunter2-crawl-proxy@crawl-proxy.internal:1080",
}
_SECRET_NAMES: Final[tuple[str, ...]] = tuple(sorted(_SECRET_VALUES))
_FILE_SUFFIX: Final[str] = "_FILE"
_SECRET_FILE_MAX_BYTES: Final[int] = 65536
_NULL_DEVICE: Final[Path] = Path("/dev/null")
_FIFO_WRITER_JOIN_SECONDS: Final[float] = 5.0
_UNREADABLE_REDIS_URL: Final[str] = (
    "REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, "
    "percent-encode reserved characters in the password"
)


@pytest.fixture(autouse=True)
def _no_secret_in_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _SECRET_NAMES:
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(f"{name}{_FILE_SUFFIX}", raising=False)


def _secret_file(folder: Path, name: str, content: bytes) -> Path:
    path = folder / name.lower()
    path.write_bytes(content)

    return path


def _load() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


def _refusal() -> str:
    with pytest.raises(ValidationError) as refusal:
        _load()

    return str(refusal.value)


@pytest.mark.parametrize("name", _SECRET_NAMES)
def test_a_secret_is_read_from_the_file_its_file_setting_names(
    name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    value = _SECRET_VALUES[name]
    monkeypatch.setenv(f"{name}{_FILE_SUFFIX}", str(_secret_file(tmp_path, name, value.encode())))

    # when
    loaded = _load()

    # then
    secret = getattr(loaded, name)
    assert isinstance(secret, SecretStr)
    assert secret.get_secret_value() == value


@pytest.mark.parametrize("name", _SECRET_NAMES)
def test_one_final_line_feed_of_a_secret_file_is_dropped(
    name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    value = _SECRET_VALUES[name]
    monkeypatch.setenv(f"{name}{_FILE_SUFFIX}", str(_secret_file(tmp_path, name, f"{value}\n".encode())))

    # when
    loaded = _load()

    # then
    assert getattr(loaded, name).get_secret_value() == value


@pytest.mark.parametrize(
    "name",
    [
        "OBJECT_STORE_S3_ACCESS_KEY",
        "OBJECT_STORE_S3_SECRET_KEY",
        "EXTRACTION_LLM_API_KEY",
        "PROXY_URL",
        "CRAWL_PROXY_URL",
    ],
)
def test_an_empty_secret_file_gives_an_empty_key(
    name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    monkeypatch.setenv(f"{name}{_FILE_SUFFIX}", str(_secret_file(tmp_path, name, b"")))

    # when
    loaded = _load()

    # then
    assert getattr(loaded, name).get_secret_value() == ""


@pytest.mark.parametrize("name", _SECRET_NAMES)
def test_a_secret_set_both_as_a_variable_and_as_a_file_is_refused(
    name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    value = _SECRET_VALUES[name]
    monkeypatch.setenv(name, value)
    monkeypatch.setenv(f"{name}{_FILE_SUFFIX}", str(_secret_file(tmp_path, name, value.encode())))

    # when
    refusal = _refusal()

    # then
    assert f"{name} and {name}{_FILE_SUFFIX} are both set, set only one of them" in refusal
    assert value not in refusal
    assert str(tmp_path) not in refusal


@pytest.mark.parametrize("name", _SECRET_NAMES)
def test_an_empty_file_setting_counts_as_unset(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    value = _SECRET_VALUES[name]
    monkeypatch.setenv(name, value)
    monkeypatch.setenv(f"{name}{_FILE_SUFFIX}", "")

    # when
    loaded = _load()

    # then
    assert getattr(loaded, name).get_secret_value() == value


def _missing(folder: Path) -> Path:
    return folder / "missing"


def _folder(folder: Path) -> Path:
    return folder


def _unreadable(folder: Path) -> Path:
    path = _secret_file(folder, "unreadable", b"hunter2-unreadable")
    path.chmod(0)

    return path


def _too_large(folder: Path) -> Path:
    return _secret_file(folder, "too-large", b"hunter2-" + b"a" * (_SECRET_FILE_MAX_BYTES - 7))


def _device(_folder: Path) -> Path:
    return _NULL_DEVICE


def _link_to_device(folder: Path) -> Path:
    link = folder / "link-to-device"
    link.symlink_to(_NULL_DEVICE)

    return link


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
@pytest.mark.parametrize("name", _SECRET_NAMES)
@pytest.mark.parametrize(
    "unreadable",
    [_missing, _folder, _unreadable, _too_large, _device, _link_to_device],
    ids=["missing", "folder", "no-read-mode", "above-64-kib", "device", "link-to-device"],
)
def test_a_file_setting_naming_no_readable_file_is_refused_naming_only_the_setting(
    name: str, unreadable: Callable[[Path], Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    path = unreadable(tmp_path)
    monkeypatch.setenv(f"{name}{_FILE_SUFFIX}", str(path))

    # when
    with pytest.raises(ValidationError) as refusal:
        _load()

    # then
    shown = str(refusal.value)
    assert f"{name}{_FILE_SUFFIX} names no file the service can read" in shown
    assert str(tmp_path) not in shown
    assert "hunter2" not in shown
    cause = refusal.value.errors()[0]["ctx"]["error"]
    assert cause.__cause__ is None
    assert cause.__context__ is None


def _write_once(fifo: Path) -> None:
    try:
        with fifo.open("wb") as writer:
            writer.write(b"hunter2-fifo")
    except OSError:
        return


def _release_writer(fifo: Path, writer: threading.Thread) -> None:
    reader = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
    try:
        writer.join(_FIFO_WRITER_JOIN_SECONDS)
    finally:
        os.close(reader)


@pytest.mark.parametrize("name", _SECRET_NAMES)
def test_a_file_setting_naming_a_fifo_is_refused_without_waiting_for_a_writer(
    name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    writer = threading.Thread(target=_write_once, args=(fifo,), daemon=True)
    writer.start()
    monkeypatch.setenv(f"{name}{_FILE_SUFFIX}", str(fifo))

    # when
    try:
        refusal = _refusal()
    finally:
        _release_writer(fifo, writer)

    # then
    assert f"{name}{_FILE_SUFFIX} names no file the service can read" in refusal
    assert "hunter2" not in refusal
    assert str(tmp_path) not in refusal


def test_a_secret_file_swapped_for_a_fifo_after_its_check_is_refused_when_opened(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    real_is_regular = stat.S_ISREG
    answers = iter([True])
    monkeypatch.setattr(stat, "S_ISREG", lambda mode: next(answers, real_is_regular(mode)))
    monkeypatch.setenv("EXTRACTION_LLM_API_KEY_FILE", str(fifo))

    # when
    refusal = _refusal()

    # then
    assert "EXTRACTION_LLM_API_KEY_FILE names no file the service can read" in refusal
    assert str(tmp_path) not in refusal


def test_a_secret_file_of_exactly_64_kib_is_read_whole(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    value = "k" * _SECRET_FILE_MAX_BYTES
    path = _secret_file(tmp_path, "EXTRACTION_LLM_API_KEY", value.encode())
    monkeypatch.setenv("EXTRACTION_LLM_API_KEY_FILE", str(path))

    # when
    loaded = _load()

    # then
    assert loaded.EXTRACTION_LLM_API_KEY.get_secret_value() == value


@pytest.mark.parametrize("name", _SECRET_NAMES)
def test_a_secret_file_reached_through_symbolic_links_is_read_as_a_mounted_secret_is(
    name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    value = _SECRET_VALUES[name]
    timestamped = tmp_path / "..2026_12_03_10_00_00.000000001"
    timestamped.mkdir()
    _secret_file(timestamped, name, value.encode())
    (tmp_path / "..data").symlink_to(timestamped.name)
    mounted = tmp_path / name.lower()
    mounted.symlink_to(Path("..data") / name.lower())
    monkeypatch.setenv(f"{name}{_FILE_SUFFIX}", str(mounted))

    # when
    loaded = _load()

    # then
    assert getattr(loaded, name).get_secret_value() == value


@pytest.mark.parametrize("name", _SECRET_NAMES)
def test_a_secret_file_that_is_no_utf8_text_is_refused_without_its_bytes(
    name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    monkeypatch.setenv(f"{name}{_FILE_SUFFIX}", str(_secret_file(tmp_path, name, b"hunter2-\xff\xfe")))

    # when
    with pytest.raises(ValidationError) as refusal:
        _load()

    # then
    shown = str(refusal.value)
    assert f"{name}{_FILE_SUFFIX} holds no UTF-8 text" in shown
    assert "hunter2" not in shown
    assert str(tmp_path) not in shown
    cause = refusal.value.errors()[0]["ctx"]["error"]
    assert cause.__cause__ is None
    assert cause.__context__ is None


@pytest.mark.parametrize(
    ("content", "refused"),
    [
        (b"http://:hunter2@redis.internal:6379/0", _UNREADABLE_REDIS_URL),
        (b"redis://:hunter2@redis.internal:6379/0/extra", _UNREADABLE_REDIS_URL),
        (b"", "REDIS_URL is required, ascend-web-hunter needs Redis"),
    ],
    ids=["not-redis", "path-beyond-a-database", "empty"],
)
def test_a_redis_url_read_from_a_file_follows_the_rule_of_the_variable(
    content: bytes, refused: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    monkeypatch.setenv("REDIS_URL_FILE", str(_secret_file(tmp_path, "REDIS_URL", content)))

    # when
    refusal = _refusal()

    # then
    assert refused in refusal
    assert "hunter2" not in refusal


def test_settings_loaded_from_secret_files_put_no_secret_into_the_process_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    for name, value in _SECRET_VALUES.items():
        monkeypatch.setenv(f"{name}{_FILE_SUFFIX}", str(_secret_file(tmp_path, name, value.encode())))
    before = dict(os.environ)

    # when
    loaded = _load()

    # then
    assert dict(os.environ) == before
    assert set(os.environ).isdisjoint(_SECRET_NAMES)
    for value in _SECRET_VALUES.values():
        assert all(value not in held for held in os.environ.values())
    assert {name: getattr(loaded, name).get_secret_value() for name in _SECRET_NAMES} == _SECRET_VALUES


def test_a_repr_of_settings_read_from_secret_files_shows_no_secret(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    for name, value in _SECRET_VALUES.items():
        monkeypatch.setenv(f"{name}{_FILE_SUFFIX}", str(_secret_file(tmp_path, name, value.encode())))

    # when
    loaded = _load()

    # then
    for shown in (repr(loaded), str(loaded), str(loaded.model_dump())):
        assert "hunter2" not in shown
