# Proposal

## Why

The owner decided on 2026-11-24 (decision 142) that ascend-web-hunter must keep a user logged in wherever a real site keeps its login. Today a NoVNC window and a session import save the Playwright `storage_state` with cookies and localStorage only. Playwright leaves IndexedDB out unless it is asked for, and the import drops an `indexedDB` field without an error. Firebase Authentication keeps its login in IndexedDB by default, so a user who logs in to such a site is logged out on the next read. Two tiers also replay a stored session without the user agent it was saved with, the NoVNC window and `5-crawlee_adaptive`, although a pass cookie such as Cloudflare's `cf_clearance` is valid only with that user agent.

## What Changes

- Every save of a NoVNC window, captcha or login, and the whole state read of a login window ask Playwright for IndexedDB. A database the browser cannot serialize falls back to cookies and localStorage, with a warning.
- `POST /api/v2/web/session/import` accepts `origins[].indexedDB` in Playwright's own shape, refuses a malformed one with `validation`, and stores it for the site's own origins.
- An IndexedDB record the site stored on its own origin counts as login state, in `holds_login_state` and so in the auth lifetime, the session status, the validation, the import, the rule that keeps a stored login and the NoVNC login check. The databases the Firebase JavaScript SDK keeps that hold no login, its heartbeat, installations, messaging, App Check, Remote Config and Firestore databases, do not count. The auth and WAF split keeps it in the auth entry.
- Every poll of a NoVNC login window reads the IndexedDB of the live site frames beside their localStorage, so a login that writes only IndexedDB on the same address resolves the window. The read is bounded per database and opens no tab.
- The NoVNC window and the Crawlee tier send the stored user agent. Crawlee turns its fingerprint generator off for such a read. `4b-camoufox` keeps its drawn Firefox identity (ADR-015 D1) and restores the stored cookies, localStorage and IndexedDB.
- The living "Captured session" requirement is corrected to match ADR-010 as amended on 2026-11-09: the automatic browser tiers save the WAF clearance they earn and never login state.
- The decision is recorded as `apps/ascend-web-hunter/docs/architecture/decisions/ADR-022-save-indexeddb-login-state.md`.

## Capabilities

### Modified Capabilities

- `web-search-authenticated-sessions`: the captured state, the replay, the login state rule and the import name IndexedDB, and the replay names the stored user agent.
- `web-search-structured-extraction`: a PDF a tier is served goes through its document route, whatever its address.

## Impact

- Code: `apps/ascend-web-hunter/src/reader/cloudflare/cookie_manager.py`, `src/reader/strategies/novnc_strategy.py`, `src/reader/strategies/crawlee_strategy.py`, `src/api/rest/rest_endpoints.py`.
- Tests: `tests/reader/cloudflare/test_cookie_manager_indexed_db_login.py`, `tests/reader/strategies/test_novnc_indexed_db.py`, `tests/reader/strategies/test_stored_session_replay.py`, `tests/api/rest/test_session_import.py`, the real browser checks `tests/integration/test_novnc_live_indexed_db.py` and `tests/integration/test_camoufox_stored_session_restore.py`, and the browser doubles of `tests/reader/strategies/test_novnc_login_capture.py` and `tests/reader/strategies/test_novnc_monitor.py`, which now accept the `indexed_db` keyword the real API takes.
- Documents: ADR-022 and the decisions index, `apps/ascend-web-hunter/AGENTS.md`, `apps/ascend-web-hunter/README.md`, `apps/ascend-web-hunter/docs/api-examples.md`, `apps/ascend-web-hunter/docs/configuration.md`, `apps/ascend-web-hunter/docs/architecture/arc42/08-crosscutting-concepts.md`, `apps/ascend-web-hunter/CHANGELOG.md` (one line under Added of the shared `## [0.0.16]` entry).
- No new setting, no new dependency, no container or compose change.
- The REST refusal `no_cookies_for_domain` keeps its code and status, and its detail now names IndexedDB.

## Relevant Skills

- `/python-patterns` for the store rule, the import models and the tests
- `/tdd-workflow` for the failing test that comes first
- `/security-review` for the import input and what a stored session may carry
- `/api-design` for the import contract and its refusals
- `/architecture-decision-records` for ADR-022
- `/e2e-runbooks` for the live check in the combined run
