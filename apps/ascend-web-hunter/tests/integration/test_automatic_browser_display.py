"""Automatic browser reads stay off the screen the human sees, in real headed browsers on two X screens."""

import asyncio
import os
import select
import shutil
import subprocess
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Final
from unittest.mock import AsyncMock

import pytest
from Xlib import X
from Xlib.display import Display
from Xlib.error import XError

from src.config.config import settings
from src.reader.cloudflare.cookie_manager import StoredReplay, cookie_manager
from src.reader.novnc.flow_registry import novnc_flow_registry
from src.reader.strategies import novnc_strategy
from src.reader.strategies.camoufox_strategy import CamoufoxStrategy
from src.reader.strategies.crawlee_strategy import CrawleeStrategy
from src.reader.strategies.novnc_strategy import _monitor_for_cookies
from src.reader.strategies.patchright_strategy import PatchrightStrategy
from src.reader.strategies.playwright_strategy import PlaywrightStrategy
from src.validator.url_validator import url_validator
from tests.integration.test_novnc_window_teardown import _flow
from tests.reader.novnc.test_flow_registry import FakeRedis

_REQUIRED_PROGRAMS: Final[tuple[str, ...]] = ("Xvfb", "fluxbox")
_MISSING_PROGRAMS: Final[list[str]] = [
    program for program in _REQUIRED_PROGRAMS if shutil.which(program) is None
]

pytestmark = [
    pytest.mark.filterwarnings("ignore:Implicitly cleaning up:ResourceWarning"),
    pytest.mark.skipif(bool(_MISSING_PROGRAMS), reason=f"needs {', '.join(_MISSING_PROGRAMS)} on PATH"),
]

_SCREEN_SIZE: Final[str] = "1920x1080"
_SCREEN_START_TIMEOUT_SECONDS: Final[float] = 10.0
_PROCESS_STOP_TIMEOUT_SECONDS: Final[float] = 10.0
_WINDOW_MANAGER_START_TIMEOUT_SECONDS: Final[float] = 10.0
_WINDOW_APPEARS_TIMEOUT_SECONDS: Final[float] = 30.0
_SETTLE_TIMEOUT_SECONDS: Final[float] = 10.0
_SETTLED_SAMPLES: Final[int] = 10
_SAMPLE_STEP_SECONDS: Final[float] = 0.05
_PAGE_ANSWER_DELAY_SECONDS: Final[float] = 1.5
_DISPLAY_NUMBER_MAX_BYTES: Final[int] = 32
_NOVNC_WINDOW_CLASS: Final[str] = "chromium-browser"
_HOST: Final[str] = "localhost"
_ARTICLE_PATH: Final[str] = "/article"
_USER_AGENT: Final[str] = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_SENTENCE: Final[bytes] = b"An automatic browser draws on a screen nobody watches, so the human keeps it."
_ARTICLE: Final[bytes] = (
    b"<html><head><title>Two screens</title></head><body><article><h1>Two screens</h1><p>"
    + b" ".join([_SENTENCE] * 12)
    + b"</p></article></body></html>"
)

_TIER_READS: Final[dict[str, Callable[[str], Awaitable[object]]]] = {
    "4-playwright_stealth": lambda url: PlaywrightStrategy(lambda: _USER_AGENT, url_validator).get_html(url),
    "4a-patchright": lambda url: PatchrightStrategy(lambda: _USER_AGENT, url_validator).get_html(url),
    "4b-camoufox": lambda url: CamoufoxStrategy(url_validator).get_html(url),
    "5-crawlee_adaptive": lambda url: CrawleeStrategy(url_validator).get_html(url),
}


@dataclass(frozen=True)
class _Screens:
    human: str
    automatic: str


@dataclass(frozen=True)
class _ScreenState:
    windows: frozenset[int]
    focus: int


@dataclass(frozen=True)
class _Sample:
    human: _ScreenState
    automatic: _ScreenState


@dataclass
class _InterventionWindow:
    task: asyncio.Task[None]
    chromium_on_human: frozenset[int]
    chromium_on_automatic: frozenset[int]

    async def close(self) -> None:
        self.task.cancel()
        await asyncio.wait({self.task})


def _program(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        pytest.fail(f"{name} is not on PATH")

    return path


def _read_display_number(read_end: int) -> str:
    ready, _, _ = select.select([read_end], [], [], _SCREEN_START_TIMEOUT_SECONDS)
    if not ready:
        pytest.fail("Xvfb did not report its display number")

    return os.read(read_end, _DISPLAY_NUMBER_MAX_BYTES).decode("ascii").strip()


def _start_screen(processes: list[subprocess.Popen[bytes]]) -> str:
    read_end, write_end = os.pipe()
    try:
        try:
            processes.append(
                subprocess.Popen(  # noqa: S603
                    [
                        _program("Xvfb"),
                        "-displayfd",
                        str(write_end),
                        "-screen",
                        "0",
                        f"{_SCREEN_SIZE}x24",
                        "-ac",
                        "+extension",
                        "GLX",
                        "+render",
                        "-noreset",
                    ],
                    pass_fds=(write_end,),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            )
        finally:
            os.close(write_end)
        number = _read_display_number(read_end)
    finally:
        os.close(read_end)

    return f":{number}"


def _has_window_manager(name: str) -> bool:
    display = Display(name)
    try:
        check = display.intern_atom("_NET_SUPPORTING_WM_CHECK")

        return display.screen().root.get_full_property(check, X.AnyPropertyType) is not None
    finally:
        display.close()


def _start_window_manager(name: str, processes: list[subprocess.Popen[bytes]]) -> None:
    processes.append(
        subprocess.Popen(  # noqa: S603
            [_program("fluxbox"), "-display", name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    )
    deadline = time.monotonic() + _WINDOW_MANAGER_START_TIMEOUT_SECONDS
    while not _has_window_manager(name):
        if time.monotonic() > deadline:
            pytest.fail(f"fluxbox did not start on {name}")
        time.sleep(_SAMPLE_STEP_SECONDS)


def _stop(process: subprocess.Popen[bytes]) -> None:
    process.terminate()
    try:
        process.wait(timeout=_PROCESS_STOP_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


@pytest.fixture(scope="module")
def screens() -> Iterator[_Screens]:
    processes: list[subprocess.Popen[bytes]] = []
    names: list[str] = []
    try:
        for _ in range(2):
            name = _start_screen(processes)
            _start_window_manager(name, processes)
            names.append(name)
        started = _Screens(human=names[0], automatic=names[1])
        _settled_sample(started)
        yield started
    finally:
        for process in reversed(processes):
            _stop(process)


def _mapped_top_level_windows(display: Any) -> frozenset[int]:
    mapped: set[int] = set()
    for child in display.screen().root.query_tree().children:
        try:
            if child.get_attributes().map_state == X.IsViewable:
                mapped.add(int(child.id))
        except XError:
            continue

    return frozenset(mapped)


def _windows_of_class(display: Any, window_class: str) -> frozenset[int]:
    found: set[int] = set()
    for frame in display.screen().root.query_tree().children:
        try:
            clients = frame.query_tree().children
        except XError:
            continue
        for window in (frame, *clients):
            try:
                names = window.get_wm_class()
            except XError:
                continue
            if names and window_class in (name.lower() for name in names):
                found.add(int(window.id))

    return frozenset(found)


def _chromium_windows(name: str) -> frozenset[int]:
    display = Display(name)
    try:
        return _windows_of_class(display, _NOVNC_WINDOW_CLASS)
    finally:
        display.close()


def _focused_window(display: Any) -> int:
    focus = display.get_input_focus().focus

    return int(focus) if isinstance(focus, int) else int(focus.id)


def _screen_state(name: str) -> _ScreenState:
    display = Display(name)
    try:
        return _ScreenState(windows=_mapped_top_level_windows(display), focus=_focused_window(display))
    finally:
        display.close()


def _sample(screens: _Screens) -> _Sample:
    return _Sample(human=_screen_state(screens.human), automatic=_screen_state(screens.automatic))


def _settled_sample(screens: _Screens) -> _Sample:
    deadline = time.monotonic() + _SETTLE_TIMEOUT_SECONDS
    last = _sample(screens)
    unchanged = 0
    while unchanged < _SETTLED_SAMPLES:
        if time.monotonic() > deadline:
            pytest.fail("the screens did not settle")
        time.sleep(_SAMPLE_STEP_SECONDS)
        current = _sample(screens)
        unchanged = unchanged + 1 if current == last else 0
        last = current

    return last


async def _samples_during(read: Awaitable[object], screens: _Screens) -> tuple[list[_Sample], object]:
    task = asyncio.ensure_future(read)
    samples: list[_Sample] = []
    while not task.done():
        samples.append(_sample(screens))
        await asyncio.sleep(_SAMPLE_STEP_SECONDS)
    [outcome] = await asyncio.gather(task, return_exceptions=True)

    return samples, outcome


def _draw_automatic_browsers_on(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISPLAY", name)
    monkeypatch.setattr(settings, "PLAYWRIGHT_HEADLESS", False)


async def _open_intervention_window(
    screens: _Screens, url: str, monkeypatch: pytest.MonkeyPatch
) -> _InterventionWindow:
    monkeypatch.setattr(settings, "NOVNC_DISPLAY", screens.human)
    monkeypatch.setattr(settings, "AUTOMATIC_BROWSER_DISPLAY", screens.automatic)
    monkeypatch.setattr(novnc_flow_registry, "_redis", FakeRedis())
    monkeypatch.setattr(novnc_strategy, "_poll_once", AsyncMock(return_value=(None, False)))
    human_before = _chromium_windows(screens.human)
    automatic_before = _chromium_windows(screens.automatic)
    task = asyncio.create_task(_monitor_for_cookies(_flow(url)))
    deadline = time.monotonic() + _WINDOW_APPEARS_TIMEOUT_SECONDS
    on_human: frozenset[int] = frozenset()
    on_automatic: frozenset[int] = frozenset()
    while time.monotonic() < deadline and not task.done():
        on_human = _chromium_windows(screens.human) - human_before
        on_automatic = _chromium_windows(screens.automatic) - automatic_before
        if on_human or on_automatic:
            break
        await asyncio.sleep(_SAMPLE_STEP_SECONDS)

    return _InterventionWindow(task=task, chromium_on_human=on_human, chromium_on_automatic=on_automatic)


def _handler() -> type[BaseHTTPRequestHandler]:
    class _Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args: object) -> None:
            pass

        def do_GET(self) -> None:
            time.sleep(_PAGE_ANSWER_DELAY_SECONDS)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(_ARTICLE)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(_ARTICLE)

    return _Handler


@pytest.fixture
def article_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler())
    monkeypatch.setattr(settings, "ALLOWED_PRIVATE_HOSTS", (_HOST,))
    monkeypatch.setattr(cookie_manager, "get_replay", AsyncMock(return_value=StoredReplay()))
    monkeypatch.setattr(cookie_manager, "has_valid_login", AsyncMock(return_value=False))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://{_HOST}:{server.server_address[1]}{_ARTICLE_PATH}"
    server.shutdown()
    server.server_close()


@pytest.fixture
async def intervention_window(
    screens: _Screens, article_url: str, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[_InterventionWindow]:
    _draw_automatic_browsers_on(screens.automatic, monkeypatch)
    window = await _open_intervention_window(screens, article_url, monkeypatch)
    yield window
    await window.close()


@pytest.mark.parametrize("tier", list(_TIER_READS))
async def test_an_automatic_read_leaves_the_screen_the_human_sees_alone(
    tier: str, screens: _Screens, article_url: str, intervention_window: _InterventionWindow
) -> None:
    # given an intervention window on the human screen, and the process display on the automatic screen
    assert intervention_window.chromium_on_human, "the intervention window did not appear on the human screen"
    assert not intervention_window.chromium_on_automatic, "the intervention window is on the automatic screen"
    before = await asyncio.to_thread(_settled_sample, screens)

    # when
    samples, outcome = await _samples_during(_TIER_READS[tier](article_url), screens)
    after = _sample(screens)

    # then
    assert {sample.human.windows for sample in samples} | {after.human.windows} == {before.human.windows}
    assert {sample.human.focus for sample in samples} | {after.human.focus} == {before.human.focus}
    assert any(sample.automatic.windows - before.automatic.windows for sample in samples), (
        f"{tier} opened no window on the automatic screen, read outcome: {outcome!r}"
    )
    assert isinstance(outcome, str), f"{tier} read failed: {outcome!r}"
    assert _SENTENCE.decode() in outcome


async def test_a_read_drawn_on_the_screen_the_human_sees_opens_a_window_there(
    screens: _Screens, article_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given every browser on the human screen, as before the two screens were separated
    _draw_automatic_browsers_on(screens.human, monkeypatch)
    before = await asyncio.to_thread(_settled_sample, screens)

    # when
    samples, outcome = await _samples_during(_TIER_READS["4a-patchright"](article_url), screens)

    # then
    assert any(sample.human.windows - before.human.windows for sample in samples), (
        f"the control read opened no window on the human screen, read outcome: {outcome!r}"
    )
