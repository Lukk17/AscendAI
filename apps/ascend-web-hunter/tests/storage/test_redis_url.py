"""A REDIS_URL that is no Redis URL is refused by its type name only: no log line and no exception message
shows any part of it or chains an inner exception, and the session store refuses to start."""

import logging
from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import patch

import pytest
import redis
import redis.asyncio

from src.api.readiness import probe_redis
from src.config.config import settings
from src.crawl.job_service import CrawlJobService
from src.download.download_store import DownloadStore
from src.main import _ServiceLifespan
from src.reader import recipe_store
from src.reader.cloudflare.cookie_manager import CookieManager
from src.storage.redis_url import redis_from_url
from tests.storage.real_redis_clients import (
    ACCEPTED_REDIS_URL_IDS,
    ACCEPTED_REDIS_URLS,
    build_real_clients_and_pack_their_commands,
)

_BROKEN_URL = "redis://:pa55/word@redis.internal:6379/0"
_PASSWORD_PART = "pa55"
_REFUSAL = "REDIS_URL is not a Redis URL: ValueError"


@pytest.fixture
def broken_redis_url() -> Iterator[None]:
    with patch.object(settings, "REDIS_URL", _BROKEN_URL):
        yield


def _assert_refused_without_the_url(raised: pytest.ExceptionInfo[RuntimeError], log_text: str) -> None:
    assert str(raised.value) == _REFUSAL
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    assert _PASSWORD_PART not in log_text


@pytest.mark.usefixtures("broken_redis_url")
def test_a_url_that_is_no_redis_url_is_refused_by_its_type_name_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # when
    with caplog.at_level(logging.DEBUG), pytest.raises(RuntimeError) as raised:
        redis_from_url(settings.REDIS_URL)

    # then
    _assert_refused_without_the_url(raised, caplog.text)


@pytest.mark.usefixtures("broken_redis_url")
def test_the_session_store_refuses_to_start_on_a_url_that_is_no_redis_url(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    CookieManager._instance = None

    # when
    with caplog.at_level(logging.DEBUG), pytest.raises(RuntimeError) as raised:
        CookieManager()

    # then
    _assert_refused_without_the_url(raised, caplog.text)


def test_the_session_store_refuses_to_start_without_a_redis_url_instead_of_keeping_sessions_in_memory() -> (
    None
):
    # given
    CookieManager._instance = None

    # when
    with patch.object(settings, "REDIS_URL", ""), pytest.raises(RuntimeError) as raised:
        CookieManager()

    # then
    assert str(raised.value) == _REFUSAL
    assert raised.value.__context__ is None


def _crawl_jobs() -> object:
    return CrawlJobService().client


def _downloads() -> object:
    return DownloadStore().client


def _crawl_worker() -> object:
    return _ServiceLifespan()._build_crawl_worker()


def _recipes() -> object:
    with patch.object(recipe_store._RecipeClientHolder, "client", None):
        return recipe_store.recipe_redis()


@pytest.mark.parametrize(
    "build", [_crawl_jobs, _downloads, _crawl_worker, _recipes], ids=["crawl", "download", "worker", "recipe"]
)
@pytest.mark.usefixtures("broken_redis_url")
def test_every_redis_client_refuses_a_url_that_is_no_redis_url_by_its_type_name_only(
    build: Callable[[], object], caplog: pytest.LogCaptureFixture
) -> None:
    # when
    with caplog.at_level(logging.DEBUG), pytest.raises(RuntimeError) as raised:
        build()

    # then
    _assert_refused_without_the_url(raised, caplog.text)


@pytest.mark.usefixtures("broken_redis_url")
async def test_the_redis_readiness_probe_reports_a_url_that_is_no_redis_url_without_showing_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # when
    with caplog.at_level(logging.DEBUG):
        result = await probe_redis()

    # then
    assert result.status == "error"
    assert "RuntimeError" in caplog.text
    assert _PASSWORD_PART not in caplog.text


async def test_the_redis_readiness_probe_logs_only_the_type_of_a_failed_ping(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    client = redis.asyncio.Redis()

    async def failing_ping(**_kwargs: Any) -> bool:
        raise ConnectionError(f"lost {_BROKEN_URL}")

    # when
    with (
        caplog.at_level(logging.DEBUG),
        patch("src.api.readiness.redis_from_url", return_value=client),
        patch.object(client, "ping", new=failing_ping),
    ):
        result = await probe_redis()

    # then
    assert result.status == "error"
    assert "ConnectionError" in caplog.text
    assert _PASSWORD_PART not in caplog.text


@pytest.mark.parametrize(
    "redis_url",
    [
        "unix:///run/redis.sock?password=pa55word",
        "admin:pa55word@redis.internal:6379/0",
        "REDIS://:pa55word@redis.internal:6379/0",
        " redis://:pa55word@redis.internal:6379/0",
        "redis://:pa55/x9@redis.internal:6379/0",
    ],
    ids=["unix-socket", "no-scheme", "uppercase-scheme", "leading-space", "unencoded-slash-in-the-password"],
)
def test_a_url_without_the_redis_or_rediss_scheme_is_refused_by_its_type_name_only(
    redis_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    # when
    with caplog.at_level(logging.DEBUG), pytest.raises(RuntimeError) as raised:
        redis_from_url(redis_url)

    # then
    _assert_refused_without_the_url(raised, caplog.text)


@pytest.mark.parametrize(
    "redis_url",
    ["redis://:123/abc@redis:6379/0", "redis://:/abc@host:6379/0", "redis://us/er:pw@host"],
    ids=["slash-in-the-password-read-as-port", "password-starts-with-a-slash", "slash-in-the-user-name"],
)
def test_a_url_with_an_at_sign_after_the_network_location_is_refused_by_its_type_name_only(
    redis_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    # when
    with caplog.at_level(logging.DEBUG), pytest.raises(RuntimeError) as raised:
        redis_from_url(redis_url)

    # then
    assert str(raised.value) == _REFUSAL
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    for fragment in (":123", "123/", "/abc", "abc@", "us/er", ":pw"):
        assert fragment not in caplog.text


@pytest.mark.parametrize("redis_url", ACCEPTED_REDIS_URLS, ids=ACCEPTED_REDIS_URL_IDS)
def test_a_redis_or_rediss_url_makes_a_client_and_the_real_clients_take_it(redis_url: str) -> None:
    # when
    client = redis_from_url(redis_url)

    # then
    assert isinstance(client, redis.asyncio.Redis)
    build_real_clients_and_pack_their_commands(redis_url)


@pytest.mark.parametrize(
    "redis_url",
    [
        "redis://:pa55\udcffword@redis.internal:6379/0",
        "redis://",
        "redis://:pa55word@/0",
        "redis://redis.internal:6379/0?socket_timeout=-1",
        "redis://redis.internal:6379/0?password=pa55word",
    ],
    ids=["password-that-is-no-utf-8", "no-host", "password-and-no-host", "value-out-of-range", "refused-key"],
)
def test_a_url_the_rule_refuses_is_refused_by_its_type_name_only(
    redis_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    # when
    with caplog.at_level(logging.DEBUG), pytest.raises(RuntimeError) as raised:
        redis_from_url(redis_url)

    # then
    _assert_refused_without_the_url(raised, caplog.text)


@pytest.mark.parametrize(
    "redis_url",
    ["redis://user%3Asecret%40redis.internal:6379/0", "redis://:123/abc%40redis:6379/0"],
    ids=["encoded-colon-and-at-in-the-host", "encoded-at-in-the-path-and-no-host"],
)
def test_a_url_with_a_percent_encoded_separator_is_refused_by_its_type_name_only(
    redis_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    # when
    with caplog.at_level(logging.DEBUG), pytest.raises(RuntimeError) as raised:
        redis_from_url(redis_url)

    # then
    assert str(raised.value) == _REFUSAL
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    for fragment in ("secret", "user", "123/abc"):
        assert fragment not in str(raised.value)
        assert fragment not in caplog.text
