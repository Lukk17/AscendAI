"""The REDIS_URL values both redis-py and the rate limiter read as Redis over TCP."""

from typing import Final
from urllib.parse import urlsplit

from redis.asyncio.connection import parse_url

REDIS_URL_PREFIXES: Final[tuple[str, ...]] = ("redis://", "rediss://")
UNREADABLE_REDIS_URL_REFUSAL: Final[str] = (
    "REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, "
    "percent-encode reserved characters in the password"
)
_USER_INFO_SEPARATOR: Final[str] = "@"


def require_readable_redis_url(url: str) -> None:
    """Refuse *url* unless it is a redis:// or rediss:// URL redis-py reads whole, naming no part of it.

    Raises:
        ValueError: on another prefix, a value redis-py refuses, or an @ after the host, with a fixed message.
    """
    if not url.startswith(REDIS_URL_PREFIXES):
        raise ValueError(UNREADABLE_REDIS_URL_REFUSAL)
    try:
        parse_url(url)
        parts = urlsplit(url)
        _ = parts.port
    except Exception:
        raise ValueError(UNREADABLE_REDIS_URL_REFUSAL) from None
    if _USER_INFO_SEPARATOR in parts.path + parts.query + parts.fragment:
        raise ValueError(UNREADABLE_REDIS_URL_REFUSAL)
