"""A cached read belongs to the stored login it was read with: once the stored login changes, by an import,
a new login or a clear, the cache never answers with the page of the old one, and a page a tier read without
that login, because its replay failed, is never cached under it."""

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from playwright.async_api import Error as PlaywrightError

from src.config.config import settings
from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare.cookie_manager import cookie_manager, storage_state_digest
from src.reader.document_router import RouteResult
from src.reader.web_reader import TierName, WebReader
from src.session.replay_context import new_replay_context
from tests.reader.cloudflare.stored_session_records import change_stored_auth

_URL = "https://app.example.com/inbox"
_SECRET = "redis://:hunter2@redis.internal:6379"
_PROFILE = settings.SESSION_DEFAULT_PROFILE


def _login(account: str) -> dict[str, Any]:
    return {
        "cookies": [
            {
                "name": "session",
                "value": account,
                "domain": ".example.com",
                "path": "/",
                "expires": -1,
                "httpOnly": False,
                "secure": True,
                "sameSite": "Lax",
            }
        ],
        "origins": [],
    }


async def _replay_like_a_tier(url: str, failing_get: AsyncMock | None) -> None:
    if failing_get is None:
        await cookie_manager.get_replay(url, None, family=BrowserFamily.CHROMIUM)

        return
    with patch.object(cookie_manager.redis_client, "get", new=failing_get):
        await cookie_manager.get_replay(url, None, family=BrowserFamily.CHROMIUM)


@contextmanager
def _reads_as(
    reader: WebReader, pages: list[str], failing_get: AsyncMock | None = None
) -> Iterator[list[str]]:
    served: list[str] = []

    async def execute(name: str, _strategy: Any, url: str, **_kwargs: Any) -> dict[str, Any]:
        await _replay_like_a_tier(url, failing_get)
        served.append(pages[len(served)])

        return {"content": served[-1], "status": "success", "mode": name}

    with patch.object(reader, "_execute_strategy", side_effect=execute):
        yield served


@pytest.mark.parametrize("links", [False, True], ids=["read", "read-with-links"])
async def test_a_page_cached_under_one_login_is_not_served_once_another_login_is_stored(links: bool) -> None:
    # given
    reader = WebReader()
    await cookie_manager.import_login(_URL, _login("alice"), "ua", None)
    with _reads_as(reader, ["inbox of alice", "inbox of bob"]), _html_reads_as(reader, ["alice", "bob"]):
        await _read(reader, links)
        await cookie_manager.import_login(_URL, _login("bob"), "ua", None)

        # when
        answer = await _read(reader, links)

    # then
    assert "bob" in answer["content"]


async def test_a_page_cached_under_one_login_is_served_while_that_login_stays_stored() -> None:
    # given
    reader = WebReader()
    await cookie_manager.import_login(_URL, _login("alice"), "ua", None)
    with _reads_as(reader, ["inbox of alice", "a second read"]) as served:
        await reader.read(_URL)

        # when
        answer = await reader.read(_URL)

    # then
    assert answer["content"] == "inbox of alice"
    assert served == ["inbox of alice"]


async def test_a_read_whose_stored_login_changed_while_it_ran_is_not_cached() -> None:
    # given
    reader = WebReader()
    await cookie_manager.import_login(_URL, _login("alice"), "ua", None)

    async def login_changes_during_the_read(name: str, _strategy: Any, url: str, **_kwargs: Any) -> Any:
        await _replay_like_a_tier(url, None)
        await cookie_manager.import_login(_URL, _login("bob"), "ua", None)

        return {"content": "inbox read while the login changed", "status": "success", "mode": name}

    with patch.object(reader, "_execute_strategy", side_effect=login_changes_during_the_read):
        await reader.read(_URL)

    # then
    assert reader._memory_cache == {}


@pytest.mark.parametrize("links", [False, True], ids=["read", "read-with-links"])
async def test_a_page_whose_tier_replay_failed_is_not_cached_under_the_stored_login(links: bool) -> None:
    # given
    reader = WebReader()
    await cookie_manager.import_login(_URL, _login("alice"), "ua", None)
    failing = AsyncMock(side_effect=ConnectionError(f"lost {_SECRET}"))

    # when
    with (
        _reads_as(reader, ["anonymous page"], failing),
        _html_reads_as(reader, ["anonymous"], failing),
    ):
        answer = await _read(reader, links)

    # then
    assert "anonymous" in answer["content"]
    assert reader._memory_cache == {}


@contextmanager
def _auth_dropped_before_the_replay(reader: WebReader, field: str, value: object) -> Iterator[None]:
    async def execute(name: str, _strategy: Any, url: str, **_kwargs: Any) -> dict[str, Any]:
        change_stored_auth(field, value)
        await _replay_like_a_tier(url, None)

        return {"content": "logged out page", "status": "success", "mode": name}

    async def execute_html(_name: str, _strategy: Any, url: str, **_kwargs: Any) -> str:
        change_stored_auth(field, value)
        await _replay_like_a_tier(url, None)

        return _ARTICLE.format(account="logged out")

    with (
        patch.object(reader, "_execute_strategy", side_effect=execute),
        patch.object(reader, "_execute_html_strategy", side_effect=execute_html),
    ):
        yield


@pytest.mark.parametrize("links", [False, True], ids=["read", "read-with-links"])
@pytest.mark.parametrize(
    ("field", "value"),
    [("saved_at", 0), ("storage_state", {"cookies": [], "origins": []})],
    ids=["expired-during-the-read", "no-login-state"],
)
async def test_a_page_whose_tier_replay_dropped_the_stored_login_is_not_cached_under_it(
    links: bool, field: str, value: object
) -> None:
    # given
    reader = WebReader()
    await cookie_manager.import_login(_URL, _login("alice"), "ua", None)
    if field == "storage_state":
        change_stored_auth(field, value)

    # when
    with _auth_dropped_before_the_replay(reader, field, value):
        answer = await _read(reader, links)

    # then
    assert "logged out" in answer["content"]
    assert reader._memory_cache == {}


_DATABASE = {"name": "app", "version": 1, "stores": []}
_RESTORE_FAILURE = (
    "Browser.new_context: Error setting storage state:\nError: Unable to restore IndexedDB: "
    "Internal error opening backing store for indexedDB.open."
)


def _login_with_indexed_db() -> dict[str, Any]:
    return {
        **_login("alice"),
        "origins": [{"origin": "https://app.example.com", "localStorage": [], "indexedDB": [_DATABASE]}],
    }


@contextmanager
def _browser_restores(reader: WebReader, *outcomes: object) -> Iterator[None]:
    new_context = AsyncMock(side_effect=outcomes)

    async def restore(url: str) -> None:
        replay = await cookie_manager.get_replay(url, None, family=BrowserFamily.CHROMIUM)
        await new_replay_context(new_context, url, None, replay.storage_state, family=BrowserFamily.CHROMIUM)

    async def execute(name: str, _strategy: Any, url: str, **_kwargs: Any) -> dict[str, Any]:
        await restore(url)

        return {"content": "page of a tier", "status": "success", "mode": name}

    async def execute_html(_name: str, _strategy: Any, url: str, **_kwargs: Any) -> str:
        await restore(url)

        return _ARTICLE.format(account="page of a tier")

    with (
        patch.object(reader, "_execute_strategy", side_effect=execute),
        patch.object(reader, "_execute_html_strategy", side_effect=execute_html),
    ):
        yield


@pytest.mark.parametrize("links", [False, True], ids=["read", "read-with-links"])
async def test_a_page_whose_browser_could_not_restore_the_whole_login_is_not_cached(links: bool) -> None:
    # given
    reader = WebReader()
    await cookie_manager.import_login(_URL, _login_with_indexed_db(), "ua", None)

    # when
    with _browser_restores(reader, PlaywrightError(_RESTORE_FAILURE), "context"):
        answer = await _read(reader, links)

    # then
    assert "page of a tier" in answer["content"]
    assert reader._memory_cache == {}


async def test_a_page_read_while_the_failed_restore_is_remembered_is_not_cached() -> None:
    # given
    reader = WebReader()
    await cookie_manager.import_login(_URL, _login_with_indexed_db(), "ua", None)

    # when
    with _browser_restores(reader, PlaywrightError(_RESTORE_FAILURE), "context", "context"):
        await reader.read(_URL)
        answer = await reader.read(_URL)

    # then
    assert answer["content"] == "page of a tier"
    assert reader._memory_cache == {}


@pytest.mark.parametrize("other_site_origins", [0, 2], ids=["whole-state", "other-sites-above-the-cap"])
async def test_a_page_whose_browser_restored_the_replayed_login_is_cached(
    monkeypatch: pytest.MonkeyPatch, other_site_origins: int
) -> None:
    # given
    monkeypatch.setattr(settings, "SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS", 1)
    reader = WebReader()
    login = _login_with_indexed_db()
    login["origins"] += [
        {"origin": f"https://frame{number}.example.net", "localStorage": [], "indexedDB": [_DATABASE]}
        for number in range(other_site_origins)
    ]
    await cookie_manager.save_storage_state(
        _URL, login, "ua", replaces_login=True, browser_family=BrowserFamily.CHROMIUM
    )

    # when
    with _browser_restores(reader, "context"):
        await reader.read(_URL)

    # then
    assert len(reader._memory_cache) == 1


@pytest.mark.parametrize("links", [False, True], ids=["read", "read-with-links"])
async def test_a_page_read_with_no_stored_login_is_cached_whatever_the_tier_replay_answered(
    links: bool,
) -> None:
    # given
    reader = WebReader()
    failing = AsyncMock(side_effect=ConnectionError(f"lost {_SECRET}"))

    # when
    with _reads_as(reader, ["public page"], failing), _html_reads_as(reader, ["public"], failing):
        await _read(reader, links)

    # then
    assert len(reader._memory_cache) == 1
    assert next(iter(reader._memory_cache)).login_digest == ""


@pytest.mark.parametrize(("logged_in", "cached"), [(True, 0), (False, 1)], ids=["login", "no-login"])
async def test_a_routed_document_fetched_without_the_stored_login_is_cached_only_without_one(
    logged_in: bool, cached: int
) -> None:
    # given
    reader = WebReader()
    if logged_in:
        await cookie_manager.import_login(_URL, _login("alice"), "ua", None)

    # when
    with patch(
        "src.reader.web_reader.route_document",
        new=AsyncMock(return_value=RouteResult("pdf", "document without a login", None)),
    ):
        answer = await reader.read(_URL)

    # then
    assert answer["content"] == "document without a login"
    assert len(reader._memory_cache) == cached


@pytest.mark.parametrize("links", [False, True], ids=["read", "read-with-links"])
@pytest.mark.parametrize(("logged_in", "cached"), [(True, 0), (False, 1)], ids=["login", "no-login"])
async def test_a_pdf_a_tier_was_served_is_cached_only_without_a_stored_login(
    logged_in: bool, cached: int, links: bool
) -> None:
    # given
    reader = WebReader()
    if logged_in:
        await cookie_manager.import_login(_URL, _login("alice"), "ua", None)
    tier = AsyncMock()
    tier.get_html = AsyncMock(return_value="%PDF-1.7")

    async def route(_url: str, *, served_pdf: bool = False) -> RouteResult | None:
        return RouteResult("pdf", "document without a login", None) if served_pdf else None

    # when
    with (
        patch.object(reader, "_select_strategies", new=AsyncMock(return_value={"1-beautifulsoup": tier})),
        patch("src.reader.web_reader.route_document", new=route),
    ):
        answer = await _read(reader, links)

    # then
    assert answer["content"] == "document without a login"
    assert len(reader._memory_cache) == cached


@pytest.mark.parametrize(("logged_in", "cached"), [(True, 0), (False, 1)], ids=["login", "no-login"])
async def test_a_page_answered_by_its_main_pdf_is_cached_only_without_a_stored_login(
    logged_in: bool, cached: int
) -> None:
    # given
    reader = WebReader()
    if logged_in:
        await cookie_manager.import_login(_URL, _login("alice"), "ua", None)

    async def execute(name: str, _strategy: Any, url: str, **_kwargs: Any) -> dict[str, Any]:
        await _replay_like_a_tier(url, None)

        return {"content": "linked document", "status": "success", "mode": name, "route": "pdf"}

    # when
    with patch.object(reader, "_execute_strategy", side_effect=execute):
        answer = await reader.read(_URL)

    # then
    assert answer["content"] == "linked document"
    assert len(reader._memory_cache) == cached


async def test_a_read_whose_login_lookup_fails_answers_and_caches_nothing() -> None:
    # given
    reader = WebReader()
    failing = AsyncMock(side_effect=ConnectionError(f"lost {_SECRET}"))

    # when
    with _reads_as(reader, ["the page"]), patch.object(cookie_manager.redis_client, "get", new=failing):
        answer = await reader.read(_URL)

    # then
    assert answer["content"] == "the page"
    assert reader._memory_cache == {}


async def test_the_login_digest_names_the_stored_login_and_is_empty_without_one() -> None:
    # given
    before = await cookie_manager.login_digest(_URL, None)
    await cookie_manager.import_login(_URL, _login("alice"), "ua", None)

    # when
    after = await cookie_manager.login_digest(_URL, _PROFILE)

    # then
    raw = await cookie_manager.redis_client.get(f"session:example.com:{_PROFILE}")
    assert isinstance(raw, str)
    stored = json.loads(raw)
    assert before == ""
    assert after == storage_state_digest(stored["auth"]["storage_state"])


async def test_the_login_digest_is_none_when_the_session_store_fails() -> None:
    # given
    failing = AsyncMock(side_effect=ConnectionError(f"lost {_SECRET}"))

    # when
    with patch.object(cookie_manager.redis_client, "get", new=failing):
        digest = await cookie_manager.login_digest(_URL, None)

    # then
    assert digest is None


_ARTICLE = (
    "<html><body><article><p>{account} "
    + "This page holds enough words to pass the content validator of the read path. " * 4
    + "</p></article></body></html>"
)


@contextmanager
def _html_reads_as(
    reader: WebReader, accounts: list[str], failing_get: AsyncMock | None = None
) -> Iterator[None]:
    served: list[str] = []

    async def execute_html(_name: str, _strategy: Any, url: str, **_kwargs: Any) -> str:
        await _replay_like_a_tier(url, failing_get)
        served.append(accounts[len(served)])

        return _ARTICLE.format(account=served[-1])

    with patch.object(reader, "_execute_html_strategy", side_effect=execute_html):
        yield


async def _read(reader: WebReader, links: bool) -> dict[str, Any]:
    if links:
        return await reader.read_with_links(_URL)

    return await reader.read(_URL)


_LOCAL_SITE = "127.0.0.1"
_OTHER_LOCAL_SITE = "localhost"
_PATH_OF_A_REDIRECT_TO_THE_OTHER_SITE = "/moved"


class _PageHandler(BaseHTTPRequestHandler):
    server: ThreadingHTTPServer

    def log_message(self, *_args: object) -> None:
        return

    def do_GET(self) -> None:
        if self.path == _PATH_OF_A_REDIRECT_TO_THE_OTHER_SITE:
            self.send_response(302)
            self.send_header("Location", f"http://{_OTHER_LOCAL_SITE}:{self.server.server_port}/")
            self.send_header("Content-Length", "0")
            self.end_headers()

            return
        body = _ARTICLE.format(account="served over http").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def page_server(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setattr(settings, "ALLOWED_PRIVATE_HOSTS", (_LOCAL_SITE, _OTHER_LOCAL_SITE))
    server = ThreadingHTTPServer((_LOCAL_SITE, 0), _PageHandler)
    thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    try:
        yield f"http://{_LOCAL_SITE}:{server.server_port}"
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def _cookie(name: str, value: str = "v", domain: str = _LOCAL_SITE) -> dict[str, Any]:
    return {"name": name, "value": value, "domain": domain, "path": "/", "expires": -1}


async def _read_over_http(reader: WebReader, url: str, tier: TierName, links: bool) -> dict[str, Any]:
    if links:
        return await reader.read_with_links(url, tier=tier)

    return await reader.read(url, tier=tier)


_HTTP_TIERS = pytest.mark.parametrize("tier", ["1-beautifulsoup", "2-trafilatura"])


@_HTTP_TIERS
@pytest.mark.parametrize("links", [False, True], ids=["read", "read-with-links"])
@pytest.mark.parametrize(
    ("storage", "cached"),
    [
        ({"localStorage": [{"name": "token", "value": "t"}]}, 0),
        ({"localStorage": [], "indexedDB": [_DATABASE]}, 0),
        ({"localStorage": [{"name": "_ga_1", "value": "t"}]}, 1),
        ({"localStorage": [], "indexedDB": [{**_DATABASE, "name": "firebase-heartbeat-database"}]}, 1),
        (None, 1),
    ],
    ids=["local-storage", "indexed-db", "analytics-key", "database-without-login", "cookies-only"],
)
async def test_an_http_tier_caches_a_page_only_when_its_cookies_are_the_whole_login(
    page_server: str, tier: TierName, links: bool, storage: dict[str, Any] | None, cached: int
) -> None:
    # given
    reader = WebReader()
    origins = [] if storage is None else [{"origin": page_server, **storage}]
    await cookie_manager.save_storage_state(
        page_server, {"cookies": [_cookie("session")], "origins": origins}, "ua", replaces_login=True
    )

    # when
    answer = await _read_over_http(reader, page_server, tier, links)

    # then
    assert answer["mode"] == tier
    assert "served over http" in answer["content"]
    assert len(reader._memory_cache) == cached


@pytest.mark.parametrize(("refused", "cached"), [("token", 0), ("_ga", 1)], ids=["login", "analytics"])
async def test_a_page_read_without_a_login_cookie_no_browser_restores_is_not_cached(
    page_server: str, refused: str, cached: int
) -> None:
    # given
    reader = WebReader()
    cookies = [_cookie("session"), _cookie(refused)]
    await cookie_manager.import_login(page_server, {"cookies": cookies, "origins": []}, "ua", None)
    stored = {"cookies": [_cookie("session"), _cookie(refused, "a;b")], "origins": []}
    change_stored_auth("storage_state", stored, site=_LOCAL_SITE)

    # when
    answer = await reader.read(page_server, tier="1-beautifulsoup")

    # then
    assert answer["mode"] == "1-beautifulsoup"
    assert len(reader._memory_cache) == cached


@pytest.mark.parametrize(
    ("other_site_cookie", "cached"), [("sso", 0), ("_ga", 1)], ids=["login", "analytics"]
)
async def test_a_page_whose_redirect_left_the_site_without_its_stored_login_cookie_is_not_cached(
    page_server: str, other_site_cookie: str, cached: int
) -> None:
    # given
    reader = WebReader()
    cookies = [_cookie("session"), _cookie(other_site_cookie, domain=_OTHER_LOCAL_SITE)]
    await cookie_manager.save_storage_state(
        page_server, {"cookies": cookies, "origins": []}, "ua", replaces_login=True
    )

    # when
    answer = await reader.read(
        f"{page_server}{_PATH_OF_A_REDIRECT_TO_THE_OTHER_SITE}", tier="1-beautifulsoup"
    )

    # then
    assert answer["mode"] == "1-beautifulsoup"
    assert len(reader._memory_cache) == cached
