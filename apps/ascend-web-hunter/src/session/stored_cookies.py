"""Stored cookies chosen per request by the rules of RFC 6265 section 5.4.

A stored cookie goes with a request only when the request host matches its domain (exactly, for a
host-only cookie), the request path matches its path, the request is https when the cookie is
Secure, and the cookie has not expired. The request host is compared in the form the browsers store a
cookie host in, see `request_cookie_host`. A Playwright cookie whose domain starts with a dot is a
domain cookie, every other one is host-only.
"""

import ipaddress
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final
from urllib.parse import urlsplit

from src.session.cookie_shape import is_cookie_domain, stored_cookie_host

_HTTPS_SCHEME: Final[str] = "https"
_ROOT_PATH: Final[str] = "/"
_DOMAIN_COOKIE_MARK: Final[str] = "."
_ADDRESS_OPEN: Final[str] = "["
_ADDRESS_CLOSE: Final[str] = "]"
_IPV6_SEPARATOR: Final[str] = ":"


def _is_address(host: str) -> bool:
    try:
        ipaddress.ip_address(host.removeprefix(_ADDRESS_OPEN).removesuffix(_ADDRESS_CLOSE))
    except ValueError:
        return False

    return True


def request_cookie_host(hostname: str) -> str | None:
    """The host the browsers store a cookie of a request to *hostname*, a URL hostname, under, or None.

    An IPv6 address comes back in brackets and a name in ASCII. None for a host the browsers send no
    stored cookie to, such as an address with a zone or a name with a trailing dot, which Chromium 148
    and Camoufox were both measured to send no cookie of the name without it.
    """
    form = f"{_ADDRESS_OPEN}{hostname}{_ADDRESS_CLOSE}" if _IPV6_SEPARATOR in hostname else hostname
    if hostname.endswith(_DOMAIN_COOKIE_MARK) or not is_cookie_domain(form):
        return None

    return stored_cookie_host(form)


def _path_matches(request_path: str, cookie_path: str) -> bool:
    if request_path == cookie_path:
        return True
    if not request_path.startswith(cookie_path):
        return False

    return cookie_path.endswith(_ROOT_PATH) or request_path[len(cookie_path)] == _ROOT_PATH


def _expiry(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, int | float) or raw <= 0:
        return None

    return float(raw)


@dataclass(frozen=True, slots=True)
class StoredCookie:
    name: str
    value: str
    domain: str
    host_only: bool
    path: str = _ROOT_PATH
    secure: bool = False
    expires: float | None = None

    @classmethod
    def from_playwright(cls, cookie: Mapping[str, Any]) -> "StoredCookie | None":
        """The cookie a Playwright storage_state entry describes, or None when its domain is no domain both
        browsers restore, such as a suffix after a leading dot."""
        name = cookie.get("name")
        value = cookie.get("value")
        raw_domain = str(cookie.get("domain") or "").strip()
        if not isinstance(name, str) or not isinstance(value, str) or not is_cookie_domain(raw_domain):
            return None
        path = cookie.get("path")

        return cls(
            name=name,
            value=value,
            domain=stored_cookie_host(raw_domain),
            host_only=not raw_domain.startswith(_DOMAIN_COOKIE_MARK),
            path=path if isinstance(path, str) and path.startswith(_ROOT_PATH) else _ROOT_PATH,
            secure=cookie.get("secure") is True,
            expires=_expiry(cookie.get("expires")),
        )

    def is_sent_to(self, host: str, path: str, is_https: bool, now: float) -> bool:
        """Whether a request to *host* and *path* carries this cookie at the time *now*."""
        if self.secure and not is_https:
            return False
        if self.expires is not None and self.expires <= now:
            return False

        return self._domain_matches(host) and _path_matches(path, self.path)

    def _domain_matches(self, host: str) -> bool:
        if host == self.domain:
            return True

        return not self.host_only and host.endswith(f".{self.domain}") and not _is_address(host)


@dataclass(frozen=True, slots=True)
class StoredCookies:
    cookies: tuple[StoredCookie, ...] = ()

    @classmethod
    def from_storage_state(cls, storage_state: Mapping[str, Any]) -> "StoredCookies":
        found = (StoredCookie.from_playwright(cookie) for cookie in storage_state.get("cookies", []))

        return cls(tuple(cookie for cookie in found if cookie is not None))

    def __bool__(self) -> bool:
        return bool(self.cookies)

    def for_url(self, url: str, now: float | None = None) -> tuple[StoredCookie, ...]:
        """The cookies a request to *url* carries, *now* defaulting to the current time."""
        parts = urlsplit(url)
        host = request_cookie_host(parts.hostname or "")
        if not host:
            return ()
        path = parts.path if parts.path.startswith(_ROOT_PATH) else _ROOT_PATH
        moment = time.time() if now is None else now
        is_https = parts.scheme == _HTTPS_SCHEME

        return tuple(cookie for cookie in self.cookies if cookie.is_sent_to(host, path, is_https, moment))
