from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from playwright.async_api import Error as PlaywrightError

from src.runtime.browser_pool import BrowserPool
from src.runtime.browser_sandbox import BrowserSandboxError


def _make_playwright_factory(mock_browser: Any) -> Any:
    pw = MagicMock()
    pw.stop = AsyncMock()
    pw.chromium.launch = AsyncMock(return_value=mock_browser)
    pw_starter = AsyncMock(return_value=pw)
    factory = MagicMock()
    factory.start = pw_starter

    return factory, pw


@pytest.mark.asyncio
async def test_start_launches_chromium_once() -> None:
    # given
    browser = MagicMock()
    browser.is_connected = MagicMock(return_value=True)
    browser.close = AsyncMock()
    factory, pw = _make_playwright_factory(browser)

    pool = BrowserPool()

    # when
    with patch("src.runtime.browser_pool.async_playwright", return_value=factory):
        await pool.start()
        await pool.start()  # second call short-circuits

    # then
    assert pw.chromium.launch.await_count == 1


@pytest.mark.asyncio
async def test_get_browser_returns_existing_when_connected() -> None:
    # given
    browser = MagicMock()
    browser.is_connected = MagicMock(return_value=True)
    browser.close = AsyncMock()
    factory, _ = _make_playwright_factory(browser)

    pool = BrowserPool()

    # when
    with patch("src.runtime.browser_pool.async_playwright", return_value=factory):
        await pool.start()
        returned = await pool.get_browser()

    # then
    assert returned is browser


@pytest.mark.asyncio
async def test_get_browser_relaunches_when_disconnected() -> None:
    # given
    disconnected = MagicMock()
    disconnected.is_connected = MagicMock(return_value=False)
    disconnected.close = AsyncMock()
    fresh = MagicMock()
    fresh.is_connected = MagicMock(return_value=True)
    fresh.close = AsyncMock()
    factory1, _pw1 = _make_playwright_factory(disconnected)
    factory2, _pw2 = _make_playwright_factory(fresh)

    pool = BrowserPool()
    with patch("src.runtime.browser_pool.async_playwright", return_value=factory1):
        await pool.start()

    # when
    # Replace the global on second relaunch
    with patch("src.runtime.browser_pool.async_playwright", return_value=factory2):
        returned = await pool.get_browser()

    # then
    assert returned is fresh


@pytest.mark.asyncio
async def test_get_browser_relaunches_when_browser_is_none() -> None:
    # given
    fresh = MagicMock()
    fresh.is_connected = MagicMock(return_value=True)
    fresh.close = AsyncMock()
    factory, _ = _make_playwright_factory(fresh)

    pool = BrowserPool()

    # when
    with patch("src.runtime.browser_pool.async_playwright", return_value=factory):
        returned = await pool.get_browser()

    # then
    assert returned is fresh


@pytest.mark.asyncio
async def test_stop_is_noop_when_never_started() -> None:
    # given
    pool = BrowserPool()

    # when / then
    await pool.stop()


@pytest.mark.asyncio
async def test_stop_closes_browser_and_playwright() -> None:
    # given
    browser = MagicMock()
    browser.is_connected = MagicMock(return_value=True)
    browser.close = AsyncMock()
    factory, pw = _make_playwright_factory(browser)

    pool = BrowserPool()
    with patch("src.runtime.browser_pool.async_playwright", return_value=factory):
        await pool.start()

    # when
    await pool.stop()

    # then
    browser.close.assert_awaited()
    pw.stop.assert_awaited()


@pytest.mark.asyncio
async def test_stop_tolerates_browser_close_error() -> None:
    # given
    browser = MagicMock()
    browser.is_connected = MagicMock(return_value=True)
    browser.close = AsyncMock(side_effect=RuntimeError("close failed"))
    factory, pw = _make_playwright_factory(browser)
    pw.stop = AsyncMock(side_effect=RuntimeError("stop failed"))

    pool = BrowserPool()
    with patch("src.runtime.browser_pool.async_playwright", return_value=factory):
        await pool.start()

    # when / then
    await pool.stop()  # must not raise


_FAILURE_TEXT = "Browser.close: failed at https://example.com/page?token=secret"


@pytest.mark.asyncio
async def test_a_failed_stop_logs_only_the_error_types(caplog: pytest.LogCaptureFixture) -> None:
    # given
    browser = MagicMock()
    browser.is_connected = MagicMock(return_value=True)
    browser.close = AsyncMock(side_effect=PlaywrightError(_FAILURE_TEXT))
    factory, pw = _make_playwright_factory(browser)
    pw.stop = AsyncMock(side_effect=PlaywrightError(_FAILURE_TEXT))
    pool = BrowserPool()
    with patch("src.runtime.browser_pool.async_playwright", return_value=factory):
        await pool.start()

    # when
    with caplog.at_level("WARNING", logger="src.runtime.browser_pool"):
        await pool.stop()

    # then
    assert [record.getMessage() for record in caplog.records if record.levelname == "WARNING"] == [
        "BrowserPool: error closing browser on shutdown: Error",
        "BrowserPool: error stopping playwright on shutdown: Error",
    ]


@pytest.mark.asyncio
async def test_a_failed_stop_of_the_prior_driver_on_relaunch_logs_only_its_error_type(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    gone = MagicMock()
    gone.is_connected = MagicMock(return_value=False)
    first_factory, first_pw = _make_playwright_factory(gone)
    first_pw.stop = AsyncMock(side_effect=PlaywrightError(_FAILURE_TEXT))
    live = MagicMock()
    live.is_connected = MagicMock(return_value=True)
    second_factory, _ = _make_playwright_factory(live)
    pool = BrowserPool()
    with patch("src.runtime.browser_pool.async_playwright", return_value=first_factory):
        await pool.start()

    # when
    with (
        caplog.at_level("WARNING", logger="src.runtime.browser_pool"),
        patch("src.runtime.browser_pool.async_playwright", return_value=second_factory),
    ):
        await pool.get_browser()

    # then
    assert "BrowserPool: error stopping prior playwright on relaunch: Error" in caplog.text
    assert "secret" not in caplog.text


@pytest.mark.asyncio
async def test_relaunch_tolerates_prior_playwright_stop_failure() -> None:
    """When a relaunch happens, the prior playwright instance is stopped. If that
    stop raises, the relaunch must still succeed."""
    # given
    first_browser = MagicMock()
    first_browser.is_connected = MagicMock(return_value=False)
    first_browser.close = AsyncMock()
    second_browser = MagicMock()
    second_browser.is_connected = MagicMock(return_value=True)
    second_browser.close = AsyncMock()

    first_pw = MagicMock()
    first_pw.stop = AsyncMock(side_effect=RuntimeError("stop failed"))
    first_pw.chromium.launch = AsyncMock(return_value=first_browser)
    second_pw = MagicMock()
    second_pw.stop = AsyncMock()
    second_pw.chromium.launch = AsyncMock(return_value=second_browser)

    first_factory = MagicMock()
    first_factory.start = AsyncMock(return_value=first_pw)
    second_factory = MagicMock()
    second_factory.start = AsyncMock(return_value=second_pw)

    pool = BrowserPool()
    with patch("src.runtime.browser_pool.async_playwright", return_value=first_factory):
        await pool.start()

    # when
    with patch("src.runtime.browser_pool.async_playwright", return_value=second_factory):
        returned = await pool.get_browser()

    # then
    assert returned is second_browser


@pytest.mark.asyncio
async def test_get_browser_double_check_inside_lock() -> Any:
    """First caller acquires the lock and relaunches; the second caller (also
    inside the lock) sees a now-connected browser and short-circuits without
    calling _launch_locked. We simulate this by populating self._browser inside
    a custom lock's __aenter__."""
    # given
    pool = BrowserPool()

    connected_after_lock = MagicMock()
    connected_after_lock.is_connected = MagicMock(return_value=True)

    class _SeedingLock:
        async def __aenter__(self) -> None:
            pool._browser = connected_after_lock
            return

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> Any:
            return False

    pool._lock = cast("Any", _SeedingLock())
    pool._browser = None  # outer check fails → fall through to lock

    # when
    result = await pool.get_browser()

    # then
    assert result is connected_after_lock


@pytest.mark.asyncio
async def test_launch_carries_the_browser_guard_arguments() -> None:
    # given
    from src.reader.browser_guard import chromium_guard_args

    browser = MagicMock()
    browser.is_connected = MagicMock(return_value=True)
    factory, pw = _make_playwright_factory(browser)

    # when
    with patch("src.runtime.browser_pool.async_playwright", return_value=factory):
        await BrowserPool().start()

    # then
    args = pw.chromium.launch.await_args.kwargs["args"]
    assert args == list(chromium_guard_args())


@pytest.mark.asyncio
async def test_a_chromium_that_cannot_start_its_sandbox_names_the_setting() -> None:
    # given
    factory, pw = _make_playwright_factory(MagicMock())
    pw.chromium.launch.side_effect = PlaywrightError("Browser logs:\nChromium sandboxing failed!")

    # when
    with (
        patch("src.runtime.browser_pool.async_playwright", return_value=factory),
        pytest.raises(BrowserSandboxError, match="BROWSER_SANDBOX_ENABLED") as refused,
    ):
        await BrowserPool().start()

    # then
    assert refused.value.__cause__ is None
    assert refused.value.__context__ is None


@pytest.mark.parametrize(("modules", "with_folder"), [(("web-download",), True), ((), False)])
async def test_chromium_writes_downloads_into_the_browser_download_folder_only_with_the_module_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, modules: tuple[str, ...], with_folder: bool
) -> None:
    # given
    from src.config.config import settings

    monkeypatch.setattr(settings, "ASCEND_MODULES", modules)
    monkeypatch.setattr(settings, "DOWNLOAD_TEMP_DIR", str(tmp_path))
    browser = MagicMock()
    browser.is_connected = MagicMock(return_value=True)
    factory, pw = _make_playwright_factory(browser)

    # when
    with patch("src.runtime.browser_pool.async_playwright", return_value=factory):
        await BrowserPool().start()

    # then
    expected = tmp_path / "ascend-web-hunter-downloads" / "browser" if with_folder else None
    assert pw.chromium.launch.await_args.kwargs["downloads_path"] == expected
