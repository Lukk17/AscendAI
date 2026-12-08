"""A settings error and an error of a file or cursor of the stores is raised alone, with no cause and no
context, so no traceback repeats what an inner error read."""

from collections.abc import Callable
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.config.blocklist_loader import BlocklistLoader
from src.config.config import Settings
from src.download.download_store import decode_cursor
from src.reader.cloudflare.challenge_signals import load_catalogue


def _file(folder: Path, content: bytes) -> str:
    path = folder / "content"
    path.write_bytes(content)

    return str(path)


def _settings_of(name: str, value: str, monkeypatch: pytest.MonkeyPatch) -> BaseException:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError) as refused:
        Settings(_env_file=None)  # type: ignore[call-arg]
    inner: BaseException = refused.value.errors()[0]["ctx"]["error"]

    return inner


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("DOWNLOAD_BUDGET_TIME_ZONE", "Europe/Atlantis", "'Europe/Atlantis' is not a known time zone"),
        ("DOWNLOAD_BUDGET_TIME_ZONE", "../etc/passwd", "'../etc/passwd' is not a known time zone"),
        ("NOVNC_DISPLAY_SIZE", "wide", "NOVNC_DISPLAY_SIZE must read <width>x<height>"),
        (
            "AUTOMATIC_BROWSER_DISPLAY_SIZE",
            "wide",
            "AUTOMATIC_BROWSER_DISPLAY_SIZE must read <width>x<height>",
        ),
    ],
)
def test_a_refused_setting_carries_no_inner_error(
    name: str, value: str, message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # when
    refused = _settings_of(name, value, monkeypatch)

    # then
    assert message in str(refused)
    assert refused.__cause__ is None
    assert refused.__context__ is None


@pytest.mark.parametrize(
    ("read", "error", "message"),
    [
        (
            lambda folder: BlocklistLoader(str(folder)).load_rules(),
            RuntimeError,
            "could not be read or parsed: IsADirectoryError",
        ),
        (lambda folder: load_catalogue(folder / "missing"), FileNotFoundError, "catalogue not found at"),
        (load_catalogue, ValueError, "is malformed"),
        (lambda folder: load_catalogue(_file(folder, b"{")), ValueError, "is malformed"),
        (lambda folder: load_catalogue(_file(folder, b"{}")), ValueError, "is malformed: 'vendors'"),
        (lambda _folder: decode_cursor("not a cursor"), ValueError, "cursor is not a cursor this service"),
    ],
    ids=[
        "unreadable-blocklist",
        "missing-catalogue",
        "folder-as-catalogue",
        "catalogue-that-is-no-json",
        "catalogue-without-its-keys",
        "foreign-cursor",
    ],
)
def test_an_unreadable_file_or_cursor_is_refused_with_no_inner_error(
    read: Callable[[Path], object], error: type[Exception], message: str, tmp_path: Path
) -> None:
    # when
    with pytest.raises(error, match=message) as refused:
        read(tmp_path)

    # then
    assert refused.value.__cause__ is None
    assert refused.value.__context__ is None
