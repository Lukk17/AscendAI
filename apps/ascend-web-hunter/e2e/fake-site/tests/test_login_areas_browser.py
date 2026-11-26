import socket
import threading
import time
from collections.abc import AsyncIterator, Iterator
from types import ModuleType

import pytest
import uvicorn
from conftest import FAKE_SITE
from playwright.async_api import Browser, BrowserContext, Page, async_playwright

LOOPBACK = "127.0.0.1"
ONE_LABEL_SITE = "e2e-fake-site"
HOST_RULES = (
    f"MAP *.{FAKE_SITE.SSO_BASE_DOMAIN} {LOOPBACK}, MAP {ONE_LABEL_SITE} {LOOPBACK}, "
    f"MAP *.{ONE_LABEL_SITE} {LOOPBACK}"
)
START_TIMEOUT_SECONDS = 10.0
START_POLL_SECONDS = 0.05
PAGE_TIMEOUT_MS = 15_000


@pytest.fixture
def site_port(fake_site: ModuleType) -> Iterator[int]:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind((LOOPBACK, 0))
    server = uvicorn.Server(uvicorn.Config(fake_site.app, lifespan="off", ws="none", log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + START_TIMEOUT_SECONDS
    while not server.started and time.monotonic() < deadline:
        time.sleep(START_POLL_SECONDS)
    assert server.started, "the fake site did not start"
    yield listener.getsockname()[1]
    server.should_exit = True
    thread.join(START_TIMEOUT_SECONDS)
    listener.close()


@pytest.fixture
async def browser() -> AsyncIterator[Browser]:
    async with async_playwright() as playwright:
        launched = await playwright.chromium.launch(
            headless=True, args=[f"--host-resolver-rules={HOST_RULES}"]
        )
        yield launched
        await launched.close()


@pytest.fixture
async def context(browser: Browser) -> AsyncIterator[BrowserContext]:
    opened = await browser.new_context()
    opened.set_default_timeout(PAGE_TIMEOUT_MS)
    yield opened
    await opened.close()


async def _sign_in(page: Page) -> None:
    await page.wait_for_selector("#password")
    await page.fill("#username", FAKE_SITE.LOGIN_ACCOUNT["username"])
    await page.fill("#password", FAKE_SITE.LOGIN_ACCOUNT["password"])
    await page.click("button[type=submit]")


async def _wait_for_canary(page: Page, area: str) -> None:
    await page.wait_for_selector(f"text={FAKE_SITE.AREA_CANARIES[area]}")


async def _cookie_domains(context: BrowserContext) -> dict[str, str]:
    return {cookie["name"]: cookie["domain"] for cookie in await context.cookies()}


async def test_domain_cookie_set_on_the_auth_host_reaches_the_other_sub_domain(
    context: BrowserContext, site_port: int
) -> None:
    # given
    page = await context.new_page()
    await page.goto(f"http://{FAKE_SITE.SSO_SITE_HOST}:{site_port}/sso/feed")
    assert page.url.startswith(f"http://{FAKE_SITE.SSO_AUTH_HOST}:{site_port}/sso/login?next=")

    # when
    await _sign_in(page)
    await _wait_for_canary(page, "sub-domain")

    # then
    assert page.url == f"http://{FAKE_SITE.SSO_SITE_HOST}:{site_port}/sso/feed"
    assert await _cookie_domains(context) == {"e2e_sso_session": f".{FAKE_SITE.SSO_BASE_DOMAIN}"}


@pytest.mark.parametrize(
    ("host", "domain", "kept"),
    [
        (FAKE_SITE.SSO_AUTH_HOST, FAKE_SITE.SSO_BASE_DOMAIN, True),
        (FAKE_SITE.SSO_AUTH_HOST, "home.arpa", False),
        (FAKE_SITE.SSO_AUTH_HOST, "arpa", False),
        (f"auth.{ONE_LABEL_SITE}", ONE_LABEL_SITE, False),
    ],
    ids=["two-label-site", "public-suffix", "top-level", "one-label-site"],
)
async def test_browser_keeps_a_domain_cookie_only_on_a_name_below_the_public_suffix(
    context: BrowserContext, site_port: int, host: str, domain: str, kept: bool
) -> None:
    # given
    page = await context.new_page()
    await page.goto(f"http://{host}:{site_port}/article")

    # when
    await page.evaluate(f"document.cookie = 'e2e_probe=1; Domain={domain}; path=/'")

    # then
    assert (await _cookie_domains(context) == {"e2e_probe": f".{domain}"}) is kept
    assert bool(await context.cookies()) is kept


async def test_js_cookie_login_keeps_a_script_cookie_that_opens_the_feed(
    context: BrowserContext, site_port: int
) -> None:
    # given
    page = await context.new_page()
    await page.goto(f"http://{ONE_LABEL_SITE}:{site_port}/app-js/feed")

    # when
    await _sign_in(page)
    await _wait_for_canary(page, "js-cookie")

    # then
    cookies = await context.cookies()
    assert [(cookie["name"], cookie["httpOnly"]) for cookie in cookies] == [("e2e_js_session", False)]


async def test_local_storage_login_keeps_the_token_in_local_storage_only(
    context: BrowserContext, site_port: int
) -> None:
    # given
    page = await context.new_page()
    await page.goto(f"http://{ONE_LABEL_SITE}:{site_port}/app-ls/feed")

    # when
    await _sign_in(page)
    await _wait_for_canary(page, "local-storage")

    # then
    state = await context.storage_state()
    assert state["cookies"] == []
    names = [entry["name"] for origin in state["origins"] for entry in origin["localStorage"]]
    assert names == [FAKE_SITE.LOCAL_STORAGE_KEY]


async def test_local_storage_login_revoked_on_the_site_shows_the_login_wall_again(
    context: BrowserContext, site_port: int
) -> None:
    # given
    page = await context.new_page()
    await page.goto(f"http://{ONE_LABEL_SITE}:{site_port}/app-ls/feed")
    await _sign_in(page)
    await _wait_for_canary(page, "local-storage")
    revoked = await context.request.post(f"http://{LOOPBACK}:{site_port}/__revoke")
    assert await revoked.json() == {"revoked": True}

    # when
    await page.reload()
    await page.wait_for_selector("#password")

    # then
    assert "/app-ls/login?next=/app-ls/feed" in page.url
    assert await page.evaluate("localStorage.getItem('e2e_ls_token')") is None


async def test_indexeddb_login_keeps_the_token_in_indexeddb_only(
    context: BrowserContext, site_port: int
) -> None:
    # given
    page = await context.new_page()
    await page.goto(f"http://{ONE_LABEL_SITE}:{site_port}/app-idb/feed")

    # when
    await _sign_in(page)
    await _wait_for_canary(page, "indexeddb")

    # then
    state = await context.storage_state(indexed_db=True)
    assert state["cookies"] == []
    origin = state["origins"][0]
    assert origin["localStorage"] == []
    databases = {database["name"]: database for database in origin["indexedDB"]}
    stores = {store["name"]: store for store in databases[FAKE_SITE.INDEXEDDB_NAME]["stores"]}
    store = stores[FAKE_SITE.INDEXEDDB_STORE]
    assert store["keyPath"] == "fbase_key"
    keys = [record["value"]["fbase_key"] for record in store["records"]]
    assert keys == [FAKE_SITE.INDEXEDDB_KEY]
