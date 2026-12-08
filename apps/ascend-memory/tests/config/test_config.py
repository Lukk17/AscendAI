import os
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import SecretStr

from src.config.config import (
    PROVIDER_CONFIGS,
    Settings,
    provider_config,
    provider_settings_value,
    settings,
    supported_providers,
)


def test_settings_defaults() -> None:
    # when
    fresh = Settings()

    # then
    assert fresh.API_PORT == 7020
    assert fresh.API_HOST == "0.0.0.0"
    assert fresh.QDRANT_HOST == "localhost"
    assert fresh.MEM0_DEFAULT_PROVIDER == "lmstudio"
    assert fresh.MEM0_LLM_MODEL == "meta-llama-3.1-8b-instruct"


def test_settings_env_override() -> None:
    # given
    env_vars = {
        "API_PORT": "9090",
        "QDRANT_HOST": "qdrant-prod",
        "MEM0_DEFAULT_PROVIDER": "openai",
    }
    with patch.dict(os.environ, env_vars):
        # when
        fresh = Settings()

        # then
        assert fresh.API_PORT == 9090
        assert fresh.QDRANT_HOST == "qdrant-prod"
        assert fresh.MEM0_DEFAULT_PROVIDER == "openai"


def test_supported_providers_is_sorted_and_complete() -> None:
    # when
    providers = supported_providers()

    # then
    assert providers == sorted(PROVIDER_CONFIGS.keys())
    assert set(providers) == {"lmstudio", "openai", "gemini"}


def test_provider_config_returns_each_provider_block() -> None:
    # when / then
    for name in supported_providers():
        cfg = provider_config(name)
        assert cfg["embedding_model"]
        assert cfg["embedding_dims"] > 0
        assert cfg["collection_name"]
        assert cfg["base_url_setting"]
        assert cfg["api_key_setting"]
        assert cfg["llm_provider"] in {"lmstudio", "openai"}


def test_provider_config_raises_keyerror_for_unknown() -> None:
    # when / then
    with pytest.raises(KeyError):
        provider_config("not-a-real-provider")


def test_provider_settings_value_reads_from_settings_object() -> None:
    # when / then
    assert provider_settings_value("LMSTUDIO_BASE_URL") == settings.LMSTUDIO_BASE_URL


def test_provider_settings_value_unwraps_an_api_key() -> None:
    # given
    keyed = Settings(OPENAI_API_KEY=SecretStr("sk-memory-test"))
    # when / then
    assert provider_settings_value("OPENAI_API_KEY", keyed) == "sk-memory-test"


@pytest.mark.parametrize("name", ["LMSTUDIO_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"])
def test_an_api_key_is_read_from_its_secret_file_and_never_printed(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    secret_file = tmp_path / "key"
    secret_file.write_text("sk-memory-from-file\n", encoding="utf-8")
    monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(f"{name}_FILE", str(secret_file))
    # when
    fresh = Settings()
    # then
    assert provider_settings_value(name, fresh) == "sk-memory-from-file"
    assert "sk-memory-from-file" not in repr(fresh)


def test_the_service_starts_without_the_keys_it_does_not_need(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    empty = tmp_path / "empty"
    empty.touch()
    for name in ("OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv(f"{name}_FILE", str(empty))
    # when
    fresh = Settings()
    # then
    assert not fresh.OPENAI_API_KEY
    assert not fresh.GEMINI_API_KEY


def test_lmstudio_provider_uses_lmstudio_llm_backend() -> None:
    # when / then
    assert provider_config("lmstudio")["llm_provider"] == "lmstudio"


def test_gemini_provider_uses_openai_compatible_llm_backend() -> None:
    # when / then
    assert provider_config("gemini")["llm_provider"] == "openai"
