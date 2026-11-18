import os
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from limits import parse as parse_rate_limit
from pydantic import BeforeValidator, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from ascend_python_common.uri_guard import FetchPolicy


def _csv_to_tuple(value: object) -> object:
    if isinstance(value, str):
        return tuple(item.strip() for item in value.split(",") if item.strip())
    return value


CsvTuple = Annotated[tuple[str, ...], NoDecode, BeforeValidator(_csv_to_tuple)]


def _upper_case(value: object) -> object:
    if isinstance(value, str):
        return value.upper()
    return value


LogLevel = Annotated[
    Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
    BeforeValidator(_upper_case),
]


def _check_rate_limit(value: object) -> object:
    if isinstance(value, str):
        try:
            parse_rate_limit(value)
        except ValueError as exc:
            raise ValueError(f"invalid rate limit {value!r}") from exc
    return value


RateLimit = Annotated[str, BeforeValidator(_check_rate_limit)]


_HTTP_URL = "an absolute http or https URL"
_BASE_HTTP_URL = "an absolute http or https URL with no user part, path, query or fragment"


def url_origin(url: str) -> str:
    """Scheme, host and port of a URL, safe for a log line or an error message.

    Returns an empty string when the value has no host or holds an @ after its host, so a value that only
    looks like a URL, or a user part the parser took for the host, is never shown.
    """
    parts = urlsplit(url)
    if not parts.hostname or any("@" in part for part in (parts.path, parts.query, parts.fragment)):
        return ""
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    try:
        port = parts.port
    except ValueError:
        port = None
    authority = host if port is None else f"{host}:{port}"

    return f"{parts.scheme}://{authority}" if parts.scheme else f"//{authority}"


def require_http_url(setting: str, url: str, *, base_only: bool) -> None:
    """Refuse a value that is not an absolute http or https URL, naming the rule and showing only its origin.

    Args:
        base_only: True also refuses a user part, a path, a query or a fragment, even an empty one.

    Raises:
        ValueError: naming the setting and the rule that failed.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        problem = "the scheme is not http or https"
    elif not parts.hostname:
        problem = "it has no host"
    elif base_only and (parts.username is not None or parts.password is not None):
        problem = "it has a user part"
    elif base_only and (parts.path or "?" in url or "#" in url):
        problem = "it has a path, query or fragment"
    else:
        return
    shape = _BASE_HTTP_URL if base_only else _HTTP_URL
    raise ValueError(f"{setting} must be {shape}: {problem}, got {url_origin(url)!r}")


class ServiceSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    API_HOST: str = Field(default="0.0.0.0")
    API_PORT: int = Field(ge=1, le=65535)
    MCP_ALLOWED_HOST_HEADERS: CsvTuple = Field(
        description="Host names the /mcp endpoint accepts in the Host header"
    )
    LOG_LEVEL: LogLevel = Field(default="INFO")
    LOG_FORMAT: Literal["json", "color"] = Field(default="json")
    OTEL_EXPORTER_OTLP_ENDPOINT: str | None = Field(default=None)
    RATE_LIMIT_DEFAULT: RateLimit
    READINESS_PROBE_TIMEOUT_SECONDS: float = Field(default=3.0, gt=0)
    STARTUP_PROBE_TIMEOUT_SECONDS: float = Field(default=2.0, gt=0)
    SECURITY_HSTS_MAX_AGE_SECONDS: int = Field(default=63072000, ge=0)

    @model_validator(mode="before")
    @classmethod
    def _refuse_legacy_allow_list(cls, data: object) -> object:
        if "MCP_ALLOWED_HOSTS" in os.environ:
            raise ValueError("MCP_ALLOWED_HOSTS is set; use ALLOWED_PRIVATE_HOSTS instead")
        return data

    @field_validator("MCP_ALLOWED_HOST_HEADERS")
    @classmethod
    def _refuse_empty_host_allow_list(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value:
            raise ValueError(
                "MCP_ALLOWED_HOST_HEADERS is empty; set it to the host names the /mcp endpoint accepts"
            )
        return value

    @field_validator("OTEL_EXPORTER_OTLP_ENDPOINT")
    @classmethod
    def _validate_otel_endpoint(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return value
        require_http_url("OTEL_EXPORTER_OTLP_ENDPOINT", value, base_only=False)
        return value


class McpFetchSettings:
    ALLOWED_PRIVATE_HOSTS: CsvTuple = Field(default=())
    MCP_FILE_URI_ROOT: str | None = Field(default=None)
    MCP_DOWNLOAD_TIMEOUT_SECONDS: float = Field(gt=0)
    FETCH_MAX_REDIRECT_HOPS: int = Field(ge=0)

    @field_validator("MCP_FILE_URI_ROOT")
    @classmethod
    def _validate_file_uri_root(cls, value: str | None) -> str | None:
        if value is not None and not Path(value).is_absolute():
            raise ValueError(f"MCP_FILE_URI_ROOT must be an absolute path, got {value!r}")
        return value

    def fetch_policy(self) -> FetchPolicy:
        root = Path(self.MCP_FILE_URI_ROOT) if self.MCP_FILE_URI_ROOT is not None else None
        return FetchPolicy(
            allowed_hosts=tuple(self.ALLOWED_PRIVATE_HOSTS),
            file_root=root,
            max_redirect_hops=self.FETCH_MAX_REDIRECT_HOPS,
        )
