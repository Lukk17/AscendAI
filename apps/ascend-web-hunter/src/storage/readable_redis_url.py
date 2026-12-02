"""The REDIS_URL values both redis-py and the rate limiter read as Redis over TCP."""

import codecs
import inspect
import re
from collections.abc import Iterable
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
PARSED_QUERY_KEYS: Final[frozenset[str]] = frozenset(URL_QUERY_ARGUMENT_PARSERS)
_NAMED_PARAMETER_KINDS: Final = (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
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
        sync_pool = redis.ConnectionPool.from_url(url)
        async_pool = redis.asyncio.ConnectionPool.from_url(url)
        codecs.lookup(str(options.get("encoding", _DEFAULT_ENCODING)))
        readable_keys = PARSED_QUERY_KEYS | (
            _keyword_parameters(sync_pool.connection_class) & _keyword_parameters(async_pool.connection_class)
        )
    except Exception:
        raise ValueError(UNREADABLE_REDIS_URL_REFUSAL) from None
    if not names_the_host_of_its_port or not query_keys <= readable_keys or _hides_a_separator(parts):
        raise ValueError(UNREADABLE_REDIS_URL_REFUSAL)


def _keyword_parameters(connection_class: type) -> frozenset[str]:
    """The keyword arguments *connection_class* takes, following ``**kwargs`` up its bases."""
    signatures = [inspect.signature(owner).parameters.values() for owner in connection_class.__mro__]
    passes_keywords_on = [_takes_any_keyword(parameters) for parameters in signatures]
    reached = signatures[: passes_keywords_on.index(False) + 1]

    return frozenset(p.name for parameters in reached for p in parameters if p.kind in _NAMED_PARAMETER_KINDS)


def _takes_any_keyword(parameters: Iterable[inspect.Parameter]) -> bool:
    return any(parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters)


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
