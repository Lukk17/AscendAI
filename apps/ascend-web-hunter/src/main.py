import asyncio
import logging
from functools import partial
from typing import TYPE_CHECKING

import uvicorn
from ascend_python_common.app import ServiceDefinition, create_service_app
from ascend_python_common.errors import McpRefusalMiddleware
from ascend_python_common.rate_limit import McpRateLimitMiddleware
from fastapi import APIRouter

from src.api import readiness as readiness_module
from src.api.exception_handlers import error_registry
from src.api.mcp.mcp_server import mcp, register_download_tools
from src.api.mcp.mcp_server import search_client as mcp_search_client
from src.api.rest.blocklist_endpoints import blocklist_router
from src.api.rest.crawl_endpoints import crawl_router
from src.api.rest.download_endpoints import DOWNLOAD_RATE_LIMIT_SCOPE, download_router, limiter
from src.api.rest.rest_endpoints import rest_router, rest_router_v2, rest_session_router
from src.api.rest.rest_endpoints import search_client as rest_search_client
from src.config.blocklist_loader import blocklist_loader
from src.config.config import settings
from src.config.service_version import SERVICE_DISTRIBUTION
from src.config.startup_banner import build_service_banner
from src.crawl.worker import Worker
from src.download.startup import DownloadModule
from src.observability.safe_address import exception_text_for_log
from src.reader.browser_guard import browser_tunnel
from src.reader.cache_purge import READ_CACHE_PURGE_HEALTH_CHECK_SECONDS, run_subscriber
from src.reader.document_router import close_document_router
from src.reader.novnc.flow_registry import novnc_flow_registry
from src.reader.web_reader import clear_all_caches, purge_domain_everywhere
from src.runtime.browser_pool import browser_pool
from src.storage.redis_url import redis_from_url

if TYPE_CHECKING:
    import redis.asyncio as redis
    from ascend_python_common.readiness import ProbeCallable, ProbeResult
    from fastapi import FastAPI

logger = logging.getLogger("uvicorn")
_TRAFILATURA_NO_TEXT_MESSAGE = "discarding data: %s"


class _TrafilaturaNoTextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return record.msg != _TRAFILATURA_NO_TEXT_MESSAGE


logging.getLogger("trafilatura.core").addFilter(_TrafilaturaNoTextFilter())

REST_ROUTERS = (rest_router, rest_router_v2, rest_session_router, blocklist_router, crawl_router)


def rest_routers() -> tuple[APIRouter, ...]:
    """The REST routers of this process: the download routes only while ``web-download`` is on."""
    if settings.downloads_enabled:
        return (*REST_ROUTERS, download_router)
    return REST_ROUTERS


def tool_rate_limits() -> dict[str, str]:
    return {DOWNLOAD_RATE_LIMIT_SCOPE: settings.RATE_LIMIT_DOWNLOAD}


async def _novnc_sweep_loop() -> None:
    """Periodically reclaim expired local flows. A failing sweep is logged
    and the loop continues: the sweeper must never raise out of itself."""
    while True:
        await asyncio.sleep(settings.NOVNC_FLOW_SWEEP_INTERVAL_SECONDS)
        try:
            await novnc_flow_registry.sweep()
        except Exception as exc:
            logger.warning("shutdown: NoVNC sweep failed: %s", exception_text_for_log(exc))


class _ProcessPurgeReader:
    """PurgeReader over every live WebReader of this process."""

    @staticmethod
    def clear_cache() -> int:
        return clear_all_caches()

    @staticmethod
    def clear_cache_for_domain(domain: str) -> int:
        return purge_domain_everywhere(domain)


class _ServiceLifespan:
    def __init__(self) -> None:
        self._novnc_sweeper: asyncio.Task[None] | None = None
        self._purge_subscriber: asyncio.Task[None] | None = None
        self._purge_stop = asyncio.Event()
        self._crawl_stop = asyncio.Event()
        self._crawl_tasks: list[asyncio.Task[None]] = []
        self._crawl_redis: redis.Redis | None = None
        self._purge_redis: redis.Redis | None = None
        self._result_expiry: asyncio.Task[None] | None = None
        self._downloads = DownloadModule()

    def _build_crawl_worker(self) -> Worker:
        self._crawl_redis = redis_from_url(settings.REDIS_URL)
        return Worker(self._crawl_redis)

    async def _start_result_expiry(self, worker: Worker) -> None:
        self._result_expiry = asyncio.create_task(worker.apply_result_expiry())
        await asyncio.wait({self._result_expiry}, timeout=settings.STARTUP_PROBE_TIMEOUT_SECONDS)

    async def __aenter__(self) -> None:
        if blocklist_loader.state is None:
            logger.critical("Startup Warning: Blocklist was not loaded")
            raise RuntimeError("Blocklist was not loaded before startup")
        rule_count = blocklist_loader.state.rule_count
        logger.info("Blocklist ready: %s rules from %s", rule_count, blocklist_loader.blocklist_path)
        if not settings.BROWSER_SANDBOX_ENABLED:
            logger.warning(
                "BROWSER_SANDBOX_ENABLED is false: Chromium runs without its sandbox, so a page that "
                "exploits a browser bug can read every file of the service user, the secret files included"
            )
        await browser_tunnel.start()
        await self._downloads.start()
        await browser_pool.start()
        self._novnc_sweeper = asyncio.create_task(_novnc_sweep_loop())
        self._purge_stop = asyncio.Event()
        self._purge_redis = purge_redis = redis_from_url(
            settings.REDIS_URL, health_check_interval=READ_CACHE_PURGE_HEALTH_CHECK_SECONDS
        )
        self._purge_subscriber = asyncio.create_task(
            run_subscriber(_ProcessPurgeReader(), lambda: purge_redis, self._purge_stop)
        )
        worker = self._build_crawl_worker()
        await self._start_result_expiry(worker)
        self._crawl_stop = asyncio.Event()
        self._crawl_tasks = [
            asyncio.create_task(worker.run_forever(self._crawl_stop))
            for _ in range(settings.CRAWL_WORKER_CONCURRENCY)
        ]

    async def _stop_purge_subscriber(self) -> None:
        if self._purge_subscriber is not None:
            self._purge_stop.set()
            self._purge_subscriber.cancel()
            await asyncio.gather(self._purge_subscriber, return_exceptions=True)
            self._purge_subscriber = None
        if self._purge_redis is not None:
            try:
                await self._purge_redis.aclose()
            except Exception as exc:
                logger.warning("shutdown: failed to close read cache purge Redis: %s", type(exc).__name__)
            finally:
                self._purge_redis = None

    async def __aexit__(self, *exc_info: object) -> None:
        await self._downloads.stop()
        if self._crawl_tasks:
            self._crawl_stop.set()
            for task in self._crawl_tasks:
                task.cancel()
            await asyncio.gather(*self._crawl_tasks, return_exceptions=True)
            self._crawl_tasks = []
        if self._result_expiry is not None:
            self._result_expiry.cancel()
            await asyncio.gather(self._result_expiry, return_exceptions=True)
            self._result_expiry = None
        if self._crawl_redis is not None:
            try:
                await self._crawl_redis.aclose()
            except Exception as exc:
                logger.warning("shutdown: failed to close crawl Redis: %s", type(exc).__name__)
            finally:
                self._crawl_redis = None
        await self._stop_purge_subscriber()
        if self._novnc_sweeper is not None:
            self._novnc_sweeper.cancel()
            await asyncio.gather(self._novnc_sweeper, return_exceptions=True)
            self._novnc_sweeper = None
        try:
            await novnc_flow_registry.shutdown()
        except Exception as exc:
            logger.warning("shutdown: failed to stop NoVNC flows: %s", exception_text_for_log(exc))
        try:
            await browser_pool.stop()
        except Exception as exc:
            logger.warning("shutdown: failed to stop browser pool: %s", exc)
        try:
            await browser_tunnel.stop()
        except Exception as exc:
            logger.warning("shutdown: failed to stop browser tunnel: %s", exc)
        await self._close_outbound_clients()

    @staticmethod
    async def _close_outbound_clients() -> None:
        try:
            await rest_search_client.aclose()
        except Exception as exc:
            logger.warning("shutdown: failed to close REST SearxngClient: %s", exc)
        try:
            await mcp_search_client.aclose()
        except Exception as exc:
            logger.warning("shutdown: failed to close MCP SearxngClient: %s", exc)
        try:
            await close_document_router()
        except Exception as exc:
            logger.warning("shutdown: failed to close the document router: %s", exc)


def service_lifespan() -> _ServiceLifespan:
    return _ServiceLifespan()


async def _redis_probe() -> "ProbeResult":
    return await readiness_module.probe_redis()


async def _searxng_probe() -> "ProbeResult":
    return await readiness_module.probe_searxng()


def _searxng_breaker_probe() -> "ProbeResult":
    return readiness_module.probe_searxng_breaker()


async def _object_store_probe() -> "ProbeResult":
    return await readiness_module.advisory_cache.result("object_store", readiness_module.probe_object_store)


async def _download_scanner_probe() -> "ProbeResult":
    return await readiness_module.advisory_cache.result(
        "download_scanner", readiness_module.probe_download_scanner
    )


def advisory_probes() -> dict[str, "ProbeCallable"]:
    """The probes ``/ready`` shows under ``advisory``, none while ``web-download`` is off."""
    if not settings.downloads_enabled:
        return {}
    probes: dict[str, ProbeCallable] = {"object_store": _object_store_probe}
    if settings.DOWNLOAD_SCAN_MODE == "clamav":
        probes["download_scanner"] = _download_scanner_probe
    return probes


def _service_definition() -> ServiceDefinition:
    return ServiceDefinition(
        name="ascend-web-hunter",
        distribution=SERVICE_DISTRIBUTION,
        settings=settings,
        mcp=mcp,
        routers=rest_routers(),
        error_registry=error_registry,
        probes={
            "redis": _redis_probe,
            "searxng": _searxng_probe,
            "searxng_breaker": _searxng_breaker_probe,
        },
        advisory_probes=advisory_probes(),
        lifespan=service_lifespan(),
        tool_rate_limits=tool_rate_limits(),
        startup_banner=partial(build_service_banner, rest_routers()),
        rate_limit_storage_uri=settings.REDIS_URL,
    )


def create_app() -> "FastAPI":
    if settings.downloads_enabled:
        register_download_tools(mcp)
    app = create_service_app(_service_definition())
    if settings.downloads_enabled:
        app.state.limiter = limiter
        _share_rate_limiter_with_mcp()
    return app


def _share_rate_limiter_with_mcp() -> None:
    """Point the MCP tool limiter at the limiter of the download routes, so REST and MCP share one budget."""
    mcp.middleware[:] = [
        middleware for middleware in mcp.middleware if not isinstance(middleware, McpRateLimitMiddleware)
    ]
    shared = McpRateLimitMiddleware(
        limiter, settings.RATE_LIMIT_DEFAULT, tool_rate_limits(), key_prefix="ascend-web-hunter"
    )
    position = next(
        (
            index
            for index, middleware in enumerate(mcp.middleware)
            if isinstance(middleware, McpRefusalMiddleware)
        ),
        len(mcp.middleware),
    )
    mcp.middleware.insert(position, shared)


definition = _service_definition()

app = create_app()

if __name__ == "__main__":  # pragma: no cover
    import asyncio
    import sys

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

    uvicorn.run(
        "src.main:app",
        host=settings.API_HOST,
        port=settings.API_PORT,
    )
