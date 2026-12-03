"""The one place that masks the secrets of a service in every text that leaves it as a log line or a span."""

import json
import re
import threading
from collections.abc import Iterable, Iterator
from typing import Any, Final
from urllib.parse import parse_qsl, quote, quote_plus, unquote

from ascend_python_common.startup_banner import MASKED_VALUE, USER_INFO_RE
from ascend_python_common.url_parts import parsed_url, url_origin

MASKING_FAILED: Final[str] = "text withheld, it could not be shown with its secrets masked"
SHORTEST_SECRET_MASKED_INSIDE_A_WORD: Final[int] = 8
_LONGEST_ESCAPE: Final[int] = 8
_URL_MARK: Final[str] = "://"
_CREDENTIAL_QUERY_KEY: Final[str] = "password"
_ESCAPED_AS_THEMSELVES: Final[str] = "'\"/"
_BACKSLASHES_OR_CHARACTER: Final[re.Pattern[str]] = re.compile(r"\\+|.", re.DOTALL)
_WORD_CHARACTER: Final[re.Pattern[str]] = re.compile(r"\w")
_WORD_STARTS_AFTER: Final[tuple[str, ...]] = (
    r"\\[abfnrtv]",
    r"\\x[0-9A-Fa-f]{2}",
    r"\\u[0-9A-Fa-f]{4}",
    "%[0-9A-Fa-f]{2}",
    r"\x1b\[\d\dm",
)
_WORD_END: Final[str] = r"(?!\w)"


class SecretMasker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._shown: dict[str, str] = {}
        self._patterns: tuple[tuple[re.Pattern[str], str], ...] = ()

    def register(self, secrets: Iterable[str]) -> None:
        """Mask each of *secrets* from now on, and the credentials inside each that is a URL."""
        with self._lock:
            for secret in secrets:
                self._shown.update(_shown_for(secret))
            longest_first = sorted(self._shown, key=len, reverse=True)
            self._patterns = tuple(
                (_pattern_of(text), self._shown[text].replace("\\", r"\\")) for text in longest_first
            )

    def mask(self, text: str) -> str:
        for pattern, shown in self._patterns:
            text = pattern.sub(shown, text)

        return USER_INFO_RE.sub(rf"\1{MASKED_VALUE}\2", text)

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


def _shown_for(secret: str) -> Iterator[tuple[str, str]]:
    for credential in _credentials_in(secret):
        yield from _spelled(credential, MASKED_VALUE)
    origin = url_origin(secret) if _URL_MARK in secret else ""
    yield from _spelled(secret, origin or MASKED_VALUE)


def _spelled(secret: str, shown: str) -> Iterator[tuple[str, str]]:
    for text in (secret, secret.strip(), unquote(secret)):
        if text.strip():
            yield text, shown


def _credentials_in(secret: str) -> Iterator[str]:
    parts = parsed_url(secret)
    if parts is None or _URL_MARK not in secret:
        return
    yield parts.password or parts.username or ""
    for key, value in parse_qsl(parts.query):
        if _CREDENTIAL_QUERY_KEY in key:
            yield value


def _pattern_of(secret: str) -> re.Pattern[str]:
    first, *rest = (_any_spelling(token) for token in _BACKSLASHES_OR_CHARACTER.findall(secret))
    pattern = "".join(rest)
    if len(secret) >= SHORTEST_SECRET_MASKED_INSIDE_A_WORD:
        return re.compile(first + pattern)
    if _WORD_CHARACTER.match(secret[0]):
        first = (
            f"{first}{_word_start_before(secret[0])}"
            if first == secret[0]
            else _word_start_before("") + first
        )
    if _WORD_CHARACTER.match(secret[-1]):
        pattern += _WORD_END

    return re.compile(first + pattern)


def _word_start_before(read: str) -> str:
    """A check that a word starts here, or before the one character *read* that is already matched."""
    escapes = "|".join(f"(?<={escape}{read})" for escape in _WORD_STARTS_AFTER)

    return rf"(?:(?<!\w{read})|{escapes})"


def _any_spelling(token: str) -> str:
    """A pattern of *token*, one character or a run of backslashes, plain, escaped or percent-encoded."""
    if token.startswith("\\"):
        return rf"(?:\\{{{len(token)},{len(token) * _LONGEST_ESCAPE}}}|(?i:{_escapes(quote(token))}))"
    spellings = {
        quote(token, safe=""),
        quote_plus(token),
        json.dumps(token)[1:-1],
        ascii(token)[1:-1],
        repr(token.encode())[2:-1],
    }
    if token in _ESCAPED_AS_THEMSELVES:
        spellings.add(f"\\{token}")
    spellings.discard(token)
    if not spellings:
        return re.escape(token)
    written = "|".join(_escapes(spelling) for spelling in sorted(spellings))

    return f"(?:{re.escape(token)}|(?i:{written}))"


def _escapes(spelling: str) -> str:
    return (
        re.escape(spelling).replace(re.escape("\\"), rf"\\{{1,{_LONGEST_ESCAPE}}}").replace("%", "%(?:25)*")
    )
