"""Per-domain tier memory in Redis.

Key ``tier_memory:{registrable_domain}``, value the tier name that last
returned accepted content, TTL ``TIER_MEMORY_TTL_SECONDS``. Every recorded
success overwrites the remembered tier, whichever end of the ladder it is on.
A name outside the ladder is never stored. A Redis failure is logged and
answered with ``None`` (get) or dropped (record): the read climbs the full
ladder instead of failing.
"""

import logging

from src.config.config import settings
from src.observability.metrics import REDIS_OPS_TOTAL
from src.reader.cloudflare.cookie_manager import cookie_manager

logger = logging.getLogger(__name__)

_KEY_PREFIX = "tier_memory:"


def _key(url: str) -> str:
    return f"{_KEY_PREFIX}{cookie_manager.registrable_domain(url)}"


def _is_ladder_tier(tier: str) -> bool:
    """True when *tier* names a rung of the ladder.

    Deferred import: `web_reader` imports this module, so a top-level import
    would cycle back into it.
    """
    from src.reader.web_reader import TIER_ORDER

    return tier in TIER_ORDER


async def get(url: str) -> str | None:
    """Return the remembered tier for the registrable domain of *url*, or None."""
    key = _key(url)
    try:
        raw = await cookie_manager.redis_client.get(key)
    except Exception as exc:
        REDIS_OPS_TOTAL.labels(op="get", result="error").inc()
        logger.warning("[tier_memory] failed to load tier memory from Redis: %s", type(exc).__name__)

        return None

    if raw is None:
        REDIS_OPS_TOTAL.labels(op="get", result="miss").inc()

        return None

    REDIS_OPS_TOTAL.labels(op="get", result="hit").inc()
    if isinstance(raw, bytes):
        return raw.decode("utf-8")

    value: str = raw

    return value


async def record(url: str, tier: str) -> None:
    """Remember *tier* for the registrable domain of *url*, replacing any remembered tier."""
    if not _is_ladder_tier(tier):
        return

    key = _key(url)

    try:
        await cookie_manager.redis_client.set(key, tier, ex=settings.TIER_MEMORY_TTL_SECONDS)
        REDIS_OPS_TOTAL.labels(op="set", result="success").inc()
    except Exception as exc:
        REDIS_OPS_TOTAL.labels(op="set", result="error").inc()
        logger.warning("[tier_memory] failed to save tier memory to Redis: %s", type(exc).__name__)
