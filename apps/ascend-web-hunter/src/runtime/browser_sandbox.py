import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Final

from playwright.async_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from src.reader.browser_environment import browser_environment
from src.unchained import raise_unchained

_SANDBOX_FAILURE: Final[str] = "Chromium sandboxing failed!"
_SANDBOX_REFUSAL: Final[str] = (
    "BROWSER_SANDBOX_ENABLED is true, but Chromium cannot start its sandbox: start the container with the "
    "seccomp profile chromium-sandbox.json, let unprivileged users create user namespaces on the host, "
    "do not run the service as root, or set BROWSER_SANDBOX_ENABLED to false"
)


class BrowserSandboxError(RuntimeError):
    """Chromium cannot start its sandbox on this host, and BROWSER_SANDBOX_ENABLED asks for it."""


@contextmanager
def naming_the_sandbox_setting() -> Iterator[None]:
    """Run a Chromium launch and pass every failure on except one of the sandbox.

    Raises:
        BrowserSandboxError: naming BROWSER_SANDBOX_ENABLED, when Chromium could not start its sandbox.
    """
    try:
        yield
    except PlaywrightError as failure:
        if _SANDBOX_FAILURE not in str(failure):
            raise

        raise_unchained(BrowserSandboxError(_SANDBOX_REFUSAL))


def require_browser_sandbox() -> None:
    """Start and close one Chromium with its sandbox on, with no screen.

    Raises:
        BrowserSandboxError: naming BROWSER_SANDBOX_ENABLED, when Chromium could not start its sandbox.
    """
    with naming_the_sandbox_setting(), sync_playwright() as driver:
        driver.chromium.launch(
            channel="chromium", headless=True, chromium_sandbox=True, env=browser_environment(os.environ)
        ).close()
