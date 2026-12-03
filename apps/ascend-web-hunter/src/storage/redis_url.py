import redis.asyncio as redis
from pydantic import SecretStr

from src.storage.readable_redis_url import require_readable_redis_url


def redis_from_url(url: SecretStr, *, health_check_interval: int = 0) -> redis.Redis:
    """A Redis client for *url* that answers text, pinging an idle connection after *health_check_interval*
    seconds when it is above 0 and the URL sets none.

    Raises:
        RuntimeError: when *url* is no Redis URL redis-py reads whole, naming only the failure type.
    """
    try:
        address = url.get_secret_value()
        require_readable_redis_url(address)
        return redis.Redis.from_url(
            address, decode_responses=True, health_check_interval=health_check_interval
        )
    except Exception as e:
        failure = type(e).__name__
    raise RuntimeError(f"REDIS_URL is not a Redis URL: {failure}")
