# ADR-022: Save the IndexedDB of a site with its login

## Status

Accepted, 2026-11-26. Change `save-indexeddb-login-state` (owner decision 142 of 2026-11-24: the service keeps a user
logged in wherever a real site keeps its login).

## Context

After a NoVNC window, `src/reader/strategies/novnc_strategy.py` saved `context.storage_state()`, and a session import
saved the `cookies` and the `localStorage` of each `origins` entry. Playwright leaves IndexedDB out of that snapshot
unless it is asked for, and the import model dropped an `indexedDB` field without an error. Firebase Authentication
keeps its login in IndexedDB by default (database `firebaseLocalStorageDb`, store `firebaseLocalStorage`), so a user who
logged in to such a site in a NoVNC window was logged out again on the next read.

The Playwright Python documentation of `BrowserContext.storage_state`, read on 2026-11-26 at
`https://playwright.dev/python/docs/api/class-browsercontext`, says of the option `indexed_db` (added in 1.51): "Set to
true to include IndexedDB in the storage state snapshot. If your application uses IndexedDB to store authentication
tokens, like Firebase Authentication, enable this." The authentication guide at `https://playwright.dev/python/docs/auth`
adds: "IndexedDB is not included in the snapshot by default."

What the pinned versions do, read in the installed packages:

- `playwright==1.60.0` and `patchright==1.60.0` both have `storage_state(path=None, indexed_db=None)` with the same
  docstring, and both driver bundles (`driver/package/lib/coreBundle.js`) restore `originState.indexedDB` of every
  origin when a context starts from a stored state, after deleting the databases that origin already had, and fail
  with "Unable to restore IndexedDB" when they cannot. Collecting it fails with "Unable to serialize IndexedDB". The
  protocol shape is `origins[].indexedDB[]` with `name`, `version` and `stores[]`, each store with `name`,
  `autoIncrement`, an optional `keyPath` or `keyPathArray`, `records[]` (`key` or `keyEncoded` only when the store has
  no key path, and `value` or `valueEncoded`, each left out when it is falsy) and `indexes[]`.
- `camoufox==0.5.8` builds its context with `AsyncNewContext`, which calls Playwright's Firefox `new_context`, so the
  stored IndexedDB is restored there too.
- `crawlee==1.3.1` passes `browser_new_context_options` to `new_context`, so the stored IndexedDB is restored. Its
  default fingerprint generator, though, draws a fingerprint for every context, and the injector of that fingerprint
  sets both the context user agent and a `User-Agent` request header. The stored user agent never reached the site.
- The NoVNC window started from the stored session but set no user agent, so it sent the one of its own Chromium.

A pass cookie such as Cloudflare's `cf_clearance` is valid only with the user agent that earned it (ADR-002).

The Firebase JavaScript SDK keeps more IndexedDB databases than its login. Read on 2026-11-26 in
`https://github.com/firebase/firebase-js-sdk` at commit `6e8b0eb9e64365fb7c4b44359949a83f865c41c4` of `main`, fetched
with curl. Every source file outside the tests that opens or deletes a database was found by a search for
`indexedDB.open`, `openDB(` and `deleteDB(` over the packages:

- `packages/auth/src/platform_browser/persistence/indexed_db.ts` line 45: `export const DB_NAME =
  'firebaseLocalStorageDb';`, line 47: `const DB_OBJECTSTORE_NAME = 'firebaseLocalStorage';`, line 48: `const
  DB_DATA_KEYPATH = 'fbase_key';`. This is the login.
- `packages/app/src/indexeddb.ts` line 25: `const DB_NAME = 'firebase-heartbeat-database';`. Dates the app was used.
- `packages/installations/src/helpers/idb-manager.ts` line 24: `const DATABASE_NAME =
  'firebase-installations-database';`. The installation identifier of the app on that browser.
- `packages/messaging/src/internals/idb-manager.ts` line 26: `export const DATABASE_NAME =
  'firebase-messaging-database';`. The push message token.
- `packages/messaging/src/helpers/migrate-old-database.ts` line 62: `const OLD_DB_NAME = 'fcm_token_details_db';` and
  line 168: `await deleteDB('fcm_vapid_details_db');`. The push token databases of older SDK versions.
- `packages/app-check/src/indexeddb.ts` line 21: `const DB_NAME = 'firebase-app-check-database';`. A token that proves
  the app is genuine, not who the user is.
- `packages/remote-config/src/storage/storage.ts` line 46: `const DB_NAME = 'firebase_remote_config';`. Settings the
  app reads.
- `packages/util/src/environment.ts` lines 210 and 211: `const DB_CHECK_NAME =
  'validate-browser-context-for-indexeddb-analytics-module';`. A probe database with no store.
- `packages/firestore/src/local/indexeddb_persistence.ts` line 1133: `return 'firestore/' + persistenceKey + '/' +
  database + '/';` and line 231: `this.dbName = persistenceKey + MAIN_DATABASE;`, with `MAIN_DATABASE = 'main'` on
  line 117. The offline cache of Firestore documents, named per app and project.

## Decision

### D1, every capture of a NoVNC window reads IndexedDB

The save of a solved captcha and of a resolved login reads `context.storage_state(indexed_db=True)`. The whole state a
login window reads once per main frame address is read the same way.

Every poll of a login window also reads the IndexedDB of each live frame on the site, the same way it reads their
localStorage, so a login that writes only IndexedDB and never changes the address resolves the window at the next
poll, a sign in inside a frame or a popup included. A whole read still happens only once per main frame address,
because it opens a helper tab for an origin no page shows, and the spec allows no extra tab while a window waits. The
cost of the live read is bounded four ways. It reads one frame per origin each poll. It skips the Firebase databases
of D3 that hold no login, the Firestore cache among them. A database of more than 500 records (`_LIVE_INDEXED_DB_MAX_RECORDS`)
is counted with `count()` and never read, and one whose records pass 262144 characters of JSON
(`_LIVE_INDEXED_DB_MAX_CHARS`) is dropped from the answer. Such a database is judged as the last whole read left it, so
a change only inside it is seen at the next address change. The live read marks a key or value that is not plain JSON
as encoded instead of copying Playwright's encoding, and the login check marks the encoded parts of a whole read the
same way, so the two reads of one record compare equal. Each frame read is cut off after
`NOVNC_COOKIE_SYNC_POLL_SECONDS`, and the poll then keeps the storage it last read. The script opens each database
with an upgrade handler that aborts the upgrade, so a database the site deleted between listing and reading is skipped
and never created again. The login entries of a poll are built off the event loop with `asyncio.to_thread`.

The state the window saves is always a whole read. When the browser cannot serialize the IndexedDB, the window logs a
warning and reads cookies and localStorage only, so an unreadable database never loses a login that worked before. A
login window whose new login entry is only in IndexedDB then saves without replacing the stored login, does not
resolve, and polls on, because the fallback save does not hold that entry. A login the fallback still holds in a
cookie or a localStorage entry resolves as before. A browser gone error is raised as before and is not tried again. The clearance an automatic browser tier saves stays its WAF cookies only (ADR-010,
amendment of 2026-11-09), so it gains no IndexedDB.

### D2, the import keeps IndexedDB in Playwright's own shape

`POST /api/v2/web/session/import` accepts `origins[].indexedDB` in the protocol shape above. The fields Playwright
needs to restore a database are required, an unknown field is refused with `validation`, the origin and localStorage
fields included, so a misspelt `indexedDb` is refused instead of dropped, and an optional field is stored only when the
import carried it, so the stored state is exactly what Playwright restores.

The import also refuses what the installed `playwright==1.60.0` cannot restore, read in
`driver/package/protocol.yml` and `driver/package/lib/coreBundle.js`:

- A `version` below 1. The protocol types it as an integer, and the restore calls `indexedDB.open(name, version)`,
  which throws a `TypeError` for 0 or a negative number.
- An explicit null in `keyPath`, `keyPathArray`, `keyEncoded` or `valueEncoded`. The protocol marks them optional,
  which accepts a field only when it is left out, so the driver refuses a null key path. A null encoded key would
  restore as a null key, which `objectStore.add` refuses.

Everything Playwright's own capture writes is accepted. It writes no `value` and no `valueEncoded` for a falsy value
(`0`, `false`, an empty string or `null`), and no `key` and no `keyEncoded` for a falsy key, so a record may carry
neither, as a NoVNC capture stores it.

### D3, an IndexedDB record of the site is login state

A record the site stored on its own origin counts as login state, as a cookie or a localStorage entry of the site does.
One rule decides it everywhere: `holds_login_state` in `src/reader/cloudflare/cookie_manager.py`, read by the auth
lifetime, `has_auth_state`, the session status, `validate`, the import, the rule that keeps a valid stored login when
a capture lacks part of it, and the NoVNC check that a login changed something since the login wall. A record is named
by its database, its store and its key. The key is `key` or `keyEncoded`, or, for a store that keeps its keys in the
value as Firebase does, the value at the store's `keyPath` or `keyPathArray`.

The databases of the Firebase JavaScript SDK that hold no login do not count: `firebase-heartbeat-database`,
`firebase-installations-database`, `firebase-messaging-database`, `fcm_token_details_db`, `fcm_vapid_details_db`,
`firebase-app-check-database`, `firebase_remote_config`, `validate-browser-context-for-indexeddb-analytics-module`, and
every database whose name starts with `firestore/`. Each name is quoted from the SDK source in the context above, and
no other name is excluded. They are still saved and restored with the login, they only do not make a login.
`firebaseLocalStorageDb` counts. The analytics and consent list of cookies and localStorage keys is not applied to
IndexedDB, because no name in it is a database name.

### D4, the auth and WAF split keeps IndexedDB in the auth entry

The auth entry holds the `origins` as captured, IndexedDB included. The WAF entry holds cookies only, and the merge
returns the auth `origins` unchanged.

### D5, no size bound

The stored state has no size bound for cookies and localStorage, and the import requirement says the endpoint shall
not refuse a storage state for its size. IndexedDB follows the same rule and adds no bound.

### D6, a replayed session carries the stored user agent of the same browser family

Every tier that replays a stored session sends the user agent a browser of the same browser family saved with it: the fast tiers through
`fetch_with_curl_cffi`, the crawl probe and the robots.txt fetch, the direct step of a download, `4-playwright_stealth`,
`4a-patchright`, the browser download step and, from this change, the NoVNC window and `5-crawlee_adaptive`. For a read
with a stored user agent the Crawlee tier turns its fingerprint generator off, sets `user_agent` and an empty
`extra_http_headers`, because both the fingerprint injector and Crawlee's header generator would replace the
`User-Agent` header otherwise. A read without a stored session keeps the drawn fingerprint.

The stored login and the stored WAF clearance each keep the browser family, `chromium` or `firefox`, next to their user
agent. `cookie_manager.get_user_agent` takes the family of the asking tier and hands out only an agent of that family,
so the Firefox agent of a clearance `4b-camoufox` earned never reaches a Chromium tier. While the WAF clearance is
valid its agent wins over the agent of the login, because `cf_clearance` is bound to the agent that earned it. A record
saved before the family was stored, and an imported session, count as `firefox` when the agent names `Firefox/` and not
`Chrome/`, and as `chromium` otherwise. The fast tiers, the crawl fetches and the direct step of a download impersonate
Chrome and ask as `chromium`.

`4b-camoufox` stays the one exception of ADR-015 D1 and never takes an injected user agent. A pass cookie earned in
Chromium is bound to Chromium's user agent and to its connection fingerprint. Forcing that user agent onto a Firefox
fingerprint would break the match between the agent, the browser features and the connection that Camoufox exists to
keep, and the pass would still not be valid. The tier still restores the stored cookies, localStorage and IndexedDB
through `AsyncNewContext`, so a login cookie or token that is not bound to the browser works there, checked in a real
Camoufox by `tests/integration/test_camoufox_stored_session_restore.py`.

## Consequences

- A login kept in IndexedDB, Firebase Authentication among them, survives into later reads, and the session status
  reports it `active`.
- A record saved before this change has no IndexedDB and stays valid.
- A login that writes only IndexedDB resolves at the next poll, also on the same address. A change only inside a
  database above the live bounds is seen at the next address change.
- Each poll of a login window opens every non-excluded database of each live site origin once, which adds time to
  every poll. That time was not measured.
- A site whose only IndexedDB is Firebase's own non-login databases holds no login state. Any other record the site
  stores counts, the same way any localStorage key of the site does today.
- A site with a large IndexedDB, a mail or chat cache for example, makes a large Redis record and a large import body.
- Every save of a NoVNC window, and every new address of a login window, reads every IndexedDB database of the origins
  the window visited, which adds time to those reads.
- A stored clearance earned in Chromium still fails in `4b-camoufox`, which sends its own Firefox user agent.
- A clearance earned in `4b-camoufox` is not used by a Chromium tier for its user agent, which keeps the login agent
  or its own.
- With a stored user agent the Crawlee tier reads with Chromium's own fingerprint and that user agent, not a drawn one.
- The live check with a real Firebase login runs in the combined run of the change.

## Alternatives considered

- Read the whole state on every poll. Not chosen, because a whole read opens a helper tab for an origin no page shows.
- Let a change in a live frame trigger a whole read. Not chosen for the same reason.
- Copy Playwright's value encoding into the live read. Not chosen, because it duplicates driver internals, and the
  login check only needs to see that a record appeared or changed.
- Exclude Firebase names from memory or from documentation. Not chosen: only names read in the SDK source are excluded.
- Leave the Crawlee fingerprint generator on and add the stored user agent as a header. Not possible, because the
  injector replaces the extra headers of the context after it is made.

## Related

- ADR-002, the cookie and user agent store.
- ADR-010, the browser tiers that save the clearance they earn.
- ADR-015 D1, the Camoufox identity.
- `tests/integration/test_novnc_live_indexed_db.py`, the live frame read in a real Chromium.
- `src/reader/cloudflare/cookie_manager.py`, `src/reader/strategies/novnc_strategy.py`,
  `src/reader/strategies/crawlee_strategy.py`, `src/api/rest/rest_endpoints.py`.
