## Context

The store is `apps/ascend-web-hunter/src/reader/cloudflare/cookie_manager.py`. It splits a captured `storage_state` into an auth entry (cookies that are not WAF clearance, plus every `origins` entry) and a WAF entry (clearance cookies only), and decides login state with `holds_login_state`: a cookie, or a localStorage entry the site set on its own origin that is not a known analytics or consent key. The NoVNC window (`src/reader/strategies/novnc_strategy.py`) saved `context.storage_state()` and judged a login by the site's cookies and localStorage. The import (`src/api/rest/rest_endpoints.py`) modelled `origins[]` with `origin` and `localStorage` and ignored other fields.

Facts read in the installed pinned packages on 2026-11-26: `playwright==1.60.0` and `patchright==1.60.0` take `storage_state(indexed_db=True)` and restore `origins[].indexedDB` on `new_context(storage_state=...)`. `camoufox==0.5.8` and `crawlee==1.3.1` both end in Playwright's `new_context`. Crawlee's default fingerprint generator replaces the user agent and the `User-Agent` header of every context it makes. ADR-022 quotes the Playwright documentation and names the files.

## Goals / Non-Goals

Goals: a login kept in IndexedDB is captured, imported, counted and restored, and every tier that replays a stored session sends the stored user agent, with the one recorded exception of `4b-camoufox`.

Non-goals: session storage (Playwright has no API to persist it), the origin private file system, passkeys, a size bound on stored state, and a change to the Camoufox identity.

## Decisions

### D1: The capture

Both saves of a NoVNC window and the whole state read of a login window call one helper, `_whole_storage_state`, which reads `storage_state(indexed_db=True)` and, on a Patchright error that is not a browser gone error, reads `storage_state()` again with a warning and reports that it fell back. A login window whose new login entry is only in IndexedDB then saves without replacing the stored login and keeps polling, because the fallback save does not hold that entry. The poll keeps the IndexedDB of the site's origins beside the localStorage it reads from live frames, and the login check counts both.

Every poll reads the IndexedDB of the live site frames in the same script that reads their localStorage, `_READ_FRAME_STORAGE`, so a login that writes only IndexedDB on the same address is seen at the next poll. Each frame read is cut off after `NOVNC_COOKIE_SYNC_POLL_SECONDS` and the poll keeps the storage it last read. The script opens a database with an upgrade handler that aborts, so a database deleted between listing and reading is skipped and never created again. The login entries of a poll are built in a worker thread with `asyncio.to_thread`, off the event loop. The whole read stays once per main-frame address, because it opens a helper tab and the spec allows none while a window waits. The cost is bounded by one frame per origin per poll, by skipping the Firebase databases of D3 that hold no login, by not reading a database of more than `_LIVE_INDEXED_DB_MAX_RECORDS` (500) records, counted first with `count()`, and by dropping a database whose records pass `_LIVE_INDEXED_DB_MAX_CHARS` (262144) characters of JSON. A database dropped for its size is judged as the last whole read left it (`_merged_live_databases`). The live read marks a key or value that is not plain JSON as `true` under `keyEncoded` or `valueEncoded`, and `_comparable_databases` marks a whole read the same way, so both reads of one record compare equal. A real Chromium checks the script in `tests/integration/test_novnc_live_indexed_db.py`.

One live read of an origin also has one budget over all its databases, read one after the other: at most `_LIVE_INDEXED_DB_READ_BUDGET_CHARS` (1048576) characters with the names of databases and stores and the key paths counted, at most `_LIVE_INDEXED_DB_MAX_DATABASES` (64) databases, a database of more than `_LIVE_INDEXED_DB_MAX_STORES` (64) stores or with a store name above `_LIVE_INDEXED_DB_MAX_NAME_CHARS` (256) characters left out, and a database name above 256 characters skipped. The read stops at the first database that does not fit in what is left. A read that stopped or skipped anything answers `indexedDBComplete` false, and `_merged_live_databases(..., complete=False)` then keeps every database it did not reach as last read. A frame read that outlasts the poll interval is left running in `_FlowProgress.pending_reads`, and its origin is not read again until it ends. `_retrieve_outcome` takes a late failure.

### D2: The import

New Pydantic models mirror the protocol shape: database `name`, `version`, `stores`, store `name`, `autoIncrement`, `records`, `indexes` and the optional `keyPath` and `keyPathArray`, record `key`, `keyEncoded`, `value` and `valueEncoded`, index `name`, `multiEntry`, `unique` and the optional key paths. Every model forbids unknown fields, the origin and localStorage models included, so a misspelt `indexedDb` is refused instead of dropped. The models refuse what the installed `playwright==1.60.0` cannot restore: a `version` below 1, because the restore calls `indexedDB.open(name, version)`, and an explicit null in `keyPath`, `keyPathArray`, `keyEncoded` or `valueEncoded`, which the protocol marks optional and accepts only when left out. A record with neither `value` nor `valueEncoded` is accepted in a store with no key path, because Playwright's own capture writes it for a falsy value. An origin is stored through `PlaywrightOrigin.to_storage_state`, which writes the IndexedDB fields the import carried and no others.

The models also refuse, by fixed rules in `src/api/rest/rest_endpoints.py` and `src/session/indexed_db_shape.py` and never by a trial restore: an `origin` that is not exactly `scheme://host[:port]` with scheme http or https, a `version` above 9007199254740991, repeated database, store or index names, a key in a store with a key path, a record without a key in a store with no key path and no `autoIncrement`, a plain `value` without a valid key at the key path of a store with no `autoIncrement`, two records of one store with one key, a `key` that is not a number, a string or an array of those, an invalid key path, `autoIncrement` with an empty key path or with `keyPathArray`, `multiEntry` with an index `keyPathArray`, and a `keyEncoded` or `valueEncoded` outside the format of Playwright's utility script serializer, which `parseEvaluationResultValue` reads. `protocol.yml` types both encoded fields only as `json`, so the serializer is the source of the shape. The one record Playwright's capture writes that is now refused is a falsy key in a store with no key path and no `autoIncrement`, which its own restore fails on.

The record rules live in one function, `unrestorable_records` in `src/session/indexed_db_shape.py`, which the store model calls and every save calls (D7). It walks the records in the order Playwright adds them and also refuses a record with neither `value` nor `valueEncoded` in a store with a key path, and a record whose plain `value` holds a key of a unique index that a record before it already holds, each item of an array counting once for a `multiEntry` index. A key that only a `valueEncoded` holds, the in-line key of an `autoIncrement` store and a regular expression pattern are not read. D8 covers them.

### D3: The login state rule

`site_indexed_db_entries` names each record of a site origin by its database, store and key, the key read from the value by the store's key path when the store keeps keys in line. `site_storage_entries` joins it to `site_local_storage_entries`, and `holds_login_state` and `_drops_valid_login` read that join. `is_login_state_database` leaves out the databases the Firebase JavaScript SDK keeps that hold no login, each name read in the SDK source and quoted in ADR-022: `firebase-heartbeat-database`, `firebase-installations-database`, `firebase-messaging-database`, `fcm_token_details_db`, `fcm_vapid_details_db`, `firebase-app-check-database`, `firebase_remote_config`, `validate-browser-context-for-indexeddb-analytics-module` and every name starting with `firestore/`. They are still saved and restored. The analytics and consent list of cookies and localStorage keys is not applied to IndexedDB.

### D4: The user agent

The stored login and the stored WAF clearance each keep the browser family, `chromium` or `firefox`, next to their user agent, and `cookie_manager.get_replay` takes the family of the asking tier and hands out only an agent of that family. While the WAF clearance is valid its agent wins over the agent of the login, because `cf_clearance` is bound to the agent that earned it. A record saved before the family was stored, and an imported session, count as `firefox` when the agent names `Firefox/` and not `Chrome/`, and as `chromium` otherwise. The fast tiers, the crawl fetches and the direct step of a download impersonate Chrome and ask as `chromium`. The NoVNC window sets `user_agent` from the replay when one is stored. The Crawlee tier does the same and, for such a read, sets `fingerprint_generator=None` and `extra_http_headers={}`, so neither Crawlee's injector nor its header generator replaces the header.

### D5: The user agent fits in one header line

`is_sendable_user_agent` in `cookie_manager.py` is the one rule: printable ASCII 0x20 to 0x7E, 1 to `USER_AGENT_MAX_CHARS` (512) characters, no space at either end. `save_storage_state` stores an agent that breaks it as no agent, and the replay never hands one out, which also covers records saved before the rule. The import model refuses such an agent with `validation`, and one that names neither `Chrome/` nor `Firefox/` (`is_browser_user_agent`). A browser tier stores with its clearance the agent it set on its context, carried by `TierContext` from the tier to `render_and_judge`, and reads `navigator.userAgent` only when it set none.

### D6: One replay reads one record

`cookie_manager.get_replay(url, profile, family=...)` loads the record once and returns `StoredReplay`, the storage state and the agent, with the WAF cookies of the other family left out together with their agent. Every tier, the crawl fetches and both download steps use it, and `get_stored_cookies` and `get_user_agent` are removed. `get_storage_state` stays for the two checks that only ask whether a session is stored.

### D7: Every save keeps only what Playwright restores

`save_storage_state` passes every capture through `restorable_storage_state`, which calls `unrestorable_records` per store and leaves out the records it refuses, keeping the rest and never a whole database, because a capture of a real browser always holds valid database and store shapes. One warning line names the site, the profile and the number of databases that lost a record. A real Chromium capture of the keys `0`, `""` and `login` in `tests/integration/test_capture_restorable_indexed_db.py` writes no key for the first two, fails Playwright's own restore, and restores after the save with the `login` record alone.

### D8: A replay goes on without an IndexedDB Playwright cannot restore

Every tier that replays a stored session makes its context through `new_replay_context` in `src/session/replay_context.py`: `4-playwright_stealth`, `4a-patchright`, `4b-camoufox`, the NoVNC window and the browser download step. Crawlee makes its context inside the library, so its pre-navigation hook restores the replay with `set_storage_state` through `restore_replay`, the same helper. On a Playwright or Patchright error that holds `Unable to restore IndexedDB`, the helper restores once more with `without_indexed_db`, the same cookies and localStorage, and logs one warning with the site and the error type name. Any other error, and a second failure, is raised.

## Risks / Trade-offs

- A change only inside a database above the live bounds is seen at the next address change.
- A page whose database list holds a name of 10 MB keeps Chromium's own `indexedDB.databases()` busy for about 9 seconds, measured, so its origin is read at most once in that time.
- No size bound, by the existing import requirement. A large IndexedDB makes a large Redis record.
- A Chromium clearance still fails in `4b-camoufox`, by ADR-015 D1.
- A replay that falls back to D8 reads without any of its stored IndexedDB, so a login kept only there is not sent on that read.
- A falsy value in a store with no key path is restored as `undefined`, because Playwright's capture does not write it. No save can bring it back.

## Migration Plan

None. Records saved before the change hold no IndexedDB and stay valid. The change ships in the shared ascend-web-hunter `0.0.16` entry.

## Open Questions

1. Answered on 2026-11-26: this change is build group 2 (ascend-web-hunter), position 13, and ships in the shared `0.0.16` release with `add-file-download`, `scale-web-hunter-across-containers` and `separate-automatic-browsers-from-novnc-display`.
2. Answered on 2026-11-26: `4b-camoufox` keeps its drawn Firefox identity as ADR-015 D1 decides. A pass cookie earned in Chromium is bound to Chromium's user agent and connection fingerprint, so forcing that agent onto a Firefox fingerprint would break the coherence Camoufox exists for and still not make the pass valid. The tier still restores the stored cookies, localStorage and IndexedDB, checked in a real Camoufox by `apps/ascend-web-hunter/tests/integration/test_camoufox_stored_session_restore.py` and in the unit suite by `tests/reader/strategies/test_stored_session_replay.py`.
