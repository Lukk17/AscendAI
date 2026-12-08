import importlib.util
import os
import warnings
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from src.config import config as config_module
from src.config.config import Settings, settings


def test_settings_defaults() -> None:
    # given
    fresh = Settings()
    # when
    host = fresh.API_HOST
    port = fresh.API_PORT
    # then
    assert port == 7017
    assert host == "0.0.0.0"
    assert fresh.MAX_UPLOAD_BYTES == 5 * 1024 * 1024 * 1024
    assert fresh.MAX_DOWNLOAD_BYTES == 5 * 1024 * 1024 * 1024
    assert fresh.MCP_FILE_URI_ROOT is None
    assert fresh.ALLOWED_PRIVATE_HOSTS == ()
    assert fresh.FFMPEG_PATH == "ffmpeg"
    assert fresh.FFPROBE_PATH == "ffprobe"


def test_settings_env_override() -> None:
    # given
    env = {"API_PORT": "9999", "FFMPEG_PATH": "/usr/bin/ffmpeg"}
    # when
    with patch.dict(os.environ, env):
        fresh = Settings()
    # then
    assert fresh.API_PORT == 9999
    assert fresh.FFMPEG_PATH == "/usr/bin/ffmpeg"


def test_api_port_7117_is_read() -> None:
    # given
    env = {"API_PORT": "7117"}
    # when
    with patch.dict(os.environ, env):
        fresh = Settings()
    # then
    assert fresh.API_PORT == 7117


def test_module_level_singleton_exists() -> None:
    # given
    port = settings.API_PORT
    # when / then
    assert port == 7017


def test_allowed_hosts_csv_env_var_splits_into_list() -> None:
    # given
    env = {"ALLOWED_PRIVATE_HOSTS": "host.docker.internal,localhost, internal-store"}
    # when
    with patch.dict(os.environ, env):
        fresh = Settings()
    # then
    assert fresh.ALLOWED_PRIVATE_HOSTS == ("host.docker.internal", "localhost", "internal-store")


def test_allowed_hosts_native_list_form_passes_through() -> None:
    # given
    hosts = ["a", "b"]
    # when
    fresh = Settings.model_validate({"ALLOWED_PRIVATE_HOSTS": hosts})
    # then
    assert fresh.ALLOWED_PRIVATE_HOSTS == ("a", "b")


def test_allowed_hosts_empty_csv_env_var_yields_empty_list() -> None:
    # given
    env = {"ALLOWED_PRIVATE_HOSTS": " , , "}
    # when
    with patch.dict(os.environ, env):
        fresh = Settings()
    # then
    assert fresh.ALLOWED_PRIVATE_HOSTS == ()


def test_legacy_allow_list_name_refuses_startup() -> None:
    # given
    env = {"MCP_ALLOWED_HOSTS": "host.docker.internal"}
    # when
    with patch.dict(os.environ, env):
        with pytest.raises(ValidationError) as exc_info:
            Settings()
    # then
    assert "MCP_ALLOWED_HOSTS" in str(exc_info.value)
    assert "ALLOWED_PRIVATE_HOSTS" in str(exc_info.value)


@pytest.mark.parametrize("name", ["OPENAI_API_KEY", "HF_TOKEN"])
def test_a_provider_key_is_read_from_its_secret_file_and_never_printed(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    secret_file = tmp_path / "key"
    secret_file.write_text("provider-key-from-file\n", encoding="utf-8")
    monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(f"{name}_FILE", str(secret_file))
    # when
    fresh = Settings()
    # then
    assert getattr(fresh, name).get_secret_value() == "provider-key-from-file"
    assert "provider-key-from-file" not in repr(fresh)


@pytest.mark.parametrize("name", ["OPENAI_API_KEY", "HF_TOKEN"])
def test_the_service_starts_without_a_provider_key(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    empty = tmp_path / "empty"
    empty.touch()
    monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(f"{name}_FILE", str(empty))
    # when / then
    assert not getattr(Settings(), name)


def test_redis_url_default_is_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.delenv("REDIS_URL", raising=False)
    # when
    default = Settings().REDIS_URL
    # then
    assert default.get_secret_value() == "redis://127.0.0.1:6379/0"


def test_fetch_max_redirect_hops_default_is_10() -> None:
    # given
    fresh = Settings()
    # when
    hops = fresh.FETCH_MAX_REDIRECT_HOPS
    # then
    assert hops == 10


def test_defining_the_settings_raises_no_warning() -> None:
    # given
    spec = importlib.util.spec_from_file_location("isolated_config", config_module.__file__)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # when
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        spec.loader.exec_module(module)
    # then
    assert module.Settings.__name__ == "Settings"


def test_fetch_settings_keep_their_defaults() -> None:
    # given
    fresh = Settings()
    # when
    timeout = fresh.MCP_DOWNLOAD_TIMEOUT_SECONDS
    hops = fresh.FETCH_MAX_REDIRECT_HOPS
    # then
    assert (timeout, hops) == (30.0, 10)


@pytest.mark.parametrize(
    ("name", "value"),
    [("MCP_DOWNLOAD_TIMEOUT_SECONDS", "0"), ("FETCH_MAX_REDIRECT_HOPS", "-1")],
)
def test_fetch_settings_refuse_out_of_range_values(name: str, value: str) -> None:
    # given
    env = {name: value}
    # when / then
    with patch.dict(os.environ, env), pytest.raises(ValidationError, match=name):
        Settings()


def test_local_decoder_settings_keep_their_defaults() -> None:
    # given
    fresh = Settings()
    # when
    decoder = (fresh.BEAM_SIZE, fresh.BEST_OF, fresh.LOCAL_OOM_RETRY_BEAM_SIZE, fresh.LOCAL_OOM_RETRY_BEST_OF)
    # then
    assert decoder == (5, 2, 1, 1)


def test_local_decoder_settings_are_read_from_the_environment() -> None:
    # given
    env = {"BEAM_SIZE": "3", "BEST_OF": "4", "LOCAL_OOM_RETRY_BEAM_SIZE": "2", "LOCAL_OOM_RETRY_BEST_OF": "2"}
    # when
    with patch.dict(os.environ, env):
        fresh = Settings()
    # then
    assert (
        fresh.BEAM_SIZE,
        fresh.BEST_OF,
        fresh.LOCAL_OOM_RETRY_BEAM_SIZE,
        fresh.LOCAL_OOM_RETRY_BEST_OF,
    ) == (
        3,
        4,
        2,
        2,
    )


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("BEAM_SIZE", "0"),
        ("BEAM_SIZE", "21"),
        ("BEST_OF", "0"),
        ("BEST_OF", "11"),
        ("LOCAL_OOM_RETRY_BEAM_SIZE", "0"),
        ("LOCAL_OOM_RETRY_BEAM_SIZE", "21"),
        ("LOCAL_OOM_RETRY_BEST_OF", "0"),
        ("LOCAL_OOM_RETRY_BEST_OF", "11"),
    ],
)
def test_local_decoder_settings_refuse_out_of_range_values(name: str, value: str) -> None:
    # given
    env = {name: value}
    # when / then
    with patch.dict(os.environ, env), pytest.raises(ValidationError, match=name):
        Settings()
