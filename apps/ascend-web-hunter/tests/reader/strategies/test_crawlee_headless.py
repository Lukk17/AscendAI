"""Tests for CrawleeStrategy honouring PLAYWRIGHT_HEADLESS (task 6.5)."""

import asyncio
import os
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from crawlee.statistics import FinalStatistics

from src.reader.cloudflare.cookie_manager import StoredReplay
from src.reader.strategies.crawlee_strategy import CrawleeStrategy
from src.validator.url_validator import URLValidator
from tests.reader.crawlee_test_support import final_statistics


def _mock_url_validator() -> URLValidator:
    rules = MagicMock()
    rules.should_block.return_value = False
    return URLValidator(rules)


def _mock_crawler(html: str = "<html><body>content</body></html>") -> MagicMock:
    crawler = MagicMock()
    crawler.router = MagicMock()
    crawler.router.default_handler = lambda f: f
    crawler.pre_navigation_hook = lambda f: f
    crawler.run = AsyncMock()

    # Simulate the result container being populated by the handler
    async def fake_run(urls: list[str]) -> FinalStatistics:
        return final_statistics(1)

    crawler.run = AsyncMock(side_effect=fake_run)
    return crawler


_CRAWLER_FACTORY_PATH = (
    "src.reader.strategies.crawlee_strategy.AdaptivePlaywrightCrawler.with_beautifulsoup_static_parser"
)


@pytest.fixture(autouse=True)
def _seed_url_check_passes() -> Any:
    """The seed-URL guard check is unit-tested separately; keep these tests hermetic."""
    with patch(
        "src.reader.strategies.crawlee_strategy.check_fetch_uri",
        new=AsyncMock(return_value=MagicMock()),
    ):
        yield


@pytest.mark.asyncio
async def test_crawlee_uses_playwright_headless_setting() -> Any:
    """headless kwarg passed to AdaptivePlaywrightCrawler must equal settings.PLAYWRIGHT_HEADLESS."""
    # given
    captured: dict[str, Any] = {}

    def fake_crawler_factory(**kwargs: Any) -> MagicMock:
        captured.update(kwargs)
        crawler = MagicMock()
        crawler.router = MagicMock()
        crawler.router.default_handler = lambda f: f
        crawler.pre_navigation_hook = lambda f: f
        crawler.run = AsyncMock(return_value=final_statistics(1))
        return crawler

    # when
    with (
        patch(
            _CRAWLER_FACTORY_PATH,
            side_effect=fake_crawler_factory,
        ),
        patch("src.reader.strategies.crawlee_strategy.settings.PLAYWRIGHT_HEADLESS", True),
        patch(
            "src.reader.strategies.crawlee_strategy.cookie_manager.get_replay",
            new=AsyncMock(return_value=StoredReplay()),
        ),
        patch(
            "src.reader.strategies.crawlee_strategy.ChallengeDetector.is_login_required", return_value=False
        ),
        patch("src.reader.strategies.crawlee_strategy.ChallengeDetector.is_blocked", return_value=False),
    ):
        strategy = CrawleeStrategy(_mock_url_validator())
        await strategy.get_html("https://example.com")

    # then
    pw_kwargs = captured.get("playwright_crawler_specific_kwargs", {})
    assert pw_kwargs.get("headless") is True


@pytest.mark.asyncio
async def test_crawlee_headless_false_when_setting_false() -> Any:
    """headless=False must be passed when PLAYWRIGHT_HEADLESS=False."""
    # given
    captured: dict[str, Any] = {}

    def fake_crawler_factory(**kwargs: Any) -> MagicMock:
        captured.update(kwargs)
        crawler = MagicMock()
        crawler.router = MagicMock()
        crawler.router.default_handler = lambda f: f
        crawler.pre_navigation_hook = lambda f: f
        crawler.run = AsyncMock(return_value=final_statistics(1))
        return crawler

    # when
    with (
        patch(
            _CRAWLER_FACTORY_PATH,
            side_effect=fake_crawler_factory,
        ),
        patch("src.reader.strategies.crawlee_strategy.settings.PLAYWRIGHT_HEADLESS", False),
        patch(
            "src.reader.strategies.crawlee_strategy.cookie_manager.get_replay",
            new=AsyncMock(return_value=StoredReplay()),
        ),
        patch(
            "src.reader.strategies.crawlee_strategy.ChallengeDetector.is_login_required", return_value=False
        ),
        patch("src.reader.strategies.crawlee_strategy.ChallengeDetector.is_blocked", return_value=False),
    ):
        strategy = CrawleeStrategy(_mock_url_validator())
        await strategy.get_html("https://example.com")

    # then
    pw_kwargs = captured.get("playwright_crawler_specific_kwargs", {})
    assert pw_kwargs.get("headless") is False


@pytest.mark.asyncio
async def test_crawlee_get_html_raises_timeout_error_when_crawler_hangs(
    monkeypatch: pytest.MonkeyPatch,
) -> Any:
    """A crawler.run() that never returns (e.g. Crawlee's autoscaler permanently reports the
    system as memory-overloaded, so no request is ever dequeued) must not hang this tier
    forever: get_html() must raise TimeoutError within the configured budget instead."""
    # given
    monkeypatch.setattr("src.reader.strategies.crawlee_strategy.settings.EXTRACT_TIMEOUT", 0.05)

    async def hanging_run(urls: list[str]) -> None:
        await asyncio.sleep(999)

    def fake_crawler_factory(**_kwargs: Any) -> MagicMock:
        crawler = MagicMock()
        crawler.router = MagicMock()
        crawler.router.default_handler = lambda f: f
        crawler.pre_navigation_hook = lambda f: f
        crawler.run = AsyncMock(side_effect=hanging_run)
        return crawler

    # when / then
    with (
        patch(_CRAWLER_FACTORY_PATH, side_effect=fake_crawler_factory),
        patch(
            "src.reader.strategies.crawlee_strategy.cookie_manager.get_replay",
            new=AsyncMock(return_value=StoredReplay()),
        ),
    ):
        strategy = CrawleeStrategy(_mock_url_validator())

        with pytest.raises(TimeoutError, match="tier exceeded its"):
            await strategy.get_html("https://example.com")


@pytest.mark.asyncio
async def test_crawlee_get_html_raises_when_cancellation_is_swallowed(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Crawlee's BasicCrawler.run() catches CancelledError internally and can return
    normally after being cancelled (see asyncio.wait_for docs: a task that suppresses
    the cancellation and returns a value has that value returned, not TimeoutError).
    get_html() must still detect the overrun via elapsed time and raise TimeoutError."""
    # given
    monkeypatch.setattr("src.reader.strategies.crawlee_strategy.settings.EXTRACT_TIMEOUT", 0.05)

    async def hangs_then_swallows_cancellation(urls: list[str]) -> None:
        try:
            await asyncio.sleep(999)
        except asyncio.CancelledError:
            await asyncio.sleep(0.05)

    def fake_crawler_factory(**_kwargs: Any) -> MagicMock:
        crawler = MagicMock()
        crawler.router = MagicMock()
        crawler.router.default_handler = lambda f: f
        crawler.pre_navigation_hook = lambda f: f
        crawler.run = AsyncMock(side_effect=hangs_then_swallows_cancellation)
        return crawler

    # when / then
    with (
        patch(_CRAWLER_FACTORY_PATH, side_effect=fake_crawler_factory),
        patch(
            "src.reader.strategies.crawlee_strategy.cookie_manager.get_replay",
            new=AsyncMock(return_value=StoredReplay()),
        ),
    ):
        strategy = CrawleeStrategy(_mock_url_validator())

        with pytest.raises(TimeoutError, match=r"ran .*permanently memory-overloaded"):
            await strategy.get_html("https://example.com")


@pytest.mark.asyncio
async def test_crawlee_sets_memory_mbytes_env_var_before_crawler_construction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CRAWLEE_MEMORY_MBYTES, when configured, must be propagated to the environment
    variable Crawlee itself reads before the crawler is constructed: Crawlee's service
    locator lazily builds and caches its Configuration singleton the first time any
    crawler is constructed in the process and never re-reads the environment afterwards,
    so setting the variable any later would silently have no effect."""
    # given
    monkeypatch.setattr("src.reader.strategies.crawlee_strategy.settings.CRAWLEE_MEMORY_MBYTES", 2048)
    monkeypatch.delenv("CRAWLEE_MEMORY_MBYTES", raising=False)

    seen_at_construction: dict[str, str | None] = {}

    def fake_crawler_factory(**_kwargs: Any) -> MagicMock:
        seen_at_construction["value"] = os.environ.get("CRAWLEE_MEMORY_MBYTES")
        crawler = MagicMock()
        crawler.router = MagicMock()
        crawler.router.default_handler = lambda f: f
        crawler.pre_navigation_hook = lambda f: f
        crawler.run = AsyncMock(return_value=final_statistics(1))
        return crawler

    # when / then
    try:
        with (
            patch(_CRAWLER_FACTORY_PATH, side_effect=fake_crawler_factory),
            patch(
                "src.reader.strategies.crawlee_strategy.cookie_manager.get_replay",
                new=AsyncMock(return_value=StoredReplay()),
            ),
        ):
            strategy = CrawleeStrategy(_mock_url_validator())
            await strategy.get_html("https://example.com")

        assert seen_at_construction["value"] == "2048"
    finally:
        os.environ.pop("CRAWLEE_MEMORY_MBYTES", None)


@pytest.mark.asyncio
async def test_crawlee_sets_storage_dir_env_var_before_crawler_construction(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CRAWLEE_STORAGE_DIR must be propagated to the environment variable Crawlee itself
    reads before the crawler is constructed, for the same reason as CRAWLEE_MEMORY_MBYTES
    above: Crawlee's service locator caches its Configuration singleton on first crawler
    construction and never re-reads the environment afterwards."""
    # given
    storage_dir = tmp_path / "storage"
    monkeypatch.setattr(
        "src.reader.strategies.crawlee_strategy.settings.CRAWLEE_STORAGE_DIR", str(storage_dir)
    )
    monkeypatch.delenv("CRAWLEE_STORAGE_DIR", raising=False)

    seen_at_construction: dict[str, str | None] = {}

    def fake_crawler_factory(**_kwargs: Any) -> MagicMock:
        seen_at_construction["value"] = os.environ.get("CRAWLEE_STORAGE_DIR")
        crawler = MagicMock()
        crawler.router = MagicMock()
        crawler.router.default_handler = lambda f: f
        crawler.pre_navigation_hook = lambda f: f
        crawler.run = AsyncMock(return_value=final_statistics(1))
        return crawler

    # when / then
    try:
        with (
            patch(_CRAWLER_FACTORY_PATH, side_effect=fake_crawler_factory),
            patch(
                "src.reader.strategies.crawlee_strategy.cookie_manager.get_replay",
                new=AsyncMock(return_value=StoredReplay()),
            ),
        ):
            strategy = CrawleeStrategy(_mock_url_validator())
            await strategy.get_html("https://example.com")

        assert seen_at_construction["value"] == str(storage_dir.resolve())
    finally:
        os.environ.pop("CRAWLEE_STORAGE_DIR", None)


@pytest.mark.asyncio
async def test_crawlee_seed_url_refusal_aborts_before_crawl() -> None:
    """A seed URL the guard refuses never reaches the crawler: UnsafeUriError propagates."""
    # given
    from ascend_python_common.uri_guard import UnsafeUriError

    # when / then
    with (
        patch(_CRAWLER_FACTORY_PATH, return_value=_mock_crawler()),
        patch(
            "src.reader.strategies.crawlee_strategy.check_fetch_uri",
            new=AsyncMock(side_effect=UnsafeUriError("URI resolves to a non-public address")),
        ),
    ):
        with pytest.raises(UnsafeUriError):
            await CrawleeStrategy(_mock_url_validator()).get_html("http://169.254.169.254/")


@pytest.mark.asyncio
async def test_crawlee_refused_navigation_raises_unsafe_uri() -> None:
    """A navigation the guard refused fails the tier even when the crawl ran."""
    # given
    from ascend_python_common.uri_guard import UnsafeUriError

    captured: dict[str, Any] = {}
    fake_context = MagicMock()
    fake_context.page.context.route = AsyncMock()
    fake_context.page.context.route_web_socket = None
    fake_context.page.on = MagicMock()

    async def fake_run(urls: list[str]) -> FinalStatistics:
        await captured["pre_nav"](fake_context)
        return final_statistics(1)

    def fake_crawler_factory(**kwargs: Any) -> MagicMock:
        crawler = MagicMock()
        crawler.router.default_handler = lambda f: f
        crawler.pre_navigation_hook = lambda f: captured.setdefault("pre_nav", f)
        crawler.run = AsyncMock(side_effect=fake_run)
        return crawler

    # when / then
    with (
        patch(_CRAWLER_FACTORY_PATH, side_effect=fake_crawler_factory),
        patch(
            "src.reader.strategies.crawlee_strategy.cookie_manager.get_replay",
            new=AsyncMock(return_value=StoredReplay()),
        ),
        patch(
            "src.reader.strategies.crawlee_strategy.install_browser_guard",
            new=AsyncMock(return_value=["http://169.254.169.254/"]),
        ),
    ):
        with pytest.raises(UnsafeUriError):
            await CrawleeStrategy(_mock_url_validator()).get_html("https://example.com/article")


@pytest.mark.asyncio
async def test_crawlee_launches_chromium_with_the_guard_arguments_and_installs_the_chromium_guard() -> None:
    # given
    from src.reader.browser_guard import BrowserFamily, chromium_guard_args

    captured: dict[str, Any] = {}
    fake_context = MagicMock()
    fake_context.page.on = MagicMock()
    install = AsyncMock(return_value=[])

    async def fake_run(urls: list[str]) -> FinalStatistics:
        await captured["pre_nav"](fake_context)
        return final_statistics(1)

    def fake_crawler_factory(**kwargs: Any) -> MagicMock:
        captured.update(kwargs)
        crawler = MagicMock()
        crawler.router.default_handler = lambda f: f
        crawler.pre_navigation_hook = lambda f: captured.setdefault("pre_nav", f)
        crawler.run = AsyncMock(side_effect=fake_run)
        return crawler

    # when
    with (
        patch(_CRAWLER_FACTORY_PATH, side_effect=fake_crawler_factory),
        patch(
            "src.reader.strategies.crawlee_strategy.cookie_manager.get_replay",
            new=AsyncMock(return_value=StoredReplay()),
        ),
        patch("src.reader.strategies.crawlee_strategy.install_browser_guard", new=install),
        patch(
            "src.reader.strategies.crawlee_strategy.ChallengeDetector.is_login_required", return_value=False
        ),
        patch("src.reader.strategies.crawlee_strategy.ChallengeDetector.is_blocked", return_value=False),
    ):
        await CrawleeStrategy(_mock_url_validator()).get_html("https://example.com/article")

    # then
    launch_options = captured["playwright_crawler_specific_kwargs"]["browser_launch_options"]
    assert launch_options["args"] == list(chromium_guard_args())
    assert install.await_args is not None
    assert install.await_args.kwargs["family"] is BrowserFamily.CHROMIUM


@pytest.mark.asyncio
async def test_crawlee_context_refuses_downloads() -> Any:
    # given
    captured: dict[str, Any] = {}

    def fake_crawler_factory(**kwargs: Any) -> MagicMock:
        captured.update(kwargs)
        crawler = MagicMock()
        crawler.router = MagicMock()
        crawler.router.default_handler = lambda f: f
        crawler.pre_navigation_hook = lambda f: f
        crawler.run = AsyncMock(return_value=final_statistics(1))
        return crawler

    # when
    with (
        patch(_CRAWLER_FACTORY_PATH, side_effect=fake_crawler_factory),
        patch(
            "src.reader.strategies.crawlee_strategy.cookie_manager.get_replay",
            new=AsyncMock(return_value=StoredReplay()),
        ),
        patch(
            "src.reader.strategies.crawlee_strategy.ChallengeDetector.is_login_required", return_value=False
        ),
        patch("src.reader.strategies.crawlee_strategy.ChallengeDetector.is_blocked", return_value=False),
    ):
        strategy = CrawleeStrategy(_mock_url_validator())
        await strategy.get_html("https://example.com")

    # then
    options = captured["playwright_crawler_specific_kwargs"]["browser_new_context_options"]
    assert options["accept_downloads"] is False
