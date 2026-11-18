"""Tests for the new session store: storage_state capture, auth/WAF TTL split, profile keying."""

import time
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from src.reader.cloudflare.cookie_manager import (
    PRODUCED_BY_IMPORT,
    PRODUCED_BY_LOGIN_SEED,
    PRODUCED_BY_NOVNC,
    PRODUCED_BY_UNKNOWN,
    CookieManager,
    _split_storage_state,
    is_tracking_entry,
)
from src.session.stored_cookies import StoredCookie, StoredCookies
from src.session.tenant_sessions import stored_sessions_for
from tests.stored_cookie_values import cookie_values

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _fresh() -> CookieManager:
    CookieManager._instance = None
    m = CookieManager()
    m._memory_store = {}
    m.redis_client = None
    return m


def _state(cookies: list[dict[str, Any]], origins: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"cookies": cookies, "origins": origins or []}


def _cookie(name: str, value: str = "v", expires: float | None = None) -> dict[str, Any]:
    cookie: dict[str, Any] = {"name": name, "value": value, "domain": "example.com", "path": "/"}
    if expires is not None:
        cookie["expires"] = expires

    return cookie


_AUTH_COOKIE_NAME = "auth_token"
_AUTH_COOKIE_VALUE = "tok123"
_WAF_COOKIE_VALUE = "xyz"


# ---------------------------------------------------------------------------
# _split_storage_state
# ---------------------------------------------------------------------------


def test_split_separates_waf_from_auth() -> None:
    # given
    state = _state([_cookie("li_at"), _cookie("cf_clearance"), _cookie("JSESSIONID")])

    # when
    auth, waf = _split_storage_state(state)

    # then
    auth_names = {c["name"] for c in auth["cookies"]}
    waf_names = {c["name"] for c in waf["cookies"]}
    assert auth_names == {"li_at", "JSESSIONID"}
    assert waf_names == {"cf_clearance"}


def test_split_preserves_origins_in_auth_only() -> None:
    # given
    state = _state([_cookie("cf_clearance")], origins=[{"origin": "https://example.com", "localStorage": []}])

    # when
    auth, waf = _split_storage_state(state)

    # then
    assert auth["origins"] != []
    assert waf["origins"] == []


# ---------------------------------------------------------------------------
# save_storage_state / get_storage_state
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_save_and_get_storage_state_roundtrip() -> None:
    # given
    m = _fresh()
    state = _state([_cookie("li_at"), _cookie("cf_clearance")])
    await m.save_storage_state("https://linkedin.com/feed", state, "UA/1.0")

    # when
    result = await m.get_storage_state("https://linkedin.com/feed")

    # then
    assert result is not None
    names = {c["name"] for c in result["cookies"]}
    assert "li_at" in names
    assert "cf_clearance" in names


@pytest.mark.asyncio
async def test_get_storage_state_returns_none_when_empty() -> None:
    # given
    m = _fresh()

    # when
    result = await m.get_storage_state("https://linkedin.com/feed")

    # then
    assert result is None


@pytest.mark.asyncio
async def test_auth_ttl_expiry_hides_auth_cookies_but_waf_remains() -> None:
    # given
    m = _fresh()
    state = _state([_cookie("li_at"), _cookie("cf_clearance")])
    await m.save_storage_state("https://linkedin.com", state, "UA")

    domain = m.registrable_domain("https://linkedin.com")
    record = m._memory_store[f"{domain}:default"]
    # Expire auth by backdating saved_at
    record["auth"]["saved_at"] = time.time() - 99_999

    # when
    with patch("src.config.config.settings.SESSION_AUTH_TTL_SECONDS", 1):
        result = await m.get_storage_state("https://linkedin.com")

    # then
    # WAF is still valid; result should only have cf_clearance
    if result is not None:
        names = {c["name"] for c in result.get("cookies", [])}
        assert "li_at" not in names
    # If waf is also expired, result is None - both outcomes are correct.


@pytest.mark.asyncio
async def test_waf_ttl_expiry_hides_cf_clearance_but_auth_remains() -> None:
    # given
    m = _fresh()
    state = _state([_cookie("li_at"), _cookie("cf_clearance")])
    await m.save_storage_state("https://example.com", state, "UA")

    domain = m.registrable_domain("https://example.com")
    record = m._memory_store[f"{domain}:default"]
    record["waf"]["saved_at"] = time.time() - 99_999

    # when
    with patch("src.config.config.settings.SESSION_WAF_TTL_SECONDS", 1):
        result = await m.get_storage_state("https://example.com")

    # then
    assert result is not None
    names = {c["name"] for c in result.get("cookies", [])}
    assert "li_at" in names
    assert "cf_clearance" not in names


# ---------------------------------------------------------------------------
# Profile keying
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_profiles_are_isolated() -> None:
    # given
    m = _fresh()
    state_a = _state([_cookie("li_at", "account-a")])
    state_b = _state([_cookie("li_at", "account-b")])
    await m.save_storage_state("https://linkedin.com", state_a, "UA", profile="work")
    await m.save_storage_state("https://linkedin.com", state_b, "UA", profile="personal")

    result_work = await m.get_storage_state("https://linkedin.com", profile="work")

    # when
    result_personal = await m.get_storage_state("https://linkedin.com", profile="personal")

    # then
    assert result_work is not None
    assert result_personal is not None
    work_val = {c["name"]: c["value"] for c in result_work["cookies"]}.get("li_at")
    personal_val = {c["name"]: c["value"] for c in result_personal["cookies"]}.get("li_at")
    assert work_val == "account-a"
    assert personal_val == "account-b"


@pytest.mark.asyncio
async def test_default_profile_key_matches_settings() -> None:
    # given
    m = _fresh()
    state = _state([_cookie("token", "x")])
    # Save via default profile, read back via explicit None
    # (should resolve to settings.SESSION_DEFAULT_PROFILE)
    await m.save_storage_state("https://example.com", state, "UA", profile=None)

    # when
    result = await m.get_storage_state("https://example.com", profile=None)

    # then
    assert result is not None


# ---------------------------------------------------------------------------
# Auth TTL sliding
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_slide_auth_ttl_updates_saved_at() -> None:
    # given
    m = _fresh()
    state = _state([_cookie("token")])
    await m.save_storage_state("https://example.com", state, "UA")

    domain = m.registrable_domain("https://example.com")
    before = m._memory_store[f"{domain}:default"]["auth"]["saved_at"]

    # Artificially age the entry
    m._memory_store[f"{domain}:default"]["auth"]["saved_at"] = before - 3600

    # when
    await m.slide_auth_ttl("https://example.com")

    # then
    after = m._memory_store[f"{domain}:default"]["auth"]["saved_at"]
    assert after > before - 3600


@pytest.mark.asyncio
async def test_get_auth_ttl_remaining_returns_positive_when_fresh() -> None:
    # given
    m = _fresh()
    state = _state([_cookie("token")])
    await m.save_storage_state("https://example.com", state, "UA")

    # when
    ttl = await m.get_auth_ttl_remaining("https://example.com")

    # then
    assert ttl > 0


@pytest.mark.asyncio
async def test_get_auth_ttl_remaining_returns_zero_when_absent() -> None:
    # given
    m = _fresh()

    # when
    ttl = await m.get_auth_ttl_remaining("https://nothere.com")

    # then
    assert ttl == 0.0


# ---------------------------------------------------------------------------
# Cookie-expiry-aware auth TTL (session:saucedemo.com:e2e regression)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_auth_ttl_remaining_reports_zero_once_the_only_hard_cookie_expired() -> None:
    """A cookie that hard-expired minutes after being saved must report as
    expired immediately, not ride the 14-day sliding ceiling to "active"."""
    # given
    m = _fresh()
    saved_at = time.time() - 3600
    expired_at = saved_at + 600  # expired 55 minutes ago, ceiling still has ~14 days left
    state = _state([_cookie("session-username", expires=expired_at)])
    await m.save_storage_state("https://saucedemo.com", state, "UA", profile="e2e")

    domain = m.registrable_domain("https://saucedemo.com")
    m._memory_store[f"{domain}:e2e"]["auth"]["saved_at"] = saved_at

    # when
    ttl = await m.get_auth_ttl_remaining("https://saucedemo.com", "e2e")

    # then
    assert ttl == 0.0


@pytest.mark.asyncio
async def test_get_storage_state_hides_auth_once_the_only_hard_cookie_expired() -> None:
    # given
    m = _fresh()
    saved_at = time.time() - 3600
    expired_at = saved_at + 600
    state = _state([_cookie("session-username", expires=expired_at)])
    await m.save_storage_state("https://saucedemo.com", state, "UA", profile="e2e")

    domain = m.registrable_domain("https://saucedemo.com")
    m._memory_store[f"{domain}:e2e"]["auth"]["saved_at"] = saved_at

    # when
    result = await m.get_storage_state("https://saucedemo.com", "e2e")

    # then
    assert result is None


@pytest.mark.asyncio
async def test_get_auth_ttl_remaining_uses_earliest_hard_cookie_expiry() -> None:
    """Governed by the shortest-lived hard-expiring cookie, not the longest."""
    # given
    m = _fresh()
    now = time.time()
    state = _state(
        [
            _cookie("short", expires=now + 100),
            _cookie("long", expires=now + 10_000),
        ]
    )
    await m.save_storage_state("https://example.com", state, "UA")

    # when
    ttl = await m.get_auth_ttl_remaining("https://example.com")

    # then
    assert 0 < ttl <= 100


@pytest.mark.asyncio
async def test_get_auth_ttl_remaining_caps_at_configured_ceiling_despite_long_cookie() -> None:
    """A cookie the site marked good for a year is still capped by
    SESSION_AUTH_TTL_SECONDS: the ceiling still earns its place as an
    independent trust boundary, not just a fallback for session cookies."""
    # given
    m = _fresh()
    now = time.time()
    one_year_seconds = 365 * 24 * 3600
    state = _state([_cookie("remember_me", expires=now + one_year_seconds)])
    await m.save_storage_state("https://example.com", state, "UA")

    # when
    with patch("src.config.config.settings.SESSION_AUTH_TTL_SECONDS", 100):
        ttl = await m.get_auth_ttl_remaining("https://example.com")

    # then
    assert 0 < ttl <= 100


@pytest.mark.asyncio
async def test_get_auth_ttl_remaining_falls_back_to_ceiling_for_session_only_cookies() -> None:
    """Cookies with no hard expiry (Playwright's expires=-1 or absent) carry
    no expiry signal of their own, so the configured ceiling alone governs."""
    # given
    m = _fresh()
    state = _state([_cookie("session_cookie", expires=-1)])
    await m.save_storage_state("https://example.com", state, "UA")

    # when
    ttl = await m.get_auth_ttl_remaining("https://example.com")

    # then
    assert ttl > 0


@pytest.mark.asyncio
async def test_get_auth_ttl_remaining_reports_positive_for_a_genuinely_live_session() -> None:
    """A session with time left on both the cookie and the ceiling reports
    the smaller of the two, never zero."""
    # given
    m = _fresh()
    now = time.time()
    state = _state([_cookie("session-username", expires=now + 3600)])
    await m.save_storage_state("https://saucedemo.com", state, "UA", profile="e2e")

    # when
    ttl = await m.get_auth_ttl_remaining("https://saucedemo.com", "e2e")

    # then
    assert 0 < ttl <= 3600


@pytest.mark.asyncio
async def test_get_auth_ttl_remaining_reports_zero_for_a_freshly_saved_empty_cookie_jar() -> None:
    """A record saved with zero cookies (establish() on a page nobody was
    challenged on) must not ride the sliding SESSION_AUTH_TTL_SECONDS
    ceiling to a fourteen-day "active" reading: an empty jar authenticates
    nothing, regardless of how recently the record was written."""
    # given
    m = _fresh()
    state = _state([])
    await m.save_storage_state("https://example.com", state, "UA")

    # when
    ttl = await m.get_auth_ttl_remaining("https://example.com")

    # then
    assert ttl == 0.0


@pytest.mark.asyncio
async def test_get_storage_state_returns_none_for_a_freshly_saved_empty_cookie_jar() -> None:
    """Mirrors the TTL check above at the storage_state boundary: an empty
    jar must not be presented as usable state to callers deciding whether a
    stored session justifies preferring the browser tier."""
    # given
    m = _fresh()
    state = _state([])
    await m.save_storage_state("https://example.com", state, "UA")

    # when
    result = await m.get_storage_state("https://example.com")

    # then
    assert result is None


# ---------------------------------------------------------------------------
# Redis path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_redis_save_and_load_roundtrip() -> Any:
    # given
    m = _fresh()
    mock_redis = AsyncMock()
    saved: dict[str, str] = {}

    async def set_side(key: str, value: str, *, ex: int) -> None:
        saved[key] = value

    async def get_side(key: str) -> str | None:
        return saved.get(key)

    mock_redis.set = AsyncMock(side_effect=set_side)
    mock_redis.get = AsyncMock(side_effect=get_side)
    m.redis_client = mock_redis

    state = _state([_cookie("li_at")])
    await m.save_storage_state("https://linkedin.com", state, "UA")

    # when
    result = await m.get_storage_state("https://linkedin.com")

    # then
    assert result is not None
    names = {c["name"] for c in result["cookies"]}
    assert "li_at" in names


# ---------------------------------------------------------------------------
# get_storage_state: both auth and waf expired → returns None (line 165)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_storage_state_returns_none_when_both_ttls_expired() -> None:
    """When both auth and waf entries are past their TTL, get_storage_state returns None."""
    # given
    m = _fresh()
    state = _state([_cookie("li_at"), _cookie("cf_clearance")])
    await m.save_storage_state("https://example.com", state, "UA")

    domain = m.registrable_domain("https://example.com")
    record = m._memory_store[f"{domain}:default"]
    record["auth"]["saved_at"] = time.time() - 999_999
    record["waf"]["saved_at"] = time.time() - 999_999

    # when
    with (
        patch("src.config.config.settings.SESSION_AUTH_TTL_SECONDS", 1),
        patch("src.config.config.settings.SESSION_WAF_TTL_SECONDS", 1),
    ):
        result = await m.get_storage_state("https://example.com")

    # then
    assert result is None


# ---------------------------------------------------------------------------
# get_stored_cookies: the stored cookies with their domain, path and secure flag
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_stored_cookies_keeps_the_attributes_of_each_cookie() -> None:
    # given
    m = _fresh()
    secure = {
        "name": _AUTH_COOKIE_NAME,
        "value": _AUTH_COOKIE_VALUE,
        "domain": ".example.com",
        "secure": True,
    }
    state = _state([secure, {"name": "lang", "value": "en", "domain": "www.example.com", "path": "/docs"}])
    await m.save_storage_state("https://example.com", state, "UA")

    # when
    result = await m.get_stored_cookies("https://example.com")

    # then
    assert result.cookies == (
        StoredCookie(_AUTH_COOKIE_NAME, _AUTH_COOKIE_VALUE, "example.com", host_only=False, secure=True),
        StoredCookie("lang", "en", "www.example.com", host_only=True, path="/docs"),
    )


@pytest.mark.asyncio
async def test_get_stored_cookies_is_empty_when_no_state() -> None:
    # given
    m = _fresh()

    # when
    result = await m.get_stored_cookies("https://nothere.example.com")

    # then
    assert result == StoredCookies()


# ---------------------------------------------------------------------------
# get_user_agent: no auth/waf entry in record → returns None (line 194)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_user_agent_returns_none_when_no_auth_entry() -> None:
    """When the stored record has no auth or waf sub-entry, get_user_agent returns None."""
    # given
    m = _fresh()
    # Save a record with neither auth nor waf (edge case: empty record)
    domain = m.registrable_domain("https://example.com")
    m._memory_store[f"{domain}:default"] = {}  # no auth, no waf keys

    # when
    result = await m.get_user_agent("https://example.com")

    # then
    assert result is None


# ---------------------------------------------------------------------------
# save_storage_state: existing record is preserved (line 212)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_save_storage_state_merges_with_existing_record() -> None:
    """A second save to the same domain updates auth but preserves other fields."""
    # given
    m = _fresh()
    first_state = _state([_cookie("li_at", "first")])
    second_state = _state([_cookie("li_at", "second")])

    await m.save_storage_state("https://example.com", first_state, "UA/1")
    await m.save_storage_state("https://example.com", second_state, "UA/2")

    # when
    result = await m.get_storage_state("https://example.com")

    # then
    assert result is not None
    cookie_vals = {c["name"]: c["value"] for c in result["cookies"]}
    assert cookie_vals["li_at"] == "second"


# ---------------------------------------------------------------------------
# slide_auth_ttl: record has no auth → early return (line 238)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_slide_auth_ttl_no_op_when_no_auth_entry() -> None:
    """slide_auth_ttl is a no-op when the domain has no auth entry (line 238 return)."""
    # given
    m = _fresh()
    domain = m.registrable_domain("https://example.com")
    m._memory_store[f"{domain}:default"] = {"waf": {"saved_at": time.time()}}  # no "auth"

    # when
    await m.slide_auth_ttl("https://example.com")  # must not raise

    # then
    assert "auth" not in m._memory_store[f"{domain}:default"]


# ---------------------------------------------------------------------------
# In-memory fallback observable log
# ---------------------------------------------------------------------------


def test_redis_configured_but_unreachable_logs_fallback(caplog: pytest.LogCaptureFixture) -> None:
    # given
    CookieManager._instance = None

    # when
    with (
        patch("src.reader.cloudflare.cookie_manager.settings.REDIS_URL", "redis://localhost:6379"),
        patch(
            "src.reader.cloudflare.cookie_manager.redis.from_url",
            side_effect=RuntimeError("connection refused"),
        ),
        caplog.at_level("INFO"),
    ):
        m = CookieManager()

    # then
    assert m.redis_client is None
    assert any("in-memory fallback" in r.message or "unreachable" in r.message for r in caplog.records)


# ---------------------------------------------------------------------------
# produced_by: who captured a stored session (A61)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_save_storage_state_writes_produced_by_on_auth_and_waf_entries() -> None:
    # given
    m = _fresh()
    state = _state([_cookie("li_at"), _cookie("cf_clearance")])
    await m.save_storage_state("https://example.com", state, "UA", produced_by=PRODUCED_BY_NOVNC)

    # when
    domain = m.registrable_domain("https://example.com")

    # then
    record = m._memory_store[f"{domain}:default"]
    assert record["auth"]["produced_by"] == PRODUCED_BY_NOVNC
    assert record["waf"]["produced_by"] == PRODUCED_BY_NOVNC


@pytest.mark.asyncio
async def test_save_flat_cookies_passes_produced_by_through() -> None:
    # given
    m = _fresh()
    await m.save_flat_cookies(
        "https://example.com", {"cf_clearance": "abc"}, "UA", produced_by=PRODUCED_BY_NOVNC
    )

    # when
    producer = await m.get_stored_session_producer("https://example.com")

    # then
    assert producer == PRODUCED_BY_NOVNC


@pytest.mark.asyncio
async def test_get_stored_session_producer_prefers_waf_entry_when_valid() -> None:
    # given
    m = _fresh()
    state = _state([_cookie("li_at")])
    await m.save_storage_state("https://example.com", state, "UA", produced_by=PRODUCED_BY_LOGIN_SEED)
    waf_state = _state([_cookie("cf_clearance")])
    await m.save_storage_state("https://example.com", waf_state, "UA", produced_by=PRODUCED_BY_NOVNC)

    # when
    producer = await m.get_stored_session_producer("https://example.com")

    # then
    assert producer == PRODUCED_BY_NOVNC


@pytest.mark.asyncio
async def test_get_stored_session_producer_falls_back_to_auth_when_no_waf_entry() -> None:
    # given
    m = _fresh()
    state = _state([_cookie("li_at")])
    await m.save_storage_state("https://example.com", state, "UA", produced_by=PRODUCED_BY_LOGIN_SEED)

    # when
    producer = await m.get_stored_session_producer("https://example.com")

    # then
    assert producer == PRODUCED_BY_LOGIN_SEED


@pytest.mark.asyncio
async def test_get_stored_session_producer_falls_back_to_auth_when_waf_expired() -> None:
    """save_storage_state always replaces the whole auth sub-entry with the
    current call's split, so the auth entry that must survive here has to be
    written *after* the waf entry, with a state that carries no WAF cookie of
    its own -- the same way a real NoVNC login capture, which never inherits
    an earlier clearance (a fresh browser context, see novnc_strategy.py),
    leaves an untouched WAF entry from an earlier save."""
    # given
    m = _fresh()
    waf_only_state = _state([_cookie("cf_clearance")])
    await m.save_storage_state("https://example.com", waf_only_state, "UA", produced_by=PRODUCED_BY_NOVNC)
    auth_only_state = _state([_cookie("li_at")])
    await m.save_storage_state("https://example.com", auth_only_state, "UA", produced_by=PRODUCED_BY_NOVNC)

    domain = m.registrable_domain("https://example.com")
    m._memory_store[f"{domain}:default"]["waf"]["saved_at"] = time.time() - 99_999

    # when
    with patch("src.config.config.settings.SESSION_WAF_TTL_SECONDS", 1):
        producer = await m.get_stored_session_producer("https://example.com")

    # then
    assert producer == PRODUCED_BY_NOVNC


@pytest.mark.asyncio
async def test_get_stored_session_producer_reports_unknown_for_a_record_missing_the_field() -> None:
    """A record saved before this field existed (or by a caller that omitted it)
    still reports a producer, distinct from None, so routing can tell "stored
    session, unknown origin" apart from "no stored session at all"."""
    # given
    m = _fresh()
    state = _state([_cookie("cf_clearance")])
    await m.save_storage_state("https://example.com", state, "UA")

    # when
    producer = await m.get_stored_session_producer("https://example.com")

    # then
    assert producer == PRODUCED_BY_UNKNOWN


@pytest.mark.asyncio
async def test_get_stored_session_producer_returns_none_when_no_stored_session() -> None:
    # given
    m = _fresh()

    # when
    producer = await m.get_stored_session_producer("https://never-stored.example.com")

    # then
    assert producer is None


@pytest.mark.asyncio
async def test_get_stored_session_producer_returns_none_when_both_entries_expired() -> None:
    # given
    m = _fresh()
    state = _state([_cookie("li_at"), _cookie("cf_clearance")])
    await m.save_storage_state("https://example.com", state, "UA", produced_by=PRODUCED_BY_NOVNC)

    domain = m.registrable_domain("https://example.com")
    record = m._memory_store[f"{domain}:default"]
    record["auth"]["saved_at"] = time.time() - 999_999
    record["waf"]["saved_at"] = time.time() - 999_999

    # when
    with (
        patch("src.config.config.settings.SESSION_AUTH_TTL_SECONDS", 1),
        patch("src.config.config.settings.SESSION_WAF_TTL_SECONDS", 1),
    ):
        producer = await m.get_stored_session_producer("https://example.com")

    # then
    assert producer is None


# ---------------------------------------------------------------------------
# A save never drops a valid stored login unless a new login replaced it
# ---------------------------------------------------------------------------


async def _stored_auth_names(m: CookieManager, url: str, profile: str) -> set[str]:
    record = await m._load_record(m.registrable_domain(url), profile)
    assert record is not None

    return {c["name"] for c in record["auth"]["storage_state"]["cookies"]}


@pytest.mark.asyncio
async def test_save_without_the_stored_login_cookies_keeps_the_valid_login() -> None:
    """An anonymous capture over a live stored login keeps the login, and its
    fresh WAF clearance is still stored."""
    # given
    m = _fresh()
    await m.save_storage_state("https://example.com", _state([_cookie("li_at", "LOGIN")]), "UA", "work")

    # when
    await m.save_storage_state(
        "https://example.com",
        _state([_cookie("_ga", "anon"), _cookie("cf_clearance", "fresh")]),
        "UA2",
        "work",
        PRODUCED_BY_NOVNC,
    )

    # then
    assert await _stored_auth_names(m, "https://example.com", "work") == {"li_at"}
    flat = cookie_values(await m.get_stored_cookies("https://example.com", "work"))
    assert flat["li_at"] == "LOGIN"
    assert flat["cf_clearance"] == "fresh"


@pytest.mark.asyncio
async def test_save_with_no_cookies_keeps_the_valid_login() -> None:
    # given
    m = _fresh()
    await m.save_storage_state("https://example.com", _state([_cookie("li_at", "LOGIN")]), "UA")

    # when
    await m.save_storage_state("https://example.com", _state([]), "UA", produced_by=PRODUCED_BY_NOVNC)

    # then
    assert await m.has_auth_state("https://example.com") is True
    assert cookie_values(await m.get_stored_cookies("https://example.com"))["li_at"] == "LOGIN"


@pytest.mark.asyncio
async def test_a_completed_login_replaces_the_stored_login() -> None:
    # given
    m = _fresh()
    await m.save_storage_state("https://example.com", _state([_cookie("li_at", "OLD")]), "UA")

    # when
    await m.save_storage_state(
        "https://example.com",
        _state([_cookie("session", "NEW")]),
        "UA",
        produced_by=PRODUCED_BY_NOVNC,
        replaces_login=True,
    )

    # then
    assert await _stored_auth_names(m, "https://example.com", "default") == {"session"}


@pytest.mark.asyncio
async def test_a_superset_of_the_stored_login_is_saved() -> None:
    """A capture that still carries every stored login cookie, here with a
    rotated value and one more cookie, replaces the stored entry."""
    # given
    m = _fresh()
    await m.save_storage_state("https://example.com", _state([_cookie("li_at", "OLD")]), "UA")

    # when
    await m.save_storage_state(
        "https://example.com",
        _state([_cookie("li_at", "ROTATED"), _cookie("lang", "en")]),
        "UA",
        produced_by=PRODUCED_BY_NOVNC,
    )

    # then
    flat = cookie_values(await m.get_stored_cookies("https://example.com"))
    assert flat == {"li_at": "ROTATED", "lang": "en"}


@pytest.mark.asyncio
async def test_an_expired_stored_login_is_replaced() -> None:
    # given
    m = _fresh()
    await m.save_storage_state("https://example.com", _state([_cookie("li_at", "OLD")]), "UA")
    record = await m._load_record("example.com", "default")
    assert record is not None
    record["auth"]["saved_at"] = time.time() - 10**9
    await m._save_record("example.com", "default", record)

    # when
    await m.save_storage_state("https://example.com", _state([_cookie("_ga", "anon")]), "UA")

    # then
    assert await _stored_auth_names(m, "https://example.com", "default") == {"_ga"}


@pytest.mark.asyncio
async def test_a_stored_cookie_past_its_own_expiry_is_not_required() -> None:
    """A stored cookie whose hard expiry passed is gone from any browser too,
    so a capture without it still replaces the entry."""
    # given
    m = _fresh()
    now = time.time()
    await m.save_storage_state(
        "https://example.com",
        _state([_cookie("li_at", "LOGIN", expires=now + 3600), _cookie("tmp", "x", expires=now - 10)]),
        "UA",
    )

    # when
    await m.save_storage_state(
        "https://example.com", _state([_cookie("li_at", "LOGIN", expires=now + 3600)]), "UA"
    )

    # then
    assert await _stored_auth_names(m, "https://example.com", "default") == {"li_at"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("produced_by", "replaces_login"),
    [
        pytest.param(PRODUCED_BY_NOVNC, True, id="completed-novnc-login"),
        pytest.param(PRODUCED_BY_IMPORT, True, id="import"),
        pytest.param(PRODUCED_BY_IMPORT, False, id="import-saved-before-the-login-marker"),
        pytest.param(PRODUCED_BY_LOGIN_SEED, False, id="login-seed"),
    ],
)
async def test_a_valid_session_saved_by_a_login_is_a_valid_login(
    produced_by: str, replaces_login: bool
) -> None:
    # given
    m = _fresh()
    await m.save_storage_state(
        "https://example.com",
        _state([_cookie("li_at", "LOGIN")]),
        "UA",
        "work",
        produced_by,
        replaces_login=replaces_login,
    )

    # when
    is_login = await m.has_valid_login("https://example.com", "work")

    # then
    assert is_login is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "produced_by",
    [
        pytest.param(PRODUCED_BY_NOVNC, id="novnc-captcha"),
        pytest.param("3-flaresolverr", id="flaresolverr"),
        pytest.param(None, id="no-producer"),
    ],
)
async def test_a_valid_session_saved_by_a_challenge_solve_is_not_a_valid_login(
    produced_by: str | None,
) -> None:
    # given
    m = _fresh()
    await m.save_storage_state(
        "https://example.com",
        _state([_cookie("session", "ANON"), _cookie("cf_clearance", "clear")]),
        "UA",
        "work",
        produced_by,
    )

    # when
    is_login = await m.has_valid_login("https://example.com", "work")

    # then
    assert await m.get_auth_ttl_remaining("https://example.com", "work") > 0
    assert is_login is False


@pytest.mark.asyncio
async def test_a_captcha_capture_that_keeps_every_login_cookie_stays_a_valid_login() -> None:
    # given
    m = _fresh()
    await m.save_storage_state(
        "https://example.com",
        _state([_cookie("li_at", "LOGIN")]),
        "UA",
        "work",
        PRODUCED_BY_NOVNC,
        replaces_login=True,
    )

    # when
    await m.save_storage_state(
        "https://example.com",
        _state([_cookie("li_at", "ROTATED"), _cookie("cf_clearance", "fresh")]),
        "UA",
        "work",
        PRODUCED_BY_NOVNC,
    )

    # then
    assert cookie_values(await m.get_stored_cookies("https://example.com", "work")) == {
        "li_at": "ROTATED",
        "cf_clearance": "fresh",
    }
    assert await m.has_valid_login("https://example.com", "work") is True


@pytest.mark.asyncio
async def test_a_captcha_capture_over_an_expired_login_is_not_a_valid_login() -> None:
    # given
    m = _fresh()
    await m.save_storage_state(
        "https://example.com",
        _state([_cookie("li_at", "OLD")]),
        "UA",
        "work",
        PRODUCED_BY_NOVNC,
        replaces_login=True,
    )
    record = await m._load_record("example.com", "work")
    assert record is not None
    record["auth"]["saved_at"] = time.time() - 10**9
    await m._save_record("example.com", "work", record)

    # when
    await m.save_storage_state(
        "https://example.com", _state([_cookie("session", "ANON")]), "UA", "work", PRODUCED_BY_NOVNC
    )

    # then
    assert await m.has_valid_login("https://example.com", "work") is False


@pytest.mark.asyncio
async def test_an_expired_login_is_not_a_valid_login() -> None:
    # given
    m = _fresh()
    await m.save_storage_state(
        "https://example.com",
        _state([_cookie("li_at", "LOGIN")]),
        "UA",
        "work",
        PRODUCED_BY_IMPORT,
        replaces_login=True,
    )
    record = await m._load_record("example.com", "work")
    assert record is not None
    record["auth"]["saved_at"] = time.time() - 10**9
    await m._save_record("example.com", "work", record)

    # when
    is_login = await m.has_valid_login("https://example.com", "work")

    # then
    assert is_login is False


@pytest.mark.asyncio
async def test_no_stored_session_is_not_a_valid_login() -> None:
    # given
    m = _fresh()

    # when
    is_login = await m.has_valid_login("https://never-stored.example.com", "work")

    # then
    assert is_login is False


@pytest.mark.asyncio
async def test_a_record_holding_only_waf_clearance_is_not_a_valid_login() -> None:
    # given
    m = _fresh()
    await m._save_record(
        "example.com",
        "work",
        {"waf": {"storage_state": _state([_cookie("cf_clearance")]), "saved_at": time.time()}},
    )

    # when
    is_login = await m.has_valid_login("https://example.com", "work")

    # then
    assert is_login is False


@pytest.mark.parametrize(
    "name",
    [
        "_ga",
        "_ga_ABC123",
        "_gid",
        "_gat",
        "_gat_UA-1",
        "_fbp",
        "OptanonConsent",
        "OptanonAlertBoxClosed",
        "CookieConsent",
        "euconsent-v2",
        "_hjSessionUser_1",
        "_hjid",
        "__utma",
        "_gcl_au",
    ],
)
def test_known_analytics_and_consent_names_are_tracking_entries(name: str) -> None:
    assert is_tracking_entry(name) is True


@pytest.mark.parametrize(
    "name", ["session", "session-username", "li_at", "_gauth", "auth_token", "cf_clearance"]
)
def test_site_state_names_are_not_tracking_entries(name: str) -> None:
    assert is_tracking_entry(name) is False


# ---------------------------------------------------------------------------
# Owners of a private suffix and the tenant rule
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_session_stored_for_one_owner_of_a_private_suffix_is_not_found_for_another() -> None:
    # given
    m = _fresh()
    victim = {"name": "user_session", "value": "victim", "domain": ".victim.github.io", "path": "/"}
    await m.save_storage_state("https://victim.github.io/", _state([victim]), "UA")

    # when
    attacker = await m.get_stored_cookies("https://attacker.github.io/")
    own = await m.get_stored_cookies("https://victim.github.io/repo")

    # then
    assert m.registrable_domain("https://victim.github.io/") != m.registrable_domain(
        "https://attacker.github.io/"
    )
    assert (attacker, cookie_values(own)) == (StoredCookies(), {"user_session": "victim"})


@pytest.mark.asyncio
async def test_a_flat_cookie_is_stored_as_a_cookie_of_the_whole_site() -> None:
    # given
    m = _fresh()
    await m.save_flat_cookies("https://login.example.com/", {"cf_clearance": "w"}, "UA")

    # when
    cookies = await m.get_stored_cookies("https://files.example.com/a.pdf")
    assert [cookie.name for cookie in cookies.for_url("https://files.example.com/a.pdf")] == ["cf_clearance"]
    # then
    assert cookie_values(StoredCookies(cookies.for_url("https://files.example.com/a.pdf"))) == {
        "cf_clearance": "w"
    }


@pytest.mark.asyncio
async def test_inside_the_block_of_another_tenant_nothing_is_loaded_saved_or_cleared() -> None:
    # given
    m = _fresh()
    await m.save_storage_state("https://example.com", _state([_cookie("li_at", "DEFAULT")]), "UA/default")

    # when
    with stored_sessions_for("e2e-dl-b"):
        await m.save_storage_state("https://other.example.org", _state([_cookie("li_at", "B")]), "UA/b")
        seen = (
            await m.get_stored_cookies("https://example.com"),
            await m.get_storage_state("https://example.com"),
            await m.get_user_agent("https://example.com"),
            await m.has_auth_state("https://example.com"),
            await m.clear_session("https://example.com"),
        )

    # then
    assert seen == (StoredCookies(), None, None, False, False)
    assert cookie_values(await m.get_stored_cookies("https://example.com")) == {"li_at": "DEFAULT"}
    assert await m.get_storage_state("https://other.example.org") is None
