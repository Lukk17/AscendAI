"""The NoVNC desktop gives a human no way to start a program, to open DevTools or to print, the programs
that draw it hold no secret of the service environment, and x11vnc takes no command from a client of the
screen.

The tests press keys and click on the live desktop at NOVNC_DISPLAY through XTEST, so they run only inside the
image, where supervisord starts that desktop with the fluxbox configuration at `FLUXBOX_INIT`. Task 6.2 of
`openspec/changes/archive/2026-12-11-save-indexeddb-login-state/tasks.md` runs them there.

Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

import asyncio
import shutil
import socket
import subprocess
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import pytest
from patchright.async_api import async_playwright
from Xlib import XK, X, Xatom
from Xlib.display import Display
from Xlib.error import XError
from Xlib.ext import xtest

from src.config.config import settings
from src.reader.novnc.window_layout import WindowRect, rect_for_slot
from src.reader.strategies.novnc_strategy import _launch_window_browser

FLUXBOX_INIT: Final[Path] = Path("/etc/ascend-web-hunter/fluxbox/init")

pytestmark = [
    pytest.mark.filterwarnings("ignore:Implicitly cleaning up:ResourceWarning"),
    pytest.mark.skipif(
        not FLUXBOX_INIT.is_file(), reason=f"needs the NoVNC desktop of the image at {FLUXBOX_INIT}"
    ),
]

_SETTLE_SECONDS: Final[float] = 4.0
_MENU_OPENS_SECONDS: Final[float] = 1.0
_DESKTOP_MARGIN_PX: Final[int] = 80
_INPUT_OFFSET_PX: Final[int] = 300
_TYPED: Final[str] = "ok"
_INSPECT: Final[str] = "context menu Inspect"
_KEY_NAMES: Final[dict[str, str]] = {"alt": "Alt_L", "ctrl": "Control_L", "shift": "Shift_L"}
_LEFT: Final[int] = 1
_RIGHT: Final[int] = 3
_PROGRAM_KEYS: Final[tuple[str, ...]] = ("alt+F1", "alt+F2", "ctrl+alt+Delete")
_DEVTOOLS_OPENINGS: Final[tuple[str, ...]] = ("F12", "ctrl+shift+i", "ctrl+shift+j", "ctrl+shift+c", _INSPECT)
_PROGRAM_ENVIRONMENTS: Final[dict[str, frozenset[str]]] = {
    "Xvfb": frozenset(),
    "x11vnc": frozenset(),
    "websockify": frozenset(),
    "fluxbox": frozenset({"HOME"}),
}
_LAUNCHERS: Final[tuple[str, ...]] = ("fbrun", "xdg-open", "x-terminal-emulator")
_REMOTE_QUERY_SECONDS: Final[float] = 20.0
_REVERSE_CONNECT_SECONDS: Final[float] = 6.0
_VNC_CONNECT: Final[str] = "VNC_CONNECT"
_X11VNC: Final[str] = "/usr/bin/x11vnc"
_PAGE: Final[str] = (
    "data:text/html,<title>novnc-desktop-probe</title>"
    "<input id=probe style='width:100%;height:400px;font-size:40px'>"
)


@dataclass(frozen=True)
class _Process:
    parent: int
    arguments: tuple[str, ...]


@dataclass(frozen=True)
class _OpenWindow:
    browser: Any
    page: Any
    display: Display
    x: int
    y: int


def _processes() -> dict[int, _Process]:
    found: dict[int, _Process] = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            arguments = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        parent = int(stat.rpartition(")")[2].split()[1])
        decoded = tuple(argument.decode(errors="replace") for argument in arguments if argument)
        found[int(entry.name)] = _Process(parent, decoded)

    return found


def _runs(process: _Process, program: str) -> bool:
    return any(Path(argument).name == program for argument in process.arguments[:2])


def _desktop_window_manager() -> int:
    for pid, process in _processes().items():
        arguments = process.arguments
        if _runs(process, "fluxbox") and "-display" in arguments:
            display_at = arguments.index("-display") + 1
            if display_at < len(arguments) and arguments[display_at] == settings.NOVNC_DISPLAY:
                return pid
    pytest.fail(f"no fluxbox runs on {settings.NOVNC_DISPLAY}")


def _descendants(ancestor: int) -> frozenset[int]:
    processes = _processes()
    found: set[int] = set()
    parents = {ancestor}
    while parents:
        children = {pid for pid, process in processes.items() if process.parent in parents} - found
        found |= children
        parents = children

    return frozenset(found)


def _environment_names(pid: int) -> frozenset[str]:
    environment = Path(f"/proc/{pid}/environ").read_bytes()

    return frozenset(entry.partition(b"=")[0].decode() for entry in environment.split(b"\0") if entry)


@contextmanager
def _desktop() -> Iterator[Display]:
    display = Display(settings.NOVNC_DISPLAY)
    try:
        yield display
    finally:
        display.close()


def _keycode(display: Display, name: str) -> int:
    keycode = display.keysym_to_keycode(XK.string_to_keysym(_KEY_NAMES.get(name, name)))
    if not keycode:
        pytest.fail(f"the key {name} has no key code on {settings.NOVNC_DISPLAY}")

    return int(keycode)


def _press(display: Display, keys: str) -> None:
    keycodes = [_keycode(display, name) for name in keys.split("+")]
    for keycode in keycodes:
        xtest.fake_input(display, X.KeyPress, keycode)
    for keycode in reversed(keycodes):
        xtest.fake_input(display, X.KeyRelease, keycode)
    display.sync()


def _click(display: Display, x: int, y: int, button: int) -> None:
    xtest.fake_input(display, X.MotionNotify, x=x, y=y)
    xtest.fake_input(display, X.ButtonPress, button)
    xtest.fake_input(display, X.ButtonRelease, button)
    display.sync()


def _viewable_windows(display: Display) -> frozenset[int]:
    viewable: set[int] = set()
    for child in display.screen().root.query_tree().children:
        try:
            if child.get_attributes().map_state == X.IsViewable:
                viewable.add(child.id)
        except XError:
            continue

    return frozenset(viewable)


def _window() -> WindowRect:
    return rect_for_slot(
        0,
        settings.NOVNC_DISPLAY_SIZE,
        (settings.NOVNC_WINDOW_WIDTH_PX, settings.NOVNC_WINDOW_HEIGHT_PX),
        settings.NOVNC_WINDOW_CASCADE_OFFSET_PX,
    )


@asynccontextmanager
async def _focused_window(chromium: Any) -> AsyncIterator[_OpenWindow]:
    rect = _window()
    browser = await _launch_window_browser(chromium, rect)
    try:
        page = await (await browser.new_context()).new_page()
        await page.goto(_PAGE)
        with _desktop() as display:
            opened = _OpenWindow(browser, page, display, rect.x + _INPUT_OFFSET_PX, rect.y + _INPUT_OFFSET_PX)
            await asyncio.sleep(_MENU_OPENS_SECONDS)
            _click(display, opened.x, opened.y, _LEFT)
            for letter in _TYPED:
                _press(display, letter)
            await asyncio.sleep(_MENU_OPENS_SECONDS)
            assert await page.input_value("#probe") == _TYPED
            yield opened
    finally:
        await browser.close()


async def _open(window: _OpenWindow, opening: str) -> None:
    if opening == _INSPECT:
        _click(window.display, window.x, window.y, _RIGHT)
        await asyncio.sleep(_MENU_OPENS_SECONDS)
        _press(window.display, "Up")
        _press(window.display, "Return")
    else:
        _press(window.display, opening)
    await asyncio.sleep(_SETTLE_SECONDS)


async def _target_addresses(browser: Any) -> list[str]:
    session = await browser.new_browser_cdp_session()
    try:
        targets = await session.send("Target.getTargets")
    finally:
        await session.detach()

    return [str(target["url"]) for target in targets["targetInfos"]]


@pytest.mark.parametrize("keys", _PROGRAM_KEYS)
def test_a_desktop_key_starts_no_program_and_keeps_the_window_manager(keys: str) -> None:
    # given
    window_manager = _desktop_window_manager()
    before = _descendants(window_manager)

    # when
    with _desktop() as display:
        _press(display, keys)
        time.sleep(_SETTLE_SECONDS)

    # then
    assert _desktop_window_manager() == window_manager
    assert _descendants(window_manager) - before == frozenset()


@pytest.mark.parametrize("button", [1, 2, 3], ids=["left", "middle", "right"])
def test_a_click_on_the_desktop_opens_no_menu_and_starts_no_program(button: int) -> None:
    # given
    window_manager = _desktop_window_manager()
    before_processes = _descendants(window_manager)
    with _desktop() as display:
        screen = display.screen()
        x = screen.width_in_pixels - _DESKTOP_MARGIN_PX
        y = screen.height_in_pixels - _DESKTOP_MARGIN_PX
        before = _viewable_windows(display)

        # when
        _click(display, x, y, button)
        time.sleep(_MENU_OPENS_SECONDS)
        opened = _viewable_windows(display) - before
        _press(display, "Escape")
        _click(display, x, y, _LEFT)

    # then
    assert opened == frozenset()
    assert _descendants(window_manager) - before_processes == frozenset()


@pytest.mark.parametrize(("program", "names"), _PROGRAM_ENVIRONMENTS.items())
def test_a_desktop_program_holds_only_the_environment_it_needs(program: str, names: frozenset[str]) -> None:
    # when
    environments = [
        _environment_names(pid) for pid, process in _processes().items() if _runs(process, program)
    ]

    # then
    assert environments
    assert all(environment == names for environment in environments)


@pytest.mark.parametrize("program", _LAUNCHERS)
def test_the_image_holds_no_program_launcher(program: str) -> None:
    # then
    assert shutil.which(program) is None


@pytest.mark.parametrize("opening", _DEVTOOLS_OPENINGS)
async def test_the_window_browser_opens_no_devtools(opening: str) -> None:
    # given
    async with async_playwright() as playwright, _focused_window(playwright.chromium) as window:
        # when
        await _open(window, opening)

        # then
        addresses = await _target_addresses(window.browser)
        assert [address for address in addresses if address.startswith("devtools://")] == []
        assert await window.page.input_value("#probe") == _TYPED


async def test_the_window_browser_opens_no_print_preview() -> None:
    # given
    async with async_playwright() as playwright, _focused_window(playwright.chromium) as window:
        # when
        await _open(window, "ctrl+p")

        # then
        addresses = await _target_addresses(window.browser)
        assert [address for address in addresses if address.startswith("chrome://print")] == []


def test_x11vnc_answers_no_remote_control_query_from_a_client_of_the_screen() -> None:
    # when
    query = subprocess.run(  # noqa: S603
        [_X11VNC, "-display", settings.NOVNC_DISPLAY, "-query", "ping"],
        capture_output=True,
        text=True,
        timeout=_REMOTE_QUERY_SECONDS,
        check=False,
    )

    # then
    assert "ans=ping" not in query.stdout + query.stderr


def _connected_to(listener: socket.socket) -> bool:
    try:
        connection, _ = listener.accept()
    except TimeoutError:
        return False
    connection.close()

    return True


def test_x11vnc_opens_no_reverse_connection_a_client_of_the_screen_asks_for() -> None:
    # given
    with socket.create_server(("127.0.0.1", 0)) as listener, _desktop() as display:
        listener.settimeout(_REVERSE_CONNECT_SECONDS)
        address = f"127.0.0.1:{listener.getsockname()[1]}".encode()
        root = display.screen().root
        connect_property = display.intern_atom(_VNC_CONNECT)
        try:
            # when
            root.change_property(connect_property, Xatom.STRING, 8, address)
            display.sync()
            connected = _connected_to(listener)
        finally:
            root.delete_property(connect_property)
            display.sync()

    # then
    assert not connected
