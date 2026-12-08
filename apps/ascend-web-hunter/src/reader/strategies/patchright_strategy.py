import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, cast

import trafilatura
from patchright.async_api import Browser, BrowserContext, async_playwright
from patchright.async_api import Error as PatchrightError

from src.config.config import settings
from src.proxy.proxy_provider import proxy_provider
from src.reader.browser_environment import browser_environment
from src.reader.browser_guard import (
    BrowserFamily,
    browser_tunnel,
    chromium_guard_args,
    install_browser_guard,
)
from src.reader.cloudflare.cookie_manager import PRODUCED_BY_PATCHRIGHT, cookie_manager
from src.reader.fingerprint import Fingerprint, get_default_fingerprint
from src.reader.screenshot import capture_page
from src.reader.strategies.base_strategy import BaseStrategy, FetchedHtml
from src.reader.strategies.browser_read import TierContext, render_and_judge
from src.reader.strategies.main_frame_response import MainFrameResponses
from src.session.replay_context import new_replay_context
from src.validator.url_validator import URLValidator

if TYPE_CHECKING:
    from playwright.async_api import Page as PlaywrightPage

_PATCHRIGHT_TIER = "patchright"


class PatchrightStrategy(BaseStrategy):
    def __init__(
        self,
        user_agent_provider: Callable[[], str],
        url_validator: URLValidator,
        profile: str | None = None,
        fingerprint: Fingerprint | None = None,
    ) -> None:
        self.user_agent_provider = user_agent_provider
        self.url_validator = url_validator
        self.profile = profile
        self.fingerprint = fingerprint or get_default_fingerprint()

    async def extract(self, url: str) -> str:
        html = await self.get_html(url)
        extracted: str | None = trafilatura.extract(html)

        return extracted or ""

    async def screenshot_page(self, url: str) -> tuple[str, bytes] | None:
        """Capture a full-page PNG of *url* through a fresh patched browser."""
        async with self._launched_browser() as browser:
            return await capture_page(
                lambda: self._create_context(browser, url),
                url,
                self.url_validator,
                family=BrowserFamily.CHROMIUM,
                tier=_PATCHRIGHT_TIER,
            )

    async def get_html(self, url: str) -> FetchedHtml:
        async with self._launched_browser() as browser:
            opened = await self._open_context(browser, url)
            context = opened.context
            try:
                page = cast("PlaywrightPage", await context.new_page())
                responses = MainFrameResponses(page)
                refused_navigations = await self._apply_protections(page)

                return await render_and_judge(
                    page,
                    url,
                    responses,
                    refused_navigations,
                    tier=_PATCHRIGHT_TIER,
                    error_type=PatchrightError,
                    producer=PRODUCED_BY_PATCHRIGHT,
                    family=BrowserFamily.CHROMIUM,
                    profile=self.profile,
                    context_user_agent=opened.user_agent,
                )
            finally:
                await context.close()

    @asynccontextmanager
    async def _launched_browser(self) -> AsyncIterator[Browser]:
        """Launch one Patchright Chromium for a single read and close it after."""
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=settings.PLAYWRIGHT_HEADLESS,
                chromium_sandbox=settings.BROWSER_SANDBOX_ENABLED,
                args=list(chromium_guard_args()),
                env=browser_environment(os.environ),
            )
            try:
                yield browser
            finally:
                await browser.close()

    async def _create_context(self, browser: Browser, url: str) -> BrowserContext:
        return (await self._open_context(browser, url)).context

    async def _open_context(self, browser: Browser, url: str) -> TierContext[BrowserContext]:
        fp = self.fingerprint
        replay = await cookie_manager.get_replay(url, self.profile, family=BrowserFamily.CHROMIUM)

        kwargs: dict[str, Any] = {
            "viewport": {"width": fp.viewport_width, "height": fp.viewport_height},
            "locale": fp.locale,
            "timezone_id": fp.timezone_id,
            "geolocation": fp.geolocation,
            "permissions": ["geolocation"],
            "service_workers": "block",
            "accept_downloads": False,
        }
        if replay.user_agent:
            kwargs["user_agent"] = replay.user_agent

        proxy = proxy_provider.for_playwright()
        if proxy is not None:
            kwargs["proxy"] = browser_tunnel.chained_proxy(proxy)

        context = await new_replay_context(
            browser.new_context,
            url,
            self.profile,
            replay.storage_state,
            family=BrowserFamily.CHROMIUM,
            **kwargs,
        )

        return TierContext(context, replay.user_agent)

    async def _apply_protections(self, page: "PlaywrightPage") -> list[str]:
        return await install_browser_guard(page.context, self.url_validator, family=BrowserFamily.CHROMIUM)
