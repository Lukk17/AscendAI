import logging
import os
import socket
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from typing import Any

from ascend_python_common.settings import url_origin
from ascend_python_common.startup_banner import (
    CONFIGURED,
    CONNECTED,
    FAILED,
    NOT_CONFIGURED,
    BannerCheck,
    BannerLine,
    BannerSection,
    build_banner,
    strip_user_info,
    warning,
)
from fastapi import APIRouter
from fastapi.routing import APIRoute
from redis import connection as redis_connection

from src.config.blocklist_loader import blocklist_loader
from src.config.config import settings
from src.crawl import result_store
from src.download import download_store as download_store_module
from src.observability.safe_address import UNREADABLE_ADDRESS

logger = logging.getLogger(__name__)

BANNER = (
    " █████╗ ███████╗ ██████╗███████╗███╗   ██╗██████╗ ██╗  ██╗██╗   ██╗███╗   ██╗████████╗███████╗██████╗ \n"
    "██╔══██╗██╔════╝██╔════╝██╔════╝████╗  ██║██╔══██╗██║  ██║██║   ██║████╗  ██║╚══██╔══╝██╔════╝██╔══██╗\n"
    "███████║███████╗██║     █████╗  ██╔██╗ ██║██║  ██║███████║██║   ██║██╔██╗ ██║   ██║   █████╗  ██████╔╝\n"
    "██╔══██║╚════██║██║     ██╔══╝  ██║╚██╗██║██║  ██║██╔══██║██║   ██║██║╚██╗██║   ██║   ██╔══╝  ██╔══██╗\n"
    "██║  ██║███████║╚██████╗███████╗██║ ╚████║██████╔╝██║  ██║╚██████╔╝██║ ╚████║   ██║   ███████╗██║  ██║\n"
    "╚═╝  ╚═╝╚══════╝ ╚═════╝╚══════╝╚═╝  ╚═══╝╚═════╝ ╚═╝  ╚═╝ ╚═════╝ ╚═╝  ╚═══╝   ╚═╝   ╚══════╝╚═╝  ╚═╝"
)

APP_NAME = "ascend-web-hunter"

_ALLOWED_PROBE_SCHEMES = ("http://", "https://")
_HEALTH_PATH = "/health"
_ROUTE_OFF = "route off"
_PROCESS_DISPLAY = "the display of the service process"
_NO_PROCESS_DISPLAY = "no DISPLAY"
_AUTOMATIC_BROWSER_DISPLAY_LABEL = "Automatic browser display"
_REDIS_DEFAULT_HOST = "localhost"
_REDIS_DEFAULT_PORT = 6379
_parse_redis_url: Callable[[str], dict[str, Any]] = redis_connection.parse_url


def _probe_url_sync(label: str, url: str) -> BannerCheck:
    safe_url = strip_user_info(url)
    if not safe_url.startswith(_ALLOWED_PROBE_SCHEMES):
        return BannerCheck(label=label, target=safe_url, status=FAILED)
    try:
        with urllib.request.urlopen(safe_url, timeout=settings.STARTUP_PROBE_TIMEOUT_SECONDS) as response:  # noqa: S310
            status = response.status
        if 200 <= status < 300:
            return BannerCheck(label=label, target=safe_url, status=CONNECTED)
        return BannerCheck(label=label, target=safe_url, status=warning(f"status={status}"))
    except urllib.error.HTTPError as exc:
        return BannerCheck(label=label, target=safe_url, status=warning(f"status={exc.code}"))
    except Exception as exc:
        logger.debug("Probe failed for %s: %s", safe_url, type(exc).__name__)
        return BannerCheck(label=label, target=safe_url, status=FAILED)


def _searxng_check_sync() -> BannerCheck:
    return _probe_url_sync("SearXNG", settings.SEARXNG_BASE_URL.rstrip("/") + "/healthz")


def _document_route_check_sync(label: str, base_url: str) -> BannerCheck:
    if not base_url.strip():
        return BannerCheck(label=label, target=_ROUTE_OFF, status=NOT_CONFIGURED)
    return _probe_url_sync(label, base_url.rstrip("/") + _HEALTH_PATH)


def _document_route_checks_sync() -> tuple[BannerCheck, ...]:
    return (
        _document_route_check_sync("Docling Serve (PDF route)", settings.DOCLING_SERVE_URL),
        _document_route_check_sync("ascend-ocr (image route)", settings.ASCEND_OCR_URL),
        _document_route_check_sync("ascend-audio-scribe (audio route)", settings.AUDIO_SCRIBE_URL),
    )


def _redis_origin() -> str:
    try:
        return url_origin(settings.REDIS_URL.get_secret_value())
    except ValueError:
        return ""


def _redis_check_sync() -> BannerCheck:
    target = _redis_origin()
    if not target:
        return BannerCheck(label="Redis", target=UNREADABLE_ADDRESS, status=FAILED)
    try:
        options = _parse_redis_url(settings.REDIS_URL.get_secret_value())
        address = (options.get("host", _REDIS_DEFAULT_HOST), options.get("port", _REDIS_DEFAULT_PORT))
        with socket.create_connection(address, timeout=settings.STARTUP_PROBE_TIMEOUT_SECONDS):
            return BannerCheck(label="Redis", target=target, status=CONNECTED)
    except Exception as exc:
        logger.debug("TCP probe failed for %s: %s", target, type(exc).__name__)
        return BannerCheck(label="Redis", target=target, status=FAILED)


def _blocklist_entry() -> BannerLine:
    state = blocklist_loader.state
    if state is None:
        return BannerLine(label="Blocklist", value=f"{blocklist_loader.blocklist_path} [not loaded]")
    return BannerLine(
        label="Blocklist",
        value=f"{blocklist_loader.blocklist_path} ({state.rule_count} rules)",
    )


def _automatic_browser_display_entry() -> BannerLine | BannerCheck:
    if not settings.AUTOMATIC_BROWSER_DISPLAY:
        return BannerLine(label=_AUTOMATIC_BROWSER_DISPLAY_LABEL, value=_PROCESS_DISPLAY)

    process_display = os.environ.get("DISPLAY", "")
    screen = f"{process_display or _NO_PROCESS_DISPLAY} {settings.AUTOMATIC_BROWSER_DISPLAY_SIZE}"
    if process_display != settings.AUTOMATIC_BROWSER_DISPLAY:
        return BannerCheck(
            label=_AUTOMATIC_BROWSER_DISPLAY_LABEL,
            target=screen,
            status=warning(f"AUTOMATIC_BROWSER_DISPLAY is {settings.AUTOMATIC_BROWSER_DISPLAY}"),
        )

    return BannerLine(label=_AUTOMATIC_BROWSER_DISPLAY_LABEL, value=screen)


def _crawl_result_expiry_entry() -> BannerCheck:
    target = (
        f"{settings.CRAWL_RESULT_S3_BUCKET}/{result_store.RESULT_KEY_ROOT} "
        f"after {result_store.retention_days()} days"
    )
    outcome = result_store.expiry_rule_status
    if outcome.applied is None:
        status = "not checked yet"
    elif outcome.applied:
        status = CONFIGURED
    else:
        status = warning(f"not set, results do not expire: {outcome.error}")
    return BannerCheck(label="Crawl result expiry", target=target, status=status)


def _rest_endpoint_entries(routers: Sequence[APIRouter], local_url: str) -> tuple[BannerLine, ...]:
    return tuple(
        BannerLine(
            label=route.summary or route.name.replace("_", " ").title(),
            value=f"{','.join(sorted(route.methods or ()))} {local_url}{route.path}",
        )
        for router in routers
        for route in router.routes
        if isinstance(route, APIRoute)
    )


def _download_buckets_entry() -> BannerCheck:
    target = f"{settings.DOWNLOAD_S3_BUCKET}, {settings.DOWNLOAD_KEPT_S3_BUCKET}"
    ready = download_store_module.bucket_status.ready
    if ready is None:
        status = "not checked yet"
    elif ready:
        status = CONNECTED
    else:
        status = FAILED
    return BannerCheck(label="Download buckets", target=target, status=status)


def _download_expiry_entry() -> BannerCheck:
    target = (
        f"{settings.DOWNLOAD_S3_BUCKET}/{download_store_module.TENANT_ROOT} "
        f"after {settings.DOWNLOAD_EXPIRY_RULE_DAYS} days"
    )
    outcome = download_store_module.expiry_rule_status
    if outcome.applied is None:
        status = "not checked yet"
    elif outcome.applied:
        status = CONFIGURED
    else:
        status = warning(f"not set, only the retention sweep deletes downloads: {outcome.error}")
    return BannerCheck(label="Download expiry rule", target=target, status=status)


def _clamd_check_sync() -> BannerCheck:
    target = f"{settings.CLAMAV_HOST}:{settings.CLAMAV_PORT}"
    if settings.DOWNLOAD_SCAN_MODE == "off":
        return BannerCheck(label="ClamAV", target="scan off", status=NOT_CONFIGURED)
    try:
        with socket.create_connection(
            (settings.CLAMAV_HOST, settings.CLAMAV_PORT), timeout=settings.STARTUP_PROBE_TIMEOUT_SECONDS
        ):
            return BannerCheck(label="ClamAV", target=target, status=CONNECTED)
    except OSError as exc:
        logger.debug("TCP probe failed for %s: %s", target, type(exc).__name__)
        return BannerCheck(label="ClamAV", target=target, status=FAILED)


def _download_section() -> BannerSection:
    return BannerSection(
        title="Downloads",
        entries=(
            _download_buckets_entry(),
            BannerLine(label="Public link address", value=settings.OBJECT_STORE_S3_PUBLIC_ENDPOINT),
            BannerLine(label="Size limit", value=f"{settings.DOWNLOAD_MAX_BYTES} bytes"),
            BannerLine(label="Zip entry size limit", value=f"{settings.DOWNLOAD_ZIP_MAX_ENTRY_BYTES} bytes"),
            BannerLine(
                label="Zip directory size limit", value=f"{settings.DOWNLOAD_ZIP_MAX_DIRECTORY_BYTES} bytes"
            ),
            BannerLine(label="Timeout", value=f"{settings.DOWNLOAD_TIMEOUT_SECONDS:g} seconds"),
            BannerLine(label="Concurrent downloads", value=str(settings.DOWNLOAD_MAX_CONCURRENT)),
            BannerLine(label="Rate limit", value=settings.RATE_LIMIT_DOWNLOAD),
            BannerLine(label="Allowed families", value=",".join(settings.DOWNLOAD_ALLOWED_FAMILIES)),
            BannerLine(label="Monthly budget", value=f"{settings.DOWNLOAD_MONTHLY_BUDGET_BYTES} bytes"),
            BannerLine(
                label="Monthly budget of all tenants",
                value=f"{settings.DOWNLOAD_MONTHLY_TOTAL_BUDGET_BYTES} bytes",
            ),
            BannerLine(label="Kept bytes limit", value=f"{settings.DOWNLOAD_KEPT_MAX_BYTES} bytes"),
            BannerLine(label="Budget time zone", value=settings.DOWNLOAD_BUDGET_TIME_ZONE),
            BannerLine(label="Scan mode", value=settings.DOWNLOAD_SCAN_MODE),
            _clamd_check_sync(),
            _download_expiry_entry(),
        ),
    )


def service_banner_sections(routers: Sequence[APIRouter]) -> list[BannerSection]:
    local_url = f"http://localhost:{settings.API_PORT}"
    download_sections = [_download_section()] if settings.downloads_enabled else []
    return [
        BannerSection(
            title="External services",
            entries=(
                _searxng_check_sync(),
                _redis_check_sync(),
                *_document_route_checks_sync(),
                _crawl_result_expiry_entry(),
                _blocklist_entry(),
                BannerLine(label="NoVNC display", value=settings.NOVNC_DISPLAY_SIZE),
                _automatic_browser_display_entry(),
            ),
        ),
        *download_sections,
        BannerSection(
            title="REST endpoints",
            entries=_rest_endpoint_entries(routers, local_url),
        ),
        BannerSection(
            title="API documentation",
            entries=(
                BannerLine(label="OpenAPI", value=f"{local_url}/openapi.json"),
                BannerLine(label="Swagger", value=f"{local_url}/docs"),
                BannerLine(label="Redoc", value=f"{local_url}/redoc"),
            ),
        ),
    ]


def build_service_banner(routers: Sequence[APIRouter]) -> list[str]:
    return build_banner(
        service_name=APP_NAME,
        api_port=settings.API_PORT,
        log_level=settings.LOG_LEVEL,
        art=BANNER,
        sections=service_banner_sections(routers),
    )
