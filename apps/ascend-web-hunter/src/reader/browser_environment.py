from collections.abc import Mapping
from typing import Final

BROWSER_ENVIRONMENT_NAMES: Final[frozenset[str]] = frozenset(
    {
        "DISPLAY",
        "HOME",
        "PATH",
        "LANG",
        "LANGUAGE",
        "TZ",
        "TMPDIR",
        "XAUTHORITY",
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
    }
)
LOCALE_NAME_PREFIX: Final[str] = "LC_"
DISPLAY_NAME: Final[str] = "DISPLAY"

type BrowserEnvironment = dict[str, str | float | bool]


def browser_environment(environment: Mapping[str, str], *, display: str = "") -> BrowserEnvironment:
    """The variables of *environment* a browser is started with, drawn on *display* when it is not empty."""
    kept: BrowserEnvironment = {
        name: value
        for name, value in environment.items()
        if name in BROWSER_ENVIRONMENT_NAMES or name.startswith(LOCALE_NAME_PREFIX)
    }
    if display:
        kept[DISPLAY_NAME] = display

    return kept
