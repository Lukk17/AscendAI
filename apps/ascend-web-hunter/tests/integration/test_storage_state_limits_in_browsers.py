"""Every cookie the import accepts restores in a real Chromium and a real Camoufox, and every cookie it
refuses fails at least one of them, except a host of more than 253 characters or with a label of more than
63, which both restore and the import refuses because no site can be reached on it. The same holds for
every cookie domain the domain rule accepts or refuses.

The localStorage quota of both browsers is 5242880 UTF-16 code units of names and values per origin,
measured on 2026-11-26, and LOCAL_STORAGE_MAX_UNITS_PER_ORIGIN stays below it. Camoufox drops a cookie
without failing the context when it expires more than 400 days ahead, when its name is empty or holds a
character above U+00FF, when its path holds a tab, or when its domain is about 2000 characters or longer,
and Chromium keeps each of them.
Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, cast

import pytest
from camoufox.async_api import AsyncCamoufox
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

from src.session.cookie_shape import LOCAL_STORAGE_MAX_UNITS_PER_ORIGIN
from tests.api.rest.test_session_import import (
    _ACCEPTED_COOKIES,
    _REFUSED_COOKIE_COMBINATIONS,
    _REFUSED_COOKIES,
    _STORAGE,
)
from tests.session.test_cookie_shape import (
    _ACCEPTED_DOMAINS,
    _DOMAINS_FAILING_IN_BOTH,
    _DOMAINS_FAILING_ONLY_IN_CAMOUFOX,
    _DOMAINS_FAILING_ONLY_IN_CHROMIUM,
    _REFUSED_DOMAINS,
)

_ORIGIN = "https://www.example.net"
_MEASURED_QUOTA_UNITS = 5_242_880
_FIREFOX_MAX_COOKIE_SECONDS = 400 * 24 * 60 * 60
_FAILS_ONLY_IN_CAMOUFOX = frozenset(
    {
        "domain-with-a-space",
        "domain-with-an-empty-label",
        "domain-with-punycode-that-does-not-decode",
        "domain-with-a-character-that-maps-to-a-space",
    }
)
_FAILS_IN_BOTH = frozenset(
    {
        "domain-with-two-leading-dots",
        "empty-domain",
        "domain-with-a-code-point-python-3-12-does-not-know",
        "empty-path",
        "expires-below-minus-one",
        "expires-after-the-year-9999",
    }
)
_DROPPED_BY_CAMOUFOX = frozenset({"empty-name", "name-beyond-latin-1", "path-with-a-tab-inside"})
_REFUSED_BY_LENGTH = frozenset({"domain-of-5000-characters", "domain-with-a-label-of-64-characters"})
_REFUSED = [(case.id, case.values[0]) for case in _REFUSED_COOKIES] + [
    (case.id, case.values[0]) for case in _REFUSED_COOKIE_COMBINATIONS
]

NewContext = Callable[..., Awaitable[Any]]


@pytest.fixture(params=["chromium", "camoufox"])
def browser_name(request: pytest.FixtureRequest) -> str:
    name: str = request.param

    return name


@pytest.fixture
async def new_context(browser_name: str) -> AsyncIterator[NewContext]:
    if browser_name == "chromium":
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            yield browser.new_context
            await browser.close()
    else:
        launch = cast("Callable[..., Any]", AsyncCamoufox)
        async with launch(headless=True) as browser:
            yield browser.new_context


def _local_storage(units: int) -> dict[str, Any]:
    return {
        "cookies": [],
        "origins": [{"origin": _ORIGIN, "localStorage": [{"name": "k", "value": "x" * (units - 1)}]}],
    }


def _imported(cookie: dict[str, Any]) -> dict[str, Any]:
    return {**_STORAGE["cookies"][0], **cookie}


async def _restored_cookies(new_context: NewContext, cookie: dict[str, Any]) -> list[dict[str, Any]] | None:
    try:
        context = await new_context(storage_state={"cookies": [cookie], "origins": []})
    except PlaywrightError:
        return None
    cookies: list[dict[str, Any]] = await context.cookies()
    await context.close()

    return cookies


def _dropped_without_failing(browser_name: str, case_id: str, cookie: dict[str, Any]) -> bool:
    if cookie["expires"] == 0:
        return True
    if browser_name != "camoufox":
        return False

    return case_id in _DROPPED_BY_CAMOUFOX or cookie["expires"] > time.time() + _FIREFOX_MAX_COOKIE_SECONDS


async def test_every_cookie_the_import_accepts_restores(new_context: NewContext, browser_name: str) -> None:
    # given
    accepted = [(case.id, _imported(case.values[0])) for case in _ACCEPTED_COOKIES]

    # when
    restored = {case_id: await _restored_cookies(new_context, cookie) for case_id, cookie in accepted}

    # then
    assert {case_id for case_id, cookies in restored.items() if cookies is None} == set()
    assert {
        case_id
        for case_id, cookie in accepted
        if [(item["name"], item["value"]) for item in restored[case_id] or []]
        == [(cookie["name"], cookie["value"])]
    } == {
        case_id for case_id, cookie in accepted if not _dropped_without_failing(browser_name, case_id, cookie)
    }


async def test_every_cookie_the_import_refuses_fails_the_browsers_measured(
    new_context: NewContext, browser_name: str
) -> None:
    # given
    every_refusal = {case_id for case_id, _ in _REFUSED}
    expected = (
        _FAILS_ONLY_IN_CAMOUFOX | _FAILS_IN_BOTH
        if browser_name == "camoufox"
        else every_refusal - _FAILS_ONLY_IN_CAMOUFOX - _REFUSED_BY_LENGTH
    )

    # when
    failing = {
        case_id
        for case_id, cookie in _REFUSED
        if await _restored_cookies(new_context, _imported(cookie)) is None
    }

    # then
    assert failing == expected


def _ids(cases: list[Any]) -> set[str]:
    return {case.id for case in cases}


async def test_every_domain_the_domain_rule_accepts_restores(new_context: NewContext) -> None:
    # given
    accepted = [(case.id, _imported({"domain": case.values[0]})) for case in _ACCEPTED_DOMAINS]

    # when
    restored = {case_id: await _restored_cookies(new_context, cookie) for case_id, cookie in accepted}

    # then
    assert {
        case_id
        for case_id, cookies in restored.items()
        if [(item["name"], item["value"]) for item in cookies or []] != [("sessionid", "canary-auth-1")]
    } == set()


async def test_every_domain_the_domain_rule_refuses_fails_the_browsers_measured(
    new_context: NewContext, browser_name: str
) -> None:
    # given
    only_here = (
        _DOMAINS_FAILING_ONLY_IN_CAMOUFOX if browser_name == "camoufox" else _DOMAINS_FAILING_ONLY_IN_CHROMIUM
    )

    # when
    failing = {
        case.id
        for case in _REFUSED_DOMAINS
        if await _restored_cookies(new_context, _imported({"domain": case.values[0]})) is None
    }

    # then
    assert failing == _ids(only_here) | _ids(_DOMAINS_FAILING_IN_BOTH)


async def test_an_origin_at_the_local_storage_limit_restores(new_context: NewContext) -> None:
    # when
    context = await new_context(storage_state=_local_storage(LOCAL_STORAGE_MAX_UNITS_PER_ORIGIN))
    await context.close()


async def test_an_origin_over_the_measured_quota_fails_the_whole_context(new_context: NewContext) -> None:
    # when / then
    with pytest.raises(PlaywrightError, match="Error setting storage state"):
        await new_context(storage_state=_local_storage(_MEASURED_QUOTA_UNITS + 1))
