from collections.abc import Callable

import pytest
from ascend_python_common import app as app_module
from ascend_python_common.rate_limit import DEFAULT_STORAGE_URI, build_limiter
from fastapi import FastAPI, Request
from limits.storage import RedisStorage
from pydantic import SecretStr
from slowapi import Limiter
from slowapi.util import get_remote_address

from src import main as main_module
from src.config.config import Settings
from src.config.config import settings as service_settings
from src.main import create_app


def test_redis_url_default_is_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.delenv("REDIS_URL", raising=False)
    # when
    default = Settings().REDIS_URL
    # then
    assert default.get_secret_value() == "redis://127.0.0.1:6379/0"


def test_limiter_storage_uri_equals_redis_url_with_service_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    monkeypatch.setattr(service_settings, "REDIS_URL", SecretStr("redis://127.0.0.1:6379/0"))
    seen: dict[str, SecretStr | str] = {}
    real_build_limiter = build_limiter

    def spy_limiter(
        default_limit: str,
        storage_uri: SecretStr | str = DEFAULT_STORAGE_URI,
        key_prefix: str = "",
        key_func: Callable[[Request], str] = get_remote_address,
    ) -> Limiter:
        seen["storage_uri"] = storage_uri
        seen["key_prefix"] = key_prefix
        return real_build_limiter(default_limit, storage_uri, key_prefix, key_func)

    monkeypatch.setattr(app_module, "build_limiter", spy_limiter)
    monkeypatch.setattr(main_module, "definition", main_module._service_definition())
    # when
    wired_app: FastAPI = create_app()
    # then
    assert seen["storage_uri"] == service_settings.REDIS_URL
    assert seen["storage_uri"] == SecretStr("redis://127.0.0.1:6379/0")
    assert seen["key_prefix"] == "ascend-memory"
    assert wired_app.state.limiter._key_prefix == "ascend-memory"
    assert isinstance(wired_app.state.limiter._storage, RedisStorage)
