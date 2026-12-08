"""The one place that masks the secrets of a service in every text that leaves it as a log line or a span."""

import json
import re
import threading
from collections.abc import Callable, Iterable, Iterator
from typing import Any, Final
from urllib.parse import parse_qsl, quote, quote_plus, unquote

from ascend_python_common.startup_banner import MASKED_VALUE, USER_INFO_RE
from ascend_python_common.url_parts import parsed_url, url_origin

MASKING_FAILED: Final[str] = "text withheld, it could not be shown with its secrets masked"
SHORTEST_SECRET_MASKED_INSIDE_A_WORD: Final[int] = 8
LOCAL_SETUP_PLACEHOLDERS: Final[frozenset[str]] = frozenset(
    {
        "admin",
        "password",
        "sk_local",
        "redis://host.docker.internal:6379/0",
        "redis://redis:6379/0",
    }
)
_URL_MARK: Final[str] = "://"
_CREDENTIAL_QUERY_KEY: Final[str] = "password"
_MATCHES_NOTHING: Final[str] = r"(?!)"
_WORD_START_OR_SYMBOL: Final[str] = r"(?:\b|(?=\W))"
_WORD_END_OR_SYMBOL: Final[str] = r"(?:\b|(?<=\W))"
_PERCENT_ESCAPE: Final[re.Pattern[str]] = re.compile(r"%[0-9A-F]{2}")
_ENCODINGS: Final[tuple[Callable[[str], str], ...]] = (
    quote,
    lambda text: quote(text, safe=""),
    lambda text: _PERCENT_ESCAPE.sub(lambda escape: escape[0].lower(), quote(text, safe="")),
    quote_plus,
    lambda text: json.dumps(text)[1:-1],
    lambda text: json.dumps(text, ensure_ascii=False)[1:-1],
    lambda text: repr(text)[1:-1],
    lambda text: ascii(text)[1:-1],
    lambda text: repr(text.encode())[2:-1],
)


class SecretMasker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._shown: dict[str, str] = {}
        self._pattern = re.compile(_MATCHES_NOTHING)

    def register(self, secrets: Iterable[str]) -> None:
        """Mask each of *secrets* from now on, and the credentials inside each that is a URL."""
        with self._lock:
            for secret in secrets:
                self._shown.update(_shown_for(secret))
            longest_first = sorted(self._shown, key=len, reverse=True)
            self._pattern = re.compile("|".join(map(_pattern_of, longest_first)) or _MATCHES_NOTHING)

    def mask(self, text: str) -> str:
        masked = self._pattern.sub(lambda match: self._shown[match[0]], text)

        return USER_INFO_RE.sub(rf"\1{MASKED_VALUE}\2", masked)

    def mask_values(self, value: Any) -> Any:
        """*value* with every text in it masked, in the keys and members of a dict and a list too."""
        if isinstance(value, str):
            return self.mask(value)
        if isinstance(value, dict):
            return {self.mask(key): self.mask_values(member) for key, member in value.items()}
        if isinstance(value, list):
            return [self.mask_values(member) for member in value]

        return value


secret_masker: Final[SecretMasker] = SecretMasker()


def mask_or_withhold(text: str) -> str:
    """*text* masked, or a note in its place when masking fails."""
    try:
        return secret_masker.mask(text)
    except Exception as exc:
        return f"{MASKING_FAILED} ({type(exc).__name__})"


def _shown_for(secret: str) -> dict[str, str]:
    credentials = set[str]().union(*map(_spellings, _credentials_in(secret)))
    origin = url_origin(secret) if _URL_MARK in secret else ""

    return dict.fromkeys(credentials, MASKED_VALUE) | dict.fromkeys(
        _spellings(secret), origin or MASKED_VALUE
    )


def _credentials_in(secret: str) -> Iterator[str]:
    parts = parsed_url(secret)
    if parts is None or _URL_MARK not in secret:
        return
    yield parts.password or parts.username or ""
    for key, value in parse_qsl(parts.query):
        if _CREDENTIAL_QUERY_KEY in key:
            yield value


def _spellings(secret: str) -> set[str]:
    if secret.strip() in LOCAL_SETUP_PLACEHOLDERS:
        return set()
    plain = {text for text in (secret, secret.strip(), unquote(secret)) if text.strip()}

    return plain | {encode(text) for text in plain for encode in _ENCODINGS}


def _pattern_of(spelling: str) -> str:
    pattern = re.escape(spelling)
    if len(spelling) >= SHORTEST_SECRET_MASKED_INSIDE_A_WORD:
        return pattern

    return f"{_WORD_START_OR_SYMBOL}{pattern}{_WORD_END_OR_SYMBOL}"
