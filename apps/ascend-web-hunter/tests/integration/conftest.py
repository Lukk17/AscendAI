"""Fixtures every live-browser integration test shares."""

import os
import select
import shutil
import subprocess
from collections.abc import AsyncIterator, Iterator
from typing import Final

import pytest

_SCREEN_SIZE: Final[str] = "1920x1080"
_SCREEN_START_TIMEOUT_SECONDS: Final[float] = 10.0
_PROCESS_STOP_TIMEOUT_SECONDS: Final[float] = 10.0
_DISPLAY_NUMBER_MAX_BYTES: Final[int] = 32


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


def _stop(process: subprocess.Popen[bytes]) -> None:
    process.terminate()
    try:
        process.wait(timeout=_PROCESS_STOP_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


class XScreens:
    """Xvfb screens of their own and the programs drawn on them, stopped in reverse order at the end."""

    def __init__(self) -> None:
        self._processes: list[subprocess.Popen[bytes]] = []

    def start_screen(self) -> str:
        """Start one Xvfb screen and answer its display name, such as ``:3``."""
        read_end, write_end = os.pipe()
        try:
            try:
                self._processes.append(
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

    def start_program(self, name: str, *arguments: str) -> None:
        """Start the program *name* found on PATH with *arguments*, stopped with the screens."""
        self._processes.append(
            subprocess.Popen(  # noqa: S603
                [_program(name), *arguments],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        )

    def stop(self) -> None:
        for process in reversed(self._processes):
            _stop(process)
        self._processes.clear()


@pytest.fixture(scope="module")
def x_screens() -> Iterator[XScreens]:
    """Xvfb screens a test module starts, every one of them and its programs stopped when the module ends."""
    screens = XScreens()
    try:
        yield screens
    finally:
        screens.stop()


@pytest.fixture(autouse=True)
def _reset_crawlee_globals() -> None:
    """Crawlee's global service locator caches a storage client and an event
    manager bound to the first test's event loop; a later test reusing them
    fails with "bound to a different event loop". Drop the cached instances so
    each test builds its own. (conftest's function-scoped async fixture keeps
    every test on its own loop, so sharing is not an option.)"""
    from crawlee import service_locator

    service_locator._storage_client = None
    service_locator._event_manager = None
    service_locator._configuration = None


@pytest.fixture(autouse=True)
def _no_window_on_the_desktop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("src.config.config.settings.PLAYWRIGHT_HEADLESS", True)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)


@pytest.fixture
def stub_page_measure() -> None:
    """A real page is measured for real, in place of the unit-suite stub."""


@pytest.fixture(autouse=True)
async def _real_browser_pool(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """Undo the unit-suite browser-pool and tunnel stubs: these tests drive the real browsers.

    The stubbed `stop` is a no-op, so close the real browser after each test
    through the real `stop`, or leaked driver sockets fail the suite.
    """
    from src.reader.browser_guard import browser_tunnel
    from src.runtime.browser_pool import BrowserPool, browser_pool

    monkeypatch.setattr(
        browser_pool, "get_browser", BrowserPool.get_browser.__get__(browser_pool, BrowserPool)
    )
    monkeypatch.setattr(browser_tunnel, "_port", None)
    monkeypatch.delattr(browser_tunnel, "chained_proxy")
    await browser_tunnel.start()
    yield
    await BrowserPool.stop(browser_pool)
    await browser_tunnel.stop()
