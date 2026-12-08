"""A saved capture keeps every IndexedDB record Playwright 1.60 restores and leaves out the rest."""

import copy
import time
from typing import Any

import pytest

from src.session.indexed_db_shape import (
    INDEXED_DB_RECORD_MAX_DEPTH,
    encoded_key_identity,
    is_web_origin,
    iso_date_milliseconds,
    record_key_identity,
    restorable_storage_state,
    unrestorable_records,
)
from tests.shared_encoded_arrays import doubling_encoded_array, value_holding, value_referencing_a_chain

_ORIGIN = "https://app.example.com"
_DATE = "2026-11-26T08:00:00.000Z"


def _store(
    records: list[dict[str, Any]],
    *,
    key_path: str | None = None,
    key_path_array: list[str] | None = None,
    auto_increment: bool = False,
    indexes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    store: dict[str, Any] = {
        "name": "store",
        "autoIncrement": auto_increment,
        "records": records,
        "indexes": indexes or [],
    }
    if key_path is not None:
        store["keyPath"] = key_path
    if key_path_array is not None:
        store["keyPathArray"] = key_path_array

    return store


def _unique(
    name: str, *, key_path: str | None = None, key_path_array: list[str] | None = None
) -> dict[str, Any]:
    index: dict[str, Any] = {"name": name, "multiEntry": False, "unique": True}
    if key_path is not None:
        index["keyPath"] = key_path
    if key_path_array is not None:
        index["keyPathArray"] = key_path_array

    return index


def _state(*stores: dict[str, Any]) -> dict[str, Any]:
    return {
        "cookies": [{"name": "session", "value": "s", "domain": "app.example.com", "path": "/"}],
        "origins": [
            {
                "origin": _ORIGIN,
                "localStorage": [{"name": "token", "value": "t"}],
                "indexedDB": [{"name": "app", "version": 1, "stores": list(stores)}],
            }
        ],
    }


def _kept_records(state: dict[str, Any]) -> list[list[dict[str, Any]]]:
    return [store["records"] for store in state["origins"][0]["indexedDB"][0]["stores"]]


_LEFT_OUT: list[Any] = [
    pytest.param(
        _store([{"value": "the value of key 0"}, {"key": "login", "value": "t"}]),
        [{"key": "login", "value": "t"}],
        id="falsy-key-in-an-out-of-line-store-without-auto-increment",
    ),
    pytest.param(
        _store([{}, {"value": {"id": "login"}}], key_path="id"),
        [{"value": {"id": "login"}}],
        id="falsy-value-in-a-key-path-store",
    ),
    pytest.param(
        _store([{}, {"value": {"id": 7}}], key_path="id", auto_increment=True),
        [{"value": {"id": 7}}],
        id="falsy-value-in-an-auto-increment-key-path-store",
    ),
    pytest.param(
        _store([{"key": "k", "value": 1}, {"key": "k", "value": 2}]),
        [{"key": "k", "value": 1}],
        id="a-second-record-of-one-key",
    ),
    pytest.param(
        _store(
            [{"value": {"id": 1, "email": "a"}}, {"value": {"id": 2, "email": "a"}}],
            key_path="id",
            indexes=[_unique("by_email", key_path="email")],
        ),
        [{"value": {"id": 1, "email": "a"}}],
        id="a-second-record-of-one-unique-index-key",
    ),
    pytest.param(
        _store(
            [{"value": {"id": 1, "tags": ["x", "y"]}}, {"value": {"id": 2, "tags": ["z", "y"]}}],
            key_path="id",
            indexes=[{"name": "by_tag", "keyPath": "tags", "multiEntry": True, "unique": True}],
        ),
        [{"value": {"id": 1, "tags": ["x", "y"]}}],
        id="a-second-record-of-one-unique-multi-entry-item",
    ),
    pytest.param(
        _store(
            [{"key": 1, "value": {"a": 1, "b": "x"}}, {"key": 2, "value": {"a": 1, "b": "x"}}],
            indexes=[_unique("by_pair", key_path_array=["a", "b"])],
        ),
        [{"key": 1, "value": {"a": 1, "b": "x"}}],
        id="a-second-record-of-one-unique-key-path-array-key",
    ),
    pytest.param(
        _store([{"key": True, "value": 1}, {"key": "k", "value": 2}]),
        [{"key": "k", "value": 2}],
        id="a-key-that-is-no-valid-key",
    ),
    pytest.param(
        _store([{"keyEncoded": {"o": [], "id": 1}, "value": 1}, {"key": "k", "value": 2}]),
        [{"key": "k", "value": 2}],
        id="an-encoded-key-that-is-no-valid-key",
    ),
    pytest.param(
        _store([{"key": "a", "valueEncoded": {"h": 0}}, {"key": "k", "value": 2}]),
        [{"key": "k", "value": 2}],
        id="an-encoded-value-playwright-cannot-parse",
    ),
    pytest.param(
        _store([{"key": "a", "value": {"id": "a"}}, {"value": {"id": "k"}}], key_path="id"),
        [{"value": {"id": "k"}}],
        id="a-key-beside-a-key-path",
    ),
    pytest.param(
        _store(
            [
                {"value": {"id": 1, "email": "a"}},
                {"valueEncoded": {"o": [{"k": "id", "v": 2}, {"k": "email", "v": "a"}], "id": 1}},
            ],
            key_path="id",
            indexes=[_unique("by_email", key_path="email")],
        ),
        [{"value": {"id": 1, "email": "a"}}],
        id="a-second-record-of-one-unique-index-key-in-an-encoded-value",
    ),
    pytest.param(
        _store(
            [
                {
                    "valueEncoded": {
                        "o": [{"k": "id", "v": 1}, {"k": "tags", "v": {"a": ["x"], "id": 2}}],
                        "id": 1,
                    }
                },
                {
                    "valueEncoded": {
                        "o": [{"k": "id", "v": 2}, {"k": "tags", "v": {"a": ["x"], "id": 2}}],
                        "id": 1,
                    }
                },
            ],
            key_path="id",
            indexes=[{"name": "by_tag", "keyPath": "tags", "multiEntry": True, "unique": True}],
        ),
        [{"valueEncoded": {"o": [{"k": "id", "v": 1}, {"k": "tags", "v": {"a": ["x"], "id": 2}}], "id": 1}}],
        id="a-second-record-of-one-unique-multi-entry-item-in-an-encoded-value",
    ),
    pytest.param(
        _store([{"valueEncoded": {"o": [], "id": 1}}, {"value": {"id": "k"}}], key_path="id"),
        [{"value": {"id": "k"}}],
        id="an-encoded-value-without-its-in-line-key",
    ),
    pytest.param(
        _store([{"value": {"id": None}}, {"value": {"id": 7}}], key_path="id", auto_increment=True),
        [{"value": {"id": 7}}],
        id="an-auto-increment-in-line-key-that-is-no-valid-key",
    ),
    pytest.param(
        _store(
            [{"valueEncoded": {"o": [{"k": "id", "v": {"v": "undefined"}}], "id": 1}}, {"value": {"id": 7}}],
            key_path="id",
            auto_increment=True,
        ),
        [{"value": {"id": 7}}],
        id="an-auto-increment-in-line-key-that-is-undefined",
    ),
    pytest.param(
        _store([{"value": "abc"}, {"value": {"id": 7}}], key_path="id", auto_increment=True),
        [{"value": {"id": 7}}],
        id="an-auto-increment-value-its-generated-key-cannot-be-written-into",
    ),
    pytest.param(
        _store([{"value": {"a": 1}}, {"value": {"id": 7}}], key_path="a.id", auto_increment=True),
        [{"value": {"id": 7}}],
        id="an-auto-increment-value-whose-key-path-runs-through-a-number",
    ),
    pytest.param(
        _store(
            [
                {"keyEncoded": {"d": None}, "value": 1},
                {"keyEncoded": {"d": "1970-01-01T00:00:00.000Z"}, "value": 2},
            ]
        ),
        [{"keyEncoded": {"d": None}, "value": 1}],
        id="two-date-keys-of-one-moment",
    ),
    pytest.param(
        _store([{"keyEncoded": {"d": "2026-11-26T08:00:00Z"}, "value": 1}, {"key": "k", "value": 2}]),
        [{"key": "k", "value": 2}],
        id="a-date-key-not-in-the-form-to-iso-string-writes",
    ),
    pytest.param(
        _store([{"key": 10**400, "value": 1}, {"key": "k", "value": 2}]),
        [{"key": "k", "value": 2}],
        id="a-number-key-too-large-for-a-double",
    ),
    pytest.param(
        _store(
            [
                {
                    "valueEncoded": {
                        "o": [{"k": "__proto__", "v": {"o": [{"k": "id", "v": 1}], "id": 2}}],
                        "id": 1,
                    }
                },
                {"value": {"id": 2}},
            ],
            key_path="id",
        ),
        [{"value": {"id": 2}}],
        id="an-encoded-in-line-key-only-under-proto",
    ),
    pytest.param(
        _store([{"value": [1, 2]}, {"value": ["a", "b"]}, {"value": "c"}], key_path="length"),
        [{"value": [1, 2]}, {"value": "c"}],
        id="two-arrays-of-one-length-under-the-length-key-path",
    ),
    pytest.param(
        _store([{"value": 5}, {"value": "ab"}], key_path="length"),
        [{"value": "ab"}],
        id="a-number-has-no-length-in-line-key",
    ),
    pytest.param(
        _store([{"value": {"a": 1, "b": True}}, {"value": {"a": 1, "b": 2}}], key_path_array=["a", "b"]),
        [{"value": {"a": 1, "b": 2}}],
        id="a-compound-in-line-key-with-a-part-that-is-no-key",
    ),
    pytest.param(
        _store([{"value": "abc"}, {"value": {"id": 7}}], key_path="a.id", auto_increment=True),
        [{"value": {"id": 7}}],
        id="an-auto-increment-string-value-under-a-key-path-of-two-steps",
    ),
]


@pytest.mark.parametrize(("store", "kept"), _LEFT_OUT)
def test_a_capture_leaves_out_each_record_playwright_cannot_restore_and_keeps_the_rest(
    store: dict[str, Any], kept: list[dict[str, Any]]
) -> None:
    # when
    restorable = restorable_storage_state(_state(store))

    # then
    assert _kept_records(restorable.storage_state) == [kept]
    assert restorable.trimmed_databases == 1


_KEPT: list[Any] = [
    pytest.param(
        _store(
            [{"key": "a", "value": "v"}, {"keyEncoded": {"d": _DATE}, "valueEncoded": {"v": "undefined"}}]
        ),
        id="plain-and-encoded-records",
    ),
    pytest.param(_store([{"value": 1}, {"value": 2}], auto_increment=True), id="generated-keys"),
    pytest.param(
        _store(
            [{"value": {"id": 1, "b": "x"}}, {"value": {"id": 2, "b": "x"}}],
            key_path="id",
            indexes=[{"name": "by_b", "keyPath": "b", "multiEntry": False, "unique": False}],
        ),
        id="one-key-twice-in-an-index-that-is-not-unique",
    ),
    pytest.param(
        _store(
            [{"value": {"id": 1, "email": True}}, {"value": {"id": 2, "email": True}}],
            key_path="id",
            indexes=[_unique("by_email", key_path="email")],
        ),
        id="a-unique-index-value-that-is-no-key-indexes-nothing",
    ),
    pytest.param(
        _store(
            [{"value": {"id": 1, "tags": ["x", "x", True]}}, {"value": {"id": 2, "tags": "y"}}],
            key_path="id",
            indexes=[{"name": "by_tag", "keyPath": "tags", "multiEntry": True, "unique": True}],
        ),
        id="a-unique-multi-entry-index-counts-the-items-of-one-record-once",
    ),
    pytest.param(
        _store([{"value": {"a": 1}}, {"value": {"id": 2}}], key_path="id", auto_increment=True),
        id="an-auto-increment-key-path-store-writes-its-key-into-an-object-value",
    ),
    pytest.param(
        _store([{"valueEncoded": {"o": [{"k": "id", "v": {"d": _DATE}}], "id": 1}}], key_path="id"),
        id="an-encoded-value-holding-its-in-line-key",
    ),
    pytest.param(
        _store([{"value": "abc"}, {"value": "de"}], key_path="length"),
        id="the-length-of-a-string-value-is-its-in-line-key",
    ),
    pytest.param(
        _store(
            [
                {
                    "valueEncoded": {
                        "o": [{"k": "id", "v": {"e": {"n": "Error", "m": "m", "s": "Error: m"}}}],
                        "id": 1,
                    }
                }
            ],
            key_path="id.message",
        ),
        id="a-key-path-into-an-object-the-rules-do-not-read-is-left-to-the-replay",
    ),
]


@pytest.mark.parametrize("store", _KEPT)
def test_a_capture_keeps_every_record_no_rule_refuses(store: dict[str, Any]) -> None:
    # given
    state = _state(store)

    # when
    restorable = restorable_storage_state(state)

    # then
    assert restorable.storage_state == state
    assert restorable.trimmed_databases == 0


def test_the_trimmed_count_names_each_database_that_lost_a_record_once() -> None:
    # given
    broken = _store([{"value": "v"}, {"value": "w"}])
    state = _state(broken, copy.deepcopy(broken))
    state["origins"].append(
        {
            "origin": "https://auth.example.com",
            "localStorage": [],
            "indexedDB": [
                {"name": "auth", "version": 1, "stores": [copy.deepcopy(broken)]},
                {"name": "clean", "version": 1, "stores": [_store([{"key": "k", "value": 1}])]},
            ],
        }
    )

    # when
    restorable = restorable_storage_state(state)

    # then
    assert restorable.trimmed_databases == 2


@pytest.mark.parametrize(
    "origin",
    [
        {"origin": _ORIGIN, "localStorage": []},
        {"origin": _ORIGIN, "localStorage": [], "indexedDB": None},
    ],
    ids=["no-indexed-db-field", "a-null-indexed-db"],
)
def test_an_origin_without_indexed_db_is_kept_as_it_was(origin: dict[str, Any]) -> None:
    # given
    state = {"cookies": [], "origins": [origin]}

    # when
    restorable = restorable_storage_state(state)

    # then
    assert restorable.storage_state == {"cookies": [], "origins": [origin]}
    assert restorable.trimmed_databases == 0


def test_the_capture_it_reads_is_left_unchanged() -> None:
    # given
    state = _state(_store([{"value": "v"}, {"key": "k", "value": 1}]))
    before = copy.deepcopy(state)

    # when
    restorable_storage_state(state)

    # then
    assert state == before


def test_the_reasons_name_the_position_of_each_record_in_restore_order() -> None:
    # given
    store = _store(
        [{"key": "k", "value": 1}, {"value": 2}, {"key": "k", "value": 3}, {"key": "m", "value": 4}]
    )

    # when
    refused = unrestorable_records(store)

    # then
    assert [(record.position, record.reason) for record in refused] == [
        (1, "a store with no key path and no autoIncrement needs a key or keyEncoded in every record"),
        (2, "must not hold two records of one key"),
    ]


@pytest.mark.parametrize(
    ("text", "milliseconds"),
    [
        pytest.param("1970-01-01T00:00:00.000Z", 0, id="the-start-of-1970"),
        pytest.param("2024-02-29T12:34:56.789Z", 1_709_210_096_789, id="a-leap-day"),
        pytest.param(
            "2000-02-29T00:00:00.000Z", 951_782_400_000, id="a-leap-day-of-a-century-divisible-by-400"
        ),
        pytest.param("0000-01-01T00:00:00.000Z", -62_167_219_200_000, id="the-first-plain-year"),
        pytest.param("+275760-09-13T00:00:00.000Z", 8_640_000_000_000_000, id="the-last-moment-a-date-holds"),
        pytest.param(
            "-271821-04-20T00:00:00.000Z", -8_640_000_000_000_000, id="the-first-moment-a-date-holds"
        ),
    ],
)
def test_a_date_text_to_iso_string_writes_is_read_as_milliseconds_since_1970(
    text: str, milliseconds: int
) -> None:
    # when / then
    assert iso_date_milliseconds(text) == milliseconds


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("2026-11-26T08:00:00Z", id="no-milliseconds"),
        pytest.param("+002026-11-26T08:00:00.000Z", id="six-digits-for-a-plain-year"),
        pytest.param("-000000-01-01T00:00:00.000Z", id="minus-year-zero"),
        pytest.param("2026-13-01T00:00:00.000Z", id="month-13"),
        pytest.param("2026-02-29T00:00:00.000Z", id="february-29-of-a-common-year"),
        pytest.param("1900-02-29T00:00:00.000Z", id="february-29-of-a-century-not-divisible-by-400"),
        pytest.param("2026-04-31T00:00:00.000Z", id="april-31"),
        pytest.param("2026-11-26T24:00:00.000Z", id="hour-24"),
        pytest.param("2026-11-26T08:60:00.000Z", id="minute-60"),
        pytest.param("2026-11-26T08:00:60.000Z", id="second-60"),
        pytest.param("+275760-09-13T00:00:00.001Z", id="after-the-last-moment-a-date-holds"),
    ],
)
def test_a_text_to_iso_string_never_writes_is_no_date(text: str) -> None:
    # when / then
    assert iso_date_milliseconds(text) is None


def _nested_lists(depth: int) -> Any:
    value: Any = "k"
    for _ in range(depth):
        value = [value]

    return value


def _nested_objects(depth: int) -> Any:
    value: Any = 1
    for _ in range(depth):
        value = {"a": value}

    return value


def _nested_encoded(levels: int) -> Any:
    value: Any = 1
    for identifier in range(levels):
        value = {"a": [value], "id": identifier}

    return value


_TOO_DEEP = INDEXED_DB_RECORD_MAX_DEPTH + 1
_DEEP_RECORDS: list[Any] = [
    pytest.param({"key": _nested_lists(_TOO_DEEP), "value": 1}, id="key-one-level-too-deep"),
    pytest.param({"key": _nested_lists(900), "value": 1}, id="key-900-levels-deep"),
    pytest.param(
        {"keyEncoded": _nested_encoded((_TOO_DEEP + 1) // 2), "value": 1}, id="key-encoded-too-deep"
    ),
    pytest.param({"keyEncoded": _nested_encoded(900), "value": 1}, id="key-encoded-900-levels-deep"),
    pytest.param({"key": "k", "value": _nested_objects(_TOO_DEEP)}, id="value-one-level-too-deep"),
    pytest.param({"key": "k", "value": _nested_objects(5000)}, id="value-5000-levels-deep"),
    pytest.param(
        {"key": "k", "valueEncoded": _nested_encoded((_TOO_DEEP + 1) // 2)}, id="value-encoded-too-deep"
    ),
    pytest.param({"key": "k", "valueEncoded": _nested_encoded(5000)}, id="value-encoded-5000-levels-deep"),
]


@pytest.mark.parametrize("record", _DEEP_RECORDS)
def test_a_record_nested_deeper_than_the_limit_is_left_out_of_the_capture(record: dict[str, Any]) -> None:
    # given
    store = _store([record, {"key": "login", "value": "t"}])

    # when
    restorable = restorable_storage_state(_state(store))
    refused = unrestorable_records(store)

    # then
    assert _kept_records(restorable.storage_state) == [[{"key": "login", "value": "t"}]]
    assert [(item.position, item.reason) for item in refused] == [
        (
            0,
            f"a key, keyEncoded, value or valueEncoded must nest at most {INDEXED_DB_RECORD_MAX_DEPTH} "
            "levels of arrays and objects",
        )
    ]


@pytest.mark.parametrize(
    "record",
    [
        pytest.param({"key": _nested_lists(INDEXED_DB_RECORD_MAX_DEPTH), "value": 1}, id="key"),
        pytest.param({"key": "k", "value": _nested_objects(INDEXED_DB_RECORD_MAX_DEPTH)}, id="value"),
        pytest.param(
            {"key": "k", "valueEncoded": _nested_encoded(INDEXED_DB_RECORD_MAX_DEPTH // 2)},
            id="value-encoded",
        ),
    ],
)
def test_a_record_nested_as_deep_as_the_limit_is_kept(record: dict[str, Any]) -> None:
    # when
    refused = unrestorable_records(_store([record]))

    # then
    assert refused == []


@pytest.mark.parametrize(
    "origin",
    [
        pytest.param("https://" + "a" * 64 + ".com", id="label-of-64-characters"),
        pytest.param("https://" + ("a" * 63 + ".") * 3 + "a" * 62, id="host-of-254-characters"),
        pytest.param("https://xn--a-" + "b" * 200_000, id="punycode-label-of-200000-characters"),
    ],
)
def test_an_origin_whose_host_no_site_can_have_is_no_web_origin(origin: str) -> None:
    # when / then
    assert is_web_origin(origin) is False


@pytest.mark.parametrize(
    "origin",
    [
        pytest.param("https://" + "a" * 63 + ".com", id="label-of-63-characters"),
        pytest.param(
            "https://" + ("a" * 63 + ".") * 3 + "a" * 61 + ":8443", id="host-of-253-characters-and-a-port"
        ),
    ],
)
def test_an_origin_whose_host_fits_the_lengths_is_a_web_origin(origin: str) -> None:
    # when / then
    assert is_web_origin(origin) is True


_DOUBLING_LEVELS = 40
_ONE_SECOND = 1.0
_LOGIN_RECORD = {"key": "login", "value": "t"}
_LOGIN_VALUE = {"value": {"id": "login", "tag": "t", "tags": ["t"]}}
_SHARED_ARRAY = {"a": [{"a": [1], "id": 2}, {"ref": 2}], "id": 1}


def _index(name: str, key_path: str, *, unique: bool, multi_entry: bool = False) -> dict[str, Any]:
    return {"name": name, "keyPath": key_path, "multiEntry": multi_entry, "unique": unique}


def _doubling_value(field: str) -> dict[str, Any]:
    return {"valueEncoded": value_holding(field, doubling_encoded_array(_DOUBLING_LEVELS))}


@pytest.mark.parametrize(
    ("store", "kept"),
    [
        pytest.param(
            _store([{"keyEncoded": doubling_encoded_array(_DOUBLING_LEVELS), "value": 1}, _LOGIN_RECORD]),
            _LOGIN_RECORD,
            id="key-encoded",
        ),
        pytest.param(
            _store([_doubling_value("id"), _LOGIN_VALUE], key_path="id"),
            _LOGIN_VALUE,
            id="value-encoded-at-the-store-key-path",
        ),
        pytest.param(
            _store([_doubling_value("tag"), _LOGIN_RECORD], indexes=[_index("by_tag", "tag", unique=True)]),
            _LOGIN_RECORD,
            id="value-encoded-at-a-unique-index-path",
        ),
        pytest.param(
            _store([_doubling_value("tag"), _LOGIN_RECORD], indexes=[_index("by_tag", "tag", unique=False)]),
            _LOGIN_RECORD,
            id="value-encoded-at-an-index-path",
        ),
        pytest.param(
            _store(
                [_doubling_value("tags"), _LOGIN_RECORD],
                indexes=[_index("by_tags", "tags", unique=True, multi_entry=True)],
            ),
            _LOGIN_RECORD,
            id="value-encoded-at-a-multi-entry-index-path",
        ),
    ],
)
def test_a_record_whose_key_paths_read_an_array_of_40_doubling_levels_is_left_out_within_one_second(
    store: dict[str, Any], kept: dict[str, Any]
) -> None:
    # given
    started = time.perf_counter()

    # when
    restorable = restorable_storage_state(_state(store))

    # then
    assert time.perf_counter() - started < _ONE_SECOND
    assert _kept_records(restorable.storage_state) == [[kept]]


@pytest.mark.parametrize(
    "encoded",
    [
        pytest.param(_SHARED_ARRAY, id="one-array-twice"),
        pytest.param({"a": [_SHARED_ARRAY, {"ref": 1}], "id": 0}, id="an-array-holding-one-array-twice"),
        pytest.param({"a": [{"a": [{"ref": 1}], "id": 2}], "id": 1}, id="an-array-holding-itself"),
    ],
)
def test_a_key_encoded_that_reaches_one_array_twice_is_no_key(encoded: dict[str, Any]) -> None:
    # when / then
    assert encoded_key_identity(encoded) is None


def _array_reached_by_two_paths(identifier: int, second_path: str) -> dict[str, Any]:
    shared = {"a": ["x"], "id": identifier + 1}

    return {
        "valueEncoded": {
            "o": [{"k": "a", "v": shared}, {"k": second_path, "v": {"ref": identifier + 1}}],
            "id": identifier,
        }
    }


def _array_at_a(identifier: int) -> dict[str, Any]:
    return {"valueEncoded": value_holding("a", {"a": ["x"], "id": identifier + 1}, identifier=identifier)}


@pytest.mark.parametrize(
    ("record", "repeated", "key_path_array"),
    [
        pytest.param(_array_at_a(0), _array_at_a(10), ["a", "a"], id="one-path-twice"),
        pytest.param(
            _array_reached_by_two_paths(0, "b"),
            _array_reached_by_two_paths(10, "b"),
            ["a", "b"],
            id="two-paths",
        ),
    ],
)
def test_a_key_path_array_that_reaches_one_array_through_two_parts_keys_the_record_as_both_browsers_do(
    record: dict[str, Any], repeated: dict[str, Any], key_path_array: list[str]
) -> None:
    # when
    refused = unrestorable_records(_store([record, repeated], key_path_array=key_path_array))

    # then
    assert [(item.position, item.reason) for item in refused] == [(1, "must not hold two records of one key")]


def test_an_index_key_path_array_that_reaches_one_array_through_two_parts_indexes_the_record() -> None:
    # given
    index = {"name": "by_pair", "keyPathArray": ["a", "b"], "multiEntry": False, "unique": True}
    first = {"key": "first", **_array_reached_by_two_paths(0, "b")}
    second = {"key": "second", **_array_reached_by_two_paths(10, "b")}

    # when
    refused = unrestorable_records(_store([first, second], indexes=[index]))

    # then
    assert [item.position for item in refused] == [1]


def test_a_part_of_a_key_path_array_that_reaches_one_array_twice_is_no_key() -> None:
    # given
    record = {"valueEncoded": value_holding("a", _SHARED_ARRAY, identifier=0)}

    # when
    refused = unrestorable_records(_store([record], key_path_array=["a", "a"]))

    # then
    assert [(item.position, item.reason) for item in refused] == [
        (0, "a store with a key path and no autoIncrement needs a valid key in every value")
    ]


def test_a_part_of_an_index_key_path_array_that_reaches_one_array_twice_refuses_the_record() -> None:
    # given
    index = {"name": "by_pair", "keyPathArray": ["a", "a"], "multiEntry": False, "unique": False}
    record = {"key": "k", "valueEncoded": value_holding("a", _SHARED_ARRAY, identifier=0)}

    # when
    refused = unrestorable_records(_store([record], indexes=[index]))

    # then
    assert [(item.position, item.reason) for item in refused] == [
        (0, "a value must reach no array twice at a key path of its store or of an index")
    ]


def test_a_multi_entry_index_reaching_one_array_twice_refuses_the_record() -> None:
    # given
    record = {"key": "k", "valueEncoded": value_holding("tags", _SHARED_ARRAY, identifier=0)}

    # when
    refused = unrestorable_records(
        _store([record], indexes=[_index("by_tags", "tags", unique=False, multi_entry=True)])
    )

    # then
    assert [(item.position, item.reason) for item in refused] == [
        (0, "a value must reach no array twice at a key path of its store or of an index")
    ]


def test_a_multi_entry_index_of_distinct_arrays_counts_each_entry_once() -> None:
    # given
    first = {"key": "a", "value": {"tags": [["x"], ["y"]]}}
    second = {"key": "b", "value": {"tags": [["y"]]}}

    # when
    refused = unrestorable_records(
        _store([first, second], indexes=[_index("by_tags", "tags", unique=True, multi_entry=True)])
    )

    # then
    assert [item.position for item in refused] == [1]


def test_a_value_whose_store_key_path_nests_deeper_than_the_limit_through_references_is_left_out() -> None:
    # given
    deep = {"valueEncoded": value_referencing_a_chain("id", 3000)}

    # when
    restorable = restorable_storage_state(_state(_store([deep, _LOGIN_VALUE], key_path="id")))

    # then
    assert _kept_records(restorable.storage_state) == [[_LOGIN_VALUE]]


@pytest.mark.parametrize(
    ("length", "refused_positions"),
    [
        pytest.param(INDEXED_DB_RECORD_MAX_DEPTH, [], id="as-deep-as-the-limit"),
        pytest.param(INDEXED_DB_RECORD_MAX_DEPTH + 1, [0], id="one-level-too-deep"),
    ],
)
def test_a_key_reached_through_references_nests_at_most_the_record_limit(
    length: int, refused_positions: list[int]
) -> None:
    # given
    record = {"valueEncoded": value_referencing_a_chain("id", length)}

    # when
    refused = unrestorable_records(_store([record], key_path="id"))

    # then
    assert [item.position for item in refused] == refused_positions


def test_a_value_whose_index_path_nests_deeper_than_the_limit_through_references_is_kept_unindexed() -> None:
    # given
    deep = {"key": "deep", "valueEncoded": value_referencing_a_chain("tag", 3000)}

    # when
    refused = unrestorable_records(_store([deep], indexes=[_index("by_tag", "tag", unique=True)]))

    # then
    assert refused == []


_PARTS_AND_ITEMS = 200_000
_DISTINCT_PATHS = 2_000
_WALK_TOO_LONG = (
    "reading the keys of a record must take at most 64 steps for each value it holds and key path step its "
    "store holds, and of all records of a store as many for each value and key path step the store holds"
)


def _store_whose_parts_each_reach_one_large_array() -> dict[str, Any]:
    return _store([{"value": {"a": list(range(_PARTS_AND_ITEMS))}}], key_path_array=["a"] * _PARTS_AND_ITEMS)


def _store_whose_distinct_paths_each_reach_one_shared_large_array() -> dict[str, Any]:
    paths = [f"p{number}" for number in range(_DISTINCT_PATHS)]
    shared = {"a": list(range(_PARTS_AND_ITEMS)), "id": 1}
    fields = [{"k": paths[0], "v": shared}] + [{"k": path, "v": {"ref": 1}} for path in paths[1:]]
    record = {"valueEncoded": {"o": fields, "id": 0}}

    return _store([record], key_path_array=paths)


def _unique_index_whose_parts_each_reach_one_large_array() -> dict[str, Any]:
    index = {"name": "by_all", "keyPathArray": ["a"] * _PARTS_AND_ITEMS, "multiEntry": False, "unique": True}

    return _store([{"key": "k", "value": {"a": list(range(_PARTS_AND_ITEMS))}}], indexes=[index])


@pytest.mark.parametrize(
    "store",
    [
        pytest.param(_store_whose_parts_each_reach_one_large_array(), id="one-path-200000-times"),
        pytest.param(
            _store_whose_distinct_paths_each_reach_one_shared_large_array(), id="distinct-paths-to-one-array"
        ),
        pytest.param(_unique_index_whose_parts_each_reach_one_large_array(), id="unique-index"),
    ],
)
def test_a_key_whose_parts_each_reach_one_large_array_is_refused_within_ten_seconds(
    store: dict[str, Any],
) -> None:
    # given
    started = time.perf_counter()

    # when
    refused = unrestorable_records(store)

    # then
    assert time.perf_counter() - started < 10.0
    assert [(item.position, item.reason) for item in refused] == [(0, _WALK_TOO_LONG)]


def test_a_large_store_whose_keys_are_read_in_proportion_to_its_records_is_kept_whole() -> None:
    # given
    indexes = [
        {"name": "by_email", "keyPath": "email", "multiEntry": False, "unique": True},
        {"name": "by_tag", "keyPath": "tags", "multiEntry": True, "unique": False},
        {"name": "by_pair", "keyPathArray": ["id", "email"], "multiEntry": False, "unique": True},
        {"name": "by_name_length", "keyPath": "profile.name.length", "multiEntry": False, "unique": False},
    ]
    records = [
        {
            "value": {
                "id": number,
                "email": f"user{number}@example.com",
                "tags": [f"t{number % 7}", f"u{number % 11}", number],
                "profile": {"name": f"User {number}", "scores": [[number, number + 1], [number + 2]]},
            }
        }
        for number in range(5_000)
    ]

    # when
    refused = unrestorable_records(_store(records, key_path="id", indexes=indexes))

    # then
    assert refused == []


def _record_reaching_one_array_by_two_fields(items: int) -> dict[str, Any]:
    shared = {"a": list(range(items)), "id": 1}

    return {"valueEncoded": {"o": [{"k": "a", "v": shared}, {"k": "b", "v": {"ref": 1}}], "id": 0}}


def test_the_length_of_one_array_reached_through_two_paths_keys_the_record_by_both_lengths() -> None:
    # given
    records = [_record_reaching_one_array_by_two_fields(3), _record_reaching_one_array_by_two_fields(3)]

    # when
    refused = unrestorable_records(_store(records, key_path_array=["a.length", "b.length"]))

    # then
    assert [(item.position, item.reason) for item in refused] == [(1, "must not hold two records of one key")]


_COSTLY_PATHS = 200
_COSTLY_ITEMS = 20_000
_CHEAP_RECORDS = 100


def _record_whose_paths_each_reach_one_shared_array(paths: list[str]) -> dict[str, Any]:
    shared = {"a": list(range(_COSTLY_ITEMS)), "id": 1}
    fields = [{"k": paths[0], "v": shared}] + [{"k": path, "v": {"ref": 1}} for path in paths[1:]]

    return {"valueEncoded": {"o": fields, "id": 0}}


def test_a_record_that_needs_more_steps_than_its_own_leaves_every_later_record_its_steps() -> None:
    # given
    paths = [f"p{number}" for number in range(_COSTLY_PATHS)]
    cheap = [{"value": dict.fromkeys(paths, number)} for number in range(1, _CHEAP_RECORDS + 1)]
    store = _store([_record_whose_paths_each_reach_one_shared_array(paths), *cheap], key_path_array=paths)

    # when
    refused = unrestorable_records(store)

    # then
    assert [(item.position, item.reason) for item in refused] == [(0, _WALK_TOO_LONG)]


_LONG_LAYOUT_PARTS = 50_000
_SMALL_RECORDS = 5_000


def test_a_long_key_path_array_over_many_small_records_is_read_within_ten_seconds() -> None:
    # given
    records = [{"value": {"a": number}} for number in range(_SMALL_RECORDS)]
    store = _store(records, key_path_array=["a"] * _LONG_LAYOUT_PARTS)
    started = time.perf_counter()

    # when
    refused = unrestorable_records(store)

    # then
    assert time.perf_counter() - started < 10.0
    assert {item.reason for item in refused} == {_WALK_TOO_LONG}


@pytest.mark.parametrize(
    ("record", "store"),
    [
        pytest.param({"key": "token", "value": {"a": 1}}, _store([]), id="key"),
        pytest.param({"keyEncoded": {"v": "-0"}, "value": 1}, _store([]), id="key-encoded"),
        pytest.param({"value": {"id": "token"}}, _store([], key_path="id"), id="value"),
        pytest.param(
            {"valueEncoded": {"o": [{"k": "id", "v": "token"}, {"k": "at", "v": {"d": _DATE}}], "id": 1}},
            _store([], key_path="id"),
            id="value-encoded",
        ),
    ],
)
def test_the_key_of_a_record_is_read_from_its_key_or_its_value_alike(
    record: dict[str, Any], store: dict[str, Any]
) -> None:
    # when
    key = record_key_identity(record, store)

    # then
    assert key == (("number", 0.0) if "keyEncoded" in record else ("string", "token"))


def test_a_record_whose_key_takes_too_many_steps_to_read_has_no_key() -> None:
    # given
    store = _store_whose_parts_each_reach_one_large_array()

    # when
    key = record_key_identity(store["records"][0], store)

    # then
    assert key is None


def test_a_refused_record_has_no_key() -> None:
    # when
    key = record_key_identity({"key": True, "value": 1}, _store([]))

    # then
    assert key is None
