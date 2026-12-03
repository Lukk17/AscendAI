import asyncio
import logging
import os

from playwright.async_api import Browser, Playwright, async_playwright

from src.config.config import settings
from src.download.temp_files import browser_downloads_folder
from src.reader.browser_environment import browser_environment
from src.reader.browser_guard import chromium_guard_args
from src.runtime.browser_sandbox import naming_the_sandbox_setting

logger = logging.getLogger(__name__)


class BrowserPool:
    """
    Single long-lived Chromium process shared across PlaywrightStrategy requests.

    Per-request browser launch was 600-1500 ms of cold start. With a singleton browser
    the per-request cost drops to ~50 ms of BrowserContext creation. The browser process
    is recreated transparently if it disconnects (Chromium OOM, crash, etc.).
    """

    def __init__(self) -> None:
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        async with self._lock:
            if self._browser is not None and self._browser.is_connected():
                return

            await self._launch_locked()

    async def stop(self) -> None:
        async with self._lock:
            if self._browser is not None:
                try:
                    await self._browser.close()
                except Exception as e:
                    logger.warning("BrowserPool: error closing browser on shutdown: %s", type(e).__name__)
                self._browser = None

            if self._playwright is not None:
                try:
                    await self._playwright.stop()
                except Exception as e:
                    logger.warning("BrowserPool: error stopping playwright on shutdown: %s", type(e).__name__)
                self._playwright = None

    async def get_browser(self) -> Browser:
        if self._browser is not None and self._browser.is_connected():
            return self._browser

        async with self._lock:
            if self._browser is not None and self._browser.is_connected():
                return self._browser

            logger.warning("BrowserPool: browser is None or disconnected, relaunching.")
            await self._launch_locked()
            assert self._browser is not None

            return self._browser

    async def _launch_locked(self) -> None:
        # Stop the previous driver subprocess on relaunch; without this the Node bridge
        # process orphans every time get_browser() detects a disconnected browser.
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception as e:
                logger.warning(
                    "BrowserPool: error stopping prior playwright on relaunch: %s", type(e).__name__
                )
            self._playwright = None

        self._playwright = await async_playwright().start()
        with naming_the_sandbox_setting():
            self._browser = await self._playwright.chromium.launch(
                headless=settings.PLAYWRIGHT_HEADLESS,
                chromium_sandbox=settings.BROWSER_SANDBOX_ENABLED,
                args=list(chromium_guard_args()),
                env=browser_environment(os.environ),
                downloads_path=browser_downloads_folder() if settings.downloads_enabled else None,
            )
        logger.info(
            f"BrowserPool: launched Chromium (headless={settings.PLAYWRIGHT_HEADLESS}, "
            f"connected={self._browser.is_connected()})"
        )


browser_pool = BrowserPool()
