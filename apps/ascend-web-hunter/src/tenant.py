import re
from typing import Final

from fastmcp import Context

DEFAULT_TENANT: Final[str] = "default"
TENANT_PATTERN: Final[str] = r"^[a-z0-9-]{1,64}$"
TENANT_HEADER: Final[str] = "X-Ascend-Tenant"
MCP_TENANT_META_KEY: Final[str] = "ascend.ai/tenant_id"
MCP_REQUEST_ID_META_KEY: Final[str] = "ascend.ai/request_id"
REQUEST_ID_PATTERN: Final[str] = r"^[A-Za-z0-9._:-]{1,128}$"


class InvalidTenantError(ValueError):
    def __init__(self, tenant: str):
        self.tenant = tenant
        self.message = f"Tenant {tenant!r} is not a value of [a-z0-9-] with 1 to 64 characters."
        super().__init__(self.message)


def resolve_tenant(header_value: str | None) -> str:
    if header_value is None or header_value in ("", DEFAULT_TENANT):
        return DEFAULT_TENANT
    if re.fullmatch(TENANT_PATTERN, header_value) is None:
        raise InvalidTenantError(header_value)
    return header_value


def _meta_text(ctx: Context | None, key: str) -> str | None:
    meta = ctx.request_context.meta if ctx is not None and ctx.request_context is not None else None
    raw = meta.get(key) if isinstance(meta, dict) else None
    return raw if isinstance(raw, str) else None


def mcp_tenant(ctx: Context | None) -> str:
    return resolve_tenant(_meta_text(ctx, MCP_TENANT_META_KEY))


def mcp_request_id(ctx: Context | None) -> str | None:
    """The ``ascend.ai/request_id`` of the tool call's ``_meta``, logged as the call's correlation id.

    A value that is not 1 to 128 letters, digits, dots, underscores, colons or hyphens is ignored.
    """
    request_id = _meta_text(ctx, MCP_REQUEST_ID_META_KEY)
    if request_id is None or re.fullmatch(REQUEST_ID_PATTERN, request_id) is None:
        return None
    return request_id
