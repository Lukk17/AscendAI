"""The cookie and localStorage shapes Chromium and Camoufox restore, checked before a session is stored.

Each rule refuses what makes Chromium or Camoufox fail the whole context, measured in both browsers on
2026-11-26. A cookie the browsers restore stays allowed, a space, a comma, a quote or text that is not
ASCII included. The domain rule is the one decided shape: a host name, optionally after one leading dot.
"""

from collections.abc import Iterable, Mapping
from typing import Final

COOKIE_MAX_NAME_AND_VALUE_BYTES: Final[int] = 4096
SESSION_COOKIE_EXPIRES: Final[float] = -1
COOKIE_MAX_EXPIRES_SECONDS: Final[float] = 253_402_300_799
LOCAL_STORAGE_MAX_UNITS_PER_ORIGIN: Final[int] = 5_000_000

_FIRST_PRINTABLE: Final[int] = 0x20
_DELETE: Final[int] = 0x7F
_SPACE: Final[str] = " "
_NAME_REFUSED: Final[frozenset[str]] = frozenset(";=")
_VALUE_REFUSED: Final[frozenset[str]] = frozenset(";")
_PATH_START: Final[str] = "/"
_PATH_REFUSED: Final[frozenset[str]] = frozenset("\x00\n\r;")
_PATH_REFUSED_AT_THE_END: Final[tuple[str, ...]] = (" ", "\t")
_DOMAIN_LEADING_DOT: Final[str] = "."
_DOMAIN_LABEL_CHARACTERS: Final[frozenset[str]] = frozenset("-_")
_SECURE_PREFIX: Final[str] = "__secure-"
_HOST_PREFIX: Final[str] = "__host-"
_HTTP_PREFIX: Final[str] = "__http-"
_HOST_HTTP_PREFIX: Final[str] = "__host-http-"
_PREFIXES: Final[tuple[str, ...]] = (_SECURE_PREFIX, _HOST_PREFIX, _HTTP_PREFIX)
_UTF_8: Final[str] = "utf-8"
_UTF_16: Final[str] = "utf-16-le"
_KEEP_LONE_SURROGATES: Final[str] = "surrogatepass"


def _holds_a_control_character(text: str) -> bool:
    return any(ord(char) < _FIRST_PRINTABLE or ord(char) == _DELETE for char in text)


def _is_cookie_text(text: str, refused: frozenset[str]) -> bool:
    return (
        not _holds_a_control_character(text)
        and not refused.intersection(text)
        and not text.startswith(_SPACE)
        and not text.endswith(_SPACE)
    )


def is_cookie_name(name: str) -> bool:
    """True when *name* holds no control character, no `;`, no `=` and no space at either end."""
    return _is_cookie_text(name, _NAME_REFUSED)


def is_cookie_value(value: str) -> bool:
    """True when *value* holds no control character, no `;` and no space at either end."""
    return _is_cookie_text(value, _VALUE_REFUSED)


def is_cookie_domain(domain: str) -> bool:
    """True when *domain* is a host name, optionally after one leading dot, with no port and no space."""
    host = domain.removeprefix(_DOMAIN_LEADING_DOT)

    return all(
        label and all(char.isalnum() or char in _DOMAIN_LABEL_CHARACTERS for char in label)
        for label in host.split(".")
    )


def is_cookie_path(path: str) -> bool:
    """True when *path* starts with a slash, holds no NUL, line break or `;`, and ends in no space or tab."""
    return (
        path.startswith(_PATH_START)
        and not _PATH_REFUSED.intersection(path)
        and not path.endswith(_PATH_REFUSED_AT_THE_END)
    )


def fits_cookie_size(name: str, value: str) -> bool:
    """True when *name* and *value* together take at most COOKIE_MAX_NAME_AND_VALUE_BYTES bytes of UTF-8."""
    return len(f"{name}{value}".encode(_UTF_8, _KEEP_LONE_SURROGATES)) <= COOKIE_MAX_NAME_AND_VALUE_BYTES


def is_cookie_expiry(expires: float) -> bool:
    """True when *expires* is SESSION_COOKIE_EXPIRES or 0 to COOKIE_MAX_EXPIRES_SECONDS seconds since 1970."""
    return expires == SESSION_COOKIE_EXPIRES or 0 <= expires <= COOKIE_MAX_EXPIRES_SECONDS


def fits_cookie_prefix(
    name: str, value: str, *, domain: str, path: str, secure: bool, http_only: bool
) -> bool:
    """True when the cookie meets the rules of the name prefix Chromium reads, in any letter case.

    A `__Secure-` name needs `secure`, `__Http-` needs `secure` and `http_only`, `__Host-` needs
    `secure`, a domain with no leading dot and the path `/`, and `__Host-Http-` needs all of those.
    A cookie with no name and a value that starts with a prefix never fits, and neither does a
    cookie with no name and no value.
    """
    if not name:
        return bool(value) and not value.lower().startswith(_PREFIXES)
    prefixed = name.lower()
    if prefixed.startswith(_PREFIXES) and not secure:
        return False
    if prefixed.startswith((_HTTP_PREFIX, _HOST_HTTP_PREFIX)) and not http_only:
        return False

    return not prefixed.startswith(_HOST_PREFIX) or (
        not domain.startswith(_DOMAIN_LEADING_DOT) and path == _PATH_START
    )


def is_restorable_cookie(cookie: Mapping[str, object]) -> bool:
    """True when *cookie*, in Playwright's storage_state shape, passes every rule of this module."""
    name, value, domain = cookie.get("name"), cookie.get("value"), cookie.get("domain")
    path, expires = cookie.get("path", _PATH_START), cookie.get("expires", SESSION_COOKIE_EXPIRES)
    if not (
        isinstance(name, str)
        and isinstance(value, str)
        and isinstance(domain, str)
        and isinstance(path, str)
        and isinstance(expires, int | float)
    ):
        return False

    return (
        is_cookie_name(name)
        and is_cookie_value(value)
        and is_cookie_domain(domain)
        and is_cookie_path(path)
        and fits_cookie_size(name, value)
        and is_cookie_expiry(expires)
        and fits_cookie_prefix(
            name,
            value,
            domain=domain,
            path=path,
            secure=cookie.get("secure") is True,
            http_only=cookie.get("httpOnly") is True,
        )
    )


def local_storage_units(items: Iterable[tuple[str, str]]) -> int:
    """The UTF-16 code units of every name and value in *items*, the way both browsers count their quota."""
    return sum(len(f"{name}{value}".encode(_UTF_16, _KEEP_LONE_SURROGATES)) // 2 for name, value in items)
