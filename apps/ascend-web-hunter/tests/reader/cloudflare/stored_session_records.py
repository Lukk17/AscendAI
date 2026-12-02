"""The stored session record of a site, in the fake Redis every cookie manager of a test uses."""

import json
from typing import Any

import fakeredis

from src.config.config import settings
from src.reader.cloudflare.cookie_manager import CookieManager
from tests.conftest import fake_redis_server

_SITE = "example.com"


def stored_text(site: str = _SITE, profile: str = settings.SESSION_DEFAULT_PROFILE) -> str | None:
    """The Redis text of the record of *site* and *profile*, None when none is stored."""
    with fakeredis.FakeRedis(server=fake_redis_server, decode_responses=True) as client:
        raw = client.get(CookieManager._redis_key(site, profile))

    assert raw is None or isinstance(raw, str)

    return raw


def stored_record(site: str = _SITE, profile: str = settings.SESSION_DEFAULT_PROFILE) -> dict[str, Any]:
    """The record of *site* and *profile*.

    Raises:
        AssertionError: when no record is stored.
    """
    raw = stored_text(site, profile)
    assert raw is not None
    record: dict[str, Any] = json.loads(raw)

    return record


def store_record(
    record: dict[str, Any], site: str = _SITE, profile: str = settings.SESSION_DEFAULT_PROFILE
) -> None:
    """Store *record* for *site* and *profile*, keeping the lifetime a stored record already has."""
    with fakeredis.FakeRedis(server=fake_redis_server, decode_responses=True) as client:
        client.set(CookieManager._redis_key(site, profile), json.dumps(record), keepttl=True)


def change_stored_auth(
    field: str, value: object, site: str = _SITE, profile: str = settings.SESSION_DEFAULT_PROFILE
) -> None:
    """Set *field* of the stored auth entry of *site* and *profile* to *value*."""
    record = stored_record(site, profile)
    record["auth"][field] = value
    store_record(record, site, profile)
