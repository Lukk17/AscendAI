import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from functools import cache
from typing import Final

import httpx
from ascend_python_common.readiness import ProbeResult
from botocore.exceptions import BotoCoreError, ClientError

from src.circuit_breaker.breaker import BreakerState, searxng_breaker
from src.config.config import settings
from src.download import scanner
from src.storage.object_store import ObjectStore, build_probe_client
from src.storage.redis_url import redis_from_url

logger = logging.getLogger(__name__)

ADVISORY_PROBE_CACHE_SECONDS: Final[float] = 5.0


class AdvisoryProbeCache:
    """The last result of each advisory probe, answered again for ``ADVISORY_PROBE_CACHE_SECONDS``."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._results: dict[str, tuple[float, ProbeResult]] = {}

    async def result(self, name: str, probe: Callable[[], Awaitable[ProbeResult]]) -> ProbeResult:
        now = self._clock()
        cached = self._results.get(name)
        if cached is not None and now - cached[0] < ADVISORY_PROBE_CACHE_SECONDS:
            return cached[1]
        result = await probe()
        self._results[name] = (now, result)
        return result

    def clear(self) -> None:
        self._results.clear()


advisory_cache = AdvisoryProbeCache()


async def probe_redis() -> ProbeResult:
    if not settings.REDIS_URL:
        return ProbeResult(status="skipped")
    try:
        client = redis_from_url(settings.REDIS_URL)
    except RuntimeError as exc:
        logger.warning("/ready: redis probe failed: %s", type(exc).__name__)
        return ProbeResult(status="error")
    try:
        await client.ping()
        return ProbeResult(status="ok")
    except Exception as exc:
        logger.warning("/ready: redis probe failed: %s", type(exc).__name__)
        return ProbeResult(status="error")
    finally:
        with contextlib.suppress(Exception):
            await client.aclose()


async def probe_searxng() -> ProbeResult:
    try:
        async with httpx.AsyncClient(timeout=settings.READINESS_PROBE_TIMEOUT_SECONDS) as client:
            response = await client.get(
                f"{settings.SEARXNG_BASE_URL.rstrip('/')}/search",
                params={"q": "ping", "format": "html"},
            )
            return ProbeResult(status="ok") if response.status_code == 200 else ProbeResult(status="error")
    except Exception as exc:
        logger.warning("/ready: searxng probe failed: %s", exc)
        return ProbeResult(status="error")


def _breaker_result(breaker_state: BreakerState) -> ProbeResult:
    if breaker_state is BreakerState.OPEN:
        return ProbeResult(status="degraded", details={"breaker": "open"})
    if breaker_state is BreakerState.HALF_OPEN:
        return ProbeResult(status="degraded", details={"breaker": "half_open"})
    return ProbeResult(status="ok", details={"breaker": "closed"})


def probe_searxng_breaker() -> ProbeResult:
    return _breaker_result(searxng_breaker.state)


@cache
def _probe_object_store() -> ObjectStore:
    return ObjectStore(client=build_probe_client())


async def probe_object_store() -> ProbeResult:
    buckets = (settings.DOWNLOAD_S3_BUCKET, settings.DOWNLOAD_KEPT_S3_BUCKET)
    store = _probe_object_store()
    try:
        for bucket in buckets:
            await store.head_bucket(bucket)
    except (BotoCoreError, ClientError) as exc:
        logger.warning("/ready: object_store probe failed: %s", type(exc).__name__)
        return ProbeResult(status="error")
    return ProbeResult(status="ok")


async def probe_download_scanner() -> ProbeResult:
    try:
        async with asyncio.timeout(settings.READINESS_PROBE_TIMEOUT_SECONDS):
            answered = await scanner.answers_ping()
    except (TimeoutError, OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError) as exc:
        logger.warning("/ready: download_scanner probe failed: %s", type(exc).__name__)
        return ProbeResult(status="error")
    return ProbeResult(status="ok") if answered else ProbeResult(status="error")
