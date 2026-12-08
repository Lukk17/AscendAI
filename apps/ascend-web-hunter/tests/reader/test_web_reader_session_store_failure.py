"""A read whose session store read fails goes on as an anonymous read, the one path keeping that fallback."""

from unittest.mock import AsyncMock, patch

from src.api.exceptions import SessionStoreUnavailableError
from src.reader.web_reader import WebReader

_URL = "https://app.example.com/page"


async def test_a_read_whose_session_check_cannot_reach_the_store_is_not_refused_as_expired() -> None:
    # when
    with (
        patch("src.reader.web_reader.cookie_manager.has_auth_state", new=AsyncMock(return_value=True)),
        patch(
            "src.reader.web_reader.session_manager.validate",
            new=AsyncMock(side_effect=SessionStoreUnavailableError),
        ),
    ):
        answer = await WebReader().expired_session_answer(_URL, None)

    # then
    assert answer is None


async def test_a_read_whose_stored_session_lookup_cannot_reach_the_store_prefers_no_browser() -> None:
    # when
    with patch(
        "src.reader.web_reader.cookie_manager.get_storage_state",
        new=AsyncMock(side_effect=SessionStoreUnavailableError),
    ):
        preferred = await WebReader()._prefer_browser(_URL, False, None)

    # then
    assert preferred is False
