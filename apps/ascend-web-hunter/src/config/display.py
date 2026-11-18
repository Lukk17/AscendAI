"""The two X screens of the service: the size format of a screen and the rule that keeps the two apart."""

import re
from typing import Final

NOVNC_DISPLAY_SETTING: Final[str] = "NOVNC_DISPLAY"
AUTOMATIC_BROWSER_DISPLAY_SETTING: Final[str] = "AUTOMATIC_BROWSER_DISPLAY"

_DISPLAY_NAME: Final[re.Pattern[str]] = re.compile(r":(?:0|[1-9][0-9]*)")
_DISPLAY_SIZE: Final[re.Pattern[str]] = re.compile(r"([1-9][0-9]*)x([1-9][0-9]*)")


def parse_display_size(display_size: str) -> tuple[int, int]:
    """Split a `<width>x<height>` screen size into its two sides.

    Raises:
        ValueError: when the value is not two whole numbers above zero joined by `x`.
    """
    match = _DISPLAY_SIZE.fullmatch(display_size)
    if match is None:
        raise ValueError(f"{display_size!r} must read <width>x<height>, e.g. '1920x1080'")

    return int(match[1]), int(match[2])


def check_display_pair(novnc_display: str, automatic_display: str, *, allow_unset: bool) -> None:
    """Refuse a pair of screen names that would put automatic browsers where the human looks.

    Both empty is a run outside the container, where every browser keeps the display of the process.

    Args:
        allow_unset: False refuses both names empty, which the container start needs.

    Raises:
        ValueError: naming the setting, when a name is malformed, only one is set, or both name one screen.
    """
    if not allow_unset and not novnc_display and not automatic_display:
        raise ValueError(
            f"{NOVNC_DISPLAY_SETTING} and {AUTOMATIC_BROWSER_DISPLAY_SETTING} are both empty: "
            "the container needs both screens"
        )
    for setting, value in (
        (NOVNC_DISPLAY_SETTING, novnc_display),
        (AUTOMATIC_BROWSER_DISPLAY_SETTING, automatic_display),
    ):
        if value and _DISPLAY_NAME.fullmatch(value) is None:
            raise ValueError(f"{setting} {value!r} must read a colon and a number, e.g. ':99'")
    if bool(novnc_display) != bool(automatic_display):
        missing, present = (
            (AUTOMATIC_BROWSER_DISPLAY_SETTING, NOVNC_DISPLAY_SETTING)
            if novnc_display
            else (NOVNC_DISPLAY_SETTING, AUTOMATIC_BROWSER_DISPLAY_SETTING)
        )
        raise ValueError(f"{missing} is empty while {present} is set: set both screens or neither")
    if novnc_display and novnc_display == automatic_display:
        raise ValueError(
            f"{NOVNC_DISPLAY_SETTING} and {AUTOMATIC_BROWSER_DISPLAY_SETTING} both name {novnc_display!r}: "
            "automatic browsers would draw on the screen the human sees"
        )
