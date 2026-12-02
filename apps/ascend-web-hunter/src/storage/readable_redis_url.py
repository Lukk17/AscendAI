"""The REDIS_URL values both redis-py and the rate limiter read as Redis over TCP."""

import codecs
import re
from typing import Final
from urllib.parse import SplitResult, parse_qsl, unquote, urlsplit

import redis
import redis.asyncio
from redis.asyncio.connection import parse_url
from redis.connection import URL_QUERY_ARGUMENT_PARSERS

REDIS_URL_PREFIXES: Final[tuple[str, ...]] = ("redis://", "rediss://")
UNREADABLE_REDIS_URL_REFUSAL: Final[str] = (
    "REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, "
    "percent-encode reserved characters in the password"
)
MISSING_REDIS_URL_REFUSAL: Final[str] = "REDIS_URL is required, ascend-web-hunter needs Redis"
READABLE_QUERY_KEYS: Final[frozenset[str]] = frozenset(URL_QUERY_ARGUMENT_PARSERS) | {"username", "password"}
_USER_INFO_SEPARATOR: Final[str] = "@"
_PERCENT: Final[str] = "%"
_IPV6_LITERAL_START: Final[str] = "["
_IPV6_ZONE: Final[re.Pattern[str]] = re.compile(r"[0-9A-Fa-f:.]+%25[A-Za-z0-9._~-]+")
_DEFAULT_ENCODING: Final[str] = "utf-8"


def require_readable_redis_url(url: str) -> None:
    """Refuse *url* unless it is a redis:// or rediss:// URL redis-py reads whole, naming no part of it.

    Raises:
        ValueError: on an empty value, another prefix, or a value redis-py or the rate limiter cannot use.
    """
    if not url:
        raise ValueError(MISSING_REDIS_URL_REFUSAL)
    if not url.startswith(REDIS_URL_PREFIXES):
        raise ValueError(UNREADABLE_REDIS_URL_REFUSAL)
    try:
        parts = urlsplit(url)
        query_keys = {key for key, _ in parse_qsl(parts.query, keep_blank_values=True)}
        names_the_host_of_its_port = bool(parts.hostname) or parts.port is None
        options = parse_url(url)
        redis.ConnectionPool.from_url(url)
        redis.asyncio.ConnectionPool.from_url(url)
        codecs.lookup(str(options.get("encoding", _DEFAULT_ENCODING)))
    except Exception:
        raise ValueError(UNREADABLE_REDIS_URL_REFUSAL) from None
    if not names_the_host_of_its_port or not query_keys <= READABLE_QUERY_KEYS or _hides_a_separator(parts):
        raise ValueError(UNREADABLE_REDIS_URL_REFUSAL)


def _hides_a_separator(parts: SplitResult) -> bool:
    return (
        _USER_INFO_SEPARATOR in parts.query
        or _USER_INFO_SEPARATOR in unquote(parts.path + parts.fragment)
        or _percent_outside_an_ipv6_zone(parts)
    )


def _percent_outside_an_ipv6_zone(parts: SplitResult) -> bool:
    host = parts.hostname or ""
    if _PERCENT not in host:
        return False
    bracketed = parts.netloc.rpartition(_USER_INFO_SEPARATOR)[2].startswith(_IPV6_LITERAL_START)

    return not (bracketed and _IPV6_ZONE.fullmatch(host))
