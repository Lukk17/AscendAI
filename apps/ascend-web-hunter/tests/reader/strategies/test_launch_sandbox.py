"""Every Chromium the service launches runs with its sandbox on, off only while `BROWSER_SANDBOX_ENABLED` is
false. Playwright and Patchright add `--no-sandbox` themselves unless `chromium_sandbox` is True."""

from collections.abc import Awaitable, Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.config.config import settings
from src.reader.cloudflare.cookie_manager import StoredReplay
from src.reader.novnc.window_layout import WindowRect
from src.reader.strategies.crawlee_strategy import CrawleeStrategy
from src.reader.strategies.novnc_strategy import _launch_window_browser
from src.reader.strategies.patchright_strategy import PatchrightStrategy
from src.runtime.browser_pool import BrowserPool
from tests.runtime.test_browser_pool import _make_playwright_factory


async def _shared_chromium_options() -> dict[str, Any]:
    browser = MagicMock(is_connected=MagicMock(return_value=True), close=AsyncMock())
    factory, driver = _make_playwright_factory(browser)
    with patch("src.runtime.browser_pool.async_playwright", return_value=factory):
        await BrowserPool().start()

    return dict(driver.chromium.launch.await_args.kwargs)


async def _patchright_options() -> dict[str, Any]:
    driver = MagicMock()
    driver.chromium.launch = AsyncMock(return_value=MagicMock(close=AsyncMock()))
    entered = MagicMock()
    entered.__aenter__ = AsyncMock(return_value=driver)
    entered.__aexit__ = AsyncMock(return_value=False)
    with patch("src.reader.strategies.patchright_strategy.async_playwright", return_value=entered):
        async with PatchrightStrategy(lambda: "ua", MagicMock())._launched_browser():
            pass

    return dict(driver.chromium.launch.await_args.kwargs)


async def _novnc_options() -> dict[str, Any]:
    chromium = MagicMock(launch=AsyncMock())
    await _launch_window_browser(chromium, WindowRect(slot=0, x=0, y=0, width=1280, height=800))

    return dict(chromium.launch.await_args.kwargs)


async def _crawlee_options() -> dict[str, Any]:
    options: dict[str, Any] = CrawleeStrategy(MagicMock())._playwright_kwargs(StoredReplay())

    return dict(options["browser_launch_options"])


@pytest.mark.parametrize("enabled", [True, False], ids=["sandbox-on", "sandbox-off"])
@pytest.mark.parametrize(
    "launch_options",
    [_shared_chromium_options, _patchright_options, _novnc_options, _crawlee_options],
    ids=["shared-chromium", "patchright", "novnc-window", "crawlee"],
)
async def test_a_chromium_launch_takes_its_sandbox_from_the_setting_alone(
    monkeypatch: pytest.MonkeyPatch,
    launch_options: Callable[[], Awaitable[dict[str, Any]]],
    enabled: bool,
) -> None:
    # given
    monkeypatch.setattr(settings, "BROWSER_SANDBOX_ENABLED", enabled)

    # when
    options = await launch_options()

    # then
    assert options["chromium_sandbox"] is enabled
    assert "--no-sandbox" not in options["args"]
