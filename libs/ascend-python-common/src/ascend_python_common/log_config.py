import json
import logging
import re
from typing import Final

import colorlog
from opentelemetry import trace
from pythonjsonlogger.json import JsonFormatter

from ascend_python_common.request_context import (
    CorrelationIdLogFilter,
    McpSessionIdRedactionFilter,
    _NeverRaisingLogFilter,
)
from ascend_python_common.secret_masking import MASKING_FAILED, secret_masker
from ascend_python_common.settings import ServiceSettings

REQUEST_LOG_FIELDS: Final[tuple[str, ...]] = ("correlation_id", "mcp_session_id", "trace_id", "span_id")


class MaskingFormatter(logging.Formatter):
    """Masks the secrets of the service in the line another formatter writes.

    A line that cannot be written or masked is replaced by one that names its logger, its place in the code
    and the failure, so it is neither lost nor shown unmasked.
    """

    def format(self, record: logging.LogRecord) -> str:
        try:
            return self._masked(super().format(record))
        except Exception as exc:
            return super().format(_withheld(record, exc))

    def _masked(self, line: str) -> str:
        return secret_masker.mask(line)


def _withheld(record: logging.LogRecord, failure: Exception) -> logging.LogRecord:
    place = f"{record.module}:{record.lineno}"
    kept = ("name", "levelname", "levelno", "module", "lineno", "created", "msecs", *REQUEST_LOG_FIELDS)

    return logging.makeLogRecord(
        {
            **{name: value for name, value in vars(record).items() if name in kept},
            "msg": f"{MASKING_FAILED} ({type(failure).__name__} at {place})",
        }
    )


class MaskingJsonFormatter(MaskingFormatter, JsonFormatter):
    def _masked(self, line: str) -> str:
        return json.dumps(secret_masker.mask_values(json.loads(line)))


class CenteredLevelFormatter(MaskingFormatter, colorlog.ColoredFormatter):
    def format(self, record: logging.LogRecord) -> str:
        formatted_string: str = super().format(record)
        match = re.search(r"(- )(\w+)( -)", formatted_string)
        if not match:
            return formatted_string

        level_text: str = match.group(2)
        centered_level: str = level_text.center(8)

        return formatted_string[: match.start(2)] + centered_level + formatted_string[match.end(2) :]


class TraceIdsLogFilter(_NeverRaisingLogFilter):
    def _apply(self, record: logging.LogRecord) -> None:
        span_context = trace.get_current_span().get_span_context()
        if span_context.is_valid:
            record.trace_id = f"{span_context.trace_id:032x}"
            record.span_id = f"{span_context.span_id:016x}"
        else:
            record.trace_id = ABSENT_LOG_FIELD
            record.span_id = ABSENT_LOG_FIELD


LOG_COLORS: dict[str, str] = {
    "DEBUG": "cyan",
    "INFO": "green",
    "WARNING": "yellow",
    "ERROR": "red",
    "CRITICAL": "red",
}


def _color_log_format(service_name: str) -> str:
    return (
        f"%(log_color)s[{service_name}] %(asctime)s - %(levelname)s - %(module)-18s"
        " [%(correlation_id)s %(mcp_session_id)s]%(reset)s >> %(log_color)s%(message)s"
    )


JSON_LOG_FIELDS: str = (
    "%(asctime)s %(levelname)s %(name)s %(module)s %(message)s"
    " %(correlation_id)s %(mcp_session_id)s %(trace_id)s %(span_id)s"
)

ABSENT_LOG_FIELD: str = "-"
COLOR_FORMAT_DEFAULTS: dict[str, str] = {
    "correlation_id": ABSENT_LOG_FIELD,
    "mcp_session_id": ABSENT_LOG_FIELD,
}

FASTMCP_LOGGER_NAME: str = "fastmcp"
UVICORN_LOGGER_NAMES: tuple[str, ...] = ("uvicorn", "uvicorn.error", "uvicorn.access")
LOGGERS_ROUTED_THROUGH_ROOT: tuple[str, ...] = (
    FASTMCP_LOGGER_NAME,
    *UVICORN_LOGGER_NAMES,
)
MCP_TRANSPORT_LOGGER_NAMES: tuple[str, ...] = (
    "mcp.server.streamable_http_manager",
    "mcp.server.streamable_http",
)
CLIENT_REQUEST_LOGGER_NAMES: tuple[str, ...] = ("httpx", "httpx2", "httpcore")
TOOL_ARGUMENT_LOGGER_NAMES: tuple[str, ...] = ("fastmcp.server.mixins.mcp_operations",)
LOGGERS_KEPT_AT_WARNING: tuple[str, ...] = (*CLIENT_REQUEST_LOGGER_NAMES, *TOOL_ARGUMENT_LOGGER_NAMES)

DATE_FORMAT: str = "%Y-%m-%d %H:%M:%S"

_MCP_TRANSPORT_REDACTION_FILTER: McpSessionIdRedactionFilter = McpSessionIdRedactionFilter()


def _build_json_handler(service_name: str) -> logging.Handler:
    handler = logging.StreamHandler()
    handler.setFormatter(
        MaskingJsonFormatter(
            JSON_LOG_FIELDS,
            datefmt=DATE_FORMAT,
            rename_fields={"asctime": "timestamp", "levelname": "level"},
            static_fields={"service": service_name},
        )
    )
    _add_handler_filters(handler)

    return handler


def _build_color_handler(service_name: str) -> logging.Handler:
    handler = colorlog.StreamHandler()
    handler.setFormatter(
        CenteredLevelFormatter(
            _color_log_format(service_name),
            datefmt=DATE_FORMAT,
            log_colors=LOG_COLORS,
            defaults=COLOR_FORMAT_DEFAULTS,
        )
    )
    _add_handler_filters(handler)

    return handler


def _add_handler_filters(handler: logging.Handler) -> None:
    handler.addFilter(CorrelationIdLogFilter())
    handler.addFilter(TraceIdsLogFilter())
    handler.addFilter(McpSessionIdRedactionFilter())


def _route_through_root(logger_name: str) -> None:
    routed_logger = logging.getLogger(logger_name)
    for own_handler in list(routed_logger.handlers):
        routed_logger.removeHandler(own_handler)

    routed_logger.setLevel(logging.NOTSET)
    routed_logger.propagate = True


def _redact_at_the_mcp_transport_loggers() -> None:
    for logger_name in MCP_TRANSPORT_LOGGER_NAMES:
        logging.getLogger(logger_name).addFilter(_MCP_TRANSPORT_REDACTION_FILTER)


def _keep_sensitive_loggers_at_warning() -> None:
    for logger_name in LOGGERS_KEPT_AT_WARNING:
        logging.getLogger(logger_name).setLevel(logging.WARNING)


def configure_logging(service_name: str, settings: ServiceSettings) -> None:
    handler = (
        _build_json_handler(service_name)
        if settings.LOG_FORMAT == "json"
        else _build_color_handler(service_name)
    )

    logging.basicConfig(
        level=settings.LOG_LEVEL,
        handlers=[handler],
        force=True,
    )
    for logger_name in LOGGERS_ROUTED_THROUGH_ROOT:
        _route_through_root(logger_name)
    _redact_at_the_mcp_transport_loggers()
    _keep_sensitive_loggers_at_warning()


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
