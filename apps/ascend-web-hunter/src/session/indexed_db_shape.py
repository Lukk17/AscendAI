"""The IndexedDB shapes Playwright 1.60 restores, checked before an imported session is stored.

Playwright restores `origins[].indexedDB` on `new_context(storage_state=...)` with
`objectStore.add(record.value ?? parse(record.valueEncoded), record.key ?? parse(record.keyEncoded))`, and
any error there fails the whole context. An encoded key or value is the value format of Playwright's
utility script serializer, the one `parseEvaluationResultValue` reads.
"""

import base64
import binascii
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any, Final, TypeGuard
from urllib.parse import urlsplit

from src.session.site import fits_host_lengths

KeyIdentity = tuple[object, ...]

MAX_INDEXED_DB_VERSION: Final[int] = 9_007_199_254_740_991
INDEXED_DB_RECORD_MAX_DEPTH: Final[int] = 200
INDEXED_DB_KEY_STEPS_PER_NODE: Final[int] = 64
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
_PROTOTYPE_NAME: Final[str] = "__proto__"
_LENGTH_STEP: Final[str] = "length"
_UTF_16: Final[str] = "utf-16-le"
_KEEP_LONE_SURROGATES: Final[str] = "surrogatepass"
_ISO_DATE: Final[re.Pattern[str]] = re.compile(
    r"([+-][0-9]{6}|[0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})\.([0-9]{3})Z"
)
_PLAIN_YEAR_DIGITS: Final[int] = 4
_LAST_PLAIN_YEAR: Final[int] = 9999
_NEGATIVE_ZERO_YEAR: Final[str] = "-000000"
_MONTHS: Final[int] = 12
_FEBRUARY: Final[int] = 2
_LEAP_FEBRUARY_DAYS: Final[int] = 29
_MONTH_DAYS: Final[tuple[int, ...]] = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
_HOURS: Final[int] = 24
_MINUTES: Final[int] = 60
_SECONDS: Final[int] = 60
_SECONDS_PER_HOUR: Final[int] = 3600
_SECONDS_PER_MINUTE: Final[int] = 60
_MILLISECONDS: Final[int] = 1000
_DAYS_PER_ERA: Final[int] = 146_097
_DAYS_FROM_YEAR_ZERO_TO_1970: Final[int] = 719_468
_MAX_DATE_MILLISECONDS: Final[int] = 8_640_000_000_000_000


def is_web_origin(origin: str) -> bool:
    """True when *origin* is exactly `scheme://host` or `scheme://host:port`, with scheme http or https."""
    try:
        parts = urlsplit(origin)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme not in WEB_ORIGIN_SCHEMES or not parts.hostname or not fits_host_lengths(parts.hostname):
        return False
    if parts.username is not None or parts.password is not None:
        return False
    if parts.path or parts.query or parts.fragment or origin.endswith(_ORIGIN_EMPTY_ENDINGS):
        return False
    if any(char.isspace() or not char.isprintable() or char == "\\" for char in origin):
        return False

    return port is None or port > 0


def fits_record_depth(value: object) -> bool:
    """True when *value* nests at most INDEXED_DB_RECORD_MAX_DEPTH levels of lists and dicts."""
    pending: list[tuple[object, int]] = [(value, 0)]
    while pending:
        item, depth = pending.pop()
        if isinstance(item, dict):
            children: Iterable[object] = item.values()
        elif isinstance(item, list):
            children = item
        else:
            continue
        if depth == INDEXED_DB_RECORD_MAX_DEPTH:
            return False
        pending.extend((child, depth + 1) for child in children)

    return True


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


def _is_creatable_key_path(shape: Mapping[str, Any]) -> bool:
    key_path_array = shape.get("keyPathArray")
    if key_path_array is not None:
        return is_key_path_array(key_path_array)
    key_path = shape.get("keyPath")

    return key_path is None or is_key_path(key_path)


def _names_once(shapes: Sequence[Mapping[str, Any]]) -> bool:
    names = [shape.get("name") for shape in shapes]

    return len(set(names)) == len(names)


def _is_creatable_index(index: Mapping[str, Any]) -> bool:
    multi_entry_over_an_array = index.get("multiEntry") is True and index.get("keyPathArray") is not None

    return _is_creatable_key_path(index) and not multi_entry_over_an_array


def _is_creatable_store(store: Mapping[str, Any]) -> bool:
    indexes: list[Mapping[str, Any]] = store.get("indexes") or []
    auto_increment_over_no_name = store.get("autoIncrement") is True and (
        store.get("keyPathArray") is not None or store.get("keyPath") == ""
    )

    return (
        _is_creatable_key_path(store)
        and not auto_increment_over_no_name
        and _names_once(indexes)
        and all(_is_creatable_index(index) for index in indexes)
    )


def holds_an_uncreatable_layout(storage_state: Mapping[str, Any]) -> bool:
    """True when a database of *storage_state* has a layout Chromium refuses to create in its upgrade.

    That is a repeated store name, a repeated index name in one store, a key path or key path array that is
    no valid key path, autoIncrement over an empty or array key path, or multiEntry over an array key path.
    """
    databases = (
        database for origin in storage_state.get("origins", []) for database in origin.get("indexedDB") or []
    )
    for database in databases:
        stores: list[Mapping[str, Any]] = database.get("stores") or []
        if not _names_once(stores) or not all(_is_creatable_store(store) for store in stores):
            return True

    return False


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
            return _is_date_text(content)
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
    """The identity of a plain `key`, None when it is no number, string or array of those.

    A number too large for a double is no key.
    """
    if isinstance(key, bool):
        return None
    if isinstance(key, int | float):
        try:
            return ("number", float(key))
        except OverflowError:
            return None
    if isinstance(key, str):
        return ("string", key)
    if isinstance(key, list):
        items = [plain_key_identity(item) for item in key]
        if any(item is None for item in items):
            return None

        return ("array", *items)

    return None


def iso_date_milliseconds(text: str) -> int | None:
    """The milliseconds since 1970 of *text* when it is exactly what `Date.toISOString` writes, else None."""
    match = _ISO_DATE.fullmatch(text)
    if match is None:
        return None
    year_text, month, day, hour, minute, second, millisecond = match.groups()
    year = int(year_text)
    four_digits = len(year_text) == _PLAIN_YEAR_DIGITS
    if four_digits != (0 <= year <= _LAST_PLAIN_YEAR) or year_text == _NEGATIVE_ZERO_YEAR:
        return None
    if not 1 <= int(month) <= _MONTHS or not 1 <= int(day) <= _days_in_month(year, int(month)):
        return None
    if int(hour) >= _HOURS or int(minute) >= _MINUTES or int(second) >= _SECONDS:
        return None
    hours = _days_since_1970(year, int(month), int(day)) * _HOURS + int(hour)
    seconds = hours * _SECONDS_PER_HOUR + int(minute) * _SECONDS_PER_MINUTE + int(second)
    milliseconds = seconds * _MILLISECONDS + int(millisecond)

    return milliseconds if abs(milliseconds) <= _MAX_DATE_MILLISECONDS else None


def _days_in_month(year: int, month: int) -> int:
    if month == _FEBRUARY:
        return _LEAP_FEBRUARY_DAYS if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28

    return _MONTH_DAYS[month - 1]


def _days_since_1970(year: int, month: int, day: int) -> int:
    shifted = year - (month <= _FEBRUARY)
    era = shifted // 400
    year_of_era = shifted - era * 400
    day_of_year = (153 * (month + (-3 if month > _FEBRUARY else 9)) + 2) // 5 + day - 1
    day_of_era = year_of_era * 365 + year_of_era // 4 - year_of_era // 100 + day_of_year

    return era * _DAYS_PER_ERA + day_of_era - _DAYS_FROM_YEAR_ZERO_TO_1970


def _is_date_text(content: object) -> bool:
    return content is None or (isinstance(content, str) and iso_date_milliseconds(content) is not None)


@dataclass(frozen=True, slots=True)
class _Leaf:
    """A value that is neither a plain object nor an array: its key identity, None when it is no key."""

    identity: KeyIdentity | None
    primitive: bool


_Node = dict[str, "_Node"] | list["_Node"] | _Leaf


class _Outcome(Enum):
    MISSING = "missing"
    UNKNOWN = "unknown"


def _plain_leaf(value: object) -> _Leaf:
    return _Leaf(plain_key_identity(value), primitive=True)


def _plain_node(value: object) -> _Node:
    if isinstance(value, dict):
        return {str(name): _plain_node(item) for name, item in value.items()}
    if isinstance(value, list):
        return [_plain_node(item) for item in value]

    return _plain_leaf(value)


def _encoded_node(encoded: object, refs: dict[int, _Node]) -> _Node:
    """*encoded* as Playwright's `parseEvaluationResultValue` reads it, for its keys only."""
    match encoded:
        case {"v": str(special)}:
            number = _SPECIAL_KEY_NUMBERS.get(special)
            return _Leaf(None if number is None else ("number", number), primitive=True)
        case {"d": content}:
            milliseconds = 0 if content is None else iso_date_milliseconds(str(content))
            return _Leaf(None if milliseconds is None else ("date", milliseconds), primitive=False)
        case {"ta": {"b": str(data)}} | {"ab": {"b": str(data)}}:
            return _Leaf(("binary", base64.b64decode(data)), primitive=False)
        case {"bi": _}:
            return _Leaf(None, primitive=True)
        case {"a": list(items), "id": int(identifier)}:
            array: list[_Node] = []
            refs[identifier] = array
            array.extend(_encoded_node(item, refs) for item in items)
            return array
        case {"o": list(entries), "id": int(identifier)}:
            fields: dict[str, _Node] = {}
            refs[identifier] = fields
            for entry in entries:
                if entry["k"] != _PROTOTYPE_NAME:
                    fields[entry["k"]] = _encoded_node(entry["v"], refs)
            return fields
        case {"ref": int(identifier)}:
            return refs.get(identifier, _Leaf(None, primitive=True))
        case dict():
            return _Leaf(None, primitive=False)

    return _plain_leaf(encoded)


class _WalkTooLongError(Exception):
    """Reading the keys of a store's records took more steps than the store allows."""


class _KeyWalk:
    """The steps left for reading keys, spent from the *store* walk as well when there is one."""

    __slots__ = ("_store", "remaining")

    def __init__(self, steps: int, store: "_KeyWalk | None" = None) -> None:
        self.remaining = steps
        self._store = store

    def spend(self, steps: int) -> None:
        if steps > self.remaining:
            raise _WalkTooLongError
        if self._store is not None:
            self._store.spend(steps)
        self.remaining -= steps


def _node_key(
    node: _Node, seen: set[int] | None = None, depth: int = 0, walk: _KeyWalk | None = None
) -> KeyIdentity | None:
    """The key *node* converts to, None when it is none.

    As the IndexedDB specification converts a value to a key, every array the conversion reaches joins
    one *seen* set and a second visit to any of them makes no key. A key nested more than
    INDEXED_DB_RECORD_MAX_DEPTH levels deep is no key either. Each array visited costs *walk* one step and
    one more for each of its items, any other value one step.
    """
    seen = set() if seen is None else seen
    if isinstance(node, _Leaf | dict) or id(node) in seen or depth == INDEXED_DB_RECORD_MAX_DEPTH:
        if walk is not None:
            walk.spend(1)
        return node.identity if isinstance(node, _Leaf) else None
    if walk is not None:
        walk.spend(1 + len(node))
    seen.add(id(node))
    items: list[KeyIdentity] = []
    for item in node:
        key = item.identity if isinstance(item, _Leaf) else _node_key(item, seen, depth + 1, walk)
        if key is None:
            return None
        items.append(key)

    return ("array", *items)


def _reaches_an_array_twice(node: _Node, walk: _KeyWalk) -> bool:
    """True when walking the arrays of *node* reaches one array a second time, through a cycle or a share.

    Each array visited costs *walk* one step and one more for each of its items.
    """
    seen: set[int] = set()
    pending: list[list[_Node]] = [node] if isinstance(node, list) else []
    while pending:
        array = pending.pop()
        if id(array) in seen:
            return True
        seen.add(id(array))
        walk.spend(1 + len(array))
        pending.extend(item for item in array if isinstance(item, list))

    return False


def encoded_key_identity(encoded: object) -> KeyIdentity | None:
    """The identity of a `keyEncoded`, None when it is no serialized value or decodes to no valid key."""
    if not is_serialized_value(encoded):
        return None

    return _node_key(_encoded_node(encoded, {}))


def _length(node: _Node) -> _Leaf | None:
    if isinstance(node, list):
        return _Leaf(("number", float(len(node))), primitive=True)
    match node:
        case _Leaf(identity=("string", str(text))):
            return _Leaf(
                ("number", float(len(text.encode(_UTF_16, _KEEP_LONE_SURROGATES)) // 2)), primitive=True
            )

    return None


def _takes_a_generated_key(node: _Node, key_path: str) -> bool:
    """False only when a generated key surely cannot be written into *node* at *key_path*."""
    *parents, _ = key_path.split(_KEY_PATH_STEP_SEPARATOR)
    found = node
    for step in parents:
        if isinstance(found, _Leaf) and found.primitive:
            return False
        if not isinstance(found, dict) or step not in found:
            return True
        found = found[step]

    return not (isinstance(found, _Leaf) and found.primitive)


def _paths_of(key_path: str | Sequence[str]) -> Sequence[str]:
    """The paths of *key_path*, a single path being the only one."""
    return [key_path] if isinstance(key_path, str) else key_path


class _RecordReader:
    """The keys one record's value holds at the key paths of its store, read through the record's *walk*.

    Each path, part key and array check is worked out once per record, and every use of a part key costs
    *walk* its size again, because the key built from it is hashed in full on every use.
    """

    def __init__(self, node: _Node, walk: _KeyWalk) -> None:
        self.node = node
        self._walk = walk
        self._found: dict[str, _Node | _Outcome] = {}
        self._lengths: dict[int, _Leaf | None] = {}
        self._keys: dict[tuple[int, int], tuple[KeyIdentity | None, int]] = {}
        self._reached_twice: dict[int, bool] = {}

    def _length(self, node: _Node) -> _Leaf | None:
        if id(node) not in self._lengths:
            self._lengths[id(node)] = _length(node)

        return self._lengths[id(node)]

    def _walked(self, key_path: str) -> _Node | _Outcome:
        """What evaluating *key_path* yields, as the IndexedDB specification evaluates it."""
        steps = key_path.split(_KEY_PATH_STEP_SEPARATOR) if key_path else []
        self._walk.spend(len(steps))
        found = self.node
        for step in steps:
            length = self._length(found) if step == _LENGTH_STEP else None
            if length is not None:
                found = length
            elif isinstance(found, dict):
                if step not in found:
                    return _Outcome.MISSING
                found = found[step]
            elif isinstance(found, list) or found.primitive:
                return _Outcome.MISSING
            else:
                return _Outcome.UNKNOWN

        return found

    def _evaluated(self, key_path: str) -> _Node | _Outcome:
        if key_path not in self._found:
            self._found[key_path] = self._walked(key_path)

        return self._found[key_path]

    def _distinct_parts(self, key_path: str | Sequence[str]) -> dict[str, _Node | _Outcome]:
        """What each distinct path of *key_path* yields, a single path being the only one, one step a path."""
        paths = _paths_of(key_path)
        self._walk.spend(len(paths))

        return {path: self._evaluated(path) for path in dict.fromkeys(paths)}

    def _part_key(self, part: _Node, depth: int, uses: int) -> KeyIdentity | None:
        if (id(part), depth) not in self._keys:
            before = self._walk.remaining
            key = _node_key(part, None, depth, self._walk)
            self._keys[id(part), depth] = key, before - self._walk.remaining
        key, size = self._keys[id(part), depth]
        self._walk.spend(size * uses)

        return key

    def key_at(self, key_path: str | Sequence[str]) -> KeyIdentity | _Outcome | None:
        """The key the value holds at *key_path*, None when it holds a value there that is no key.

        Each part of a key path array converts to a key on its own, so two parts may reach one array, as
        Chromium 148 and Camoufox both measured to accept.
        """
        parts = self._distinct_parts(key_path)
        for outcome in (_Outcome.MISSING, _Outcome.UNKNOWN):
            if outcome in parts.values():
                return outcome
        found = {path: part for path, part in parts.items() if not isinstance(part, _Outcome)}
        if isinstance(key_path, str):
            return self._part_key(found[key_path], 0, 1)
        uses = Counter(key_path)
        keys = {path: self._part_key(part, 1, uses[path]) for path, part in found.items()}
        if None in keys.values():
            return None

        return ("array", *[keys[path] for path in key_path])

    def index_keys(self, key_path: str | Sequence[str], multi_entry: bool) -> frozenset[KeyIdentity]:
        found = self._distinct_parts(key_path)[key_path] if isinstance(key_path, str) else None
        if multi_entry and isinstance(found, list):
            seen = {id(found)}
            items = [_node_key(item, seen, 1, self._walk) for item in found]

            return frozenset(item for item in items if item is not None)
        key = self.key_at(key_path)

        return frozenset({key}) if isinstance(key, tuple) else frozenset()

    def _reaches_an_array_twice(self, part: _Node) -> bool:
        if id(part) not in self._reached_twice:
            self._reached_twice[id(part)] = _reaches_an_array_twice(part, self._walk)

        return self._reached_twice[id(part)]

    def reads_an_array_twice(self, key_paths: Iterable[str | list[str]]) -> bool:
        return any(
            not isinstance(part, _Outcome) and self._reaches_an_array_twice(part)
            for key_path in key_paths
            for part in self._distinct_parts(key_path).values()
        )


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
_RECORD_TOO_DEEP: Final[str] = (
    f"a key, keyEncoded, value or valueEncoded must nest at most {INDEXED_DB_RECORD_MAX_DEPTH} "
    "levels of arrays and objects"
)
_RECORD_FIELDS: Final[tuple[str, ...]] = ("key", "keyEncoded", "value", "valueEncoded")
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
_IN_LINE_KEY_INVALID: Final[str] = "a value must hold no value at its key path that is no valid key"
_GENERATED_KEY_REFUSED: Final[str] = (
    "an autoIncrement store with a key path needs a value its generated key can be written into"
)
_KEY_REPEATED: Final[str] = "must not hold two records of one key"
_UNIQUE_KEY_REPEATED: Final[str] = "must not hold two records of one key of a unique index"
_ARRAY_REACHED_TWICE: Final[str] = (
    "a value must reach no array twice at a key path of its store or of an index"
)
_WALK_TOO_LONG: Final[str] = (
    f"reading the keys of a record must take at most {INDEXED_DB_KEY_STEPS_PER_NODE} steps for each value "
    "it holds and key path step its store holds, and of all records of a store as many for each value and "
    "key path step the store holds"
)


def _value_node(record: Mapping[str, Any]) -> _Node | None:
    """The value Playwright adds for *record*: its value, else its parsed valueEncoded, None for neither."""
    value, value_encoded = record.get("value"), record.get("valueEncoded")
    if value is not None:
        return _plain_node(value)

    return None if value_encoded is None else _encoded_node(value_encoded, {})


def _in_line_key(
    reader: _RecordReader, key_path: str | list[str], auto_increment: bool
) -> tuple[KeyIdentity | None, str | None]:
    key = reader.key_at(key_path)
    if isinstance(key, tuple):
        return key, None
    if key is _Outcome.UNKNOWN:
        return None, None
    if not auto_increment:
        return None, _IN_LINE_KEY_MISSING
    if key is None:
        return None, _IN_LINE_KEY_INVALID
    if isinstance(key_path, str) and not _takes_a_generated_key(reader.node, key_path):
        return None, _GENERATED_KEY_REFUSED

    return None, None


def _record_refusal(record: Mapping[str, Any]) -> str | None:
    """Why *record* is refused before its value is read, None when nothing refuses it yet."""
    if not all(fits_record_depth(record.get(field)) for field in _RECORD_FIELDS):
        return _RECORD_TOO_DEEP
    key, key_encoded = record.get("key"), record.get("keyEncoded")
    value_encoded = record.get("valueEncoded")
    if key is not None and plain_key_identity(key) is None:
        return _KEY_REFUSED
    if key_encoded is not None and encoded_key_identity(key_encoded) is None:
        return _ENCODED_KEY_REFUSED
    if value_encoded is not None and not is_serialized_value(value_encoded):
        return _ENCODED_VALUE_REFUSED

    return None


def _record_key(
    record: Mapping[str, Any],
    reader: _RecordReader | None,
    key_path: str | list[str] | None,
    auto_increment: bool,
) -> tuple[KeyIdentity | None, str | None]:
    key, key_encoded = record.get("key"), record.get("keyEncoded")
    carries_key = key is not None or key_encoded is not None
    if key_path is None:
        if not carries_key:
            return None, (None if auto_increment else _KEY_MISSING)

        return (plain_key_identity(key) if key is not None else encoded_key_identity(key_encoded)), None
    if carries_key:
        return None, _KEY_BESIDE_A_KEY_PATH
    if reader is None:
        return None, _VALUE_MISSING

    return _in_line_key(reader, key_path, auto_increment)


def _read_key_paths(store: Mapping[str, Any]) -> list[str | list[str]]:
    """The key paths of *store* and of each of its indexes, the paths a browser reads keys from."""
    indexes: list[Mapping[str, Any]] = store.get("indexes") or []
    paths = (_key_path_of(shape) for shape in (store, *indexes))

    return [path for path in paths if path is not None]


def _unique_indexes(store: Mapping[str, Any]) -> list[_UniqueIndex]:
    indexes: list[Mapping[str, Any]] = store.get("indexes") or []
    found = ((_key_path_of(index), index) for index in indexes if index.get("unique") is True)

    return [
        _UniqueIndex(key_path, index.get("multiEntry") is True)
        for key_path, index in found
        if key_path is not None
    ]


def _key_path_steps(key_paths: Iterable[str | list[str]]) -> int:
    return sum(
        path.count(_KEY_PATH_STEP_SEPARATOR) + 1 for key_path in key_paths for path in _paths_of(key_path)
    )


def _record_values(record: Mapping[str, Any]) -> int:
    """The values *record* holds in its key and value fields, each list, dict and other value counted once."""
    values = 0
    pending: list[object] = [record.get(field) for field in _RECORD_FIELDS]
    while pending:
        item = pending.pop()
        values += 1
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)

    return values


@dataclass(frozen=True, slots=True)
class _StoreKeys:
    key_path: str | list[str] | None
    auto_increment: bool
    unique_indexes: list[_UniqueIndex]
    read_key_paths: list[str | list[str]]


def _read_record(
    record: Mapping[str, Any], store: _StoreKeys, walk: _KeyWalk, kept_keys: set[KeyIdentity]
) -> tuple[KeyIdentity | None, list[frozenset[KeyIdentity]], str | None]:
    """The key of *record*, its keys in each unique index and why it is refused, None for no refusal."""
    no_index_keys: list[frozenset[KeyIdentity]] = [frozenset() for _ in store.unique_indexes]
    reason = _record_refusal(record)
    node = _value_node(record) if reason is None else None
    reader = None if node is None else _RecordReader(node, walk)
    if reason is not None:
        return None, no_index_keys, reason
    key, reason = _record_key(record, reader, store.key_path, store.auto_increment)
    if reason is None and key is not None and key in kept_keys:
        reason = _KEY_REPEATED
    if reason is not None or reader is None:
        return key, no_index_keys, reason
    if reader.reads_an_array_twice(store.read_key_paths):
        return key, no_index_keys, _ARRAY_REACHED_TWICE

    return key, [reader.index_keys(index.key_path, index.multi_entry) for index in store.unique_indexes], None


def record_key_identity(record: Mapping[str, Any], store: Mapping[str, Any]) -> KeyIdentity | None:
    """The key *store* holds *record* under, read from its key, its keyEncoded, or its value or parsed
    valueEncoded at the key path of *store*, None when no key can be read from it.

    Reading it may take as many steps as `unrestorable_records` gives the record.
    """
    walk = _KeyWalk(
        INDEXED_DB_KEY_STEPS_PER_NODE * (_key_path_steps(_read_key_paths(store)) + _record_values(record))
    )
    node = _value_node(record) if _record_refusal(record) is None else None
    reader = None if node is None else _RecordReader(node, walk)
    try:
        key, _ = _record_key(record, reader, _key_path_of(store), store.get("autoIncrement") is True)
    except _WalkTooLongError:
        return None

    return key


def unrestorable_records(store: Mapping[str, Any]) -> list[UnrestorableRecord]:
    """Each record of *store* Playwright 1.60 cannot add, in the order its restore adds them.

    A record whose key, or whose key in a unique index, a record kept before it already holds is refused,
    so the records left restore together. The keys are read from the value or the parsed valueEncoded.
    A record whose value reaches one array twice at a key path of the store or of any index is refused
    too, because Chromium and Camoufox walk a shared array again on every visit. Reading the keys of one
    record may take INDEXED_DB_KEY_STEPS_PER_NODE steps for each value it holds and each key path step of
    the store and its indexes, and reading those of all records as many for each value the records hold
    and each such key path step once. A record that needs a step neither has left is refused, and the
    steps a refused record spent are its own budget at most.
    """
    keys = _StoreKeys(
        _key_path_of(store),
        store.get("autoIncrement") is True,
        _unique_indexes(store),
        _read_key_paths(store),
    )
    records: list[Mapping[str, Any]] = store.get("records") or []
    layout_steps = _key_path_steps(keys.read_key_paths)
    record_values = [_record_values(record) for record in records]
    store_walk = _KeyWalk(INDEXED_DB_KEY_STEPS_PER_NODE * (layout_steps + sum(record_values)))
    kept_keys: set[KeyIdentity] = set()
    kept_index_keys: list[set[KeyIdentity]] = [set() for _ in keys.unique_indexes]
    refused: list[UnrestorableRecord] = []
    for position, (record, values) in enumerate(zip(records, record_values, strict=True)):
        walk = _KeyWalk(INDEXED_DB_KEY_STEPS_PER_NODE * (layout_steps + values), store_walk)
        try:
            key, index_keys, reason = _read_record(record, keys, walk, kept_keys)
            if reason is None and any(
                found & kept for found, kept in zip(index_keys, kept_index_keys, strict=True)
            ):
                reason = _UNIQUE_KEY_REPEATED
        except _WalkTooLongError:
            reason = _WALK_TOO_LONG
        if reason is not None:
            refused.append(UnrestorableRecord(position, reason))
            continue
        if key is not None:
            kept_keys.add(key)
        for found, kept in zip(index_keys, kept_index_keys, strict=True):
            kept.update(found)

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
