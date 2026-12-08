from typing import Any

import httpx
from ascend_python_common.errors import INTERNAL, VALIDATION, ErrorRegistry, ProblemCode
from ascend_python_common.uri_guard import UnsafeUriError
from pydantic import ValidationError
from pydantic_core import ErrorDetails

from src.api.exceptions import (
    ExtractionFailedError,
    ExtractionNotConfiguredError,
    FormatCombinationError,
    HumanInterventionRequiredException,
    NoCookiesForDomainError,
    NoVNCFlowBusyException,
    NoVNCFlowNotFoundError,
    ScreenshotUnavailableError,
    SessionStoreUnavailableError,
    TierDisabledError,
)
from src.config.blocklist_loader import BlocklistRefreshThrottledError, BlocklistValidationError
from src.config.config import settings
from src.crawl.models import JobNotFoundError
from src.download.errors import (
    DownloadBudgetExceededError,
    DownloadFailedError,
    DownloadNotFoundError,
    DownloadSessionExpiredError,
    DownloadTimeoutError,
    DownloadTooLargeError,
    FileTypeNotAllowedError,
    InvalidFileNameError,
    MalwareDetectedError,
    NotAFileError,
    ScannerUnavailableError,
    StorageUnavailableError,
    TooManyDownloadsError,
    TypeMismatchError,
)
from src.observability.metrics import HUMAN_INTERVENTION_TOTAL, NOVNC_FLOW_BUSY_TOTAL
from src.session.profile import InvalidProfileError
from src.tenant import InvalidTenantError

EXTERNAL_SERVICE_UNAVAILABLE = ProblemCode("external_service_unavailable", 503)
BLOCKLIST_REFRESH_INVALID = ProblemCode("blocklist_refresh_invalid", 502)
BLOCKLIST_REFRESH_THROTTLED = ProblemCode("blocklist_refresh_throttled", 429)
HUMAN_INTERVENTION_REQUIRED = ProblemCode("human_intervention_required", 428)
NOVNC_BUSY = ProblemCode("novnc_busy", 409)
UNSAFE_URI = ProblemCode("unsafe_uri", 400)
JOB_NOT_FOUND = ProblemCode("job_not_found", 404)
FLOW_NOT_FOUND = ProblemCode("flow_not_found", 404)
INVALID_TENANT = ProblemCode("invalid_tenant", 400)
TIER_DISABLED = ProblemCode("tier_disabled", 409)
INVALID_PROFILE = ProblemCode("invalid_profile", 400)
NO_COOKIES_FOR_DOMAIN = ProblemCode("no_cookies_for_domain", 400)
EXTRACTION_NOT_CONFIGURED = ProblemCode("extraction_not_configured", 400)
SCREENSHOT_UNAVAILABLE = ProblemCode("screenshot_unavailable", 400)
BAD_FORMAT_COMBINATION = ProblemCode("bad_request", 400)
EXTRACTION_FAILED = ProblemCode("extraction_failed", 502)
INVALID_FILE_NAME = ProblemCode("invalid_file_name", 400)
NOT_A_FILE = ProblemCode("not_a_file", 422)
FILE_TYPE_NOT_ALLOWED = ProblemCode("file_type_not_allowed", 422)
TYPE_MISMATCH = ProblemCode("type_mismatch", 422)
FILE_TOO_LARGE = ProblemCode("file_too_large", 422)
MALWARE_DETECTED = ProblemCode("malware_detected", 422)
DOWNLOAD_NOT_FOUND = ProblemCode("download_not_found", 404)
SESSION_EXPIRED = ProblemCode("session_expired", 409)
DOWNLOAD_FAILED = ProblemCode("download_failed", 502)
DOWNLOAD_TIMEOUT = ProblemCode("download_timeout", 504)
TOO_MANY_DOWNLOADS = ProblemCode("too_many_downloads", 503)
DOWNLOAD_BUDGET_EXCEEDED = ProblemCode("download_budget_exceeded", 429)
SCANNER_UNAVAILABLE = ProblemCode("scanner_unavailable", 503)
STORAGE_UNAVAILABLE = ProblemCode("storage_unavailable", 503)


def _human_detail(exc: BaseException) -> str:
    assert isinstance(exc, HumanInterventionRequiredException)
    HUMAN_INTERVENTION_TOTAL.labels(
        intervention_type=exc.intervention_type, joined=str(exc.joined).lower()
    ).inc()
    return exc.message


def _human_extensions(exc: BaseException) -> dict[str, Any] | None:
    assert isinstance(exc, HumanInterventionRequiredException)
    return {
        "intervention_type": exc.intervention_type,
        "vnc_url": exc.vnc_url,
        "flow_id": exc.flow_id,
        "joined": exc.joined,
        "window": exc.window,
    }


def _novnc_detail(exc: BaseException) -> str:
    assert isinstance(exc, NoVNCFlowBusyException)
    NOVNC_FLOW_BUSY_TOTAL.inc()
    return exc.message


def _novnc_extensions(exc: BaseException) -> dict[str, Any] | None:
    assert isinstance(exc, NoVNCFlowBusyException)
    return {
        "holder_url": exc.holder_url,
        "holder_profile": exc.holder_profile,
        "active_flows": exc.active_flows,
        "max_concurrent_flows": exc.max_concurrent_flows,
        "flows": exc.flows,
    }


def _validation_error_text(error: ErrorDetails) -> str:
    location = ".".join(str(part) for part in error["loc"])

    return f"{location}: {error['msg']}" if location else error["msg"]


def _validation_detail(exc: BaseException) -> str:
    assert isinstance(exc, ValidationError)
    errors = exc.errors(include_url=False, include_context=False, include_input=False)

    return "; ".join(_validation_error_text(error) for error in errors)


def _throttle_retry_after(exc: BaseException) -> dict[str, str] | None:
    assert isinstance(exc, BlocklistRefreshThrottledError)
    return {"Retry-After": str(max(1, int(exc.retry_after_seconds) + 1))}


def _download_retry_after(exc: BaseException) -> dict[str, str] | None:
    assert isinstance(exc, TooManyDownloadsError | DownloadBudgetExceededError)
    if exc.retry_after_seconds is None:
        return None
    return {"Retry-After": str(exc.retry_after_seconds)}


def _session_expired_extensions(exc: BaseException) -> dict[str, Any] | None:
    assert isinstance(exc, DownloadSessionExpiredError)
    return {"profile": exc.profile, "message": exc.message}


def _register_download_codes(registry: ErrorRegistry) -> None:
    registry.register(InvalidFileNameError, INVALID_FILE_NAME, str)
    registry.register(NotAFileError, NOT_A_FILE, str)
    registry.register(FileTypeNotAllowedError, FILE_TYPE_NOT_ALLOWED, str)
    registry.register(TypeMismatchError, TYPE_MISMATCH, str)
    registry.register(DownloadTooLargeError, FILE_TOO_LARGE, str)
    registry.register(MalwareDetectedError, MALWARE_DETECTED, str)
    registry.register(DownloadNotFoundError, DOWNLOAD_NOT_FOUND, str)
    registry.register(
        DownloadSessionExpiredError, SESSION_EXPIRED, str, extensions=_session_expired_extensions
    )
    registry.register(DownloadFailedError, DOWNLOAD_FAILED, str, expected=True)
    registry.register(DownloadTimeoutError, DOWNLOAD_TIMEOUT, str, expected=True)
    registry.register(
        TooManyDownloadsError, TOO_MANY_DOWNLOADS, str, headers=_download_retry_after, expected=True
    )
    registry.register(
        DownloadBudgetExceededError, DOWNLOAD_BUDGET_EXCEEDED, str, headers=_download_retry_after
    )
    registry.register(ScannerUnavailableError, SCANNER_UNAVAILABLE, str)
    registry.register(StorageUnavailableError, STORAGE_UNAVAILABLE, str)


def build_error_registry() -> ErrorRegistry:
    registry = ErrorRegistry(internal_code=INTERNAL)
    registry.register(UnsafeUriError, UNSAFE_URI, str)
    registry.register(JobNotFoundError, JOB_NOT_FOUND, str)
    registry.register(NoVNCFlowNotFoundError, FLOW_NOT_FOUND, str)
    registry.register(InvalidTenantError, INVALID_TENANT, str)
    registry.register(TierDisabledError, TIER_DISABLED, str)
    registry.register(InvalidProfileError, INVALID_PROFILE, str)
    registry.register(NoCookiesForDomainError, NO_COOKIES_FOR_DOMAIN, str)
    registry.register(SessionStoreUnavailableError, STORAGE_UNAVAILABLE, str, expected=True)
    registry.register(ExtractionNotConfiguredError, EXTRACTION_NOT_CONFIGURED, str)
    registry.register(ScreenshotUnavailableError, SCREENSHOT_UNAVAILABLE, str)
    registry.register(FormatCombinationError, BAD_FORMAT_COMBINATION, str)
    registry.register(ExtractionFailedError, EXTRACTION_FAILED, str, expected=True)
    _register_download_codes(registry)
    registry.register(ValidationError, VALIDATION, _validation_detail)
    registry.register(ValueError, VALIDATION, str)
    registry.register(
        httpx.HTTPError,
        EXTERNAL_SERVICE_UNAVAILABLE,
        "An upstream dependency failed to respond.",
    )
    registry.register(BlocklistValidationError, BLOCKLIST_REFRESH_INVALID, str)
    registry.register(
        BlocklistRefreshThrottledError,
        BLOCKLIST_REFRESH_THROTTLED,
        str,
        headers=_throttle_retry_after,
    )
    registry.register(
        HumanInterventionRequiredException,
        HUMAN_INTERVENTION_REQUIRED,
        _human_detail,
        extensions=_human_extensions,
    )
    registry.register(
        NoVNCFlowBusyException,
        NOVNC_BUSY,
        _novnc_detail,
        headers={"Retry-After": str(settings.NOVNC_BUSY_RETRY_AFTER_SECONDS)},
        extensions=_novnc_extensions,
    )
    return registry


error_registry = build_error_registry()
