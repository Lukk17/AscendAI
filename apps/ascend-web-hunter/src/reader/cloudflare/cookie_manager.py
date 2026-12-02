import hashlib
import json
import logging
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from itertools import chain
from typing import Any, NoReturn, TypeGuard
from urllib.parse import urlparse

import redis.asyncio as redis

from src.config.config import settings
from src.observability.metrics import REDIS_OPS_TOTAL
from src.reader.browser_guard import BrowserFamily
from src.session.cookie_shape import browser_host, is_restorable_cookie, stored_cookie_host, url_host
from src.session.indexed_db_shape import restorable_storage_state
from src.session.site import registrable_site
from src.session.stored_cookies import StoredCookies
from src.session.tenant_sessions import stored_sessions_allowed

logger = logging.getLogger(__name__)

PRODUCED_BY_PLAYWRIGHT = "4-playwright_stealth"
PRODUCED_BY_PATCHRIGHT = "4a-patchright"
PRODUCED_BY_CAMOUFOX = "4b-camoufox"
PRODUCED_BY_NOVNC = "6-novnc"
PRODUCED_BY_LOGIN_SEED = "login-seed"
PRODUCED_BY_IMPORT = "import"

_LOGIN_PRODUCERS = frozenset({PRODUCED_BY_IMPORT, PRODUCED_BY_LOGIN_SEED})

FORGET_INDEXED_DB_ATTEMPTS = 3
SAVE_UNCHANGED_ATTEMPTS = 3

_REPLACE_UNCHANGED_SCRIPT = (
    "if redis.call('GET', KEYS[1]) == ARGV[1] "
    "then redis.call('SET', KEYS[1], ARGV[2], 'KEEPTTL') return 1 "
    "else return 0 end"
)
_SAVE_UNCHANGED_SCRIPT = (
    "if (redis.call('GET', KEYS[1]) or '') == ARGV[1] "
    "then redis.call('SET', KEYS[1], ARGV[2], 'EX', ARGV[3]) return 1 "
    "else return 0 end"
)

SiteEntry = tuple[str, str, str, str]

_FIREFOX_PRODUCT = "Firefox/"
_CHROME_PRODUCT = "Chrome/"

USER_AGENT_MAX_CHARS = 512

_FIRST_PRINTABLE_ASCII = 0x20
_LAST_PRINTABLE_ASCII = 0x7E


def is_sendable_user_agent(user_agent: object) -> TypeGuard[str]:
    """True when *user_agent* fits in one header line.

    That is printable ASCII only, at most USER_AGENT_MAX_CHARS characters, and no space at either end.
    """
    if not isinstance(user_agent, str) or not 0 < len(user_agent) <= USER_AGENT_MAX_CHARS:
        return False
    if user_agent != user_agent.strip():
        return False

    return all(_FIRST_PRINTABLE_ASCII <= ord(char) <= _LAST_PRINTABLE_ASCII for char in user_agent)


def is_browser_user_agent(user_agent: object) -> TypeGuard[str]:
    """True when *user_agent* is sendable and names Chrome or Firefox, the only browsers the service runs."""
    return is_sendable_user_agent(user_agent) and (
        _CHROME_PRODUCT in user_agent or _FIREFOX_PRODUCT in user_agent
    )


def browser_family_of(user_agent: str) -> BrowserFamily:
    """The browser family a user agent string names: Firefox when it names Firefox and not Chrome."""
    if _FIREFOX_PRODUCT in user_agent and _CHROME_PRODUCT not in user_agent:
        return BrowserFamily.FIREFOX

    return BrowserFamily.CHROMIUM


def storage_state_digest(storage_state: Mapping[str, Any]) -> str:
    """The SHA-256 digest of *storage_state* written as JSON with sorted keys and no spaces."""
    serialized = json.dumps(storage_state, sort_keys=True, separators=(",", ":"))

    return hashlib.sha256(serialized.encode()).hexdigest()


@dataclass(frozen=True)
class StoredReplay:
    """What one replay of a stored session sends: its storage state and its user agent, either None.

    `auth_digest` is the `storage_state_digest` of the valid stored auth state it holds, None without one.
    """

    storage_state: dict[str, Any] | None = None
    user_agent: str | None = None
    auth_digest: str | None = None

    @property
    def cookies(self) -> StoredCookies:
        if self.storage_state is None:
            return StoredCookies()

        return StoredCookies.from_storage_state(self.storage_state)


def is_waf_cookie(name: str) -> bool:
    """Return True for known short-lived WAF-clearance cookie names."""
    return name in {"cf_clearance", "__cf_bm", "_cfuvid"}


_TRACKING_NAMES = frozenset(
    {
        "_ga",
        "_gid",
        "_gat",
        "_fbp",
        "_fbc",
        "_clck",
        "_clsk",
        "OptanonConsent",
        "OptanonAlertBoxClosed",
        "CookieConsent",
        "euconsent-v2",
        "cookieyes-consent",
        "ajs_anonymous_id",
    }
)

_TRACKING_NAME_PREFIXES = ("_ga_", "_gat_", "_gcl_", "_hj", "__utm", "_pk_", "_uet", "amplitude_")


def is_tracking_entry(name: str) -> bool:
    """Return True for a known analytics or consent cookie or localStorage key."""
    return name in _TRACKING_NAMES or name.startswith(_TRACKING_NAME_PREFIXES)


def belongs_to_site(address: str, site: str) -> bool:
    """True when *address*, a host, cookie domain or origin, sits on the registrable domain *site*."""
    return bool(site) and CookieManager.registrable_domain(stored_cookie_host(address)) == site


def is_login_state_name(name: str) -> bool:
    return bool(name) and not is_waf_cookie(name) and not is_tracking_entry(name)


@dataclass(frozen=True, slots=True)
class ReplayOrigins:
    """The origins a replay restores and the origins of other sites it leaves out, both in stored order."""

    replayed: list[dict[str, Any]]
    left_out: list[dict[str, Any]]


def _holds_storage(origin: dict[str, Any]) -> bool:
    return bool(origin.get("localStorage") or origin.get("indexedDB"))


def _holds_login_like_storage(origin: dict[str, Any]) -> bool:
    return any(
        is_login_state_database(str(database.get("name", ""))) for database in origin.get("indexedDB") or []
    ) or any(is_login_state_name(str(item.get("name", ""))) for item in origin.get("localStorage") or [])


def replay_origins(storage_state: dict[str, Any], site: str) -> ReplayOrigins:
    """The origins of *storage_state* a replay of *site* restores and those of other sites it leaves out.

    Every origin of *site* is replayed. Of the origins of other sites that hold localStorage or IndexedDB the
    first SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS are replayed, those holding IndexedDB or a localStorage key
    `is_login_state_name` accepts before the rest, stored order kept within each group. An origin of another
    site that holds neither is in neither list.
    """
    stored = storage_state.get("origins", [])
    own_site = [belongs_to_site(str(origin.get("origin", "")), site) for origin in stored]
    other_sites = [
        index for index, origin in enumerate(stored) if not own_site[index] and _holds_storage(origin)
    ]
    ranked = sorted(other_sites, key=lambda index: not _holds_login_like_storage(stored[index]))
    replayed_other_sites = set(ranked[: settings.SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS])

    return ReplayOrigins(
        replayed=[
            origin for index, origin in enumerate(stored) if own_site[index] or index in replayed_other_sites
        ],
        left_out=[stored[index] for index in other_sites if index not in replayed_other_sites],
    )


@dataclass(frozen=True, slots=True)
class WindowReplay:
    """What the replay of a stored login gave a NoVNC window when it opened, for the save it ends with.

    `auth_digest` is the `storage_state_digest` of the stored auth state the replay read, None when it read
    none. `left_out` names the origins of other sites the replay left out, in stored order.
    `restored_other_sites` holds each origin of another site the window was made with, with its content.
    """

    auth_digest: str | None = None
    left_out: tuple[str, ...] = ()
    restored_other_sites: frozenset[tuple[str, str]] = frozenset()


def _origin_content(origin: Mapping[str, Any]) -> str:
    """The localStorage of *origin* in key order and its IndexedDB, as one JSON text."""
    local_storage = sorted(
        (str(item.get("name", "")), str(item.get("value", ""))) for item in origin.get("localStorage") or []
    )

    return json.dumps([local_storage, origin.get("indexedDB") or []], sort_keys=True)


def window_replay_of(replay: StoredReplay, site: str, restored: Mapping[str, Any] | None) -> WindowReplay:
    """What *replay* of *site* gave a window made from *restored*, None when made without a state."""
    stored = replay.storage_state or {}

    return WindowReplay(
        auth_digest=replay.auth_digest,
        left_out=tuple(str(origin.get("origin", "")) for origin in replay_origins(stored, site).left_out),
        restored_other_sites=frozenset(
            (str(origin.get("origin", "")), _origin_content(origin))
            for origin in (restored or {}).get("origins", [])
            if not belongs_to_site(str(origin.get("origin", "")), site)
        ),
    )


def _without_restored_other_sites(
    origins: list[dict[str, Any]], window_replay: WindowReplay, site: str
) -> list[dict[str, Any]]:
    """*origins* without each origin of another site that *window_replay* restored and the window kept."""
    return [
        origin
        for origin in origins
        if belongs_to_site(str(origin.get("origin", "")), site)
        or (str(origin.get("origin", "")), _origin_content(origin)) not in window_replay.restored_other_sites
    ]


NON_LOGIN_INDEXED_DB_NAMES = frozenset(
    {
        "firebase-heartbeat-database",
        "firebase-installations-database",
        "firebase-messaging-database",
        "fcm_token_details_db",
        "fcm_vapid_details_db",
        "firebase-app-check-database",
        "firebase_remote_config",
        "validate-browser-context-for-indexeddb-analytics-module",
    }
)

NON_LOGIN_INDEXED_DB_NAME_PREFIXES = ("firestore/",)


def is_login_state_database(name: str) -> bool:
    """Return False for an IndexedDB database the Firebase SDK keeps that holds no login."""
    return name not in NON_LOGIN_INDEXED_DB_NAMES and not name.startswith(NON_LOGIN_INDEXED_DB_NAME_PREFIXES)


def _local_storage_entries(storage_state: dict[str, Any], site: str) -> Iterator[SiteEntry]:
    for origin in storage_state.get("origins", []):
        address = str(origin.get("origin", ""))
        if not belongs_to_site(address, site):
            continue
        for item in origin.get("localStorage", []):
            name = str(item.get("name", ""))
            if is_login_state_name(name):
                yield ("localStorage", address, name, str(item.get("value", "")))


def site_local_storage_entries(storage_state: dict[str, Any], site: str) -> set[SiteEntry]:
    """The localStorage entries the site set on its own origins, minus known analytics or consent keys."""
    return set(_local_storage_entries(storage_state, site))


def _key_path_value(value: Any, key_path: str) -> Any:
    for part in key_path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)

    return value


def _indexed_db_record_key(record: dict[str, Any], store: dict[str, Any]) -> Any:
    """The key of one IndexedDB record, read from the value when the store keeps its keys in line."""
    if "key" in record:
        return record["key"]
    if "keyEncoded" in record:
        return record["keyEncoded"]
    value = record.get("value")
    key_path_array = store.get("keyPathArray")
    if key_path_array:
        return [_key_path_value(value, path) for path in key_path_array]
    key_path = store.get("keyPath")

    return _key_path_value(value, key_path) if key_path else None


def _indexed_db_entries(storage_state: dict[str, Any], site: str) -> Iterator[SiteEntry]:
    for origin in storage_state.get("origins", []):
        address = str(origin.get("origin", ""))
        if not belongs_to_site(address, site):
            continue
        for database in origin.get("indexedDB") or []:
            if not is_login_state_database(str(database.get("name", ""))):
                continue
            for store in database.get("stores", []):
                for record in store.get("records", []):
                    key = _indexed_db_record_key(record, store)
                    name = json.dumps([database.get("name"), store.get("name"), key], sort_keys=True)
                    value = json.dumps(record.get("value", record.get("valueEncoded")), sort_keys=True)
                    yield ("indexedDB", address, name, value)


def site_indexed_db_entries(storage_state: dict[str, Any], site: str) -> set[SiteEntry]:
    """The IndexedDB records the site stored on its own origins, each named by database, store and key,
    minus the databases the Firebase SDK keeps that hold no login."""
    return set(_indexed_db_entries(storage_state, site))


def site_storage_entries(storage_state: dict[str, Any], site: str) -> set[SiteEntry]:
    """The localStorage entries and IndexedDB records the site set on its own origins."""
    return site_local_storage_entries(storage_state, site) | site_indexed_db_entries(storage_state, site)


def holds_login_state(storage_state: dict[str, Any], site: str) -> bool:
    """True when *storage_state* carries a cookie, or a localStorage entry or IndexedDB record of the site.

    Stops at the first one found.
    """
    if storage_state.get("cookies"):
        return True

    return any(chain(_local_storage_entries(storage_state, site), _indexed_db_entries(storage_state, site)))


def _split_storage_state(
    storage_state: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Partition a full storage_state into auth vs WAF sub-states."""
    all_cookies: list[dict[str, Any]] = storage_state.get("cookies", [])
    origins: list[dict[str, Any]] = storage_state.get("origins", [])

    auth_cookies = [c for c in all_cookies if not is_waf_cookie(c.get("name", ""))]
    waf_cookies = [c for c in all_cookies if is_waf_cookie(c.get("name", ""))]

    auth_state: dict[str, Any] = {"cookies": auth_cookies, "origins": origins}
    waf_state: dict[str, Any] = {"cookies": waf_cookies, "origins": []}
    return auth_state, waf_state


def _merge_storage_states(
    auth_state: dict[str, Any] | None,
    waf_state: dict[str, Any] | None,
) -> dict[str, Any]:
    """Merge auth and WAF sub-states into a single Playwright storage_state dict."""
    cookies: list[dict[str, Any]] = []
    origins: list[dict[str, Any]] = []

    if auth_state:
        cookies.extend(auth_state.get("cookies", []))
        origins.extend(auth_state.get("origins", []))
    if waf_state:
        cookies.extend(waf_state.get("cookies", []))

    return {"cookies": cookies, "origins": origins}


def _restorable_cookies_only(storage_state: dict[str, Any] | None) -> dict[str, Any] | None:
    """*storage_state* without the cookies `is_restorable_cookie` refuses, *storage_state* unchanged."""
    if storage_state is None:
        return None
    cookies = storage_state.get("cookies") or []

    return {**storage_state, "cookies": [cookie for cookie in cookies if is_restorable_cookie(cookie)]}


def _refuse_non_finite_number(constant: str) -> NoReturn:
    raise ValueError(f"a stored session record holds the number {constant}")


def _without_failed_indexed_db(
    stored_state: dict[str, Any], replayed_state: dict[str, Any]
) -> tuple[dict[str, Any], int]:
    """*stored_state* without each IndexedDB *replayed_state* replayed, and how many origins lost one."""
    replayed = {
        origin.get("origin"): origin["indexedDB"]
        for origin in replayed_state.get("origins", [])
        if origin.get("indexedDB")
    }
    origins: list[dict[str, Any]] = []
    removed = 0
    for origin in stored_state.get("origins", []):
        if origin.get("indexedDB") and replayed.get(origin.get("origin")) == origin["indexedDB"]:
            origins.append({name: value for name, value in origin.items() if name != "indexedDB"})
            removed += 1
        else:
            origins.append(origin)

    return {**stored_state, "origins": origins}, removed


def _record_without_failed_indexed_db(
    record: dict[str, Any], replayed_state: dict[str, Any]
) -> tuple[dict[str, Any], int]:
    """*record* without each origin's IndexedDB *replayed_state* replayed, and how many origins lost one."""
    auth_entry = record.get("auth")
    if not auth_entry:
        return record, 0
    stored_state, removed = _without_failed_indexed_db(auth_entry.get("storage_state") or {}, replayed_state)

    return {**record, "auth": {**auth_entry, "storage_state": stored_state}}, removed


def _cookie_identity(cookie: dict[str, Any]) -> tuple[str, str, bool, str]:
    """Name, host, domain cookie or not, and path: what makes two Playwright cookies the same cookie."""
    domain = str(cookie.get("domain", ""))

    return (
        str(cookie.get("name", "")),
        stored_cookie_host(domain),
        domain.startswith("."),
        str(cookie.get("path", "/")),
    )


def _hard_cookie_expiries(cookies: list[dict[str, Any]]) -> list[float]:
    """Return the epoch-second expiries of cookies that carry a real one.

    Playwright represents a session cookie (no persistent expiry) with
    `expires` absent or set to -1; those tell us nothing about when a real
    browser would drop them, so they are excluded here.
    """
    return [
        float(c["expires"]) for c in cookies if isinstance(c.get("expires"), int | float) and c["expires"] > 0
    ]


@dataclass(frozen=True, slots=True)
class _Capture:
    auth_state: dict[str, Any]
    waf_state: dict[str, Any]
    user_agent: str | None
    family: BrowserFamily
    produced_by: str | None
    replaces_login: bool
    saved_at: float
    window_replay: WindowReplay


class CookieManager:
    _instance: "CookieManager | None" = None
    _initialized: bool

    def __new__(cls, *args: Any, **kwargs: Any) -> "CookieManager":  # noqa: ARG004
        if cls._instance is None:
            instance = super().__new__(cls)
            instance._initialized = False
            cls._instance = instance

        return cls._instance

    def __init__(self) -> None:
        if self._initialized:
            return

        self.redis_client: redis.Redis | None = None
        if settings.REDIS_URL:
            try:
                self.redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)
                logger.info("[CookieManager] Redis backend configured")
            except Exception as e:
                logger.warning(
                    "[CookieManager] Redis configured but unreachable (%s); using in-memory fallback", e
                )

        if self.redis_client is None and settings.REDIS_URL:
            logger.info("[CookieManager] configured, using in-memory fallback")

        self._memory_store: dict[str, dict[str, Any]] = {}
        self._initialized = True

    @staticmethod
    def _handle_error(message: str, error: Exception) -> None:
        logger.warning("%s: %s", message, error)

    @staticmethod
    def registrable_domain(url: str) -> str:
        """Return the site a session record for *url* is keyed by, private suffixes included."""
        host = url_host(url if urlparse(url).netloc else f"//{url}")
        if not host:
            return ""
        host = browser_host(host) or host.lower()

        return registrable_site(host) or host

    @staticmethod
    def _redis_key(domain: str, profile: str) -> str:
        return f"session:{domain}:{profile}"

    @staticmethod
    def _auth_ttl_remaining_from_entry(auth_entry: dict[str, Any], site: str) -> float:
        """Seconds remaining before *auth_entry* stops authenticating.

        Governed by whichever runs out first: the sliding SESSION_AUTH_TTL_SECONDS
        ceiling since the entry was last saved/validated, or the earliest hard
        cookie expiry in its storage_state. The ceiling still matters even once a
        real expiry is known, since it also caps how long we trust a session that
        a site marked as absurdly long-lived (a "remember me" cookie good for a
        year); the two compose via whichever is smaller.

        An entry made up entirely of session cookies (no hard expiry at all)
        falls back to the ceiling alone. This is deliberately conservative in
        the safe direction: a site may keep a user logged in past one
        short-lived, non-essential cookie's expiry using a different cookie
        that outlives it, in which case this reports "expired" earlier than
        the site actually would. That costs one wasted NoVNC re-establish; the
        alternative -- trusting the longest-lived cookie present -- risks the
        opposite failure this fix exists to close: reporting a dead session
        as active.

        An entry holding only localStorage or IndexedDB the site set on its own
        origins (a site that keeps its login in browser storage and sets no
        cookie) has no hard expiry either and also falls back to the ceiling alone.

        An entry with neither a cookie nor such a browser storage entry reports 0
        regardless of the ceiling: the ceiling is a trust boundary for login
        state that exists, not a reason to treat an empty jar as an
        authenticated session on its own.
        """
        saved_at = float(auth_entry.get("saved_at", 0) or 0)
        now = time.time()
        ceiling_remaining = settings.SESSION_AUTH_TTL_SECONDS - (now - saved_at)

        storage_state = auth_entry.get("storage_state", {})
        if not holds_login_state(storage_state, site):
            return 0.0

        cookies = storage_state.get("cookies", [])
        hard_expiries = _hard_cookie_expiries(cookies)
        if not hard_expiries:
            return max(ceiling_remaining, 0.0)

        cookie_remaining = min(hard_expiries) - now

        return max(min(ceiling_remaining, cookie_remaining), 0.0)

    @staticmethod
    def _memory_key(domain: str, profile: str) -> str:
        return f"{domain}:{profile}"

    @staticmethod
    def _entry_family(entry: dict[str, Any]) -> BrowserFamily:
        """The browser family that saved *entry*, classified by its agent string when none was stored."""
        user_agent = entry.get("user_agent")
        stored_family = entry.get("browser_family")
        if stored_family in {BrowserFamily.CHROMIUM, BrowserFamily.FIREFOX}:
            return BrowserFamily(stored_family)

        return browser_family_of(user_agent if isinstance(user_agent, str) else "")

    @classmethod
    def _agent_of_family(cls, entry: dict[str, Any] | None, family: BrowserFamily) -> str | None:
        """The user agent of *entry* when a browser of *family* saved it and it fits in one header line."""
        if not entry:
            return None
        user_agent = entry.get("user_agent")
        if not is_sendable_user_agent(user_agent):
            return None

        return user_agent if cls._entry_family(entry) == family else None

    @staticmethod
    def _waf_entry_is_valid(waf_entry: dict[str, Any] | None) -> TypeGuard[dict[str, Any]]:
        if not waf_entry:
            return False

        saved_at = float(waf_entry.get("saved_at", 0) or 0)

        return (time.time() - saved_at) < settings.SESSION_WAF_TTL_SECONDS

    @classmethod
    def _valid_storage_state(
        cls, record: dict[str, Any], domain: str, family: BrowserFamily | None
    ) -> dict[str, Any] | None:
        """The valid auth state merged with the valid WAF cookies, of *family* only when one is named."""
        auth_entry = record.get("auth")
        waf_entry = record.get("waf")

        auth_state: dict[str, Any] | None = None
        waf_state: dict[str, Any] | None = None

        if auth_entry and cls._auth_ttl_remaining_from_entry(auth_entry, domain) > 0:
            auth_state = auth_entry.get("storage_state")
        if cls._waf_entry_is_valid(waf_entry) and (family is None or cls._entry_family(waf_entry) == family):
            waf_state = waf_entry.get("storage_state")

        if auth_state is None and waf_state is None:
            return None

        return _merge_storage_states(auth_state, waf_state)

    async def get_storage_state(
        self,
        url: str,
        profile: str | None = None,
    ) -> dict[str, Any] | None:
        """Return a merged Playwright storage_state for the given URL + profile, or None.

        It answers whether a session is stored, whatever browser saved it. A replay uses get_replay.
        """
        domain = self.registrable_domain(url)
        effective_profile = profile or settings.SESSION_DEFAULT_PROFILE
        record = await self._load_record(domain, effective_profile)
        if record is None:
            return None

        return self._valid_storage_state(record, domain, None)

    async def get_replay(
        self,
        url: str,
        profile: str | None = None,
        *,
        family: BrowserFamily,
    ) -> StoredReplay:
        """The storage state and the user agent a browser of *family* replays, read from one record load.

        A WAF entry another family saved adds no cookie and no agent. The agent of a valid WAF entry of
        *family* wins over the agent of the auth entry. A cookie `is_restorable_cookie` refuses, which a
        record saved before that rule can hold, is not replayed, as a save leaves it out.
        """
        domain = self.registrable_domain(url)
        effective_profile = profile or settings.SESSION_DEFAULT_PROFILE
        record = await self._load_record(domain, effective_profile)
        if record is None:
            return StoredReplay()

        waf_entry = record.get("waf")
        clearance_agent = (
            self._agent_of_family(waf_entry, family) if self._waf_entry_is_valid(waf_entry) else None
        )

        return StoredReplay(
            storage_state=_restorable_cookies_only(self._valid_storage_state(record, domain, family)),
            user_agent=clearance_agent or self._agent_of_family(record.get("auth"), family),
            auth_digest=self._auth_digest(record.get("auth"), domain),
        )

    async def save_storage_state(
        self,
        url: str,
        storage_state: dict[str, Any],
        user_agent: str | None,
        profile: str | None = None,
        produced_by: str | None = None,
        *,
        replaces_login: bool = False,
        browser_family: BrowserFamily | None = None,
        window_replay: WindowReplay | None = None,
    ) -> WindowReplay:
        """Persist a full Playwright storage_state, split into auth/WAF sub-records, and return the window
        record the next save of the same window hands back.

        `produced_by` names the tier that captured *storage_state* (see the
        `PRODUCED_BY_*` constants). `browser_family` names the browser that ran
        with *user_agent*, and without it the agent string is classified. A
        *user_agent* that does not fit in one header line is not stored, and
        neither is a cookie Chromium or Camoufox cannot restore or an IndexedDB
        record Playwright cannot restore. An
        import or login-seed producer marks the auth entry a login. A capture that
        drops an auth cookie of a valid stored login keeps that login, unless
        `replaces_login` says a new login was completed. The saved auth entry is
        a login when `replaces_login` is set or it carries a valid stored login forward.
        Without `replaces_login` the new auth entry also keeps each origin of another
        site the replay of *window_replay* left out and *storage_state* lacks, at most
        SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS, while the valid stored auth state is still
        the one that replay read, merged in Redis as a compare and set, see
        `_saved_unless_changed`. With `replaces_login` it leaves out each origin of another
        site that *window_replay* restored and *storage_state* holds unchanged. The window
        record returned is *window_replay* with the digest of the auth state this save stored.
        """
        domain = self.registrable_domain(url)
        effective_profile = profile or settings.SESSION_DEFAULT_PROFILE
        restorable = restorable_storage_state(storage_state)
        if restorable.trimmed_databases:
            logger.warning(
                "[CookieManager] Saved the session of %s (profile=%s) without the IndexedDB records "
                "Playwright cannot restore, in %d databases",
                domain,
                effective_profile,
                restorable.trimmed_databases,
            )
        cookies = restorable.storage_state.get("cookies") or []
        restorable_cookies = [cookie for cookie in cookies if is_restorable_cookie(cookie)]
        if len(restorable_cookies) < len(cookies):
            logger.warning(
                "[CookieManager] Saved the session of %s (profile=%s) without the cookies Chromium or "
                "Camoufox cannot restore, %d cookies",
                domain,
                effective_profile,
                len(cookies) - len(restorable_cookies),
            )
        auth_state, waf_state = _split_storage_state(
            {**restorable.storage_state, "cookies": restorable_cookies}
        )
        stored_agent = user_agent if is_sendable_user_agent(user_agent) else None
        if user_agent is not None and stored_agent is None:
            logger.warning(
                "[CookieManager] Saved the session of %s (profile=%s) without its user agent: "
                "it does not fit in one header line",
                domain,
                effective_profile,
            )
        capture = _Capture(
            auth_state=auth_state,
            waf_state=waf_state,
            user_agent=stored_agent,
            family=browser_family or browser_family_of(stored_agent or ""),
            produced_by=produced_by,
            replaces_login=replaces_login,
            saved_at=time.time(),
            window_replay=window_replay or WindowReplay(),
        )
        existing = await self._load_record(domain, effective_profile)
        record, carried = self._record_with_capture(existing, capture, domain, effective_profile)
        if carried:
            record, carried = await self._saved_unless_changed(
                domain, effective_profile, capture, record, carried
            )
        else:
            await self._save_record(domain, effective_profile, record)
        if carried:
            logger.info(
                "[CookieManager] Kept %d origins of other sites the replay of %s (profile=%s) left out",
                carried,
                domain,
                effective_profile,
            )

        return replace(capture.window_replay, auth_digest=self._auth_digest(record.get("auth"), domain))

    @classmethod
    def _record_with_capture(
        cls, existing: dict[str, Any] | None, capture: _Capture, domain: str, profile: str
    ) -> tuple[dict[str, Any], int]:
        """*existing* with *capture* saved in it, and how many origins of other sites it carried over."""
        record: dict[str, Any] = dict(existing) if existing else {}
        stored_auth = record.get("auth")
        carried: list[dict[str, Any]] = []
        if capture.replaces_login or not cls._drops_valid_login(stored_auth, capture.auth_state, domain):
            if capture.replaces_login:
                origins = _without_restored_other_sites(
                    capture.auth_state["origins"], capture.window_replay, domain
                )
            else:
                carried = cls._left_out_origins(stored_auth, capture, domain)
                origins = [*capture.auth_state["origins"], *carried]
            record["auth"] = {
                "storage_state": {**capture.auth_state, "origins": origins},
                "user_agent": capture.user_agent,
                "browser_family": capture.family,
                "saved_at": capture.saved_at,
                "produced_by": capture.produced_by,
                "is_login": capture.replaces_login or cls._is_valid_login_entry(stored_auth, domain),
            }
        else:
            logger.info(
                "[CookieManager] Kept the stored login for %s (profile=%s): "
                "the capture lacks its auth cookies or its browser storage login",
                domain,
                profile,
            )
        if capture.waf_state["cookies"]:
            record["waf"] = {
                "storage_state": capture.waf_state,
                "user_agent": capture.user_agent,
                "browser_family": capture.family,
                "saved_at": capture.saved_at,
                "produced_by": capture.produced_by,
            }

        return record, len(carried)

    @classmethod
    def _auth_digest(cls, auth_entry: dict[str, Any] | None, site: str) -> str | None:
        """The `storage_state_digest` of the state of *auth_entry* while it is valid, None otherwise."""
        if not auth_entry or cls._auth_ttl_remaining_from_entry(auth_entry, site) <= 0:
            return None

        return storage_state_digest(auth_entry.get("storage_state") or {})

    @classmethod
    def _left_out_origins(
        cls, stored_auth: dict[str, Any] | None, capture: _Capture, site: str
    ) -> list[dict[str, Any]]:
        """The origins of other sites the window replay of *capture* left out and its state lacks, as
        *stored_auth* holds them, the first SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS in stored order.

        Empty unless *stored_auth* is valid and its state is still the one that replay read.
        """
        window_replay = capture.window_replay
        if (
            window_replay.auth_digest is None
            or cls._auth_digest(stored_auth, site) != window_replay.auth_digest
        ):
            return []
        captured = {origin.get("origin") for origin in capture.auth_state["origins"]}
        carried = set(window_replay.left_out) - captured
        stored_origins: list[dict[str, Any]] = (stored_auth or {}).get("storage_state", {}).get("origins", [])

        return [origin for origin in stored_origins if origin.get("origin") in carried][
            : settings.SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS
        ]

    async def _saved_unless_changed(
        self, domain: str, profile: str, capture: _Capture, record: dict[str, Any], carried: int
    ) -> tuple[dict[str, Any], int]:
        """Save *capture* merged into the stored record, and return the saved record and how many origins it
        carried over.

        *record* is the record built with *carried* origins from the record read first. In Redis each
        attempt builds it again from the one Redis holds and writes it with a new lifetime only while Redis
        still holds that one, up to SAVE_UNCHANGED_ATTEMPTS times. When every attempt finds it changed or a
        Redis call fails, the record built from the last read is saved over the stored one. Nothing is
        saved, and 0 origins returned, while `stored_sessions_allowed` refuses.
        """
        if not stored_sessions_allowed():
            return record, 0
        if not self.redis_client:
            await self._save_record(domain, profile, record)

            return record, carried
        key = self._redis_key(domain, profile)
        try:
            for _ in range(SAVE_UNCHANGED_ATTEMPTS):
                raw = await self.redis_client.get(key)
                existing = (
                    json.loads(raw, parse_constant=_refuse_non_finite_number)
                    if raw
                    else self._memory_store.get(self._memory_key(domain, profile))
                )
                record, carried = self._record_with_capture(existing, capture, domain, profile)
                serialized = json.dumps(record, allow_nan=False)
                if await self.redis_client.eval(
                    _SAVE_UNCHANGED_SCRIPT, 1, key, raw or "", serialized, settings.SESSION_AUTH_TTL_SECONDS
                ):
                    REDIS_OPS_TOTAL.labels(op="set", result="success").inc()
                    logger.info("[CookieManager] Saved session to Redis for %s", domain)

                    return record, carried
        except Exception as e:
            REDIS_OPS_TOTAL.labels(op="set", result="error").inc()
            self._handle_error("Failed to merge the session in Redis, saving it over the stored one", e)
            await self._save_record(domain, profile, record)

            return record, carried
        logger.warning(
            "[CookieManager] Saved the session of %s (profile=%s) over the stored one: it changed during "
            "each of %d attempts to merge it",
            domain,
            profile,
            SAVE_UNCHANGED_ATTEMPTS,
        )
        await self._save_record(domain, profile, record)

        return record, carried

    @classmethod
    def _is_valid_login_entry(cls, auth_entry: dict[str, Any] | None, site: str) -> bool:
        """True when *auth_entry* still authenticates and a login, an import or a login seed saved it."""
        if not auth_entry or cls._auth_ttl_remaining_from_entry(auth_entry, site) <= 0:
            return False

        return bool(auth_entry.get("is_login")) or auth_entry.get("produced_by") in _LOGIN_PRODUCERS

    async def has_valid_login(
        self,
        url: str,
        profile: str | None = None,
    ) -> bool:
        """Return whether the stored auth entry is a valid login, not a challenge solve's capture."""
        domain = self.registrable_domain(url)
        effective_profile = profile or settings.SESSION_DEFAULT_PROFILE
        record = await self._load_record(domain, effective_profile)
        if record is None:
            return False

        return self._is_valid_login_entry(record.get("auth"), domain)

    @classmethod
    def _drops_valid_login(
        cls, auth_entry: dict[str, Any] | None, auth_state: dict[str, Any], site: str
    ) -> bool:
        """True when *auth_entry* is a valid login and *auth_state* lacks one
        of its live auth cookies or one of the site's own localStorage keys or IndexedDB records."""
        if not auth_entry or cls._auth_ttl_remaining_from_entry(auth_entry, site) <= 0:
            return False
        now = time.time()
        stored_state = auth_entry.get("storage_state", {})
        required = {
            _cookie_identity(cookie)
            for cookie in stored_state.get("cookies", [])
            if not isinstance(cookie.get("expires"), int | float)
            or cookie["expires"] <= 0
            or cookie["expires"] > now
        }
        captured = {_cookie_identity(cookie) for cookie in auth_state.get("cookies", [])}
        required_keys = {entry[:3] for entry in site_storage_entries(stored_state, site)}
        captured_keys = {entry[:3] for entry in site_storage_entries(auth_state, site)}

        return not (required <= captured and required_keys <= captured_keys)

    async def slide_auth_ttl(
        self,
        url: str,
        profile: str | None = None,
    ) -> None:
        """Slide the auth TTL on a successful authenticated read."""
        domain = self.registrable_domain(url)
        effective_profile = profile or settings.SESSION_DEFAULT_PROFILE
        record = await self._load_record(domain, effective_profile)
        if record is None or "auth" not in record:
            return

        record["auth"]["saved_at"] = time.time()
        await self._save_record(domain, effective_profile, record)

    async def has_auth_state(
        self,
        url: str,
        profile: str | None = None,
    ) -> bool:
        """Return whether a login was ever captured for this domain/profile.

        Deliberately ignores the TTL: this answers "is there a session to
        validate", which is the question the read path asks before it decides
        whether an expired session is worth reporting. The auth entry counts
        when it holds a cookie, or a localStorage entry or IndexedDB record the
        site set on its own origins. A record holding only WAF clearance answers
        False, because nobody logged in to expire.
        """
        domain = self.registrable_domain(url)
        effective_profile = profile or settings.SESSION_DEFAULT_PROFILE
        record = await self._load_record(domain, effective_profile)
        if record is None:
            return False

        auth_entry: dict[str, Any] = record.get("auth") or {}

        return holds_login_state(auth_entry.get("storage_state", {}), domain)

    async def has_session_record(
        self,
        url: str,
        profile: str | None = None,
    ) -> bool:
        """Return whether anything at all is stored for this domain/profile.

        Wider than `has_auth_state`: a record holding only WAF clearance, or an
        auth entry whose jar is empty, still answers True. This is the question
        that tells a session which expired apart from one that was never
        established.
        """
        domain = self.registrable_domain(url)
        effective_profile = profile or settings.SESSION_DEFAULT_PROFILE

        return await self._load_record(domain, effective_profile) is not None

    async def get_auth_saved_at(
        self,
        url: str,
        profile: str | None = None,
    ) -> float | None:
        """Return when the auth entry was last saved or validated, or None.

        The timestamp moves on capture and on every slid TTL, so it reads as
        "last validated" to a caller. None means no auth entry is stored, or the
        stored one predates the field.
        """
        domain = self.registrable_domain(url)
        effective_profile = profile or settings.SESSION_DEFAULT_PROFILE
        record = await self._load_record(domain, effective_profile)
        if record is None or "auth" not in record:
            return None

        saved_at = record["auth"].get("saved_at")

        return saved_at if isinstance(saved_at, int | float) else None

    async def get_auth_ttl_remaining(
        self,
        url: str,
        profile: str | None = None,
    ) -> float:
        """Return seconds remaining before the stored login state stops
        authenticating, or 0 if expired/absent. See
        `_auth_ttl_remaining_from_entry` for how cookie expiry and the
        configured ceiling combine.
        """
        domain = self.registrable_domain(url)
        effective_profile = profile or settings.SESSION_DEFAULT_PROFILE
        record = await self._load_record(domain, effective_profile)
        if record is None or "auth" not in record:
            return 0.0

        return self._auth_ttl_remaining_from_entry(record["auth"], domain)

    async def save_flat_cookies(
        self,
        url: str,
        cookies: dict[str, str],
        user_agent: str,
        profile: str | None = None,
        produced_by: str | None = None,
    ) -> None:
        """Convert a flat cookie dict to Playwright storage_state format and persist."""
        playwright_cookies = [
            {
                "name": name,
                "value": value,
                "domain": f".{self.registrable_domain(url)}",
                "path": "/",
                "expires": -1,
                "httpOnly": False,
                "secure": url.startswith("https"),
                "sameSite": "Lax",
            }
            for name, value in cookies.items()
        ]
        storage_state: dict[str, Any] = {"cookies": playwright_cookies, "origins": []}
        await self.save_storage_state(url, storage_state, user_agent, profile, produced_by)

    async def save_session_data(
        self,
        url: str,
        cookies: dict[str, str],
        user_agent: str,
        _ttl_seconds: int = 7200,
        profile: str | None = None,
        produced_by: str | None = None,
    ) -> None:
        """Legacy: accept flat cookie dict and persist via save_flat_cookies."""
        await self.save_flat_cookies(url, cookies, user_agent, profile, produced_by)

    async def forget_unrestorable_indexed_db(
        self,
        url: str,
        profile: str | None,
        replayed_state: dict[str, Any],
    ) -> None:
        """Remove from the stored login each origin's IndexedDB that *replayed_state* replayed and Playwright
        could not restore, and keep its cookies and localStorage.

        In Redis the removal is a compare and set: a Lua script writes only while the key still holds the
        text it read, keeps the remaining lifetime of the key, and the removal reads again up to
        FORGET_INDEXED_DB_ATTEMPTS times. In both stores an IndexedDB saved since that replay differs from
        the one replayed and is kept.
        """
        domain = self.registrable_domain(url)
        effective_profile = profile or settings.SESSION_DEFAULT_PROFILE
        if not stored_sessions_allowed():
            return
        removed = await self._forget_in_redis(domain, effective_profile, replayed_state)
        if removed is None:
            logger.warning(
                "[CookieManager] Kept the IndexedDB of the stored session of %s (profile=%s): the session "
                "changed during each of %d attempts to remove it",
                domain,
                effective_profile,
                FORGET_INDEXED_DB_ATTEMPTS,
            )

            return
        if not removed:
            return
        logger.warning(
            "[CookieManager] Removed the IndexedDB Playwright could not restore from the stored session "
            "of %s (profile=%s), in %d origins",
            domain,
            effective_profile,
            removed,
        )

    async def _forget_in_redis(self, domain: str, profile: str, replayed_state: dict[str, Any]) -> int | None:
        """Origins that lost their IndexedDB in Redis, 0 when none did, None when the record changed on every
        attempt.

        With no Redis, no record in Redis or a failed Redis call the memory store is used instead, as
        `_load_record` does.
        """
        if not self.redis_client:
            return self._forget_in_memory(domain, profile, replayed_state)
        key = self._redis_key(domain, profile)
        try:
            for _ in range(FORGET_INDEXED_DB_ATTEMPTS):
                raw = await self.redis_client.get(key)
                if not raw:
                    return self._forget_in_memory(domain, profile, replayed_state)
                record = json.loads(raw, parse_constant=_refuse_non_finite_number)
                updated, removed = _record_without_failed_indexed_db(record, replayed_state)
                if not removed:
                    return 0
                serialized = json.dumps(updated, allow_nan=False)
                if await self.redis_client.eval(_REPLACE_UNCHANGED_SCRIPT, 1, key, raw, serialized):
                    REDIS_OPS_TOTAL.labels(op="set", result="success").inc()

                    return removed
        except Exception as e:
            REDIS_OPS_TOTAL.labels(op="set", result="error").inc()
            self._handle_error("Failed to remove the IndexedDB from Redis, falling back to memory", e)

            return self._forget_in_memory(domain, profile, replayed_state)

        return None

    def _forget_in_memory(self, domain: str, profile: str, replayed_state: dict[str, Any]) -> int:
        """Origins that lost their IndexedDB in memory, 0 for no record."""
        key = self._memory_key(domain, profile)
        loaded = self._memory_store.get(key)
        if loaded is None:
            return 0
        updated, removed = _record_without_failed_indexed_db(loaded, replayed_state)
        if removed:
            self._memory_store[key] = updated

        return removed

    async def clear_session(
        self,
        url: str,
        profile: str | None = None,
    ) -> bool:
        """Delete the stored session record for *url* + *profile*, from Redis
        and the in-memory fallback. Idempotent: returns whether a record
        existed, but deleting an absent record is not an error.
        """
        if not stored_sessions_allowed():
            return False
        domain = self.registrable_domain(url)
        effective_profile = profile or settings.SESSION_DEFAULT_PROFILE
        memory_key = self._memory_key(domain, effective_profile)
        existed = self._memory_store.pop(memory_key, None) is not None

        if self.redis_client:
            try:
                deleted = await self.redis_client.delete(self._redis_key(domain, effective_profile))
                existed = existed or bool(deleted)
                REDIS_OPS_TOTAL.labels(op="delete", result="success").inc()
            except Exception as e:
                REDIS_OPS_TOTAL.labels(op="delete", result="error").inc()
                self._handle_error("Failed to delete session from Redis", e)

        logger.info("[CookieManager] Cleared session for %s (profile=%s)", domain, effective_profile)

        return existed

    # ---------------------------------------------------------------------------
    # Internal storage helpers
    # ---------------------------------------------------------------------------
    async def _load_record(
        self,
        domain: str,
        profile: str,
    ) -> dict[str, Any] | None:
        if not stored_sessions_allowed():
            return None
        if self.redis_client:
            try:
                raw = await self.redis_client.get(self._redis_key(domain, profile))
                if raw:
                    REDIS_OPS_TOTAL.labels(op="get", result="hit").inc()
                    loaded: dict[str, Any] = json.loads(raw, parse_constant=_refuse_non_finite_number)

                    return loaded
                REDIS_OPS_TOTAL.labels(op="get", result="miss").inc()
            except Exception as e:
                REDIS_OPS_TOTAL.labels(op="get", result="error").inc()
                self._handle_error("Failed to load session from Redis", e)

        return self._memory_store.get(self._memory_key(domain, profile))

    async def _save_record(
        self,
        domain: str,
        profile: str,
        record: dict[str, Any],
    ) -> None:
        """Store *record* in Redis, or in memory without Redis.

        Raises:
            ValueError: when *record* holds a number that is not finite, which is then stored nowhere.
        """
        if not stored_sessions_allowed():
            logger.info(
                "[CookieManager] Saved no session for %s: stored sessions serve the tenant default only",
                domain,
            )

            return
        serialized = json.dumps(record, allow_nan=False)
        if self.redis_client:
            try:
                await self.redis_client.set(
                    self._redis_key(domain, profile),
                    serialized,
                    ex=settings.SESSION_AUTH_TTL_SECONDS,
                )
                REDIS_OPS_TOTAL.labels(op="set", result="success").inc()
                logger.info("[CookieManager] Saved session to Redis for %s", domain)

                return
            except Exception as e:
                REDIS_OPS_TOTAL.labels(op="set", result="error").inc()
                self._handle_error("Failed to save session to Redis, falling back to memory", e)

        self._memory_store[self._memory_key(domain, profile)] = record
        logger.info("[CookieManager] Saved session to memory for %s", domain)


cookie_manager = CookieManager()
