import re
from typing import Final
from urllib.parse import SplitResult, unquote, urlsplit

_USER_INFO_SEPARATOR: Final[str] = "@"
_PERCENT: Final[str] = "%"
_HOST_WITH_AN_IPV6_ZONE: Final[re.Pattern[str]] = re.compile(
    r"\[[0-9A-Fa-f:.]+%25[A-Za-z0-9._~-]+\](?::[0-9]*)?"
)


def has_percent_outside_an_ipv6_zone(parts: SplitResult) -> bool:
    """Whether the host or port holds percent-encoded text, which can be a user part with its @ encoded."""
    host_and_port = parts.netloc.rpartition(_USER_INFO_SEPARATOR)[2]

    return _PERCENT in host_and_port and not _HOST_WITH_AN_IPV6_ZONE.fullmatch(host_and_port)


def parsed_url(url: str) -> SplitResult | None:
    try:
        return urlsplit(url)
    except ValueError:
        return None


def url_origin(url: str) -> str:
    """Scheme, host and port of a URL, safe for a log line or an error message.

    Returns an empty string when the value does not parse, has no host, or holds an @ after its host or a
    percent-encoded host, so a value that only looks like a URL, or a user part the parser took for the host,
    is never shown.
    """
    parts = parsed_url(url)
    if parts is None or not parts.hostname or has_percent_outside_an_ipv6_zone(parts):
        return ""
    if "@" in unquote(parts.path + parts.query + parts.fragment):
        return ""
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    try:
        port = parts.port
    except ValueError:
        port = None
    authority = host if port is None else f"{host}:{port}"

    return f"{parts.scheme}://{authority}" if parts.scheme else f"//{authority}"
