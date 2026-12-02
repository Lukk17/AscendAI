"""The schemes a REDIS_URL may use, the ones both redis-py and the rate limiter read as Redis over TCP."""

from typing import Final
from urllib.parse import urlsplit

REDIS_URL_SCHEMES: Final[frozenset[str]] = frozenset({"redis", "rediss"})
SCHEME_REFUSAL: Final[str] = "REDIS_URL must use the scheme redis or rediss"


def require_redis_scheme(url: str) -> None:
    """Refuse *url* unless its scheme is redis or rediss, naming no part of it.

    Raises:
        ValueError: when *url* does not parse or its scheme is another one, with a fixed message.
    """
    try:
        scheme = urlsplit(url).scheme
    except ValueError:
        raise ValueError(SCHEME_REFUSAL) from None
    if scheme not in REDIS_URL_SCHEMES:
        raise ValueError(SCHEME_REFUSAL)
