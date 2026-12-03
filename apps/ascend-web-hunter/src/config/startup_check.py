"""Refuse a container start the service could not work with, before supervisord starts anything."""

import sys
from importlib import import_module
from typing import TYPE_CHECKING, Final

from pydantic import ValidationError

from src.config.display import check_display_pair
from src.runtime.browser_sandbox import BrowserSandboxError, require_browser_sandbox

if TYPE_CHECKING:
    from src.config.config import Settings

_SETTINGS_MODULE: Final[str] = "src.config.config"
_REFUSED_EXIT_CODE: Final[int] = 1


def main() -> int:
    """Build the settings the service builds, require both screens and the sandbox. Returns the exit code."""
    try:
        loaded: Settings = import_module(_SETTINGS_MODULE).settings
        check_display_pair(loaded.NOVNC_DISPLAY, loaded.AUTOMATIC_BROWSER_DISPLAY, allow_unset=False)
    except ValidationError as exc:
        return _refuse(_validation_messages(exc))
    except ValueError as exc:
        return _refuse(str(exc))
    except Exception as exc:
        return _refuse(type(exc).__name__)

    try:
        if loaded.BROWSER_SANDBOX_ENABLED:
            require_browser_sandbox()
    except BrowserSandboxError as exc:
        return _refuse(str(exc))

    return 0


def _validation_messages(refusal: ValidationError) -> str:
    return ", ".join(
        _located(error["loc"], error["msg"])
        for error in refusal.errors(include_url=False, include_context=False, include_input=False)
    )


def _located(location: tuple[int | str, ...], message: str) -> str:
    if not location:
        return message

    return f"{'.'.join(str(part) for part in location)}: {message}"


def _refuse(reason: str) -> int:
    sys.stderr.write(f"[ascend-web-hunter] The settings are refused, nothing is started: {reason}\n")

    return _REFUSED_EXIT_CODE


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
