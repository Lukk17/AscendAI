"""The IndexedDB shapes Playwright 1.60 restores, checked before an imported session is stored.

Playwright restores `origins[].indexedDB` on `new_context(storage_state=...)` with
`objectStore.add(record.value ?? parse(record.valueEncoded), record.key ?? parse(record.keyEncoded))`, and
any error there fails the whole context. An encoded key or value is the value format of Playwright's
utility script serializer, the one `parseEvaluationResultValue` reads.
"""

import base64
import binascii
import re
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any, Final, TypeGuard
from urllib.parse import urlsplit

KeyIdentity = tuple[object, ...]

MAX_INDEXED_DB_VERSION: Final[int] = 9_007_199_254_740_991
WEB_ORIGIN_SCHEMES: Final[frozenset[str]] = frozenset({"http", "https"})

_SPECIAL_VALUES: Final[frozenset[str]] = frozenset(
    {"null", "undefined", "NaN", "Infinity", "-Infinity", "-0"}
)
_SPECIAL_KEY_NUMBERS: Final[dict[str, float]] = {
    "Infinity": float("inf"),
    "-Infinity": float("-inf"),
    "-0": 0.0,
}
_TYPED_ARRAY_KINDS: Final[frozenset[str]] = frozenset(
    {"i8", "ui8", "ui8c", "i16", "ui16", "i32", "ui32", "f32", "f64", "bi64", "bui64"}
)
_REGULAR_EXPRESSION_FLAGS: Final[frozenset[str]] = frozenset("dgimsuyv")
_BIG_INTEGER: Final[re.Pattern[str]] = re.compile(r"-?[0-9]+")
_KEY_PATH_STEP_SEPARATOR: Final[str] = "."
_IDENTIFIER_DOLLAR: Final[str] = "$"
_IDENTIFIER_JOINERS: Final[str] = "‌‍"
_SINGLE_TAGS: Final[frozenset[str]] = frozenset({"v", "d", "u", "bi", "e", "r", "ta", "ab", "ref"})
_TYPED_ARRAY_FIELDS: Final[frozenset[str]] = frozenset({"b", "k"})
_BUFFER_FIELDS: Final[frozenset[str]] = frozenset({"b"})
_ORIGIN_EMPTY_ENDINGS: Final[tuple[str, ...]] = ("?", "#", ":")


def is_web_origin(origin: str) -> bool:
    """True when *origin* is exactly `scheme://host` or `scheme://host:port`, with scheme http or https."""
    try:
        parts = urlsplit(origin)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme not in WEB_ORIGIN_SCHEMES or not parts.hostname:
        return False
    if parts.username is not None or parts.password is not None:
        return False
    if parts.path or parts.query or parts.fragment or origin.endswith(_ORIGIN_EMPTY_ENDINGS):
        return False
    if any(char.isspace() or not char.isprintable() or char == "\\" for char in origin):
        return False

    return port is None or port > 0


def _is_identifier(step: str) -> bool:
    plain = step.replace(_IDENTIFIER_DOLLAR, "_")

    return plain[:1].isidentifier() and all(
        f"_{char}".isidentifier() or char in _IDENTIFIER_JOINERS for char in plain
    )


def is_key_path(path: str) -> bool:
    """True when *path* is a valid IndexedDB key path: empty, or identifiers joined by dots."""
    if path == "":
        return True

    return all(_is_identifier(step) for step in path.split(_KEY_PATH_STEP_SEPARATOR))


def is_key_path_array(paths: Sequence[str]) -> bool:
    """True when *paths* is a non-empty list of valid key paths."""
    return bool(paths) and all(is_key_path(path) for path in paths)


def _is_base64(text: object) -> bool:
    if not isinstance(text, str):
        return False
    try:
        base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return False

    return True


def _holds_strings(value: object, names: Iterable[str]) -> TypeGuard[dict[str, str]]:
    expected = set(names)

    return (
        isinstance(value, dict)
        and set(value) == expected
        and all(isinstance(value[name], str) for name in expected)
    )


def _is_regular_expression(value: object) -> bool:
    if not _holds_strings(value, ("p", "f")):
        return False
    flags = set(value["f"])

    return len(flags) == len(value["f"]) and flags <= _REGULAR_EXPRESSION_FLAGS and not {"u", "v"} <= flags


def _is_address(value: object) -> bool:
    return (
        isinstance(value, str) and bool(urlsplit(value).scheme) and not any(char.isspace() for char in value)
    )


def _is_binary(content: object, names: frozenset[str]) -> TypeGuard[dict[str, Any]]:
    return isinstance(content, dict) and set(content) == names and _is_base64(content["b"])


def _is_single_tag(tag: str, content: object) -> bool:
    match tag:
        case "v":
            return content in _SPECIAL_VALUES
        case "d":
            return isinstance(content, str)
        case "bi":
            return isinstance(content, str) and _BIG_INTEGER.fullmatch(content) is not None
        case "u":
            return _is_address(content)
        case "e":
            return _holds_strings(content, ("n", "m", "s"))
        case "r":
            return _is_regular_expression(content)
        case "ta":
            return _is_binary(content, _TYPED_ARRAY_FIELDS) and content["k"] in _TYPED_ARRAY_KINDS
        case "ab":
            return _is_binary(content, _BUFFER_FIELDS)
        case _:
            return _is_identifier_number(content)


def _is_identifier_number(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def is_serialized_value(value: object) -> bool:
    """True when *value* is in the format Playwright's utility script serializer writes."""
    if isinstance(value, bool | int | float | str):
        return True
    if not isinstance(value, dict):
        return False
    if len(value) == 1:
        ((tag, content),) = value.items()

        return tag in _SINGLE_TAGS and _is_single_tag(tag, content)
    if set(value) == {"a", "id"} and isinstance(value["a"], list):
        return _is_identifier_number(value["id"]) and all(is_serialized_value(item) for item in value["a"])
    if set(value) == {"o", "id"} and isinstance(value["o"], list):
        return _is_identifier_number(value["id"]) and all(
            isinstance(entry, dict)
            and set(entry) == {"k", "v"}
            and isinstance(entry["k"], str)
            and is_serialized_value(entry["v"])
            for entry in value["o"]
        )

    return False


def plain_key_identity(key: object) -> KeyIdentity | None:
    """The identity of a plain `key`, None when it is no number, string or array of those."""
    if isinstance(key, bool):
        return None
    if isinstance(key, int | float):
        return ("number", float(key))
    if isinstance(key, str):
        return ("string", key)
    if isinstance(key, list):
        items = [plain_key_identity(item) for item in key]
        if any(item is None for item in items):
            return None

        return ("array", *items)

    return None


def _is_date(text: str) -> bool:
    try:
        datetime.fromisoformat(text)
    except ValueError:
        return False

    return True


def encoded_key_identity(encoded: object) -> KeyIdentity | None:
    """The identity of a `keyEncoded`, None when it is no serialized value or decodes to no valid key."""
    if not is_serialized_value(encoded):
        return None
    if not isinstance(encoded, dict):
        return plain_key_identity(encoded)
    match encoded:
        case {"v": special} if special in _SPECIAL_KEY_NUMBERS:
            return ("number", _SPECIAL_KEY_NUMBERS[str(special)])
        case {"d": str(text)} if _is_date(text):
            return ("date", text)
        case {"ta": {"b": str(data)}} | {"ab": {"b": str(data)}}:
            return ("binary", data)
        case {"a": list(items)}:
            identities = [encoded_key_identity(item) for item in items]
            if any(identity is None for identity in identities):
                return None

            return ("array", *identities)

    return None


def in_line_key_identity(value: object, key_path: str | Sequence[str]) -> KeyIdentity | None:
    """The identity of the key a plain *value* holds at *key_path*, None when it holds no plain key there."""
    if not isinstance(key_path, str):
        parts = [in_line_key_identity(value, path) for path in key_path]
        if any(part is None for part in parts):
            return None

        return ("array", *parts)
    found = value
    for step in key_path.split(_KEY_PATH_STEP_SEPARATOR) if key_path else []:
        if not isinstance(found, dict) or step not in found:
            return None
        found = found[step]

    return plain_key_identity(found)
