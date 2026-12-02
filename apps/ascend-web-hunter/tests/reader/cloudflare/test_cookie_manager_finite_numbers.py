"""No session record holding a number that is not finite is stored, or read back from Redis."""

import json
import logging
from typing import Any
from unittest.mock import AsyncMock

import fakeredis
import fakeredis.aioredis
import pytest

from src.reader.cloudflare.cookie_manager import PRODUCED_BY_IMPORT, CookieManager

_DOMAIN = "example.com"
_PROFILE = "default"


def _fresh(redis_client: AsyncMock | None) -> CookieManager:
    CookieManager._instance = None
    manager = CookieManager()
    manager._memory_store = {}
    manager.redis_client = redis_client

    return manager


def _record(number: float) -> dict[str, Any]:
    cookie = {"name": "session", "value": "secret-cookie", "domain": _DOMAIN, "path": "/", "expires": number}

    return {"auth": {"storage_state": {"cookies": [cookie], "origins": []}, "saved_at": 1.0}}


@pytest.mark.parametrize(
    "number", [float("nan"), float("inf"), float("-inf")], ids=["nan", "infinity", "minus-infinity"]
)
@pytest.mark.parametrize("with_redis", [True, False], ids=["redis", "memory"])
async def test_a_record_holding_a_number_that_is_not_finite_is_stored_nowhere(
    number: float, with_redis: bool
) -> None:
    # given
    redis_client = AsyncMock() if with_redis else None
    manager = _fresh(redis_client)

    # when
    with pytest.raises(ValueError, match="Out of range float values are not JSON compliant"):
        await manager._save_record(_DOMAIN, _PROFILE, _record(number))

    # then
    assert manager._memory_store == {}
    if redis_client is not None:
        redis_client.set.assert_not_awaited()


async def test_a_finite_record_is_stored_in_redis() -> None:
    # given
    redis_client = AsyncMock()
    manager = _fresh(redis_client)

    # when
    await manager._save_record(_DOMAIN, _PROFILE, _record(-1))

    # then
    redis_client.set.assert_awaited_once()


@pytest.mark.parametrize(
    ("number", "constant"),
    [(float("nan"), "NaN"), (float("inf"), "Infinity"), (float("-inf"), "-Infinity")],
    ids=["nan", "infinity", "minus-infinity"],
)
async def test_a_record_in_redis_holding_a_number_that_is_not_finite_is_not_replayed(
    number: float, constant: str, caplog: pytest.LogCaptureFixture
) -> None:
    # given a record an earlier version stored, which Python's JSON writes with a bare NaN or Infinity
    redis_client = AsyncMock()
    redis_client.get.return_value = json.dumps(_record(number)).encode()
    manager = _fresh(redis_client)

    # when
    with caplog.at_level(logging.WARNING, logger="src.reader.cloudflare.cookie_manager"):
        record = await manager._load_record(_DOMAIN, _PROFILE)

    # then
    assert record is None
    assert f"holds the number {constant}" in caplog.text
    assert "secret" not in caplog.text


async def test_a_save_replaces_a_record_in_redis_holding_a_number_that_is_not_finite() -> None:
    # given
    server = fakeredis.FakeServer()
    manager = _fresh(None)
    manager.redis_client = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)
    direct = fakeredis.FakeRedis(server=server, decode_responses=True)
    key = f"session:{_DOMAIN}:{_PROFILE}"
    direct.set(key, json.dumps(_record(float("nan"))))
    capture = {
        "cookies": [{"name": "session", "value": "new", "domain": _DOMAIN, "path": "/"}],
        "origins": [],
    }

    # when
    await manager.save_storage_state(
        f"https://{_DOMAIN}/", capture, "ua", None, PRODUCED_BY_IMPORT, replaces_login=True
    )

    # then
    raw = direct.get(key)
    assert isinstance(raw, str)
    assert json.loads(raw)["auth"]["storage_state"] == capture
