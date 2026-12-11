"""No process of the running container that serves a request or drives a browser holds a secret of the service
in its environment, because compose hands every secret to the container as a file, and no process that runs a
page reaches those files, because the browser sandbox gives it an empty root folder.

The environment test reads `/proc/<id>/environ` of the uvicorn process supervisord started and of every
Playwright, Patchright and Camoufox driver and browser process while the automatic tiers and an intervention
window run. Chromium writes its process titles over its command line and the memory `/proc/<id>/environ`
shows, so for a Chromium process the read shows what is left there, and
`tests/integration/test_novnc_window_address_block.py` proves the renderer environment itself. The tests run
only inside the image, where supervisord starts the service with the configured environment of the container,
and task 6.2 of `openspec/changes/archive/2026-12-11-save-indexeddb-login-state/tasks.md` runs them there.

Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import pytest
from camoufox.async_api import AsyncCamoufox
from patchright.async_api import async_playwright as patchright

from src.config.config import settings
from src.config.secret_files import AWS_KEY_VARIABLES, SECRET_SETTINGS
from src.reader.novnc.window_layout import rect_for_slot
from src.reader.strategies.camoufox_strategy import _launch_kwargs
from src.reader.strategies.novnc_strategy import _launch_window_browser
from src.reader.strategies.patchright_strategy import PatchrightStrategy
from src.runtime.browser_pool import browser_pool
from src.validator.url_validator import url_validator

SUPERVISORD_CONFIGURATION: Final[Path] = Path("/etc/supervisor/conf.d/supervisord.conf")

pytestmark = [
    pytest.mark.filterwarnings("ignore:Implicitly cleaning up:ResourceWarning"),
    pytest.mark.skipif(
        not SUPERVISORD_CONFIGURATION.is_file(),
        reason=f"needs the service the image starts with {SUPERVISORD_CONFIGURATION}",
    ),
]

_SECRET_NAMES: Final[frozenset[str]] = frozenset({*SECRET_SETTINGS, *AWS_KEY_VARIABLES, "VNC_PASSWORD"})
_SERVICE_MODULE: Final[str] = "src.main:app"
_DRIVER_COMMAND: Final[str] = "run-driver"
_CHROMIUM_PROGRAMS: Final[frozenset[str]] = frozenset(
    {"chrome", "chrome-headless-shell", "chrome_crashpad_handler"}
)
_FIREFOX_PROGRAMS: Final[frozenset[str]] = frozenset({"camoufox-bin"})
_PATCHRIGHT_FOLDER: Final[str] = "/patchright/"
_PLAYWRIGHT_FOLDER: Final[str] = "/playwright/"
_CHROMIUM_PAGE_ARGUMENT: Final[str] = "--type=renderer"
_FIREFOX_PAGE_ARGUMENT: Final[str] = "-isForBrowser"
_SECRETS_FOLDER: Final[str] = "run/secrets"
_OPEN_PAGE: Final[str] = "data:text/html,<p>sandbox works</p>"
_KINDS: Final[tuple[str, ...]] = (
    "uvicorn",
    "playwright driver",
    "patchright driver",
    "chromium browser",
    "camoufox browser",
)


@dataclass(frozen=True)
class _Process:
    pid: int
    arguments: tuple[str, ...]


def _processes() -> list[_Process]:
    found: list[_Process] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            arguments = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        found.append(
            _Process(int(entry.name), tuple(part.decode(errors="replace") for part in arguments if part))
        )

    return found


def _kind(process: _Process) -> str | None:
    arguments = process.arguments
    if not arguments:
        return None
    program = Path(arguments[0].split(" ", 1)[0]).name
    if _SERVICE_MODULE in arguments and any(Path(part).name == "uvicorn" for part in arguments[:2]):
        return "uvicorn"
    if _DRIVER_COMMAND in arguments:
        driver = " ".join(arguments[:2])
        if _PATCHRIGHT_FOLDER in driver:
            return "patchright driver"
        if _PLAYWRIGHT_FOLDER in driver:
            return "playwright driver"
    if program in _CHROMIUM_PROGRAMS:
        return "chromium browser"
    if program in _FIREFOX_PROGRAMS:
        return "camoufox browser"

    return None


def _environment_names(pid: int) -> frozenset[str] | None:
    try:
        environment = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return None

    return frozenset(
        entry.partition(b"=")[0].decode(errors="replace") for entry in environment.split(b"\0") if entry
    )


def _runs_a_page(process: _Process) -> bool:
    command = " ".join(process.arguments)

    return (_kind(process) == "chromium browser" and _CHROMIUM_PAGE_ARGUMENT in command) or (
        _kind(process) == "camoufox browser" and _FIREFOX_PAGE_ARGUMENT in command
    )


def _reaches_the_secret_files(process: Path) -> bool:
    try:
        (process / "root" / _SECRETS_FOLDER).stat()
    except (FileNotFoundError, ProcessLookupError):
        return False

    return True


def _is_sandboxed(pid: int) -> bool | None:
    """Whether process *pid* has its own user namespace and no secret file, None when it already ended."""
    process = Path(f"/proc/{pid}")
    try:
        own_namespace = (process / "ns/user").readlink() != Path("/proc/self/ns/user").readlink()
    except (FileNotFoundError, ProcessLookupError):
        return None

    return own_namespace and not _reaches_the_secret_files(process)


@asynccontextmanager
async def _every_browser_running() -> AsyncIterator[tuple[Any, ...]]:
    window = rect_for_slot(
        0,
        settings.NOVNC_DISPLAY_SIZE,
        (settings.NOVNC_WINDOW_WIDTH_PX, settings.NOVNC_WINDOW_HEIGHT_PX),
        settings.NOVNC_WINDOW_CASCADE_OFFSET_PX,
    )
    camoufox: Any = AsyncCamoufox
    shared_browser = await browser_pool.get_browser()
    async with (
        PatchrightStrategy(lambda: "ua", url_validator)._launched_browser() as patchright_browser,
        camoufox(**_launch_kwargs()) as camoufox_browser,
        patchright() as window_driver,
    ):
        window_browser = await _launch_window_browser(window_driver.chromium, window)
        try:
            yield shared_browser, patchright_browser, camoufox_browser, window_browser
        finally:
            await window_browser.close()


async def test_no_service_driver_or_browser_process_holds_a_secret_of_the_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    monkeypatch.setenv("DISPLAY", settings.AUTOMATIC_BROWSER_DISPLAY)
    monkeypatch.setattr(settings, "PLAYWRIGHT_HEADLESS", False)
    held: dict[str, list[tuple[int, frozenset[str]]]] = {kind: [] for kind in _KINDS}

    # when
    async with _every_browser_running():
        for process in _processes():
            kind = _kind(process)
            names = _environment_names(process.pid) if kind is not None else None
            if kind is not None and names is not None:
                held[kind].append((process.pid, names & _SECRET_NAMES))

    # then
    assert all(held[kind] for kind in _KINDS), {kind: len(found) for kind, found in held.items()}
    leaks = {kind: [found for found in processes if found[1]] for kind, processes in held.items()}
    assert not any(leaks.values()), leaks


async def test_no_process_that_runs_a_page_reaches_the_secret_files(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setenv("DISPLAY", settings.AUTOMATIC_BROWSER_DISPLAY)
    monkeypatch.setattr(settings, "PLAYWRIGHT_HEADLESS", False)
    assert _reaches_the_secret_files(Path("/proc/self"))
    sandboxed: dict[str, list[tuple[int, bool]]] = {"chromium browser": [], "camoufox browser": []}

    # when
    async with _every_browser_running() as browsers:
        for browser in browsers:
            page = await browser.new_page()
            await page.goto(_OPEN_PAGE)
            assert await page.inner_text("p") == "sandbox works"
        for process in filter(_runs_a_page, _processes()):
            kind, answer = _kind(process), _is_sandboxed(process.pid)
            if kind is not None and answer is not None:
                sandboxed[kind].append((process.pid, answer))

    # then
    assert all(sandboxed.values()), sandboxed
    assert all(answer for processes in sandboxed.values() for _, answer in processes), sandboxed
