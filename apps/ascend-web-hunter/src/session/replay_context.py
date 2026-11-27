"""A browser context made from a stored replay, made again without IndexedDB when its restore fails.

Every tier that replays a stored session creates its context here, so a stored IndexedDB that no rule
in `src.session.indexed_db_shape` refuses still never fails the read: the cookies and localStorage go on.
When a Chromium tier fails on the stored data itself, with one of the DataError, DataCloneError,
ConstraintError, SyntaxError, TypeError or InvalidAccessError messages Chromium 148 was measured to give,
each origin's IndexedDB is restored alone, and the stored login loses the IndexedDB of each origin that
fails alone on its data, so the next read restores the rest whole. The aborted upgrade counts as such a
failure only when the stored layout is one Chromium cannot create. Any other failure, a state with the
IndexedDB of more than SESSION_REPLAY_MAX_ORIGINS_RESTORED_ALONE origins, and every failure in Camoufox,
replays without IndexedDB for that read only and keeps the stored IndexedDB. This process then remembers
the failed state of that site and profile, and replays it without IndexedDB at once until a new save
changes it or FAILED_RESTORE_MEMORY_SECONDS pass. Each copy keeps its own memory, so a stored state costs
each copy at most one round of restores in that time.
"""

import asyncio
import hashlib
import json
import logging
import re
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from patchright.async_api import Error as PatchrightError
from playwright.async_api import Error as PlaywrightError

from src.config.config import settings
from src.reader.browser_guard import BrowserFamily
from src.reader.cloudflare.cookie_manager import CookieManager, cookie_manager
from src.session.indexed_db_shape import holds_an_uncreatable_layout

logger = logging.getLogger(__name__)

INDEXED_DB_RESTORE_FAILURE: Final[str] = "Unable to restore IndexedDB"
FAILED_RESTORE_MEMORY_SECONDS: Final[float] = 3600.0
FAILED_RESTORES_MAX_RECORDS: Final[int] = 1024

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
        r"\w+ is not a constructor",
        r"Cannot read properties of (?:null|undefined) \(reading '[mpb]'\)",
        r"value\.\w+ is not iterable",
        re.escape("Failed to construct 'URL': Invalid URL"),
        r"Cannot convert .* to a BigInt",
        r"Invalid regular expression: .*",
    )
)


_UPGRADE_ABORTED: Final[str] = "Version change transaction was aborted in upgradeneeded event handler."
_RESTORE_ERRORS: Final[tuple[type[Exception], ...]] = (PlaywrightError, PatchrightError)


class _Closable(Protocol):
    async def close(self) -> None: ...


def _fails_on_the_stored_data(
    error: Exception, family: BrowserFamily, storage_state: Mapping[str, Any]
) -> bool:
    detail = str(error).partition(_DETAIL_START)[2].partition(_DETAIL_END)[0]
    if family is not BrowserFamily.CHROMIUM:
        return False
    if detail == _UPGRADE_ABORTED:
        return holds_an_uncreatable_layout(storage_state)

    return any(pattern.fullmatch(detail) for pattern in _CHROMIUM_DATA_ERRORS)


def _is_indexed_db_failure(error: Exception) -> bool:
    return INDEXED_DB_RESTORE_FAILURE in str(error)


def _keeping_indexed_db_of(storage_state: Mapping[str, Any], origins: Collection[object]) -> dict[str, Any]:
    """*storage_state* with the IndexedDB of *origins* only, *storage_state* unchanged."""
    return {
        **storage_state,
        "origins": [
            origin
            if origin.get("origin") in origins
            else {name: value for name, value in origin.items() if name != "indexedDB"}
            for origin in storage_state.get("origins", [])
        ],
    }


def without_indexed_db(storage_state: Mapping[str, Any]) -> dict[str, Any]:
    """*storage_state* with its cookies and localStorage and no IndexedDB, *storage_state* unchanged."""
    return _keeping_indexed_db_of(storage_state, ())


def _origins_with_indexed_db(storage_state: Mapping[str, Any]) -> list[object]:
    return [origin.get("origin") for origin in storage_state.get("origins", []) if origin.get("indexedDB")]


def _record_of(url: str, profile: str | None) -> tuple[str, str]:
    return CookieManager.registrable_domain(url), profile or settings.SESSION_DEFAULT_PROFILE


def _digest(storage_state: Mapping[str, Any]) -> str:
    serialized = json.dumps(storage_state, sort_keys=True, separators=(",", ":"))

    return hashlib.sha256(serialized.encode()).hexdigest()


@dataclass(slots=True)
class FailedRestores:
    """The stored state of each site and profile whose IndexedDB failed to restore in this process.

    A record is remembered by the digest of its replayed state for FAILED_RESTORE_MEMORY_SECONDS, at most
    FAILED_RESTORES_MAX_RECORDS records at once, the least recently remembered going first.
    """

    clock: Callable[[], float] = time.monotonic
    _records: OrderedDict[tuple[str, str], tuple[str, float]] = field(default_factory=OrderedDict)

    def holds(self, record: tuple[str, str], digest: str) -> bool:
        remembered = self._records.get(record)
        if remembered is None:
            return False
        remembered_digest, forgotten_at = remembered
        if forgotten_at <= self.clock():
            del self._records[record]

            return False

        return remembered_digest == digest

    def remember(self, record: tuple[str, str], digest: str) -> None:
        self._records.pop(record, None)
        self._records[record] = (digest, self.clock() + FAILED_RESTORE_MEMORY_SECONDS)
        while len(self._records) > FAILED_RESTORES_MAX_RECORDS:
            self._records.popitem(last=False)

    def clear(self) -> None:
        self._records.clear()


failed_restores = FailedRestores()

_PENDING: set[asyncio.Future[Any]] = set()


def _keep_until_done(pending: asyncio.Future[Any]) -> None:
    _PENDING.add(pending)
    pending.add_done_callback(_PENDING.discard)


async def _discard_logged[ResultT](discard: Callable[[ResultT], Awaitable[object]], result: ResultT) -> None:
    try:
        await discard(result)
    except _RESTORE_ERRORS as error:
        logger.warning(
            "[ReplayContext] Could not close a context a cancelled read made: %s", type(error).__name__
        )


def _discard_when_made[ResultT](
    attempt: asyncio.Future[ResultT], discard: Callable[[ResultT], Awaitable[object]] | None
) -> None:
    if attempt.cancelled() or attempt.exception() is not None or discard is None:
        return
    _keep_until_done(asyncio.ensure_future(_discard_logged(discard, attempt.result())))


async def _restored[ResultT](
    restore: Callable[[dict[str, Any]], Awaitable[ResultT]],
    storage_state: dict[str, Any],
    discard: Callable[[ResultT], Awaitable[object]] | None,
) -> ResultT:
    """What *restore* makes of *storage_state*, handed to *discard* once made when the read is cancelled."""
    attempt = asyncio.ensure_future(restore(storage_state))
    try:
        return await asyncio.shield(attempt)
    except asyncio.CancelledError:
        _keep_until_done(attempt)
        attempt.add_done_callback(lambda done: _discard_when_made(done, discard))
        raise


async def _discarded[ResultT](discard: Callable[[ResultT], Awaitable[object]], result: ResultT) -> None:
    """Hand *result* to *discard*, which finishes even when the read is cancelled."""
    closing = asyncio.ensure_future(discard(result))
    try:
        await asyncio.shield(closing)
    except asyncio.CancelledError:
        _keep_until_done(closing)
        raise


async def _origins_failing_alone[ResultT](
    restore: Callable[[dict[str, Any]], Awaitable[ResultT]],
    storage_state: dict[str, Any],
    origins: list[object],
    family: BrowserFamily,
    discard: Callable[[ResultT], Awaitable[object]] | None,
) -> tuple[set[object], set[object]]:
    """The origins whose IndexedDB fails alone on its data, and all whose IndexedDB fails alone."""
    on_the_data: set[object] = set()
    failing: set[object] = set()
    for origin in origins:
        alone = _keeping_indexed_db_of(storage_state, (origin,))
        try:
            restored = await _restored(restore, alone, discard)
        except _RESTORE_ERRORS as error:
            if not _is_indexed_db_failure(error):
                raise
            failing.add(origin)
            if _fails_on_the_stored_data(error, family, alone):
                on_the_data.add(origin)
            continue
        if discard is not None:
            await _discarded(discard, restored)

    return on_the_data, failing


async def _close(context: _Closable) -> None:
    await context.close()


async def restore_replay[ResultT](
    restore: Callable[[dict[str, Any]], Awaitable[ResultT]],
    storage_state: dict[str, Any],
    url: str,
    profile: str | None,
    *,
    family: BrowserFamily,
    discard: Callable[[ResultT], Awaitable[object]] | None = None,
) -> ResultT:
    """Restore *storage_state* through *restore*, then without the IndexedDB Playwright cannot restore.

    When a *family* Chromium browser failed on the stored data, each origin's IndexedDB is restored alone,
    up to SESSION_REPLAY_MAX_ORIGINS_RESTORED_ALONE origins, every such result handed to *discard*, and
    the stored session of *url* and *profile* loses the IndexedDB of each origin that fails alone on its
    data, see the module docstring. A state whose IndexedDB failed before is replayed without it at once.
    A result made after the read is cancelled is handed to *discard* too.

    Raises:
        PlaywrightError: when the restore fails for another reason, or fails again without IndexedDB.
    """
    record = _record_of(url, profile)
    if _origins_with_indexed_db(storage_state) and failed_restores.holds(record, _digest(storage_state)):
        logger.info(
            "[ReplayContext] Replayed the stored session of %s without its IndexedDB, it failed to restore "
            "on an earlier read",
            record[0],
        )

        return await _restored(restore, without_indexed_db(storage_state), discard)
    try:
        return await _restored(restore, storage_state, discard)
    except _RESTORE_ERRORS as error:
        if not _is_indexed_db_failure(error):
            raise
        failure = error
    failed_restores.remember(record, _digest(storage_state))
    origins = _origins_with_indexed_db(storage_state)
    on_the_data: set[object] = set()
    failing: set[object] = set(origins)
    fails_on_the_data = _fails_on_the_stored_data(failure, family, storage_state)
    above_the_cap = len(origins) > settings.SESSION_REPLAY_MAX_ORIGINS_RESTORED_ALONE
    if fails_on_the_data and not above_the_cap:
        on_the_data, failing = (
            (set(origins), set(origins))
            if len(origins) == 1
            else await _origins_failing_alone(restore, storage_state, origins, family, discard)
        )
    if on_the_data:
        logger.warning(
            "[ReplayContext] Replayed the stored session of %s without its IndexedDB, "
            "Playwright could not restore it: %s",
            record[0],
            type(failure).__name__,
        )
        await cookie_manager.forget_unrestorable_indexed_db(
            url, profile, _keeping_indexed_db_of(storage_state, on_the_data)
        )
    elif fails_on_the_data and above_the_cap:
        logger.warning(
            "[ReplayContext] Replayed the stored session of %s without its IndexedDB for this read only "
            "and kept the stored IndexedDB of its %d origins, more than the %d a replay restores alone: %s",
            record[0],
            len(origins),
            settings.SESSION_REPLAY_MAX_ORIGINS_RESTORED_ALONE,
            type(failure).__name__,
        )
    else:
        logger.warning(
            "[ReplayContext] Replayed the stored session of %s without its IndexedDB for this read only "
            "and kept the stored IndexedDB, the restore failed for a reason other than its data: %s",
            record[0],
            type(failure).__name__,
        )
    restorable = [origin for origin in origins if origin not in failing]
    if not failing or not restorable:
        return await _restored(restore, without_indexed_db(storage_state), discard)
    try:
        return await _restored(restore, _keeping_indexed_db_of(storage_state, restorable), discard)
    except _RESTORE_ERRORS as error:
        if not _is_indexed_db_failure(error):
            raise

    return await _restored(restore, without_indexed_db(storage_state), discard)


async def new_replay_context[ContextT: _Closable](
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
        lambda state: new_context(**options, storage_state=state),
        storage_state,
        url,
        profile,
        family=family,
        discard=_close,
    )
