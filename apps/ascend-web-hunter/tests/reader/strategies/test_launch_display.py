"""Which X screen each browser launch draws on, the NoVNC launch on the human screen and the rest on the
screen of the process, and that each starts with the browser environment, never a copy of the process
environment."""

import os
from collections.abc import Iterator, Mapping
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.config.config import settings
from src.reader.browser_environment import browser_environment
from src.reader.cloudflare.cookie_manager import StoredReplay
from src.reader.novnc.flow_registry import novnc_flow_registry
from src.reader.strategies.camoufox_strategy import _launch_kwargs
from src.reader.strategies.crawlee_strategy import CrawleeStrategy
from src.reader.strategies.novnc_strategy import _monitor_for_cookies
from src.reader.strategies.patchright_strategy import PatchrightStrategy
from src.runtime.browser_pool import BrowserPool
from tests.reader.crawlee_test_support import final_statistics
from tests.reader.novnc.test_flow_registry import FakeRedis
from tests.reader.strategies.test_crawlee_headless import _CRAWLER_FACTORY_PATH, _mock_url_validator
from tests.reader.strategies.test_novnc_monitor import _build_playwright_factory, _make_flow
from tests.runtime.test_browser_pool import _make_playwright_factory

_HUMAN_SCREEN = ":99"
_AUTOMATIC_SCREEN = ":98"
_SECRET_NAME = "REDIS_URL"
_SECRET_VALUE = "redis://:hunter2@redis.internal:6379/0"


@pytest.fixture(autouse=True)
def _process_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISPLAY", _AUTOMATIC_SCREEN)
    monkeypatch.setenv(_SECRET_NAME, _SECRET_VALUE)


@pytest.fixture(autouse=True)
def _isolated_registry(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(novnc_flow_registry, "_redis", FakeRedis())
    novnc_flow_registry._local.clear()
    yield
    novnc_flow_registry._local.clear()


def _draws_on_the_process_screen_with_the_browser_environment(options: Mapping[str, Any]) -> bool:
    arguments = [str(argument) for argument in options.get("args", [])]

    return (
        options.get("env") == browser_environment(os.environ)
        and options["env"]["DISPLAY"] == _AUTOMATIC_SCREEN
        and _SECRET_NAME not in options["env"]
        and not any(argument.startswith("--display") for argument in arguments)
    )


async def _novnc_launch_options(monkeypatch: pytest.MonkeyPatch, novnc_display: str) -> dict[str, Any]:
    monkeypatch.setattr(settings, "NOVNC_DISPLAY", novnc_display)
    factory, _, _, _ = _build_playwright_factory(page_url="http://site-a.com/done")
    with (
        patch("src.reader.strategies.novnc_strategy.async_playwright", return_value=factory),
        patch(
            "src.reader.strategies.novnc_strategy._poll_once",
            new=AsyncMock(return_value=("resolved", False)),
        ),
    ):
        await _monitor_for_cookies(_make_flow("https://site-a.com/1", "captcha"))

    return dict(factory.__aenter__.return_value.chromium.launch.await_args.kwargs)


@pytest.mark.asyncio
async def test_the_novnc_launch_draws_on_the_human_screen_with_the_browser_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # when
    options = await _novnc_launch_options(monkeypatch, _HUMAN_SCREEN)

    # then
    assert options["env"] == browser_environment(os.environ, display=_HUMAN_SCREEN)
    assert options["env"]["DISPLAY"] == _HUMAN_SCREEN
    assert _SECRET_NAME not in options["env"]
    assert os.environ["DISPLAY"] == _AUTOMATIC_SCREEN


@pytest.mark.asyncio
async def test_the_novnc_launch_without_a_human_screen_keeps_the_process_screen_and_the_browser_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # when
    options = await _novnc_launch_options(monkeypatch, "")

    # then
    assert _draws_on_the_process_screen_with_the_browser_environment(options)


@pytest.mark.asyncio
async def test_the_shared_chromium_draws_on_the_process_screen_with_the_browser_environment() -> None:
    # given
    browser = MagicMock(is_connected=MagicMock(return_value=True), close=AsyncMock())
    factory, driver = _make_playwright_factory(browser)

    # when
    with patch("src.runtime.browser_pool.async_playwright", return_value=factory):
        await BrowserPool().start()

    # then
    assert _draws_on_the_process_screen_with_the_browser_environment(driver.chromium.launch.await_args.kwargs)


@pytest.mark.asyncio
async def test_the_patchright_launch_draws_on_the_process_screen_with_the_browser_environment() -> None:
    # given
    driver = MagicMock()
    driver.chromium.launch = AsyncMock(return_value=MagicMock(close=AsyncMock()))
    entered = MagicMock()
    entered.__aenter__ = AsyncMock(return_value=driver)
    entered.__aexit__ = AsyncMock(return_value=False)

    # when
    with patch("src.reader.strategies.patchright_strategy.async_playwright", return_value=entered):
        async with PatchrightStrategy(lambda: "ua", MagicMock())._launched_browser():
            pass

    # then
    assert _draws_on_the_process_screen_with_the_browser_environment(driver.chromium.launch.await_args.kwargs)


def test_the_camoufox_launch_draws_on_the_process_screen_with_the_browser_environment_and_headless() -> None:
    # when
    options = _launch_kwargs()

    # then
    assert _draws_on_the_process_screen_with_the_browser_environment(options)
    assert options["headless"] is settings.PLAYWRIGHT_HEADLESS


@pytest.mark.asyncio
async def test_the_crawlee_launch_draws_on_the_process_screen_with_the_browser_environment() -> None:
    # given
    captured: dict[str, Any] = {}

    def _crawler_factory(**kwargs: Any) -> MagicMock:
        captured.update(kwargs)
        crawler = MagicMock()
        crawler.router.default_handler = lambda handler: handler
        crawler.pre_navigation_hook = lambda hook: hook
        crawler.run = AsyncMock(return_value=final_statistics(1))

        return crawler

    # when
    with (
        patch(_CRAWLER_FACTORY_PATH, side_effect=_crawler_factory),
        patch(
            "src.reader.strategies.crawlee_strategy.check_fetch_uri",
            new=AsyncMock(return_value=MagicMock()),
        ),
        patch(
            "src.reader.strategies.crawlee_strategy.cookie_manager.get_replay",
            new=AsyncMock(return_value=StoredReplay()),
        ),
        patch(
            "src.reader.strategies.crawlee_strategy.ChallengeDetector.is_login_required", return_value=False
        ),
        patch("src.reader.strategies.crawlee_strategy.ChallengeDetector.is_blocked", return_value=False),
    ):
        await CrawleeStrategy(_mock_url_validator()).get_html("https://example.com")

    # then
    playwright_options = captured["playwright_crawler_specific_kwargs"]
    assert "env" not in playwright_options
    assert _draws_on_the_process_screen_with_the_browser_environment(
        playwright_options["browser_launch_options"]
    )
