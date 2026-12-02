import redis.asyncio as redis


def redis_from_url(url: str) -> redis.Redis:
    """A Redis client for *url* that answers text.

    Raises:
        RuntimeError: when *url* is no Redis URL, naming only the type of the parse failure.
    """
    try:
        return redis.Redis.from_url(url, decode_responses=True)
    except Exception as e:
        raise RuntimeError(f"REDIS_URL is not a Redis URL: {type(e).__name__}") from None
