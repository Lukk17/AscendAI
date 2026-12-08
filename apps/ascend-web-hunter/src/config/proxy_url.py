"""The one shape of PROXY_URL and CRAWL_PROXY_URL that curl and the browser tunnel read alike."""

import ipaddress
import re
from typing import Final
from urllib.parse import unquote

HIGHEST_PORT: Final[int] = 65535
_PRINTABLE_ESCAPE: Final[str] = r"%(?:[2-6][0-9A-Fa-f]|7[0-9A-Ea-e]|[89A-Fa-f][0-9A-Fa-f])"
_USER_INFO_TEXT: Final[str] = rf"(?:[A-Za-z0-9._~-]|{_PRINTABLE_ESCAPE})*"
_PROXY_URL: Final[re.Pattern[str]] = re.compile(
    rf"https?://(?:{_USER_INFO_TEXT}(?::{_USER_INFO_TEXT})?@)?"
    r"(?:[A-Za-z0-9._~-]+|\[(?P<address>[0-9A-Fa-f:.]+)\])"
    r":(?P<port>[0-9]{1,5})"
)


def require_proxy_url(setting: str, url: str) -> None:
    """Refuse *url* unless it is empty or an http or https proxy URL in the one shape, naming only *setting*.

    Raises:
        ValueError: naming *setting* and the shape, never a part of *url*.
    """
    if url and not _is_proxy_url(url):
        raise ValueError(
            f"{setting} is not an http:// or https:// proxy URL with a host and a port and nothing after it, "
            "percent-encode reserved characters in the user name and password"
        )


def _is_proxy_url(url: str) -> bool:
    shape = _PROXY_URL.fullmatch(url)
    if shape is None or not 1 <= int(shape["port"]) <= HIGHEST_PORT:
        return False
    try:
        unquote(url, errors="strict")
        if shape["address"] is not None:
            ipaddress.IPv6Address(shape["address"])
    except ValueError:
        return False

    return True
