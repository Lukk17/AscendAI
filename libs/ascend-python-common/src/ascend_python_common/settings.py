import os
from pathlib import Path
from typing import Annotated, ClassVar, Literal, Self

from limits import parse as parse_rate_limit
from pydantic import BeforeValidator, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from ascend_python_common.redis_url import MISSING_REDIS_URL_REFUSAL, require_readable_redis_url
from ascend_python_common.secret_files import read_secret_files
from ascend_python_common.secret_masking import secret_masker
from ascend_python_common.uri_guard import FetchPolicy
from ascend_python_common.url_parts import parsed_url, url_origin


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
    if isinstance(value, str) and not _is_rate_limit(value):
        raise ValueError(f"invalid rate limit {value!r}")
    return value


def _is_rate_limit(value: str) -> bool:
    try:
        parse_rate_limit(value)
    except ValueError:
        return False
    return True


RateLimit = Annotated[str, BeforeValidator(_check_rate_limit)]


_HTTP_URL = "an absolute http or https URL"
_BASE_HTTP_URL = "an absolute http or https URL with no user part, path, query or fragment"


def require_http_url(setting: str, url: str, *, base_only: bool) -> None:
    """Refuse a value that is not an absolute http or https URL, naming the rule and showing only its origin.

    Args:
        base_only: True also refuses a user part, a path, a query or a fragment, even an empty one.

    Raises:
        ValueError: naming the setting and the rule that failed.
    """
    parts = parsed_url(url)
    if parts is None:
        problem = "it does not parse"
    elif parts.scheme not in ("http", "https"):
        problem = "the scheme is not http or https"
    elif not parts.hostname:
        problem = "it has no host"
    elif base_only and (parts.username is not None or parts.password is not None):
        problem = "it has a user part"
    elif base_only and (parts.path or "?" in url or "#" in url):
        problem = "it has a path, query or fragment"
    elif not url_origin(url):
        problem = "its host cannot be told from a user part"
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
    secret_settings: ClassVar[tuple[str, ...]] = ("REDIS_URL",)
    missing_redis_url_refusal: ClassVar[str] = MISSING_REDIS_URL_REFUSAL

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
    REDIS_URL: SecretStr = Field(default=SecretStr("redis://127.0.0.1:6379/0"))
    REDIS_URL_FILE: str = Field(
        default="",
        description=(
            "Path of a file holding REDIS_URL, read once when the settings load. Set only one of the two."
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def _refuse_legacy_allow_list(cls, data: object) -> object:
        if "MCP_ALLOWED_HOSTS" in os.environ:
            raise ValueError("MCP_ALLOWED_HOSTS is set; use ALLOWED_PRIVATE_HOSTS instead")
        return data

    @model_validator(mode="before")
    @classmethod
    def _read_secret_files(cls, data: dict[str, object]) -> dict[str, object]:
        return read_secret_files(data, cls.secret_settings)

    @model_validator(mode="after")
    def _mask_its_secrets(self) -> Self:
        values = (getattr(self, name) for name in type(self).model_fields)
        secret_masker.register(value.get_secret_value() for value in values if isinstance(value, SecretStr))
        return self

    @field_validator("REDIS_URL")
    @classmethod
    def _validate_redis_url(cls, value: SecretStr) -> SecretStr:
        require_readable_redis_url(value.get_secret_value(), cls.missing_redis_url_refusal)
        return value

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


__all__ = [
    "CsvTuple",
    "LogLevel",
    "McpFetchSettings",
    "RateLimit",
    "ServiceSettings",
    "require_http_url",
    "url_origin",
]
