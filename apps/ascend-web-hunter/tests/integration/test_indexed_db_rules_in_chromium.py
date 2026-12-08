"""The IndexedDB rules of `src.session.indexed_db_shape` agree with a real Chromium restore.

Each store the rules trim fails Playwright's restore whole and restores once trimmed, and each store
they keep restores. Two rules are deliberately stricter than Playwright and are named here.
Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any, cast

import pytest
from playwright.async_api import Browser, async_playwright
from playwright.async_api import Error as PlaywrightError

from tests.session.test_indexed_db_shape import _KEPT, _LEFT_OUT, _state

if TYPE_CHECKING:
    from playwright.async_api import StorageState

_STRICTER_THAN_PLAYWRIGHT = frozenset(
    {"an-encoded-value-playwright-cannot-parse", "a-date-key-not-in-the-form-to-iso-string-writes"}
)


@pytest.fixture
async def chromium() -> AsyncIterator[Browser]:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        yield browser
        await browser.close()


async def _restore_failure(browser: Browser, store: dict[str, Any]) -> str | None:
    try:
        context = await browser.new_context(storage_state=cast("StorageState", _state(store)))
    except PlaywrightError as error:
        return str(error)
    await context.close()

    return None


@pytest.mark.parametrize(("store", "kept"), _LEFT_OUT)
async def test_a_store_the_rules_trim_fails_whole_and_restores_trimmed(
    chromium: Browser, store: dict[str, Any], kept: list[dict[str, Any]], request: pytest.FixtureRequest
) -> None:
    # when
    whole = await _restore_failure(chromium, store)
    trimmed = await _restore_failure(chromium, {**store, "records": kept})

    # then
    if request.node.callspec.id in _STRICTER_THAN_PLAYWRIGHT:
        assert whole is None
    else:
        assert whole is not None
        assert "Unable to restore IndexedDB" in whole
    assert trimmed is None


@pytest.mark.parametrize("store", _KEPT)
async def test_a_store_the_rules_keep_restores(chromium: Browser, store: dict[str, Any]) -> None:
    # when / then
    assert await _restore_failure(chromium, store) is None
