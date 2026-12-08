"""A NoVNC window whose save fails because the session store failed says so and polls on, never reporting a
captured session, and a window whose start cannot read the stored login opens as not logged in."""

import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.api.exceptions import SessionStoreUnavailableError
from src.reader.cloudflare.cookie_manager import WindowReplay
from src.reader.strategies.main_frame_response import MainFrameResponses
from src.reader.strategies.novnc_strategy import _FlowProgress, _poll_captcha, _poll_login, _starts_logged_in
from tests.reader.strategies.test_novnc_monitor import _ORDINARY_PAGE, _READABLE_PAGE, _make_flow

_SITE = "direct-site.com"
_URL = f"https://{_SITE}/"
_LOGGER = "src.reader.strategies.novnc_strategy"
_LOGIN_STATE: dict[str, Any] = {
    "cookies": [{"name": "li_at", "value": "TOKEN", "domain": f".{_SITE}"}],
    "origins": [],
}


def _window_page(content: str) -> MagicMock:
    page = MagicMock()
    page.url = f"https://{_SITE}/other"
    page.content = AsyncMock(return_value=content)
    page.evaluate = AsyncMock(return_value="UA")
    page.locator = MagicMock(return_value=MagicMock(count=AsyncMock(return_value=0)))

    return page


def _window_context() -> MagicMock:
    context = MagicMock()
    context.storage_state = AsyncMock(return_value=_LOGIN_STATE)

    return context


def _save_fails() -> Any:
    return patch(
        "src.reader.strategies.novnc_strategy.cookie_manager.save_storage_state",
        new=AsyncMock(side_effect=SessionStoreUnavailableError),
    )


async def test_a_cleared_captcha_the_store_could_not_save_polls_on_and_reports_no_captured_session(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    page = _window_page(_READABLE_PAGE)
    flow = _make_flow(_URL, "captcha")

    # when
    with caplog.at_level(logging.INFO, logger=_LOGGER), _save_fails():
        resolved, blocked = await _poll_captcha(
            page, MainFrameResponses(page), _window_context(), _LOGIN_STATE, flow, _FlowProgress(site=_SITE)
        )

    # then
    assert (resolved, blocked) == (False, False)
    assert "captured session" not in caplog.text
    warnings = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "could not be saved" in warnings[0]
    assert flow.flow_id in warnings[0]


async def test_a_login_the_store_could_not_save_polls_on_and_marks_the_window_replay_lost(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # given
    page = _window_page(_ORDINARY_PAGE)
    flow = _make_flow(_URL, "login")
    progress = _FlowProgress(
        site=_SITE, login_wall_seen=True, login_wall_entries=frozenset(), window_replay=WindowReplay("basis")
    )

    # when
    with (
        caplog.at_level(logging.INFO, logger=_LOGGER),
        _save_fails(),
        patch(
            "src.reader.strategies.novnc_strategy.ChallengeDetector.is_login_redirect_url", return_value=False
        ),
    ):
        outcome = await _poll_login(
            page, MainFrameResponses(page), _window_context(), _LOGIN_STATE, flow, progress
        )

    # then
    assert outcome is None
    assert progress.window_replay == WindowReplay("basis", lost=True)
    assert "captured session" not in caplog.text
    assert "only in IndexedDB" not in caplog.text
    warnings = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "could not be saved" in warnings[0]


async def test_a_window_whose_start_cannot_read_the_stored_login_opens_as_not_logged_in() -> None:
    # when
    with patch(
        "src.reader.strategies.novnc_strategy.cookie_manager.has_valid_login",
        new=AsyncMock(side_effect=SessionStoreUnavailableError),
    ):
        logged_in = await _starts_logged_in(_make_flow(_URL, "login"))

    # then
    assert logged_in is False


async def test_a_window_whose_start_reads_a_valid_stored_login_opens_as_logged_in() -> None:
    # when
    with patch(
        "src.reader.strategies.novnc_strategy.cookie_manager.has_valid_login",
        new=AsyncMock(return_value=True),
    ):
        logged_in = await _starts_logged_in(_make_flow(_URL, "login"))

    # then
    assert logged_in is True
