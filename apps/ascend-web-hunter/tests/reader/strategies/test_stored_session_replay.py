"""Every tier that replays a stored session restores its IndexedDB and sends the user agent it was saved with.

A pass cookie such as Cloudflare's `cf_clearance` is valid only with the user agent that earned it.
`4b-camoufox` is the one exception: it keeps its drawn Firefox identity (ADR-015 D1).
"""

import logging
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from patchright.async_api import Error as PatchrightError
from playwright.async_api import Error as PlaywrightError

from src.config.config import settings
from src.download import browser_download
from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare.cookie_manager import PRODUCED_BY_CAMOUFOX, PRODUCED_BY_NOVNC, cookie_manager
from src.reader.fingerprint import get_default_fingerprint
from src.reader.novnc.flow_registry import NoVNCFlow, flow_key_for
from src.reader.novnc.window_layout import rect_for_slot
from src.reader.strategies.camoufox_strategy import CamoufoxStrategy
from src.reader.strategies.crawlee_strategy import CrawleeStrategy
from src.reader.strategies.patchright_strategy import PatchrightStrategy
from src.reader.strategies.playwright_strategy import PlaywrightStrategy
from src.validator.url_validator import URLValidator
from tests.reader.crawlee_test_support import final_statistics

_URL = "https://app.example.com/dashboard"
_STORED_AGENT = "Mozilla/5.0 (X11; Linux x86_64) Chrome/148.0.0.0 Stored/1"
_FIREFOX_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:135.0) Gecko/20100101 Firefox/135.0"
_CRAWLER_FACTORY = (
    "src.reader.strategies.crawlee_strategy.AdaptivePlaywrightCrawler.with_beautifulsoup_static_parser"
)


def _stored_state() -> dict[str, Any]:
    return {
        "cookies": [{"name": "session", "value": "s", "domain": ".example.com", "path": "/"}],
        "origins": [
            {
                "origin": "https://app.example.com",
                "localStorage": [],
                "indexedDB": [
                    {
                        "name": "firebaseLocalStorageDb",
                        "version": 1,
                        "stores": [
                            {
                                "name": "firebaseLocalStorage",
                                "autoIncrement": False,
                                "keyPath": "fbase_key",
                                "records": [{"value": {"fbase_key": "firebase:authUser:k", "value": "t"}}],
                                "indexes": [],
                            }
                        ],
                    }
                ],
            }
        ],
    }


async def _store_login(profile: str | None = None) -> None:
    await cookie_manager.save_storage_state(
        _URL, _stored_state(), _STORED_AGENT, profile, PRODUCED_BY_NOVNC, replaces_login=True
    )


def _validator() -> URLValidator:
    rules = MagicMock()
    rules.should_block.return_value = False

    return URLValidator(rules)


def _recording_browser() -> MagicMock:
    browser = MagicMock()
    browser.new_context = AsyncMock(return_value=MagicMock())

    return browser


async def test_the_playwright_tier_restores_the_indexed_db_and_sends_the_stored_agent() -> None:
    # given
    await _store_login()
    browser = _recording_browser()

    # when
    with patch("src.reader.strategies.playwright_strategy.proxy_provider.for_playwright", return_value=None):
        await PlaywrightStrategy(lambda: "Drawn/1", _validator())._create_stealth_context(browser, _URL)

    # then
    options = browser.new_context.call_args.kwargs
    assert (options["storage_state"], options["user_agent"]) == (_stored_state(), _STORED_AGENT)


async def test_the_patchright_tier_restores_the_indexed_db_and_sends_the_stored_agent() -> None:
    # given
    await _store_login()
    browser = _recording_browser()

    # when
    with patch("src.reader.strategies.patchright_strategy.proxy_provider.for_playwright", return_value=None):
        await PatchrightStrategy(lambda: "Drawn/1", _validator())._create_context(browser, _URL)

    # then
    options = browser.new_context.call_args.kwargs
    assert (options["storage_state"], options["user_agent"]) == (_stored_state(), _STORED_AGENT)


async def test_the_camoufox_tier_restores_the_indexed_db_and_keeps_its_drawn_agent() -> None:
    # given
    await _store_login()
    new_context = AsyncMock(return_value=MagicMock())

    # when
    with patch("src.reader.strategies.camoufox_strategy.AsyncNewContext", new=new_context):
        await CamoufoxStrategy(_validator())._create_context(MagicMock(), _URL, None)

    # then
    options = new_context.call_args.kwargs
    assert options["storage_state"] == _stored_state()
    assert "user_agent" not in options


async def test_the_browser_download_step_restores_the_indexed_db_and_sends_the_stored_agent() -> None:
    # given
    await _store_login()
    browser = _recording_browser()

    # when
    with patch("src.download.browser_download.browser_tunnel.download_proxy", return_value=None):
        await browser_download._download_context(browser, _URL, None)

    # then
    options = browser.new_context.call_args.kwargs
    assert (options["storage_state"], options["user_agent"]) == (_stored_state(), _STORED_AGENT)


async def _crawlee_options(*, stored: bool) -> dict[str, Any]:
    if stored:
        await _store_login()
    captured: dict[str, Any] = {}

    def factory(**kwargs: Any) -> MagicMock:
        captured.update(kwargs["playwright_crawler_specific_kwargs"])
        crawler = MagicMock()
        crawler.router.default_handler = lambda handler: handler
        crawler.pre_navigation_hook = lambda hook: hook
        crawler.run = AsyncMock(return_value=final_statistics(1))

        return crawler

    with (
        patch(_CRAWLER_FACTORY, side_effect=factory),
        patch(
            "src.reader.strategies.crawlee_strategy.check_fetch_uri", new=AsyncMock(return_value=MagicMock())
        ),
        patch("src.reader.strategies.crawlee_strategy.proxy_provider.for_playwright", return_value=None),
    ):
        await CrawleeStrategy(_validator()).get_html(_URL)

    return captured


async def test_the_crawlee_tier_restores_the_indexed_db_and_sends_the_stored_agent() -> None:
    # given
    set_storage_state = AsyncMock(return_value=None)

    # when
    options = await _crawlee_options(stored=True)
    await _crawlee_restores(set_storage_state)

    # then
    assert _replayed_states(set_storage_state) == [_stored_state()]
    context_options = options["browser_new_context_options"]
    assert context_options["user_agent"] == _STORED_AGENT
    assert context_options["extra_http_headers"] == {}
    assert options["fingerprint_generator"] is None


async def test_the_crawlee_tier_logs_the_cap_on_origins_of_other_sites_once_per_read(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    pages = 3
    stored = _stored_state()
    stored["origins"].extend(
        {
            "origin": f"https://login{number}.provider{number}.net",
            "localStorage": [{"name": "t", "value": "v"}],
        }
        for number in range(3)
    )
    await cookie_manager.save_storage_state(
        _URL, stored, _STORED_AGENT, None, PRODUCED_BY_NOVNC, replaces_login=True
    )
    set_storage_state = AsyncMock(return_value=None)

    # when
    with (
        caplog.at_level(logging.WARNING, logger="src.session.replay_context"),
        patch("src.session.replay_context.settings.SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS", 1),
    ):
        await _crawlee_restores(set_storage_state, pages=pages)

    # then
    capped = {**stored, "origins": stored["origins"][:2]}
    assert _replayed_states(set_storage_state) == [capped] * pages
    assert [
        record.getMessage() for record in caplog.records if record.name == "src.session.replay_context"
    ] == [
        "[ReplayContext] Replayed the stored session of example.com (profile=default) without 2 origins "
        "of other sites, more than the 1 a replay restores"
    ]


async def test_the_crawlee_tier_keeps_its_drawn_fingerprint_without_a_stored_session() -> None:
    # when
    options = await _crawlee_options(stored=False)

    # then
    assert "fingerprint_generator" not in options
    assert "user_agent" not in options["browser_new_context_options"]
    assert "extra_http_headers" not in options["browser_new_context_options"]


def _novnc_flow(profile: str = "default") -> NoVNCFlow:
    window = rect_for_slot(
        0,
        settings.NOVNC_DISPLAY_SIZE,
        (settings.NOVNC_WINDOW_WIDTH_PX, settings.NOVNC_WINDOW_HEIGHT_PX),
        settings.NOVNC_WINDOW_CASCADE_OFFSET_PX,
    )

    return NoVNCFlow(
        flow_id="a7b8c9d0e1f2",
        key=flow_key_for(_URL, profile),
        url=_URL,
        profile=profile,
        intervention_type="login",
        window=window,
        vnc_url="http://vnc/vnc.html?autoconnect=true",
        started_at=time.time(),
        request_id="test-request",
        lease_started=time.monotonic(),
    )


def _novnc_context() -> MagicMock:
    page = MagicMock()
    page.url = "about:blank"
    context = MagicMock()
    context.route = AsyncMock()
    context.route_web_socket = None
    context.new_page = AsyncMock(return_value=page)

    return context


async def _novnc_context_options() -> dict[str, Any]:
    browser = await _run_novnc_window(AsyncMock(return_value=_novnc_context()))
    options: dict[str, Any] = browser.new_context.call_args.kwargs

    return options


async def _run_novnc_window(new_context: AsyncMock, profile: str = "default") -> MagicMock:
    from src.reader.strategies import novnc_strategy

    browser = MagicMock()
    browser.new_context = new_context
    browser.close = AsyncMock()
    playwright = MagicMock()
    playwright.__aenter__ = AsyncMock(return_value=playwright)
    playwright.__aexit__ = AsyncMock(return_value=False)
    playwright.chromium.launch = AsyncMock(return_value=browser)

    with (
        patch("src.reader.strategies.novnc_strategy.async_playwright", return_value=playwright),
        patch("src.reader.strategies.novnc_strategy.guarded_goto", new=AsyncMock(return_value=None)),
        patch("src.reader.strategies.novnc_strategy.proxy_provider.for_playwright", return_value=None),
        patch("src.reader.strategies.novnc_strategy.settings.NOVNC_TIMEOUT_SECONDS", 0),
    ):
        await novnc_strategy._monitor_for_cookies(_novnc_flow(profile))

    return browser


async def test_the_novnc_window_restores_the_indexed_db_and_sends_the_stored_agent() -> None:
    # given
    await _store_login()

    # when
    options = await _novnc_context_options()

    # then
    assert (options["storage_state"], options["user_agent"]) == (_stored_state(), _STORED_AGENT)


async def test_the_novnc_window_keeps_its_own_agent_without_a_stored_session() -> None:
    # when
    options = await _novnc_context_options()

    # then
    assert "user_agent" not in options
    assert "storage_state" not in options


@pytest.mark.parametrize("stored", [True, False], ids=["stored", "none"])
async def test_the_fast_tiers_send_the_stored_agent_with_the_stored_cookies(stored: bool) -> None:
    # given
    from src.reader.strategies import curl_cffi_fetcher

    if stored:
        await _store_login()
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    send_hop = MagicMock()

    # when
    with (
        patch.object(curl_cffi_fetcher, "check_pinned_uri", new=AsyncMock(return_value=MagicMock())),
        patch("src.reader.strategies.curl_cffi_fetcher.requests.AsyncSession", return_value=session),
        patch.object(curl_cffi_fetcher, "make_send_hop", side_effect=send_hop) as make_send_hop,
        patch.object(curl_cffi_fetcher, "_read_capped", new=AsyncMock(return_value="<html></html>")),
    ):
        await curl_cffi_fetcher.fetch_with_curl_cffi(_URL, lambda: "Drawn/1", "test", profile=None)

    # then
    headers, cookies = make_send_hop.call_args.args[1], make_send_hop.call_args.args[2]
    assert headers["User-Agent"] == (_STORED_AGENT if stored else "Drawn/1")
    assert bool(cookies) is stored


async def _store_firefox_clearance() -> None:
    await cookie_manager.save_storage_state(
        _URL,
        {
            "cookies": [{"name": "cf_clearance", "value": "c", "domain": ".example.com", "path": "/"}],
            "origins": [],
        },
        _FIREFOX_AGENT,
        None,
        PRODUCED_BY_CAMOUFOX,
        browser_family=BrowserFamily.FIREFOX,
    )


async def _playwright_agent() -> str | None:
    browser = _recording_browser()
    with patch("src.reader.strategies.playwright_strategy.proxy_provider.for_playwright", return_value=None):
        await PlaywrightStrategy(lambda: "Drawn/1", _validator())._create_stealth_context(browser, _URL)

    agent: str | None = browser.new_context.call_args.kwargs.get("user_agent")

    return agent


async def _patchright_agent() -> str | None:
    browser = _recording_browser()
    with patch("src.reader.strategies.patchright_strategy.proxy_provider.for_playwright", return_value=None):
        await PatchrightStrategy(lambda: "Drawn/1", _validator())._create_context(browser, _URL)

    agent: str | None = browser.new_context.call_args.kwargs.get("user_agent")

    return agent


async def _browser_download_agent() -> str | None:
    browser = _recording_browser()
    with patch("src.download.browser_download.browser_tunnel.download_proxy", return_value=None):
        await browser_download._download_context(browser, _URL, None)

    agent: str | None = browser.new_context.call_args.kwargs.get("user_agent")

    return agent


async def _crawlee_agent() -> str | None:
    options = await _crawlee_options(stored=False)

    agent: str | None = options["browser_new_context_options"].get("user_agent")

    return agent


async def _novnc_agent() -> str | None:
    return (await _novnc_context_options()).get("user_agent")


async def _fast_tier_agent() -> str | None:
    from src.reader.strategies import curl_cffi_fetcher

    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    with (
        patch.object(curl_cffi_fetcher, "check_pinned_uri", new=AsyncMock(return_value=MagicMock())),
        patch("src.reader.strategies.curl_cffi_fetcher.requests.AsyncSession", return_value=session),
        patch.object(curl_cffi_fetcher, "make_send_hop", side_effect=MagicMock()) as make_send_hop,
        patch.object(curl_cffi_fetcher, "_read_capped", new=AsyncMock(return_value="<html></html>")),
    ):
        await curl_cffi_fetcher.fetch_with_curl_cffi(_URL, lambda: "Drawn/1", "test", profile=None)

    headers: dict[str, str] = make_send_hop.call_args.args[1]

    return headers.get("User-Agent")


@pytest.mark.parametrize(
    ("sent_agent", "own_agent"),
    [
        pytest.param(_playwright_agent, get_default_fingerprint().user_agent, id="4-playwright_stealth"),
        pytest.param(_patchright_agent, None, id="4a-patchright"),
        pytest.param(_crawlee_agent, None, id="5-crawlee_adaptive"),
        pytest.param(_browser_download_agent, get_default_fingerprint().user_agent, id="browser-download"),
        pytest.param(_novnc_agent, None, id="6-novnc"),
        pytest.param(_fast_tier_agent, "Drawn/1", id="fast-tiers"),
    ],
)
async def test_a_chromium_tier_never_sends_the_agent_of_a_clearance_a_firefox_browser_earned(
    sent_agent: Callable[[], Awaitable[str | None]], own_agent: str | None
) -> None:
    # given
    await _store_firefox_clearance()

    # when
    agent = await sent_agent()

    # then
    assert agent == own_agent


_RESTORE_FAILURE = (
    "Browser.new_context: Error setting storage state:\n"
    "Error: Unable to restore IndexedDB: Failed to execute 'add' on 'IDBObjectStore': "
    "Evaluating the object store's key path did not yield a value."
)
_OTHER_FAILURE = "Browser.new_context: Target page, context or browser has been closed"


def _stored_state_without_indexed_db() -> dict[str, Any]:
    state = _stored_state()
    del state["origins"][0]["indexedDB"]

    return state


def _replayed_states(attempt: AsyncMock) -> list[Any]:
    return [
        attempt_call.kwargs.get("storage_state", attempt_call.args[0] if attempt_call.args else None)
        for attempt_call in attempt.await_args_list
    ]


def _browser_with(new_context: AsyncMock) -> MagicMock:
    browser = MagicMock()
    browser.new_context = new_context

    return browser


async def _playwright_opens(new_context: AsyncMock, profile: str | None = None) -> None:
    with patch("src.reader.strategies.playwright_strategy.proxy_provider.for_playwright", return_value=None):
        await PlaywrightStrategy(lambda: "Drawn/1", _validator(), profile=profile)._create_stealth_context(
            _browser_with(new_context), _URL
        )


async def _patchright_opens(new_context: AsyncMock, profile: str | None = None) -> None:
    with patch("src.reader.strategies.patchright_strategy.proxy_provider.for_playwright", return_value=None):
        await PatchrightStrategy(lambda: "Drawn/1", _validator(), profile=profile)._create_context(
            _browser_with(new_context), _URL
        )


async def _camoufox_opens(new_context: AsyncMock, profile: str | None = None) -> None:
    with patch("src.reader.strategies.camoufox_strategy.AsyncNewContext", new=new_context):
        await CamoufoxStrategy(_validator(), profile=profile)._create_context(MagicMock(), _URL, None)


async def _browser_download_opens(new_context: AsyncMock, profile: str | None = None) -> None:
    with patch("src.download.browser_download.browser_tunnel.download_proxy", return_value=None):
        await browser_download._download_context(_browser_with(new_context), _URL, profile)


async def _novnc_opens(new_context: AsyncMock, profile: str | None = None) -> None:
    await _run_novnc_window(new_context, profile or "default")


async def _crawlee_restores(
    set_storage_state: AsyncMock, profile: str | None = None, *, pages: int = 1
) -> None:
    captured: dict[str, Any] = {}
    crawlee_context = MagicMock()
    crawlee_context.page.context.set_storage_state = set_storage_state

    def factory(**_kwargs: Any) -> MagicMock:
        crawler = MagicMock()
        crawler.router.default_handler = lambda handler: handler
        crawler.pre_navigation_hook = lambda hook: captured.setdefault("pre_nav", hook)

        async def run(_urls: list[str]) -> Any:
            for _page in range(pages):
                await captured["pre_nav"](crawlee_context)

            return final_statistics(1)

        crawler.run = AsyncMock(side_effect=run)

        return crawler

    with (
        patch(_CRAWLER_FACTORY, side_effect=factory),
        patch(
            "src.reader.strategies.crawlee_strategy.check_fetch_uri", new=AsyncMock(return_value=MagicMock())
        ),
        patch("src.reader.strategies.crawlee_strategy.proxy_provider.for_playwright", return_value=None),
        patch("src.reader.strategies.crawlee_strategy.install_browser_guard", new=AsyncMock(return_value=[])),
        patch("src.reader.strategies.crawlee_strategy.guard_page_goto"),
    ):
        await CrawleeStrategy(_validator(), profile=profile).get_html(_URL)


_CHROMIUM_TIER_REPLAYS: list[Any] = [
    pytest.param(_playwright_opens, PlaywrightError, id="4-playwright_stealth"),
    pytest.param(_patchright_opens, PatchrightError, id="4a-patchright"),
    pytest.param(_crawlee_restores, PlaywrightError, id="5-crawlee_adaptive"),
    pytest.param(_novnc_opens, PlaywrightError, id="6-novnc"),
    pytest.param(_browser_download_opens, PlaywrightError, id="browser-download"),
]
_TIER_REPLAYS: list[Any] = [
    *_CHROMIUM_TIER_REPLAYS,
    pytest.param(_camoufox_opens, PlaywrightError, id="4b-camoufox"),
]


@pytest.mark.parametrize(("replays", "error_type"), _TIER_REPLAYS)
async def test_every_tier_replays_the_cookies_and_local_storage_again_when_its_indexed_db_fails_to_restore(
    replays: Callable[[AsyncMock], Awaitable[None]], error_type: type[Exception]
) -> None:
    # given
    await _store_login()
    attempt = AsyncMock(side_effect=[error_type(_RESTORE_FAILURE), _novnc_context()])

    # when
    await replays(attempt)

    # then
    assert _replayed_states(attempt) == [_stored_state(), _stored_state_without_indexed_db()]


@pytest.mark.parametrize(("replays", "error_type"), _TIER_REPLAYS)
async def test_every_tier_replays_only_once_when_its_context_fails_for_another_reason(
    replays: Callable[[AsyncMock], Awaitable[None]], error_type: type[Exception]
) -> None:
    # given
    await _store_login()
    attempt = AsyncMock(side_effect=error_type(_OTHER_FAILURE))

    # when
    with suppress(error_type):
        await replays(attempt)

    # then
    assert _replayed_states(attempt) == [_stored_state()]


@pytest.mark.parametrize(("replays", "error_type"), _CHROMIUM_TIER_REPLAYS)
async def test_every_chromium_tier_removes_the_indexed_db_that_failed_from_the_stored_login_of_its_profile(
    replays: Callable[..., Awaitable[None]], error_type: type[Exception]
) -> None:
    # given
    await _store_login("work")
    await _store_login()
    attempt = AsyncMock(side_effect=[error_type(_RESTORE_FAILURE), _novnc_context()])

    # when
    await replays(attempt, profile="work")

    # then
    assert await cookie_manager.get_storage_state(_URL, "work") == _stored_state_without_indexed_db()
    assert await cookie_manager.get_storage_state(_URL) == _stored_state()


@pytest.mark.parametrize(("replays", "error_type"), _TIER_REPLAYS)
async def test_every_tier_keeps_the_stored_indexed_db_when_its_context_fails_for_another_reason(
    replays: Callable[..., Awaitable[None]], error_type: type[Exception]
) -> None:
    # given
    await _store_login("work")
    attempt = AsyncMock(side_effect=error_type(_OTHER_FAILURE))

    # when
    with suppress(error_type):
        await replays(attempt, profile="work")

    # then
    assert await cookie_manager.get_storage_state(_URL, "work") == _stored_state()


async def test_the_camoufox_tier_keeps_the_stored_indexed_db_when_its_restore_fails() -> None:
    # given
    await _store_login("work")
    attempt = AsyncMock(side_effect=[PlaywrightError(_RESTORE_FAILURE), _novnc_context()])

    # when
    await _camoufox_opens(attempt, profile="work")

    # then
    assert _replayed_states(attempt) == [_stored_state(), _stored_state_without_indexed_db()]
    assert await cookie_manager.get_storage_state(_URL, "work") == _stored_state()
