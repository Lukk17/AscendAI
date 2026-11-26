"""The IndexedDB shapes Playwright 1.60 restores, checked before an imported session is stored.

Playwright restores `origins[].indexedDB` on `new_context(storage_state=...)` with
`objectStore.add(record.value ?? parse(record.valueEncoded), record.key ?? parse(record.keyEncoded))`, and
any error there fails the whole context. An encoded key or value is the value format of Playwright's
utility script serializer, the one `parseEvaluationResultValue` reads.
"""

import base64
import binascii
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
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


def _value_at(value: object, key_path: str) -> object:
    found = value
    for step in key_path.split(_KEY_PATH_STEP_SEPARATOR) if key_path else []:
        if not isinstance(found, dict) or step not in found:
            return None
        found = found[step]

    return found


def in_line_key_identity(value: object, key_path: str | Sequence[str]) -> KeyIdentity | None:
    """The identity of the key a plain *value* holds at *key_path*, None when it holds no plain key there."""
    if not isinstance(key_path, str):
        parts = [in_line_key_identity(value, path) for path in key_path]
        if any(part is None for part in parts):
            return None

        return ("array", *parts)

    return plain_key_identity(_value_at(value, key_path))


def _index_keys(value: object, key_path: str | Sequence[str], multi_entry: bool) -> frozenset[KeyIdentity]:
    found = _value_at(value, key_path) if isinstance(key_path, str) else None
    if multi_entry and isinstance(found, list):
        items = (plain_key_identity(item) for item in found)

        return frozenset(item for item in items if item is not None)
    key = in_line_key_identity(value, key_path)

    return frozenset() if key is None else frozenset({key})


def _key_path_of(shape: Mapping[str, Any]) -> str | list[str] | None:
    key_path_array: list[str] | None = shape.get("keyPathArray")

    return key_path_array if key_path_array is not None else shape.get("keyPath")


@dataclass(frozen=True, slots=True)
class UnrestorableRecord:
    """A record Playwright cannot add: its position in the store's records and why."""

    position: int
    reason: str


@dataclass(frozen=True, slots=True)
class _UniqueIndex:
    key_path: str | list[str]
    multi_entry: bool


_KEY_REFUSED: Final[str] = "a key must be a number, a string or an array of those"
_ENCODED_KEY_REFUSED: Final[str] = (
    "a keyEncoded must be a serialized Playwright value that is a valid IndexedDB key"
)
_ENCODED_VALUE_REFUSED: Final[str] = "a valueEncoded must be a serialized Playwright value"
_KEY_BESIDE_A_KEY_PATH: Final[str] = "a store with a key path takes no key and no keyEncoded"
_VALUE_MISSING: Final[str] = "a store with a key path needs a value or valueEncoded in every record"
_KEY_MISSING: Final[str] = (
    "a store with no key path and no autoIncrement needs a key or keyEncoded in every record"
)
_IN_LINE_KEY_MISSING: Final[str] = (
    "a store with a key path and no autoIncrement needs a valid key in every value"
)
_KEY_REPEATED: Final[str] = "must not hold two records of one key"
_UNIQUE_KEY_REPEATED: Final[str] = "must not hold two records of one key of a unique index"


def _record_key(
    record: Mapping[str, Any], key_path: str | list[str] | None, auto_increment: bool
) -> tuple[KeyIdentity | None, str | None]:
    key, key_encoded = record.get("key"), record.get("keyEncoded")
    value, value_encoded = record.get("value"), record.get("valueEncoded")
    if key is not None and plain_key_identity(key) is None:
        return None, _KEY_REFUSED
    if key_encoded is not None and encoded_key_identity(key_encoded) is None:
        return None, _ENCODED_KEY_REFUSED
    if value_encoded is not None and not is_serialized_value(value_encoded):
        return None, _ENCODED_VALUE_REFUSED
    carries_key = key is not None or key_encoded is not None
    if key_path is None:
        if not carries_key:
            return None, (None if auto_increment else _KEY_MISSING)

        return (plain_key_identity(key) if key is not None else encoded_key_identity(key_encoded)), None
    if carries_key:
        return None, _KEY_BESIDE_A_KEY_PATH
    if value is None and value_encoded is None:
        return None, _VALUE_MISSING
    in_line = in_line_key_identity(value, key_path)
    if in_line is None and value is not None and not auto_increment:
        return None, _IN_LINE_KEY_MISSING

    return in_line, None


def _unique_indexes(store: Mapping[str, Any]) -> list[_UniqueIndex]:
    indexes: list[Mapping[str, Any]] = store.get("indexes") or []
    found = ((_key_path_of(index), index) for index in indexes if index.get("unique") is True)

    return [
        _UniqueIndex(key_path, index.get("multiEntry") is True)
        for key_path, index in found
        if key_path is not None
    ]


def unrestorable_records(store: Mapping[str, Any]) -> list[UnrestorableRecord]:
    """Each record of *store* Playwright 1.60 cannot add, in the order its restore adds them.

    A record whose key, or plain value's key in a unique index, a record kept before it already holds is
    refused, so the records left restore together. A unique index key held by a valueEncoded is not read.
    """
    key_path = _key_path_of(store)
    auto_increment = store.get("autoIncrement") is True
    unique_indexes = _unique_indexes(store)
    kept_keys: set[KeyIdentity] = set()
    kept_index_keys: list[set[KeyIdentity]] = [set() for _ in unique_indexes]
    refused: list[UnrestorableRecord] = []
    records: list[Mapping[str, Any]] = store.get("records") or []
    for position, record in enumerate(records):
        key, reason = _record_key(record, key_path, auto_increment)
        value = record.get("value")
        index_keys = [
            _index_keys(value, index.key_path, index.multi_entry) if value is not None else frozenset()
            for index in unique_indexes
        ]
        if reason is None and key is not None and key in kept_keys:
            reason = _KEY_REPEATED
        if reason is None and any(
            keys & kept for keys, kept in zip(index_keys, kept_index_keys, strict=True)
        ):
            reason = _UNIQUE_KEY_REPEATED
        if reason is not None:
            refused.append(UnrestorableRecord(position, reason))
            continue
        if key is not None:
            kept_keys.add(key)
        for keys, kept in zip(index_keys, kept_index_keys, strict=True):
            kept.update(keys)

    return refused


@dataclass(frozen=True, slots=True)
class RestorableState:
    """A storage state without the IndexedDB records Playwright cannot restore.

    `trimmed_databases` counts the databases that lost a record.
    """

    storage_state: dict[str, Any]
    trimmed_databases: int


def _restorable_store(store: Mapping[str, Any]) -> dict[str, Any]:
    refused = {record.position for record in unrestorable_records(store)}
    records: list[Any] = store.get("records") or []

    return {
        **store,
        "records": [record for position, record in enumerate(records) if position not in refused],
    }


def _restorable_database(database: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    stores: list[Mapping[str, Any]] = database.get("stores") or []
    kept = [_restorable_store(store) for store in stores]
    trimmed = any(
        len(kept_store["records"]) != len(store.get("records") or [])
        for kept_store, store in zip(kept, stores, strict=True)
    )

    return {**database, "stores": kept}, trimmed


def restorable_storage_state(storage_state: Mapping[str, Any]) -> RestorableState:
    """*storage_state* without the IndexedDB records `unrestorable_records` refuses.

    *storage_state* itself is left unchanged.
    """
    origins: list[dict[str, Any]] = []
    trimmed_databases = 0
    for origin in storage_state.get("origins", []):
        databases: list[Mapping[str, Any]] | None = origin.get("indexedDB")
        if not databases:
            origins.append(origin)
            continue
        restorable = [_restorable_database(database) for database in databases]
        trimmed_databases += sum(trimmed for _, trimmed in restorable)
        origins.append({**origin, "indexedDB": [database for database, _ in restorable]})

    return RestorableState({**storage_state, "origins": origins}, trimmed_databases)
