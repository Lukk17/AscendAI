"""A cookie in Playwright's storage_state shape is restorable exactly when the import would accept it."""

from typing import Any

import pytest

from src.session.cookie_shape import is_restorable_cookie
from tests.api.rest.test_session_import import (
    _ACCEPTED_COOKIES,
    _REFUSED_COOKIE_COMBINATIONS,
    _REFUSED_COOKIES,
    _STORAGE,
)


def _cookie(**fields: Any) -> dict[str, Any]:
    return {**_STORAGE["cookies"][0], **fields}


@pytest.mark.parametrize("fields", _ACCEPTED_COOKIES)
def test_a_cookie_the_import_accepts_is_restorable(fields: dict[str, Any]) -> None:
    # when / then
    assert is_restorable_cookie(_cookie(**fields)) is True


@pytest.mark.parametrize(
    "fields",
    [pytest.param(case.values[0], id=case.id) for case in _REFUSED_COOKIES] + _REFUSED_COOKIE_COMBINATIONS,
)
def test_a_cookie_the_import_refuses_is_not_restorable(fields: dict[str, Any]) -> None:
    # when / then
    assert is_restorable_cookie(_cookie(**fields)) is False


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"name": None}, id="name-not-text"),
        pytest.param({"value": 1}, id="value-not-text"),
        pytest.param({"domain": None}, id="domain-not-text"),
        pytest.param({"path": 1}, id="path-not-text"),
        pytest.param({"expires": "soon"}, id="expires-not-a-number"),
    ],
)
def test_a_cookie_with_a_field_of_another_type_is_not_restorable(fields: dict[str, Any]) -> None:
    # when / then
    assert is_restorable_cookie(_cookie(**fields)) is False


def test_a_cookie_without_a_name_is_not_restorable() -> None:
    # given
    cookie = _cookie()
    del cookie["name"]

    # when / then
    assert is_restorable_cookie(cookie) is False


def test_a_cookie_without_path_expiry_and_flags_takes_the_defaults_the_import_takes() -> None:
    # when / then
    assert is_restorable_cookie({"name": "n", "value": "v", "domain": "www.example.net"}) is True
