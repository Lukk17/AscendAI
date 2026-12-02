import redis.asyncio as redis

from src.storage.readable_redis_url import require_readable_redis_url


def redis_from_url(url: str) -> redis.Redis:
    """A Redis client for *url* that answers text.

    Raises:
        RuntimeError: when *url* is no Redis URL redis-py reads whole, naming only the failure type.
    """
    try:
        require_readable_redis_url(url)
        return redis.Redis.from_url(url, decode_responses=True)
    except Exception as e:
        failure = type(e).__name__
    raise RuntimeError(f"REDIS_URL is not a Redis URL: {failure}")
