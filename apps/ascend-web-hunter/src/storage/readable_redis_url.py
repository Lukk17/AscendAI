"""The REDIS_URL values both redis-py and the rate limiter read as Redis over TCP."""

import re
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Final
from urllib.parse import SplitResult, parse_qsl, unquote, urlsplit

import redis
import redis.asyncio
from redis.asyncio.connection import parse_url

REDIS_URL_PREFIXES: Final[tuple[str, ...]] = ("redis://", "rediss://")
UNREADABLE_REDIS_URL_REFUSAL: Final[str] = (
    "REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, "
    "percent-encode reserved characters in the password"
)
MISSING_REDIS_URL_REFUSAL: Final[str] = "REDIS_URL is required, ascend-web-hunter needs Redis"
PLAIN_QUERY_KEYS: Final[frozenset[str]] = frozenset(
    {
        "socket_timeout",
        "socket_connect_timeout",
        "socket_keepalive",
        "health_check_interval",
        "max_connections",
        "retry_on_timeout",
        "client_name",
    }
)
TLS_QUERY_KEYS: Final[frozenset[str]] = PLAIN_QUERY_KEYS | frozenset(
    {
        "ssl_cert_reqs",
        "ssl_ca_certs",
        "ssl_ca_path",
        "ssl_certfile",
        "ssl_keyfile",
        "ssl_password",
        "ssl_check_hostname",
    }
)
LONGEST_SECONDS: Final[int] = 86_400
_TLS_SCHEME: Final[str] = "rediss"
_ALLOWED_QUERY_KEYS: Final[Mapping[str, frozenset[str]]] = MappingProxyType(
    {"redis": PLAIN_QUERY_KEYS, _TLS_SCHEME: TLS_QUERY_KEYS}
)
_KEYS_THAT_NEED_A_CERTIFICATE: Final[frozenset[str]] = frozenset({"ssl_keyfile", "ssl_password"})
_CERTIFICATE_KEY: Final[str] = "ssl_certfile"
_TEXT_SENT_TO_REDIS: Final[tuple[str, ...]] = ("username", "password", "client_name", "ssl_password")
_TEXT_ENCODING: Final[str] = "utf-8"
_FLAG_TEXTS: Final[frozenset[str]] = frozenset({"true", "false", "yes", "no", "1", "0"})
_CERTIFICATE_REQUIREMENTS: Final[frozenset[str]] = frozenset({"none", "optional", "required"})
_DECIMAL: Final[re.Pattern[str]] = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_WHOLE_NUMBER: Final[re.Pattern[str]] = re.compile(r"[0-9]+")
_CLIENT_NAME: Final[re.Pattern[str]] = re.compile(r"[!-~]+")
_USER_INFO_SEPARATOR: Final[str] = "@"
_PERCENT: Final[str] = "%"
_IPV6_LITERAL_START: Final[str] = "["
_IPV6_ZONE: Final[re.Pattern[str]] = re.compile(r"[0-9A-Fa-f:.]+%25[A-Za-z0-9._~-]+")
_DATABASE_PATH: Final[re.Pattern[str]] = re.compile(r"/?|/[0-9]{1,5}")
_REWRITTEN_BY_THE_RATE_LIMITER: Final[str] = "redis+unix"


def require_readable_redis_url(url: str) -> None:
    """Refuse *url* unless it is a redis:// or rediss:// URL redis-py reads whole, naming no part of it.

    Raises:
        ValueError: on an empty value, another prefix, or a value redis-py or the rate limiter cannot use.
    """
    if not url:
        raise ValueError(MISSING_REDIS_URL_REFUSAL)
    if not url.startswith(REDIS_URL_PREFIXES) or _REWRITTEN_BY_THE_RATE_LIMITER in url:
        raise ValueError(UNREADABLE_REDIS_URL_REFUSAL)
    try:
        readable = _is_readable(url)
    except Exception:
        readable = False
    if not readable:
        raise ValueError(UNREADABLE_REDIS_URL_REFUSAL)


def _is_readable(url: str) -> bool:
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    options = parse_url(url)
    for name in _TEXT_SENT_TO_REDIS:
        str(options.get(name, "")).encode(_TEXT_ENCODING)
    _build_unconnected_connection(redis.ConnectionPool.from_url(url))
    _build_unconnected_connection(redis.asyncio.ConnectionPool.from_url(url))

    return (
        bool(parts.hostname)
        and parts.port != 0
        and _is_database_path(parts.path)
        and _is_usable_query(parts.scheme, query)
        and not _hides_a_separator(parts)
    )


def _is_database_path(path: str) -> bool:
    return bool(_DATABASE_PATH.fullmatch(path))


def _build_unconnected_connection(pool: redis.ConnectionPool | redis.asyncio.ConnectionPool) -> None:
    pool.connection_class(**pool.connection_kwargs)


def _is_usable_query(scheme: str, query: list[tuple[str, str]]) -> bool:
    texts = {key: unquote(value) for key, value in query}
    if len(texts) != len(query) or not texts.keys() <= _ALLOWED_QUERY_KEYS[scheme]:
        return False
    if _KEYS_THAT_NEED_A_CERTIFICATE & texts.keys() and _CERTIFICATE_KEY not in texts:
        return False

    return all(_VALUE_RULES[key](text) for key, text in texts.items())


def _is_positive_seconds(text: str) -> bool:
    return bool(_DECIMAL.fullmatch(text)) and 0 < float(text) <= LONGEST_SECONDS


def _is_interval_seconds(text: str) -> bool:
    return bool(_WHOLE_NUMBER.fullmatch(text)) and int(text) <= LONGEST_SECONDS


def _is_pool_size(text: str) -> bool:
    return bool(_WHOLE_NUMBER.fullmatch(text)) and int(text) >= 1


def _is_flag(text: str) -> bool:
    return text.isascii() and text.lower() in _FLAG_TEXTS


def _is_client_name(text: str) -> bool:
    return bool(_CLIENT_NAME.fullmatch(text))


def _is_certificate_requirement(text: str) -> bool:
    return text in _CERTIFICATE_REQUIREMENTS


def _is_file_name(text: str) -> bool:
    return bool(text) and text.isprintable()


def _is_present(text: str) -> bool:
    return bool(text)


_VALUE_RULES: Final[Mapping[str, Callable[[str], bool]]] = MappingProxyType(
    {
        "socket_timeout": _is_positive_seconds,
        "socket_connect_timeout": _is_positive_seconds,
        "health_check_interval": _is_interval_seconds,
        "max_connections": _is_pool_size,
        "socket_keepalive": _is_flag,
        "retry_on_timeout": _is_flag,
        "ssl_check_hostname": _is_flag,
        "client_name": _is_client_name,
        "ssl_cert_reqs": _is_certificate_requirement,
        "ssl_ca_certs": _is_file_name,
        "ssl_ca_path": _is_file_name,
        "ssl_certfile": _is_file_name,
        "ssl_keyfile": _is_file_name,
        "ssl_password": _is_present,
    }
)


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
