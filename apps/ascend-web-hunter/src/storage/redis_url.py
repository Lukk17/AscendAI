import redis.asyncio as redis

from src.storage.redis_scheme import require_redis_scheme


def redis_from_url(url: str) -> redis.Redis:
    """A Redis client for *url* that answers text.

    Raises:
        RuntimeError: when *url* is no Redis URL or has another scheme, naming only the failure type.
    """
    try:
        require_redis_scheme(url)
        return redis.Redis.from_url(url, decode_responses=True)
    except Exception as e:
        raise RuntimeError(f"REDIS_URL is not a Redis URL: {type(e).__name__}") from None
