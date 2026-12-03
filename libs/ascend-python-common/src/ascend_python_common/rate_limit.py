import logging
import math
import time
from collections.abc import Callable
from http import HTTPStatus
from typing import Any, Final, cast

import mcp.types as mt
from fastapi import FastAPI
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from limits import parse
from limits.limits import RateLimitItem
from pydantic import SecretStr
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.extension import HEADERS
from slowapi.middleware import SlowAPIASGIMiddleware, async_check_limits
from slowapi.util import get_remote_address
from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import BaseRoute, Match
from starlette.types import ASGIApp, Receive, Scope, Send

from ascend_python_common.route_lookup import resolve_route_handler

logger = logging.getLogger(__name__)

EXEMPT_PATHS: Final[tuple[str, str, str]] = ("/health", "/ready", "/metrics")
FALLBACK_KEY: Final[str] = "127.0.0.1"
DEFAULT_STORAGE_URI: Final[str] = "memory://"


def _parse_limit(value: str) -> RateLimitItem:
    try:
        return parse(value)
    except ValueError:
        pass
    raise ValueError(f"invalid rate limit {value!r}")


class _RefusalOnlyRetryAfterLimiter(Limiter):
    def _check_request_limit(
        self,
        request: Request,
        endpoint_func: Callable[..., Any] | None,
        in_middleware: bool = True,
    ) -> None:
        refusal: RateLimitExceeded | None = None
        try:
            super()._check_request_limit(request, endpoint_func, in_middleware)
        except RateLimitExceeded as exc:
            refusal = exc
        if refusal is not None:
            refusal.headers = self._refusal_headers(request.state.view_rate_limit)
            refusal.__cause__ = refusal.__context__ = None
            raise refusal

    def _refusal_headers(self, current_limit: tuple[RateLimitItem, list[str]]) -> dict[str, str]:
        item, identifiers = current_limit
        try:
            reset_at, remaining = self.limiter.get_window_stats(item, *identifiers)
        except Exception:
            logger.warning("Rate limit storage unreachable, answering the refusal with a full window")
            reset_at, remaining = int(time.time()) + item.get_expiry(), 0
        names = self._header_mapping
        return {
            names[HEADERS.LIMIT]: str(item.amount),
            names[HEADERS.REMAINING]: str(remaining),
            names[HEADERS.RESET]: str(1 + reset_at),
            names[HEADERS.RETRY_AFTER]: str(max(1, math.ceil(reset_at - time.time()))),
        }

    def _inject_headers(
        self, response: Response | None, current_limit: tuple[RateLimitItem, list[str]]
    ) -> Response:
        if not isinstance(response, Response):
            return super()._inject_headers(cast("Response", response), current_limit)
        original = self._retry_after_of(response.headers)
        try:
            injected = super()._inject_headers(response, current_limit)
        except Exception:
            injected = response
        if injected.status_code == HTTPStatus.TOO_MANY_REQUESTS and original is None:
            return injected
        self._restore_retry_after(injected.headers, original)

        return injected

    def _inject_asgi_headers(
        self, headers: MutableHeaders, current_limit: tuple[RateLimitItem, list[str]]
    ) -> MutableHeaders:
        original = self._retry_after_of(headers)
        try:
            injected = super()._inject_asgi_headers(headers, current_limit)
        except Exception:
            injected = headers
        self._restore_retry_after(injected, original)

        return injected

    def _retry_after_of(self, headers: MutableHeaders) -> str | None:
        return headers.get(self._header_mapping[HEADERS.RETRY_AFTER])

    def _restore_retry_after(self, headers: MutableHeaders, original: str | None) -> None:
        name = self._header_mapping[HEADERS.RETRY_AFTER]
        if original is not None:
            headers[name] = original
        else:
            del headers[name]


def build_limiter(
    default_limit: str,
    storage_uri: SecretStr | str = DEFAULT_STORAGE_URI,
    key_prefix: str = "",
    key_func: Callable[[Request], str] = get_remote_address,
) -> Limiter:
    _parse_limit(default_limit)
    try:
        return _RefusalOnlyRetryAfterLimiter(
            key_func=key_func,
            default_limits=[default_limit],
            headers_enabled=True,
            storage_uri=storage_uri.get_secret_value() if isinstance(storage_uri, SecretStr) else storage_uri,
            key_prefix=key_prefix,
            in_memory_fallback=[default_limit],
        )
    except Exception as exc:
        failure = type(exc).__name__
    raise ValueError(f"rate limit storage cannot be built: {failure}")


class RateLimitMiddleware(SlowAPIASGIMiddleware):
    def __init__(self, app: ASGIApp, mcp_path: str = "/mcp") -> None:
        super().__init__(app)
        self._mcp_path = mcp_path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path") or ""
        if (
            scope["type"] != "http"
            or path in EXEMPT_PATHS
            or path == self._mcp_path
            or path.startswith(self._mcp_path + "/")
        ):
            await self.app(scope, receive, send)

            return
        application = scope["app"]
        limiter: Limiter = application.state.limiter
        if not limiter.enabled:
            await self.app(scope, receive, send)

            return
        handler = resolve_route_handler(application.routes, scope)
        if handler is None or _slowapi_finds_handler(application.routes, scope):
            await super().__call__(scope, receive, _guarded_send(send))

            return
        request = Request(scope, receive=receive, send=send)
        error_response, _ = await async_check_limits(limiter, request, handler, application)
        if error_response is not None:
            await error_response(scope, receive, send)

            return
        await self.app(scope, receive, send)


def _slowapi_finds_handler(routes: list[BaseRoute], scope: Scope) -> bool:
    for route in routes:
        match, _ = route.matches(scope)
        if match == Match.FULL and hasattr(route, "endpoint"):
            return True

    return False


def _guarded_send(send: Send) -> Send:
    sent_start = False

    async def guarded_send(message: Any) -> None:
        nonlocal sent_start
        if message["type"] == "http.response.start":
            if sent_start:
                return
            sent_start = True
        await send(message)

    return guarded_send


def install_rate_limiting(app: FastAPI, limiter: Limiter, mcp_path: str = "/mcp") -> None:
    app.state.limiter = limiter
    app.add_middleware(RateLimitMiddleware, mcp_path=mcp_path)


class McpRateLimitMiddleware(Middleware):
    def __init__(
        self,
        limiter: Limiter,
        default_limit: str,
        tool_limits: dict[str, str] | None = None,
        key_func: Callable[[Any], str] = get_remote_address,
        key_prefix: str = "",
    ) -> None:
        self._limiter = limiter
        self._default_item = _parse_limit(default_limit)
        self._key_func = key_func
        self._key_prefix = key_prefix
        self._items: dict[str, RateLimitItem] = {}
        for name, value in (tool_limits or {}).items():
            self._items[name] = _parse_limit(value)

    async def on_call_tool(
        self,
        context: MiddlewareContext[mt.CallToolRequestParams],
        call_next: CallNext[mt.CallToolRequestParams, Any],
    ) -> Any:
        message = getattr(context, "message", None)
        tool_name = str(getattr(message, "name", "unknown"))
        request = getattr(
            getattr(getattr(context, "fastmcp_context", None), "request_context", None),
            "request",
            None,
        )
        key = FALLBACK_KEY if request is None else self._key_func(request)
        item = self._items.get(tool_name, self._default_item)
        identifiers = [key, tool_name]
        if self._key_prefix:
            identifiers = [self._key_prefix, *identifiers]
        try:
            allowed = self._limiter.limiter.hit(item, *identifiers)
        except Exception:
            logger.warning("Rate limit storage unreachable, letting the MCP call through")
            allowed = True
        if not allowed:
            raise ToolError(f"rate_limited: Rate limit exceeded: {item}")
        return await call_next(context)
