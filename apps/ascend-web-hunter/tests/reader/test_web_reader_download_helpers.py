from unittest.mock import AsyncMock

import pytest

from src.config.config import settings
from src.reader.cloudflare.cookie_manager import cookie_manager
from src.reader.web_reader import NOVNC_STRATEGY_NAME, WebReader
from src.session.session_manager import session_manager


@pytest.mark.parametrize("camoufox", [True, False])
def test_download_tiers_are_the_browser_ladder_with_switched_off_tiers_left_out(
    monkeypatch: pytest.MonkeyPatch, camoufox: bool
) -> None:
    # given
    monkeypatch.setattr(settings, "CAMOUFOX_ENABLED", camoufox)

    # when
    tiers = list(WebReader().download_tiers("work"))

    # then
    expected = [
        "4-playwright_stealth",
        "4a-patchright",
        "4b-camoufox",
        "5-crawlee_adaptive",
        NOVNC_STRATEGY_NAME,
    ]
    assert tiers == [name for name in expected if camoufox or name != "4b-camoufox"]


async def test_an_expired_login_answers_the_read_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(cookie_manager, "has_auth_state", AsyncMock(return_value=True))
    monkeypatch.setattr(session_manager, "validate", AsyncMock(return_value=False))

    # when
    answer = await WebReader().expired_session_answer("https://files.example.test/a.pdf", "work")

    # then
    assert answer is not None
    assert (answer["status"], answer["profile"], answer["content"]) == ("session_expired", "work", "")


async def test_a_target_nobody_logged_into_has_no_expired_answer() -> None:
    # when / then
    assert await WebReader().expired_session_answer("https://files.example.test/a.pdf", None) is None
