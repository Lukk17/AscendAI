from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import pytest
from playwright.async_api import Error as PlaywrightError

from src.runtime.browser_sandbox import BrowserSandboxError, require_browser_sandbox

_SANDBOX_FAILURE = (
    "BrowserType.launch: Target page, context or browser has been closed\n"
    "Browser logs:\nChromium sandboxing failed!\n================================"
)


@pytest.fixture
def chromium() -> Iterator[MagicMock]:
    driver = MagicMock()
    manager = MagicMock()
    manager.__enter__.return_value = driver
    manager.__exit__.return_value = False
    with patch("src.runtime.browser_sandbox.sync_playwright", return_value=manager):
        yield driver.chromium


def test_the_check_starts_one_headless_chromium_with_the_sandbox_on_and_closes_it(
    chromium: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", "redis://:hunter2@redis.internal:6379/0")

    # when
    require_browser_sandbox()

    # then
    options = chromium.launch.call_args.kwargs
    assert (options["chromium_sandbox"], options["headless"], options["channel"]) == (True, True, "chromium")
    assert "REDIS_URL" not in options["env"]
    chromium.launch.return_value.close.assert_called_once_with()


def test_a_chromium_that_cannot_start_its_sandbox_is_refused_with_one_line_that_names_the_setting(
    chromium: MagicMock,
) -> None:
    # given
    chromium.launch.side_effect = PlaywrightError(_SANDBOX_FAILURE)

    # when
    with pytest.raises(BrowserSandboxError, match="BROWSER_SANDBOX_ENABLED") as refused:
        require_browser_sandbox()

    # then
    assert "\n" not in str(refused.value)
    assert refused.value.__cause__ is None
    assert refused.value.__context__ is None


def test_another_launch_failure_is_not_blamed_on_the_sandbox(chromium: MagicMock) -> None:
    # given
    chromium.launch.side_effect = PlaywrightError("Executable doesn't exist at /ms-playwright/chrome")

    # when / then
    with pytest.raises(PlaywrightError, match="Executable doesn't exist"):
        require_browser_sandbox()
