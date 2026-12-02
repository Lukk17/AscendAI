"""The cookie and localStorage shapes Chromium and Camoufox restore, checked before a session is stored.

Each rule refuses what makes Chromium or Camoufox fail the whole context, measured in both browsers on
2026-11-26. A cookie the browsers restore stays allowed, a space, a comma, a quote or text that is not
ASCII included. A domain passes the Unicode domain mapping both browsers apply, and a code point Python's
own Unicode tables do not know is refused. So is a host of more than 253 characters or with a label of
more than 63, before any label is decoded.
"""

import codecs
import ipaddress
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Final
from urllib.parse import urlsplit

import idna

from src.session.site import fits_host_lengths, is_public_suffix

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
_LABEL_SEPARATOR: Final[str] = "."
_DOMAIN_REFUSED: Final[frozenset[str]] = frozenset(" #%/:<>?@[\\]^|")
_DOMAIN_REFUSED_AFTER_A_LEADING_DOT: Final[str] = ";"
_PORT_SEPARATOR: Final[str] = ":"
_ADDRESS_OPEN: Final[str] = "["
_ADDRESS_CLOSE: Final[str] = "]"
_ADDRESS_ZONE: Final[str] = "%"
_USERINFO_END: Final[str] = "@"
_SCHEME_END: Final[str] = "://"
_DEFAULT_PORTS: Final[dict[str, int]] = {"http": 80, "https": 443}
_HIGHEST_PORT: Final[int] = 65_535
_PORT_MAX_DIGITS: Final[int] = 5
_DECIMAL_DIGITS: Final[frozenset[str]] = frozenset("0123456789")
_OCTAL_DIGITS: Final[frozenset[str]] = frozenset("01234567")
_HEX_DIGITS: Final[frozenset[str]] = frozenset("0123456789abcdef")
_HEX_PREFIX: Final[str] = "0x"
_OCTAL_PREFIX: Final[str] = "0"
_ZERO: Final[str] = "0"
_DECIMAL: Final[int] = 10
_OCTAL: Final[int] = 8
_HEX: Final[int] = 16
_IPV4_MAX_PARTS: Final[int] = 4
_IPV4_PART_MAX: Final[int] = 255
_IPV4_PART_RANGE: Final[int] = 256
_IPV4_MAX_SIGNIFICANT_DIGITS: Final[int] = 11
_IPV6_PIECE_BYTES: Final[int] = 2
_IPV6_PIECE_SEPARATOR: Final[str] = ":"
_IPV6_COMPRESSED_RUN: Final[str] = "::"
_ACE_PREFIX: Final[str] = "xn--"
_RIGHT_TO_LEFT: Final[frozenset[str]] = frozenset({"R", "AL", "AN"})
_JOINERS: Final[frozenset[str]] = frozenset("\u200c\u200d")
_COMBINING_MARK: Final[str] = "M"
_UNASSIGNED: Final[str] = "Cn"
_NORMAL_FORM: Final = "NFC"
_PUNYCODE: Final[str] = "punycode"
_ASCII: Final[str] = "ascii"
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
    """True when both browsers restore a cookie of *domain*, a host or an address with an optional port."""
    return _stored_host(domain) is not None


def stored_cookie_host(domain: str) -> str:
    """The host the browsers store a cookie of *domain* under, with no dot at either end, no port, in ASCII.

    Text that is no cookie domain, such as an address with a scheme, comes back in lower case without its
    leading dots.
    """
    return _stored_host(domain) or domain.lstrip(_DOMAIN_LEADING_DOT).lower()


def canonical_cookie_domain(domain: str) -> str:
    """*domain* as the browsers store it: its `stored_cookie_host`, after a leading dot when it has one."""
    host = stored_cookie_host(domain)

    return _DOMAIN_LEADING_DOT + host if domain.startswith(_DOMAIN_LEADING_DOT) else host


def url_host(url: str) -> str | None:
    """The host of *url* as written, after the last at sign and without port, an address in its brackets.

    None when *url* does not parse or names no host. Unlike `urlsplit`, the text is not lower-cased, so
    `browser_host` maps it as a browser does.
    """
    try:
        netloc = urlsplit(url).netloc
    except ValueError:
        return None
    host_and_port = netloc.rpartition(_USERINFO_END)[2]
    if host_and_port.startswith(_ADDRESS_OPEN):
        address, close = host_and_port.partition(_ADDRESS_CLOSE)[:2]
        host = address + close
    else:
        host = host_and_port.partition(_PORT_SEPARATOR)[0]

    return host or None


def browser_host(host: str) -> str | None:
    """*host*, a URL host as `urlsplit` or `url_host` gives it, in the form a browser reaches, None for none.

    A name comes back in ASCII and lower case with the dot at its end kept, an address in the form the URL
    standard writes it, without brackets. A host in brackets is an IPv6 address or has no form.
    """
    if host.startswith(_ADDRESS_OPEN) or _PORT_SEPARATOR in host:
        bracketed = host if host.startswith(_ADDRESS_OPEN) else _ADDRESS_OPEN + host + _ADDRESS_CLOSE
        address = _address_host(bracketed)

        return None if address is None else address.removeprefix(_ADDRESS_OPEN).removesuffix(_ADDRESS_CLOSE)
    stored = _stored_host(host)
    if (
        stored is None
        or not (_mapped_host(host) or "").endswith(_LABEL_SEPARATOR)
        or _ends_in_a_number(stored.split(_LABEL_SEPARATOR))
    ):
        return stored

    return stored + _LABEL_SEPARATOR


def browser_origin(origin: str) -> str:
    """*origin* as a browser serializes it: scheme and host in lower case, the host in ASCII, and no port
    when it is the default of the scheme. *origin* unchanged when it names no scheme or no host a browser
    reaches."""
    try:
        parts = urlsplit(origin)
        port = parts.port
    except ValueError:
        return origin
    written_host = url_host(origin)
    host = browser_host(written_host) if written_host else None
    if not parts.scheme or host is None:
        return origin
    scheme = parts.scheme.lower()
    shown_host = _ADDRESS_OPEN + host + _ADDRESS_CLOSE if _PORT_SEPARATOR in host else host
    shown_port = "" if port in {None, _DEFAULT_PORTS.get(scheme)} else f"{_PORT_SEPARATOR}{port}"

    return f"{scheme}{_SCHEME_END}{shown_host}{shown_port}"


def _stored_host(domain: str) -> str | None:
    after_a_leading_dot = domain.startswith(_DOMAIN_LEADING_DOT)
    host_and_port = _split_port(domain.removeprefix(_DOMAIN_LEADING_DOT))
    if host_and_port is None:
        return None
    host, has_port = host_and_port
    if (after_a_leading_dot and has_port) or not fits_host_lengths(host):
        return None
    if host.startswith(_ADDRESS_OPEN):
        return None if after_a_leading_dot else _address_host(host)

    return _name_host(host, after_a_leading_dot=after_a_leading_dot)


def _split_port(text: str) -> tuple[str, bool] | None:
    if text.startswith(_ADDRESS_OPEN):
        address, close, tail = text.partition(_ADDRESS_CLOSE)
        host = address + close
    else:
        host, separator, port = text.partition(_PORT_SEPARATOR)
        tail = separator + port
    if not tail:
        return host, False
    port = tail.removeprefix(_PORT_SEPARATOR)

    return (host, True) if port != tail and _is_port(port) else None


def _is_port(port: str) -> bool:
    significant = port.lstrip(_ZERO)

    return (
        _DECIMAL_DIGITS.issuperset(port)
        and len(significant) <= _PORT_MAX_DIGITS
        and int(significant or _ZERO) <= _HIGHEST_PORT
    )


def _address_host(host: str) -> str | None:
    address = host.removeprefix(_ADDRESS_OPEN).removesuffix(_ADDRESS_CLOSE)
    if not host.endswith(_ADDRESS_CLOSE) or _ADDRESS_ZONE in address:
        return None
    try:
        packed = ipaddress.IPv6Address(address).packed
    except ValueError:
        return None

    return _ADDRESS_OPEN + _serialized_ipv6(packed) + _ADDRESS_CLOSE


def _serialized_ipv6(packed: bytes) -> str:
    """*packed* as the URL standard writes an IPv6 address: lower case hex pieces, the first longest run of
    two or more zero pieces written as `::`.
    """
    pieces = [
        int.from_bytes(packed[start : start + _IPV6_PIECE_BYTES])
        for start in range(0, len(packed), _IPV6_PIECE_BYTES)
    ]
    run_start, run_length, start = 0, 1, 0
    while start < len(pieces):
        end = start
        while end < len(pieces) and pieces[end] == 0:
            end += 1
        if end - start > run_length:
            run_start, run_length = start, end - start
        start = max(end, start + 1)
    texts = [f"{piece:x}" for piece in pieces]
    if run_length == 1:
        return _IPV6_PIECE_SEPARATOR.join(texts)

    return (
        _IPV6_PIECE_SEPARATOR.join(texts[:run_start])
        + _IPV6_COMPRESSED_RUN
        + _IPV6_PIECE_SEPARATOR.join(texts[run_start + run_length :])
    )


def _name_host(host: str, *, after_a_leading_dot: bool) -> str | None:
    labels = _mapped_labels(host, after_a_leading_dot=after_a_leading_dot)
    if labels is None:
        return None
    unicode_labels = [_unicode_label(label) for label in labels]
    if not all(unicode_labels) or not _is_bidi_name([label for label in unicode_labels if label]):
        return None
    if _ends_in_a_number(labels):
        return None if after_a_leading_dot else _ipv4_address(labels)
    name = _LABEL_SEPARATOR.join(labels)
    if after_a_leading_dot and (len(labels) == 1 or is_public_suffix(name)):
        return None

    return name


def _mapped_labels(host: str, *, after_a_leading_dot: bool) -> list[str] | None:
    mapped = _mapped_host(host)
    if mapped is None or _holds_a_control_character(mapped) or not _DOMAIN_REFUSED.isdisjoint(mapped):
        return None
    if after_a_leading_dot and _DOMAIN_REFUSED_AFTER_A_LEADING_DOT in mapped:
        return None
    labels = mapped.split(_LABEL_SEPARATOR)
    if len(labels) > 1 and not labels[-1]:
        labels.pop()

    return None if "" in labels else [_ascii_label(label) for label in labels]


def _mapped_host(host: str) -> str | None:
    if any(not char.isascii() and unicodedata.category(char) == _UNASSIGNED for char in host):
        return None
    try:
        return _LABEL_SEPARATOR.join(
            label.lower() if label.isascii() else idna.uts46_remap(label, std3_rules=False)
            for label in host.split(_LABEL_SEPARATOR)
        )
    except idna.IDNAError:
        return None


def _ascii_label(label: str) -> str:
    if label.isascii():
        return label

    return _ACE_PREFIX + label.encode(_PUNYCODE).decode(_ASCII)


def _unicode_label(label: str) -> str | None:
    if not label.startswith(_ACE_PREFIX):
        return label
    decoded = _decoded_punycode(label.removeprefix(_ACE_PREFIX))
    if decoded is None or decoded.isascii() or _mapped_host(decoded) != decoded:
        return None

    return decoded if _is_valid_unicode_label(decoded) else None


def _decoded_punycode(encoded: str) -> str | None:
    try:
        return codecs.decode(encoded.encode(_ASCII), _PUNYCODE)
    except (UnicodeError, ValueError, OverflowError):
        return None


def _is_valid_unicode_label(label: str) -> bool:
    return (
        unicodedata.normalize(_NORMAL_FORM, label) == label
        and not unicodedata.category(label[0]).startswith(_COMBINING_MARK)
        and all(
            idna.valid_contextj(label, position) for position, char in enumerate(label) if char in _JOINERS
        )
    )


def _is_bidi_name(labels: list[str]) -> bool:
    if all(unicodedata.bidirectional(char) not in _RIGHT_TO_LEFT for label in labels for char in label):
        return True
    try:
        return all(idna.check_bidi(label, check_ltr=True) for label in labels)
    except idna.IDNABidiError:
        return False


def _ends_in_a_number(labels: list[str]) -> bool:
    last = labels[-1]

    return _DECIMAL_DIGITS.issuperset(last) or (
        last.startswith(_HEX_PREFIX) and _HEX_DIGITS.issuperset(last.removeprefix(_HEX_PREFIX))
    )


def _ipv4_address(labels: list[str]) -> str | None:
    """The dotted decimal address *labels* name as the URL standard reads them, None when they name none."""
    numbers = [_ipv4_number(label) for label in labels]
    if len(numbers) > _IPV4_MAX_PARTS or None in numbers:
        return None
    *leading, last = [number for number in numbers if number is not None]
    if any(number > _IPV4_PART_MAX for number in leading) or last >= _IPV4_PART_RANGE ** (
        _IPV4_MAX_PARTS + 1 - len(numbers)
    ):
        return None
    value = last + sum(
        number * _IPV4_PART_RANGE ** (_IPV4_MAX_PARTS - 1 - position)
        for position, number in enumerate(leading)
    )

    return str(ipaddress.IPv4Address(value))


def _ipv4_number(part: str) -> int | None:
    if part.startswith(_HEX_PREFIX):
        digits, base, allowed = part.removeprefix(_HEX_PREFIX), _HEX, _HEX_DIGITS
    elif len(part) > 1 and part.startswith(_OCTAL_PREFIX):
        digits, base, allowed = part.removeprefix(_OCTAL_PREFIX), _OCTAL, _OCTAL_DIGITS
    else:
        digits, base, allowed = part, _DECIMAL, _DECIMAL_DIGITS
    significant = digits.lstrip(_ZERO)
    if not allowed.issuperset(digits) or len(significant) > _IPV4_MAX_SIGNIFICANT_DIGITS:
        return None

    return int(significant or _ZERO, base)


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
