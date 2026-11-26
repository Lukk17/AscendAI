"""A browser context made from a stored replay, made again without IndexedDB when its restore fails.

Every tier that replays a stored session creates its context here, so a stored IndexedDB that no rule
in `src.session.indexed_db_shape` refuses still never fails the read: the cookies and localStorage go on.
"""

import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Final

from patchright.async_api import Error as PatchrightError
from playwright.async_api import Error as PlaywrightError

from src.reader.cloudflare.cookie_manager import CookieManager

logger = logging.getLogger(__name__)

INDEXED_DB_RESTORE_FAILURE: Final[str] = "Unable to restore IndexedDB"


def without_indexed_db(storage_state: Mapping[str, Any]) -> dict[str, Any]:
    """*storage_state* with its cookies and localStorage and no IndexedDB, *storage_state* unchanged."""
    return {
        **storage_state,
        "origins": [
            {name: value for name, value in origin.items() if name != "indexedDB"}
            for origin in storage_state.get("origins", [])
        ],
    }


async def restore_replay[ResultT](
    restore: Callable[[dict[str, Any]], Awaitable[ResultT]], storage_state: dict[str, Any], url: str
) -> ResultT:
    """Restore *storage_state* through *restore*, then without IndexedDB when Playwright cannot restore it.

    Raises:
        PlaywrightError: when the restore fails for another reason, or fails again without IndexedDB.
    """
    try:
        return await restore(storage_state)
    except (PlaywrightError, PatchrightError) as error:
        if INDEXED_DB_RESTORE_FAILURE not in str(error):
            raise
        logger.warning(
            "[ReplayContext] Replayed the stored session of %s without its IndexedDB, "
            "Playwright could not restore it: %s",
            CookieManager.registrable_domain(url),
            type(error).__name__,
        )

    return await restore(without_indexed_db(storage_state))


async def new_replay_context[ContextT](
    new_context: Callable[..., Awaitable[ContextT]],
    url: str,
    storage_state: dict[str, Any] | None,
    **options: Any,
) -> ContextT:
    """A context from *new_context* with *options* and the stored *storage_state*, see `restore_replay`.

    Raises:
        PlaywrightError: when the context cannot be made, see `restore_replay`.
    """
    if storage_state is None:
        return await new_context(**options)

    return await restore_replay(lambda state: new_context(**options, storage_state=state), storage_state, url)
