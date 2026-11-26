"""The cookie and localStorage shapes Chromium and Camoufox restore, checked before an import is stored.

A cookie name is an RFC 6265 token and a value is cookie-octets, optionally in double quotes. A cookie
Chromium refuses, or a localStorage origin above the quota of either browser, fails the whole context.
"""

from collections.abc import Iterable
from typing import Final

COOKIE_MAX_NAME_AND_VALUE_BYTES: Final[int] = 4096
SESSION_COOKIE_EXPIRES: Final[float] = -1
COOKIE_MAX_EXPIRES_SECONDS: Final[float] = 253_402_300_799
LOCAL_STORAGE_MAX_UNITS_PER_ORIGIN: Final[int] = 5_000_000

_TOKEN_SEPARATORS: Final[frozenset[str]] = frozenset('()<>@,;:\\"/[]?={} \t')
_FIRST_VISIBLE_ASCII: Final[int] = 0x21
_LAST_VISIBLE_ASCII: Final[int] = 0x7E
_NOT_COOKIE_OCTETS: Final[frozenset[str]] = frozenset('",;\\')
_QUOTE: Final[str] = '"'
_DOMAIN_LEADING_DOT: Final[str] = "."
_DOMAIN_LABEL_CHARACTERS: Final[frozenset[str]] = frozenset("-_")
_PATH_START: Final[str] = "/"
_PATH_REFUSED: Final[str] = ";"
_FIRST_PRINTABLE: Final[int] = 0x20
_DELETE: Final[int] = 0x7F
_UTF_8: Final[str] = "utf-8"
_UTF_16: Final[str] = "utf-16-le"
_KEEP_LONE_SURROGATES: Final[str] = "surrogatepass"


def _is_visible_ascii(char: str) -> bool:
    return _FIRST_VISIBLE_ASCII <= ord(char) <= _LAST_VISIBLE_ASCII


def is_cookie_name(name: str) -> bool:
    """True when *name* is an RFC 6265 token: visible ASCII with no separator, at least one character."""
    return bool(name) and all(_is_visible_ascii(char) and char not in _TOKEN_SEPARATORS for char in name)


def is_cookie_value(value: str) -> bool:
    """True when *value* is RFC 6265 cookie-octets, optionally inside one pair of double quotes."""
    quoted = len(value) > 1 and value.startswith(_QUOTE) and value.endswith(_QUOTE)
    octets = value[1:-1] if quoted else value

    return all(_is_visible_ascii(char) and char not in _NOT_COOKIE_OCTETS for char in octets)


def is_cookie_domain(domain: str) -> bool:
    """True when *domain* is a host name, optionally after one leading dot, with no port and no space."""
    host = domain.removeprefix(_DOMAIN_LEADING_DOT)

    return all(
        label and all(char.isalnum() or char in _DOMAIN_LABEL_CHARACTERS for char in label)
        for label in host.split(".")
    )


def is_cookie_path(path: str) -> bool:
    """True when *path* starts with a slash and holds no control character and no semicolon."""
    return path.startswith(_PATH_START) and all(
        ord(char) >= _FIRST_PRINTABLE and ord(char) != _DELETE and char != _PATH_REFUSED for char in path
    )


def fits_cookie_size(name: str, value: str) -> bool:
    """True when *name* and *value* together take at most COOKIE_MAX_NAME_AND_VALUE_BYTES bytes of UTF-8."""
    return len(f"{name}{value}".encode(_UTF_8, _KEEP_LONE_SURROGATES)) <= COOKIE_MAX_NAME_AND_VALUE_BYTES


def is_cookie_expiry(expires: float) -> bool:
    """True when *expires* is SESSION_COOKIE_EXPIRES or 0 to COOKIE_MAX_EXPIRES_SECONDS seconds since 1970."""
    return expires == SESSION_COOKIE_EXPIRES or 0 <= expires <= COOKIE_MAX_EXPIRES_SECONDS


def local_storage_units(items: Iterable[tuple[str, str]]) -> int:
    """The UTF-16 code units of every name and value in *items*, the way both browsers count their quota."""
    return sum(len(f"{name}{value}".encode(_UTF_16, _KEEP_LONE_SURROGATES)) // 2 for name, value in items)
