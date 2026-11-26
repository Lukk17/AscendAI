"""A browser context made from a stored replay, made again without IndexedDB when its restore fails.

Every tier that replays a stored session creates its context here, so a stored IndexedDB that no rule
in `src.session.indexed_db_shape` refuses still never fails the read: the cookies and localStorage go on.
When a Chromium tier fails on the stored data itself, with one of the DataError, DataCloneError,
ConstraintError, SyntaxError, TypeError or InvalidAccessError messages Chromium 148 was measured to give,
the stored login loses that IndexedDB, so the next read restores it whole. Any other failure, and every
failure in Camoufox, replays without IndexedDB for that read only and keeps the stored IndexedDB.
"""

import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Final

from patchright.async_api import Error as PatchrightError
from playwright.async_api import Error as PlaywrightError

from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare.cookie_manager import CookieManager, cookie_manager

logger = logging.getLogger(__name__)

INDEXED_DB_RESTORE_FAILURE: Final[str] = "Unable to restore IndexedDB"

_DETAIL_START: Final[str] = f"{INDEXED_DB_RESTORE_FAILURE}: "
_DETAIL_END: Final[str] = "\n"
_ADD_FAILURE: Final[str] = re.escape("Failed to execute 'add' on 'IDBObjectStore': ")
_CHROMIUM_DATA_ERRORS: Final[tuple[re.Pattern[str], ...]] = tuple(
    re.compile(pattern)
    for pattern in (
        _ADD_FAILURE + re.escape("Evaluating the object store's key path did not yield a value."),
        _ADD_FAILURE
        + re.escape(
            "The object store uses out-of-line keys and has no key generator and the key parameter was "
            "not provided."
        ),
        _ADD_FAILURE + re.escape("The parameter is not a valid key."),
        _ADD_FAILURE + re.escape("The object store uses in-line keys and the key parameter was provided."),
        _ADD_FAILURE
        + re.escape("Evaluating the object store's key path yielded a value that is not a valid key."),
        _ADD_FAILURE + re.escape("A generated key could not be inserted into the value."),
        _ADD_FAILURE + r".+ could not be cloned\.",
        re.escape("Key already exists in the object store."),
        r"Unable to add key to index '.*': at least one key does not satisfy the uniqueness requirements\.",
        re.escape("Version change transaction was aborted in upgradeneeded event handler."),
        r"\w+ is not a constructor",
        r"Cannot read properties of (?:null|undefined) \(reading '.*'\)",
        r"value\.\w+ is not iterable",
        re.escape("Failed to construct 'URL': Invalid URL"),
        r"Cannot convert .* to a BigInt",
        r"Invalid regular expression: .*",
    )
)


def _fails_on_the_stored_data(error: Exception, family: BrowserFamily) -> bool:
    detail = str(error).partition(_DETAIL_START)[2].partition(_DETAIL_END)[0]

    return family is BrowserFamily.CHROMIUM and any(
        pattern.fullmatch(detail) for pattern in _CHROMIUM_DATA_ERRORS
    )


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
    restore: Callable[[dict[str, Any]], Awaitable[ResultT]],
    storage_state: dict[str, Any],
    url: str,
    profile: str | None,
    *,
    family: BrowserFamily,
) -> ResultT:
    """Restore *storage_state* through *restore*, then without IndexedDB when Playwright cannot restore it.

    The stored session of *url* and *profile* loses the IndexedDB that failed only when a *family*
    Chromium browser failed on the stored data, see the module docstring.

    Raises:
        PlaywrightError: when the restore fails for another reason, or fails again without IndexedDB.
    """
    try:
        return await restore(storage_state)
    except (PlaywrightError, PatchrightError) as error:
        if INDEXED_DB_RESTORE_FAILURE not in str(error):
            raise
        forgets = _fails_on_the_stored_data(error, family)
        site = CookieManager.registrable_domain(url)
        if forgets:
            logger.warning(
                "[ReplayContext] Replayed the stored session of %s without its IndexedDB, "
                "Playwright could not restore it: %s",
                site,
                type(error).__name__,
            )
        else:
            logger.warning(
                "[ReplayContext] Replayed the stored session of %s without its IndexedDB for this read only "
                "and kept the stored IndexedDB, the restore failed for a reason other than its data: %s",
                site,
                type(error).__name__,
            )
    if forgets:
        await cookie_manager.forget_unrestorable_indexed_db(url, profile, storage_state)

    return await restore(without_indexed_db(storage_state))


async def new_replay_context[ContextT](
    new_context: Callable[..., Awaitable[ContextT]],
    url: str,
    profile: str | None,
    storage_state: dict[str, Any] | None,
    *,
    family: BrowserFamily,
    **options: Any,
) -> ContextT:
    """A context from *new_context* with *options* and the stored *storage_state* of *url* and *profile*,
    in a *family* browser.

    See `restore_replay`.

    Raises:
        PlaywrightError: when the context cannot be made, see `restore_replay`.
    """
    if storage_state is None:
        return await new_context(**options)

    return await restore_replay(
        lambda state: new_context(**options, storage_state=state), storage_state, url, profile, family=family
    )
