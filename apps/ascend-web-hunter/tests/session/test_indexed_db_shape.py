"""A saved capture keeps every IndexedDB record Playwright 1.60 restores and leaves out the rest."""

import copy
from typing import Any

import pytest

from src.session.indexed_db_shape import restorable_storage_state, unrestorable_records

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
        _store(
            [
                {"value": {"id": 1, "email": "a"}},
                {"valueEncoded": {"o": [{"k": "id", "v": 2}, {"k": "email", "v": "a"}], "id": 1}},
            ],
            key_path="id",
            indexes=[_unique("by_email", key_path="email")],
        ),
        id="a-unique-index-break-through-an-encoded-value-is-left-to-the-replay",
    ),
    pytest.param(
        _store([{"value": "abc"}], key_path="id", auto_increment=True),
        id="an-auto-increment-key-path-store-value-without-its-key-is-left-to-the-replay",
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
