"""A NoVNC window captures the IndexedDB of the site with the rest of the storage state."""

import asyncio
import threading
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from patchright.async_api import Error as PatchrightError

from src.config.config import settings
from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare.cookie_manager import NON_LOGIN_INDEXED_DB_NAMES
from src.reader.novnc.flow_registry import NoVNCFlow, flow_key_for
from src.reader.novnc.window_layout import rect_for_slot
from src.reader.strategies import novnc_strategy
from src.reader.strategies.novnc_strategy import (
    _RESOLVED_OUTCOME,
    _FlowProgress,
    _poll_once,
)

_SITE = "shop-site.com"
_SIGNIN_URL = "https://www.shop-site.com/signin"
_HOME_URL = "https://www.shop-site.com/home"
_ORIGIN = "https://www.shop-site.com"
_ARTICLE = (
    "<html><head><title>Shop</title></head><body><article><p>"
    + "word " * 400
    + "</p></article></body></html>"
)
_LOGIN_FORM = (
    "<html><head><title>Shop</title></head><body><form action='/session' method='post'>"
    "<input type='text' name='user'><input type='password' name='password'>"
    "<button type='submit'>Go</button></form></body></html>"
)
_OK = (200, {"content-type": "text/html"})
_SAVE = "src.reader.strategies.novnc_strategy.cookie_manager.save_storage_state"


def _flow(url: str, intervention_type: str) -> NoVNCFlow:
    window = rect_for_slot(
        0,
        settings.NOVNC_DISPLAY_SIZE,
        (settings.NOVNC_WINDOW_WIDTH_PX, settings.NOVNC_WINDOW_HEIGHT_PX),
        settings.NOVNC_WINDOW_CASCADE_OFFSET_PX,
    )

    return NoVNCFlow(
        flow_id="f6a7b8c9d0e1",
        key=flow_key_for(url, "default"),
        url=url,
        profile="default",
        intervention_type=intervention_type,
        window=window,
        vnc_url="http://vnc/vnc.html?autoconnect=true",
        started_at=time.time(),
        request_id="test-request",
        lease_started=time.monotonic(),
    )


def _responses() -> MagicMock:
    responses = MagicMock()
    responses.status_and_headers = AsyncMock(return_value=_OK)
    responses.serves_file = AsyncMock(return_value=False)

    return responses


def _page(url: str, content: str, frames: list[MagicMock] | None = None) -> MagicMock:
    page = MagicMock()
    page.url = url
    page.frames = frames or []
    page.is_closed = MagicMock(return_value=False)
    page.content = AsyncMock(return_value=content)
    page.evaluate = AsyncMock(return_value="UA/poll")
    page.locator = MagicMock(
        return_value=MagicMock(count=AsyncMock(return_value=int(content == _LOGIN_FORM)))
    )

    return page


def _context(
    page: MagicMock, storage_state: AsyncMock, cookies: list[dict[str, Any]] | None = None
) -> MagicMock:
    context = MagicMock()
    context.pages = [page]
    context.cookies = AsyncMock(return_value=cookies or [])
    context.storage_state = storage_state

    return context


def _signed_in_state() -> dict[str, Any]:
    return {
        "cookies": [],
        "origins": [
            {
                "origin": _ORIGIN,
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


def _signed_out_state() -> dict[str, Any]:
    return {"cookies": [], "origins": [{"origin": _ORIGIN, "localStorage": []}]}


def _go_home(page: MagicMock) -> None:
    page.url = _HOME_URL
    page.content = AsyncMock(return_value=_ARTICLE)
    page.locator = MagicMock(return_value=MagicMock(count=AsyncMock(return_value=0)))


async def test_a_resolved_captcha_saves_the_state_read_with_indexed_db() -> None:
    # given
    clearance = {"name": "cf_clearance", "value": "c", "domain": ".www.shop-site.com", "path": "/"}
    full_state = {**_signed_in_state(), "cookies": [clearance]}
    storage_state = AsyncMock(return_value=full_state)
    page = _page(_HOME_URL, _ARTICLE)
    context = _context(page, storage_state, cookies=[clearance])
    save = AsyncMock()

    # when
    with patch(_SAVE, new=save):
        outcome, _ = await _poll_once(
            page, _responses(), context, _flow(_HOME_URL, "captcha"), _FlowProgress(_SITE)
        )

    # then
    assert outcome == _RESOLVED_OUTCOME
    storage_state.assert_awaited_once_with(indexed_db=True)
    assert save.await_args is not None
    assert save.await_args.args[1] == full_state
    assert save.await_args.kwargs["browser_family"] is BrowserFamily.CHROMIUM


async def test_a_login_seen_only_in_indexed_db_resolves_and_saves_it() -> None:
    # given
    storage_state = AsyncMock(side_effect=[_signed_out_state(), _signed_in_state(), _signed_in_state()])
    page = _page(_SIGNIN_URL, _LOGIN_FORM)
    context = _context(page, storage_state)
    flow = _flow(_SIGNIN_URL, "login")
    progress = _FlowProgress(site=_SITE)
    save = AsyncMock()

    # when
    with patch(_SAVE, new=save):
        before, _ = await _poll_once(page, _responses(), context, flow, progress)
        _go_home(page)
        after, _ = await _poll_once(page, _responses(), context, flow, progress)

    # then
    assert (before, after) == (None, _RESOLVED_OUTCOME)
    assert [call.kwargs for call in storage_state.await_args_list] == [{"indexed_db": True}] * 3
    assert save.await_args is not None
    assert save.await_args.args[1] == _signed_in_state()
    assert save.await_args.kwargs["replaces_login"] is True
    assert save.await_args.kwargs["browser_family"] is BrowserFamily.CHROMIUM


async def test_an_indexed_db_the_browser_cannot_serialize_falls_back_to_cookies_and_local_storage() -> None:
    # given
    unreadable = PatchrightError("Unable to serialize IndexedDB: DataCloneError")
    storage_state = AsyncMock(side_effect=[unreadable, _signed_out_state()])
    page = _page(_HOME_URL, _ARTICLE)
    clearance = {"name": "cf_clearance", "value": "c", "domain": ".www.shop-site.com", "path": "/"}
    context = _context(page, storage_state, cookies=[clearance])
    save = AsyncMock()

    # when
    with patch(_SAVE, new=save):
        outcome, _ = await _poll_once(
            page, _responses(), context, _flow(_HOME_URL, "captcha"), _FlowProgress(_SITE)
        )

    # then
    assert outcome == _RESOLVED_OUTCOME
    assert [call.kwargs for call in storage_state.await_args_list] == [{"indexed_db": True}, {}]
    assert save.await_args is not None
    assert save.await_args.args[1] == _signed_out_state()


async def test_a_browser_gone_while_reading_indexed_db_is_not_retried() -> None:
    # given
    gone = PatchrightError("Target page, context or browser has been closed")
    storage_state = AsyncMock(side_effect=gone)
    page = _page(_SIGNIN_URL, _LOGIN_FORM)
    context = _context(page, storage_state)

    # when
    with pytest.raises(Exception, match="flow browser is gone"):
        await _poll_once(page, _responses(), context, _flow(_SIGNIN_URL, "login"), _FlowProgress(_SITE))

    # then
    assert storage_state.await_count == 1


def _firebase_database() -> dict[str, Any]:
    database: dict[str, Any] = _signed_in_state()["origins"][0]["indexedDB"][0]

    return database


def _live_read(*databases: dict[str, Any]) -> dict[str, Any]:
    return {"origin": _ORIGIN, "localStorage": [], "indexedDB": list(databases)}


def _frame(url: str, *reads: dict[str, Any] | None) -> MagicMock:
    frame = MagicMock()
    frame.url = url
    frame.evaluate = AsyncMock(side_effect=list(reads))

    return frame


def _app_database(*records: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": "app-cache",
        "version": 2,
        "stores": [
            {"name": "items", "autoIncrement": True, "records": list(records), "indexes": []},
        ],
    }


async def _wall_then_content(
    frame: MagicMock, storage_state: AsyncMock, save: AsyncMock, polls_after_wall: int = 1
) -> list[str | None]:
    page = _page(_HOME_URL, _LOGIN_FORM, frames=[frame])
    context = _context(page, storage_state)
    flow = _flow(_HOME_URL, "login")
    progress = _FlowProgress(site=_SITE)
    with patch(_SAVE, new=save):
        outcomes = [(await _poll_once(page, _responses(), context, flow, progress))[0]]
        page.content = AsyncMock(return_value=_ARTICLE)
        page.locator = MagicMock(return_value=MagicMock(count=AsyncMock(return_value=0)))
        outcomes.extend(
            [
                (await _poll_once(page, _responses(), context, flow, progress))[0]
                for _ in range(polls_after_wall)
            ]
        )

    return outcomes


async def test_a_login_written_only_to_indexed_db_on_the_same_address_resolves() -> None:
    # given
    frame = _frame(_HOME_URL, _live_read(), _live_read(_firebase_database()))
    storage_state = AsyncMock(side_effect=[_signed_out_state(), _signed_in_state()])
    save = AsyncMock()

    # when
    outcomes = await _wall_then_content(frame, storage_state, save)

    # then
    assert outcomes == [None, _RESOLVED_OUTCOME]
    assert storage_state.await_count == 2
    assert save.await_args is not None
    assert save.await_args.args[1] == _signed_in_state()


async def test_an_unchanged_live_indexed_db_on_the_same_address_does_not_resolve() -> None:
    # given
    frame = _frame(_HOME_URL, _live_read(_firebase_database()), _live_read(_firebase_database()))
    storage_state = AsyncMock(return_value=_signed_in_state())
    save = AsyncMock()

    # when
    outcomes = await _wall_then_content(frame, storage_state, save)

    # then
    assert outcomes == [None, None]
    save.assert_not_awaited()


async def test_an_encoded_value_reads_alike_from_the_whole_state_and_a_live_frame() -> None:
    # given
    whole = _signed_out_state()
    whole["origins"][0]["indexedDB"] = [
        _app_database({"keyEncoded": {"d": "2026-11-26"}, "valueEncoded": {"ta": {"b": "AA==", "k": "ui8"}}})
    ]
    live = _app_database({"keyEncoded": True, "valueEncoded": True})
    frame = _frame(_HOME_URL, None, _live_read(live))
    save = AsyncMock()

    # when
    outcomes = await _wall_then_content(frame, AsyncMock(return_value=whole), save)

    # then
    assert outcomes == [None, None]
    save.assert_not_awaited()


async def test_a_database_left_out_of_a_live_read_for_its_size_keeps_its_last_whole_read() -> None:
    # given
    whole = _signed_out_state()
    whole["origins"][0]["indexedDB"] = [_app_database({"key": 1, "value": "cached"})]
    truncated = {"name": "app-cache", "truncated": True}
    frame = _frame(_HOME_URL, None, _live_read(truncated), _live_read(truncated))
    page = _page(_HOME_URL, _LOGIN_FORM, frames=[frame])
    context = _context(page, AsyncMock(return_value=whole))
    flow = _flow(_HOME_URL, "login")
    progress = _FlowProgress(site=_SITE)
    save = AsyncMock()

    # when
    with patch(_SAVE, new=save):
        await _poll_once(page, _responses(), context, flow, progress)
        await _poll_once(page, _responses(), context, flow, progress)
        page.url = f"{_ORIGIN}/account"
        page.content = AsyncMock(return_value=_ARTICLE)
        page.locator = MagicMock(return_value=MagicMock(count=AsyncMock(return_value=0)))
        outcome, _ = await _poll_once(page, _responses(), context, flow, progress)

    # then
    assert outcome is None
    save.assert_not_awaited()
    assert progress.site_indexed_db[_ORIGIN] == whole["origins"][0]["indexedDB"]


async def test_a_database_left_out_of_a_live_read_and_never_read_whole_is_not_judged() -> None:
    # given
    truncated = {"name": "app-cache", "truncated": True}
    frame = _frame(_HOME_URL, _live_read(), _live_read(truncated))
    save = AsyncMock()

    # when
    outcomes = await _wall_then_content(frame, AsyncMock(return_value=_signed_out_state()), save)

    # then
    assert outcomes == [None, None]
    save.assert_not_awaited()


async def test_a_frame_read_without_indexed_db_keeps_the_indexed_db_last_read() -> None:
    # given
    without_indexed_db = {"origin": _ORIGIN, "localStorage": []}
    frame = _frame(_HOME_URL, without_indexed_db, without_indexed_db)
    save = AsyncMock()

    # when
    outcomes = await _wall_then_content(frame, AsyncMock(return_value=_signed_in_state()), save)

    # then
    assert outcomes == [None, None]
    save.assert_not_awaited()


async def test_indexed_db_is_read_once_per_origin_with_the_bounds_and_the_firebase_exclusions() -> None:
    # given
    first = _frame(f"{_ORIGIN}/a", None)
    second = _frame(f"{_ORIGIN}/b", _live_read())
    third = _frame(f"{_ORIGIN}/c", _live_read())
    other_origin = _frame("https://auth.shop-site.com/widget", _live_read())
    page = _page(_SIGNIN_URL, _LOGIN_FORM, frames=[first, second, third, other_origin])
    context = _context(page, AsyncMock(return_value=_signed_out_state()))

    # when
    await _poll_once(page, _responses(), context, _flow(_SIGNIN_URL, "login"), _FlowProgress(_SITE))

    # then
    options = [frame.evaluate.await_args.args[1] for frame in (first, second, third, other_origin)]
    assert [option["readIndexedDb"] for option in options] == [True, True, False, True]
    assert options[0]["excludedNames"] == sorted(NON_LOGIN_INDEXED_DB_NAMES)
    assert options[0]["excludedPrefixes"] == ["firestore/"]
    assert (options[0]["maxRecords"], options[0]["maxChars"]) == (500, 262_144)


async def test_a_frame_read_that_outlasts_the_poll_interval_keeps_the_storage_last_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given a frame read once, then a read that never answers
    monkeypatch.setattr(settings, "NOVNC_COOKIE_SYNC_POLL_SECONDS", 0.01)
    first = {**_live_read(_firebase_database()), "localStorage": [{"name": "token", "value": "t"}]}
    reads = 0

    async def evaluate(_script: str, _options: dict[str, Any]) -> dict[str, Any]:
        nonlocal reads
        reads += 1
        if reads == 1:
            return first
        await asyncio.Event().wait()
        raise AssertionError("a frame read that never answers returned")

    frame = MagicMock()
    frame.url = _HOME_URL
    frame.evaluate = evaluate
    page = _page(_HOME_URL, _ARTICLE, frames=[frame])
    context = _context(page, AsyncMock(return_value=_signed_out_state()))
    flow = _flow(_HOME_URL, "login")
    progress = _FlowProgress(site=_SITE)
    await _poll_once(page, _responses(), context, flow, progress)

    # when
    outcome, _ = await asyncio.wait_for(_poll_once(page, _responses(), context, flow, progress), timeout=5)

    # then
    assert (outcome, reads) == (None, 2)
    assert progress.site_storage[_ORIGIN] == first["localStorage"]
    assert progress.site_indexed_db[_ORIGIN] == first["indexedDB"]


async def test_an_indexed_db_login_the_whole_read_cannot_capture_keeps_the_stored_login_and_polls_on() -> (
    None
):
    # given a login seen only in the live IndexedDB, then a whole read that falls back to no IndexedDB
    unreadable = PatchrightError("Unable to serialize IndexedDB: DataCloneError")
    frame = _frame(_HOME_URL, _live_read(), _live_read(_firebase_database()))
    storage_state = AsyncMock(side_effect=[_signed_out_state(), unreadable, _signed_out_state()])
    save = AsyncMock()

    # when
    outcomes = await _wall_then_content(frame, storage_state, save)

    # then
    assert outcomes == [None, None]
    save.assert_awaited_once()
    assert save.await_args is not None
    assert save.await_args.args[1] == _signed_out_state()
    assert save.await_args.kwargs["replaces_login"] is False


async def test_a_cookie_login_resolves_when_the_whole_read_falls_back_to_no_indexed_db() -> None:
    # given a login seen in a new cookie, then a whole read that falls back to no IndexedDB
    login_cookie = {"name": "session", "value": "s", "domain": ".www.shop-site.com", "path": "/"}
    unreadable = PatchrightError("Unable to serialize IndexedDB: DataCloneError")
    fallback = {**_signed_out_state(), "cookies": [login_cookie]}
    page = _page(_HOME_URL, _LOGIN_FORM)
    context = _context(page, AsyncMock(side_effect=[_signed_out_state(), unreadable, fallback]))
    context.cookies = AsyncMock(side_effect=[[], [login_cookie]])
    flow = _flow(_HOME_URL, "login")
    progress = _FlowProgress(site=_SITE)
    save = AsyncMock()

    # when
    with patch(_SAVE, new=save):
        before, _ = await _poll_once(page, _responses(), context, flow, progress)
        page.content = AsyncMock(return_value=_ARTICLE)
        page.locator = MagicMock(return_value=MagicMock(count=AsyncMock(return_value=0)))
        after, _ = await _poll_once(page, _responses(), context, flow, progress)

    # then
    assert (before, after) == (None, _RESOLVED_OUTCOME)
    assert save.await_args is not None
    assert save.await_args.args[1] == fallback
    assert save.await_args.kwargs["replaces_login"] is True


async def test_the_login_entries_of_a_poll_are_built_off_the_event_loop() -> None:
    # given
    threads: list[int] = []
    real = novnc_strategy._site_login_entries

    def recording(storage_state: dict[str, Any], site: str) -> frozenset[Any]:
        threads.append(threading.get_ident())

        return real(storage_state, site)

    page = _page(_SIGNIN_URL, _LOGIN_FORM)
    context = _context(page, AsyncMock(return_value=_signed_out_state()))

    # when
    with patch.object(novnc_strategy, "_site_login_entries", new=recording):
        await _poll_once(page, _responses(), context, _flow(_SIGNIN_URL, "login"), _FlowProgress(_SITE))

    # then
    assert threads
    assert threading.get_ident() not in threads
