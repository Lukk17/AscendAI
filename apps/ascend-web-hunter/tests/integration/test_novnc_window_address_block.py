"""A NoVNC window, launched the way a flow launches it, shows a human no local file, no browser internal
page and no secret of the service environment.

The address block is the Chromium managed policy the image installs at `CHROMIUM_POLICY_FILE`, so the
block tests run only where that file exists, inside the image. The environment test runs anywhere: it
starts each renderer of the window's browser through a command prefix that writes the environment the
renderer inherits from the browser. `/proc/<id>/environ` cannot show it, because Chromium writes its
process titles over that memory, and the page `file:///proc/self/environ` reads as empty.

Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Final

import pytest
from patchright.async_api import Error as PatchrightError
from patchright.async_api import async_playwright

from src.config.config import settings
from src.reader.novnc.window_layout import WindowRect, rect_for_slot
from src.reader.strategies.novnc_strategy import _launch_window_browser

pytestmark = pytest.mark.filterwarnings("ignore:Implicitly cleaning up:ResourceWarning")

CHROMIUM_POLICY_FILE: Final[Path] = Path(
    "/etc/opt/chrome_for_testing/policies/managed/ascend-web-hunter.json"
)
_SECRET_NAMES: Final[tuple[str, ...]] = ("REDIS_URL", "OBJECT_STORE_S3_SECRET_KEY", "EXTRACTION_LLM_API_KEY")
_SECRET_VALUE: Final[str] = "hunter2-window-secret"
_BLOCKED_ADDRESSES: Final[tuple[str, ...]] = (
    "file:///proc/self/environ",
    "file:///proc/1/environ",
    "file:///etc/hostname",
    "file:///",
    "view-source:file:///proc/self/environ",
    "chrome://version",
    "chrome://newtab",
    "chrome-untrusted://lens/",
    "devtools://devtools/bundled/inspector.html",
    "chrome-extension://nkeimhogjdpnpccoofpliimaahmaaome/background.html",
)
_BLOCKED_BY_POLICY: Final[str] = "ERR_BLOCKED_BY_ADMINISTRATOR"
_OPEN_PAGE: Final[str] = "data:text/html,<p>window works</p>"
_EXTENSION_MANIFEST: Final[dict[str, object]] = {
    "manifest_version": 3,
    "name": "window extension probe",
    "version": "1.0",
    "background": {"service_worker": "worker.js"},
}
_EXTENSION_SCHEME: Final[str] = "chrome-extension://"
_EXTENSION_ID_LENGTH: Final[int] = 32
_EXTENSION_STARTS_SECONDS: Final[float] = 10.0
_EXTENSION_POLL_SECONDS: Final[float] = 0.25
_POLICY_INSTALLED: Final[bool] = CHROMIUM_POLICY_FILE.is_file()
_NEEDS_THE_POLICY: Final[str] = f"needs the Chromium policy of the image at {CHROMIUM_POLICY_FILE}"


def _window() -> WindowRect:
    return rect_for_slot(
        0,
        settings.NOVNC_DISPLAY_SIZE,
        (settings.NOVNC_WINDOW_WIDTH_PX, settings.NOVNC_WINDOW_HEIGHT_PX),
        settings.NOVNC_WINDOW_CASCADE_OFFSET_PX,
    )


class _HeadlessChromium:
    """The window's Chromium binary started headless, other options kept, so a host test opens no window."""

    def __init__(self, chromium: Any, *extra_args: str) -> None:
        self._chromium = chromium
        self._extra_args = extra_args

    async def launch(self, **options: Any) -> Any:
        headless = {"args": [*options["args"], *self._extra_args], "headless": True, "channel": "chromium"}
        return await self._chromium.launch(**{**options, **headless})


@asynccontextmanager
async def _window_page(chromium: Any) -> AsyncIterator[Any]:
    browser = await _launch_window_browser(chromium, _window())
    try:
        context = await browser.new_context()
        yield await context.new_page()
    finally:
        await browser.close()


@pytest.mark.skipif(not _POLICY_INSTALLED, reason=_NEEDS_THE_POLICY)
def test_the_installed_policy_is_the_one_the_repository_ships() -> None:
    # when
    installed = json.loads(CHROMIUM_POLICY_FILE.read_text(encoding="utf-8"))

    # then
    assert installed == {
        "URLBlocklist": [
            "file://*",
            "chrome://*",
            "chrome-untrusted://*",
            "chrome-extension://*",
            "view-source:*",
            "devtools://*",
        ],
        "URLAllowlist": ["chrome-extension://mhjfbmdgcfjbbpaeojofohoefgiehjai"],
        "AllowFileSelectionDialogs": False,
        "PrintingEnabled": False,
        "ExtensionInstallBlocklist": ["*"],
        "BrowserGuestModeEnabled": False,
        "BrowserAddPersonEnabled": False,
    }


@pytest.mark.skipif(not _POLICY_INSTALLED, reason=_NEEDS_THE_POLICY)
@pytest.mark.parametrize("address", _BLOCKED_ADDRESSES)
async def test_the_window_refuses_an_address_of_the_local_disk_or_of_the_browser(address: str) -> None:
    # given
    async with async_playwright() as playwright, _window_page(playwright.chromium) as page:
        # when
        with pytest.raises(PatchrightError, match=_BLOCKED_BY_POLICY):
            await page.goto(address)

        # then
        open_page = await page.context.new_page()
        await open_page.goto(_OPEN_PAGE)
        assert await open_page.inner_text("p") == "window works"


def _environment_writer(script: Path, written_to: Path) -> Path:
    script.write_text(f'#!/bin/sh\nenv > "{written_to}"\nexec "$@"\n', encoding="utf-8")
    script.chmod(0o700)
    return script


async def test_the_window_browser_environment_holds_no_secret_of_the_service(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    for name in _SECRET_NAMES:
        monkeypatch.setenv(name, f"{name}-{_SECRET_VALUE}")
    written_to = tmp_path / "renderer-environment.txt"
    writer = _environment_writer(tmp_path / "write-environment.sh", written_to)

    # when
    async with async_playwright() as playwright:
        chromium = _HeadlessChromium(playwright.chromium, f"--renderer-cmd-prefix={writer}")
        async with _window_page(chromium) as page:
            await page.goto(_OPEN_PAGE)
            await page.inner_text("p")

    # then
    environment = written_to.read_text(encoding="utf-8")
    names = {line.partition("=")[0] for line in environment.splitlines()}
    assert {"HOME", "PATH"} <= names
    assert _SECRET_VALUE not in environment
    assert names.isdisjoint(_SECRET_NAMES)


def _unpacked_extension(folder: Path) -> Path:
    folder.mkdir()
    (folder / "manifest.json").write_text(json.dumps(_EXTENSION_MANIFEST), encoding="utf-8")
    (folder / "worker.js").write_text("self.addEventListener('install', () => {});\n", encoding="utf-8")

    return folder


def _unpacked_extension_id(folder: Path) -> str:
    digest = hashlib.sha256(str(folder).encode()).hexdigest()[:_EXTENSION_ID_LENGTH]

    return "".join(chr(ord("a") + int(digit, 16)) for digit in digest)


async def _extension_targets(browser: Any, extension_id: str) -> list[str]:
    session = await browser.new_browser_cdp_session()
    found: list[str] = []
    deadline = asyncio.get_running_loop().time() + _EXTENSION_STARTS_SECONDS
    while not found and asyncio.get_running_loop().time() < deadline:
        targets = (await session.send("Target.getTargets"))["targetInfos"]
        found = [
            target["url"]
            for target in targets
            if target["url"].startswith(f"{_EXTENSION_SCHEME}{extension_id}/")
        ]
        await asyncio.sleep(_EXTENSION_POLL_SECONDS)

    return found


@pytest.mark.skipif(not _POLICY_INSTALLED, reason=_NEEDS_THE_POLICY)
async def test_the_window_runs_no_extension_even_one_loaded_from_the_command_line(tmp_path: Path) -> None:
    # given
    extension = _unpacked_extension(tmp_path / "extension")

    # when
    async with async_playwright() as playwright:
        chromium = _HeadlessChromium(playwright.chromium, f"--load-extension={extension}")
        async with _window_page(chromium) as page:
            await page.goto(_OPEN_PAGE)
            running = await _extension_targets(page.context.browser, _unpacked_extension_id(extension))

            # then
            assert running == []
            assert await page.inner_text("p") == "window works"
