"""The REDIS_URL values both redis-py and the rate limiter read as Redis over TCP."""

from typing import Final
from urllib.parse import urlsplit

from redis.asyncio.connection import parse_url

REDIS_URL_PREFIXES: Final[tuple[str, ...]] = ("redis://", "rediss://")
SCHEME_REFUSAL: Final[str] = "REDIS_URL must use the scheme redis or rediss"


def require_redis_scheme(url: str) -> None:
    """Refuse *url* unless it starts with redis:// or rediss:// and redis-py reads it, naming no part of it.

    Raises:
        ValueError: when *url* has another prefix or redis-py refuses it, with a fixed message.
    """
    if not url.startswith(REDIS_URL_PREFIXES):
        raise ValueError(SCHEME_REFUSAL)
    try:
        parse_url(url)
        _ = urlsplit(url).port
    except Exception:
        raise ValueError(SCHEME_REFUSAL) from None
