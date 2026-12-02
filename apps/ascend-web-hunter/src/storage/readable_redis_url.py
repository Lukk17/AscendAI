"""The REDIS_URL values both redis-py and the rate limiter read as Redis over TCP."""

import codecs
import contextlib
import inspect
import re
import types
from collections.abc import Iterable
from enum import Enum, auto
from typing import Final, Union, get_args, get_origin, get_type_hints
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
URL_PART_QUERY_KEYS: Final[frozenset[str]] = frozenset({"host", "port", "path", "db"})
EXCEPTION_CLASS_QUERY_KEYS: Final[frozenset[str]] = frozenset({"retry_on_error"})
_UNION_ORIGINS: Final = (Union, types.UnionType)
_UNRESOLVED_HINT_ERRORS: Final = (NameError, TypeError, AttributeError, SyntaxError)
_NAMED_PARAMETER_KINDS: Final = (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
_USER_INFO_SEPARATOR: Final[str] = "@"
_PERCENT: Final[str] = "%"
_IPV6_LITERAL_START: Final[str] = "["
_IPV6_ZONE: Final[re.Pattern[str]] = re.compile(r"[0-9A-Fa-f:.]+%25[A-Za-z0-9._~-]+")
_DEFAULT_ENCODING: Final[str] = "utf-8"
_DEFAULT_ENCODING_ERRORS: Final[str] = "strict"
_UNDECODABLE_BYTES: Final[bytes] = b"\xff"
_CLIENT_NAME: Final[re.Pattern[str]] = re.compile(r"[!-~]*")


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
        _build_unconnected_connection(sync_pool)
        _build_unconnected_connection(async_pool)
        codecs.lookup(str(options.get("encoding", _DEFAULT_ENCODING)))
        _require_decoding_error_handler(str(options.get("encoding_errors", _DEFAULT_ENCODING_ERRORS)))
        readable_keys = readable_query_keys(sync_pool.connection_class, async_pool.connection_class)
    except Exception:
        raise ValueError(UNREADABLE_REDIS_URL_REFUSAL) from None
    if (
        not names_the_host_of_its_port
        or not query_keys <= readable_keys
        or not _CLIENT_NAME.fullmatch(str(options.get("client_name", "")))
        or _hides_a_separator(parts)
    ):
        raise ValueError(UNREADABLE_REDIS_URL_REFUSAL)


def readable_query_keys(sync_class: type, async_class: type) -> frozenset[str]:
    """The query keys a URL may hold for the two connection classes of its scheme.

    A key redis-py parses is readable, and so is a key both classes take as a str. A key that names the host,
    the port, the socket path or the database is never readable, and neither is a key that needs exception
    classes.
    """
    sync_annotations = _keyword_annotations(sync_class)
    async_annotations = _keyword_annotations(async_class)
    shared = sync_annotations.keys() & async_annotations.keys()
    text_keys = {key for key in shared if _takes_text((sync_annotations[key], async_annotations[key]))}

    return (PARSED_QUERY_KEYS | text_keys) - URL_PART_QUERY_KEYS - EXCEPTION_CLASS_QUERY_KEYS


def _build_unconnected_connection(pool: redis.ConnectionPool | redis.asyncio.ConnectionPool) -> None:
    pool.connection_class(**pool.connection_kwargs)


def _require_decoding_error_handler(name: str) -> None:
    handler = codecs.lookup_error(name)
    with contextlib.suppress(UnicodeDecodeError):
        handler(UnicodeDecodeError(_DEFAULT_ENCODING, _UNDECODABLE_BYTES, 0, len(_UNDECODABLE_BYTES), name))


class _Hint(Enum):
    ABSENT = auto()
    UNRESOLVED = auto()


def _keyword_annotations(connection_class: type) -> dict[str, object]:
    """Each keyword argument *connection_class* takes, mapped to its resolved annotation."""
    annotations: dict[str, object] = {}
    for owner in _owners_reached(connection_class):
        hints = _resolved_hints(owner)
        for parameter in inspect.signature(owner).parameters.values():
            if parameter.kind in _NAMED_PARAMETER_KINDS:
                annotations.setdefault(
                    parameter.name,
                    _Hint.UNRESOLVED if hints is None else hints.get(parameter.name, _Hint.ABSENT),
                )

    return annotations


def _owners_reached(connection_class: type) -> tuple[type, ...]:
    owners = connection_class.__mro__
    passes_keywords_on = [
        _takes_any_keyword(inspect.signature(owner).parameters.values()) for owner in owners
    ]

    return owners[: passes_keywords_on.index(False) + 1]


def _resolved_hints(owner: type) -> dict[str, object] | None:
    try:
        return get_type_hints(inspect.getattr_static(owner, "__init__"))
    except _UNRESOLVED_HINT_ERRORS:
        return None


def _takes_text(annotations: tuple[object, object]) -> bool:
    if _Hint.UNRESOLVED in annotations:
        return False
    declared = [annotation for annotation in annotations if annotation is not _Hint.ABSENT]

    return bool(declared) and all(_admits_str(annotation) for annotation in declared)


def _admits_str(annotation: object) -> bool:
    return annotation is str or (get_origin(annotation) in _UNION_ORIGINS and str in get_args(annotation))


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
