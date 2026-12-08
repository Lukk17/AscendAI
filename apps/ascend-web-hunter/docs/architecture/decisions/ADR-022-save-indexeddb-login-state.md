# ADR-022: Save the IndexedDB of a site with its login

## Status

Accepted, 2026-11-26. Change `save-indexeddb-login-state` (owner decision 142 of 2026-11-24: the service keeps a user
logged in wherever a real site keeps its login). Amended the same day after a security review of commit `d7a89e7`: the
user agent rule of D7, the replay of D8, the IndexedDB import rules of D2 and the read budget of D1. Amended again the
same day: every save keeps only what Playwright restores (D9), the unique index and missing value rules of D2, and a
replay that goes on without an IndexedDB Playwright cannot restore (D10). Amended a third time the same day after a
security review of commit `20cea5e`: keys read from encoded values and exact dates in D2, the removal of an IndexedDB
that failed in D10, the localStorage budget and the origin cap of D1, no number that is not finite (D11), and the
cookie and localStorage rules of the import (D12). Amended a fourth time the same day after the review of commit
`6914161`: the cookie rules of D12 follow what the browsers fail on, and every save applies them. Amended a fifth time
the same day after the review of commit `bfeb363`: the cookie domain rule of D12 follows what the browsers fail on,
and one stored host decides which site a cookie belongs to. Amended a sixth time the same day after the review of
commit `2c25b97`: the host length rule and the stored domain form of D12, the removal in D10 only for a Chromium data
error and as a compare and set, and the record depth limit of D13. Amended a seventh time the same day after the
review of commit `b67a422`: a key reaches each array once (D14), the removal in D10 per origin, for an aborted upgrade
only with a layout fault and with the remaining lifetime kept, and the host-only flag of a cookie, the stored cookie
domain check and the site length check of D12. Amended an eighth time the same day after the review of commit
`0a83757`: a bounded number of contexts for a failed restore and a closed context for a cancelled read in D10, the
replay cookie filter, the request host form and the metric label of D12, each part of a key path array converting
alone in D14, and a pinned hop to a Unicode name (D15). Amended a ninth time on 2026-11-27 after the review of commit
`40cdfd3`: the failed restore memory per browser family, the replay of the origins that restored, the per-origin state
and the time limit of each background close in D10, the address forms and the session key of D12, the label of a host
with no site in D12, the key budget of a store in D14, and the address a browser reaches in D15. Amended a tenth time
the same day after the review of commit `b58c285`: every check of the guard judges the address a browser reaches, in
D15. Amended an eleventh time the same day after the review of commit `51aaa71`: a walk per record beside the walk of
the store in D14, and in D15 the host read as written, the refusal of every host with no browser form, the name
libcurl is sent to, the checked host of the tunnel, and no address check for session status and clear. Amended a
twelfth time the same day after the review of commit `f1a0d02`: in D15 the REST status passes its address through
`browser_url`, and a host in brackets is judged as an IPv6 address only. Amended a thirteenth time on 2026-12-01
(owner decision 155): in D10 a replay restores the localStorage of every origin of the session's own site and of the
first `SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS` origins of other sites only, and keeps the stored session whole.
Amended a fourteenth time the same day (owner decisions 162 and 163): in D10 one cap counts every origin of another
site that holds localStorage or IndexedDB, an origin past it is left out whole, the digest of `FailedRestores` is taken
after the cap, `5-crawlee_adaptive` logs the cap once per read, and a NoVNC save after a capped replay does not carry
the origins left out over. Amended a fifteenth time on 2026-12-02 (owner decisions 165 and 167): in D10 a save that
does not replace the login keeps the origins of other sites a replay left out, merged in Redis as a compare and set,
the origins of other sites that hold login state go first under the cap, and a second `set_storage_state` on a live
Chromium context was measured to leave nothing of the first state. Amended a sixteenth time the same day after the
security review of commit `74b2d33` (owner decisions 163 and 165): in D10 a NoVNC window records what its replay gave
it, a save that does not replace the login carries over only the origins that replay left out, at most
`SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS`, and only while the stored login is still the one replayed, a save that gives
up its compare and set writes the record built from its last read, a save of a new login leaves out each origin of
another site the window holds as the replay gave it, the ranking counts IndexedDB only when a database holds login
state, the merge writes nothing for another tenant, and `SESSION_AUTH_TTL_SECONDS` is at least 1. Amended a
seventeenth time the same day after the security review of commit `fba98cc` (owner decisions 163 and 165): in D10 a
save of a new login compares each cookie of another site, localStorage item, IndexedDB database and IndexedDB record on
its own and treats an origin without an `indexedDB` key as one whose IndexedDB was not read, every save is a compare
and set that never writes an old auth entry when it gives up, a solved CAPTCHA carries over only while the window still
holds each own-site login entry of the stored login unchanged, the digest is computed only for a NoVNC window, its saves
and a restore that needs it, off the event loop, and a database with an empty name is no login storage. Amended an
eighteenth time the same day after the security review of commit `ecf27e3` (owner decisions 163 and 165): in D10 a
window save that keeps the login keeps a stored login that changed since the window opened and merges only its WAF
entry, a save of a new login drops what the replay gave on other sites by identity and on the site itself by value, a
successful Redis write removes the memory record, of a Redis record and a memory record the one saved last wins (both
replaced by the nineteenth amendment), and a slide never re-dates an expired auth entry. Amended a nineteenth time the
same day after the security review of commit `2648de6` (owner decisions 163 and 165): in D10 the memory store serves
only a service with no Redis client, and with one a Redis failure writes nothing and reads as no stored session, a
window compares the stored auth state with its basis whatever its validity and stays lost once its login changed, the
window record is read from the browser after the guard and compares origins in the form a browser serializes them,
and the window's own removal of IndexedDB moves its basis. Amended a twentieth time on 2026-12-02 after the security
review of commit `0a06a45` (owner decisions 163 and 165): in D10 an import or a clear that Redis could not store or
delete answers 503 `storage_unavailable`, a window whose save of a new login stored nothing polls on and saves again, a
save of a new login also drops each own-site entry the window held with the same value at its last poll that still
showed the login wall, a `REDIS_URL` that is no Redis URL refuses startup and no log line or error shows its text, a
stored text that is no JSON object or nests too deep reads as no record, a left-out origin is compared in its browser
form, and no log line of a NoVNC window, the browser pool or the browser guard shows the text of a browser error.
Amended a twenty-first time on 2026-12-02 after the security review of commit `d320bb8`: in D10 a `REDIS_URL` whose
scheme is not `redis` or `rediss` refuses the settings before the rate limiter is built, with a message that names no
part of it, and `redis_from_url` refuses the same schemes.
Amended a twenty-second time on 2026-12-02 after the security review of commit `57b8dd0`: in D10 the settings and
`redis_from_url` refuse a `REDIS_URL` that does not start with `redis://` or `rediss://` or that redis-py cannot read,
such as an uppercase scheme or a password with an unencoded `/`, the startup banner shows only the scheme, host and port
of `REDIS_URL`, and the promise covers the password and the user name of `REDIS_URL`, not its host.
Amended a twenty-third time on 2026-12-02 after the review of commit `7b82e82`: in D10 the rule also refuses a
`REDIS_URL` with an `@` after the host, such as `redis://:123/abc@redis:6379/0`, its one fixed message names both
causes, the rule is `require_readable_redis_url`, and the startup banner shows an empty `REDIS_URL` as not configured,
with sessions kept in memory (replaced by the twenty-fourth amendment).
Amended a twenty-fourth time on 2026-12-02 after the security review of commit `e7eebf6`: in D10 the settings refuse an
empty `REDIS_URL`, because the service needs Redis, and the rule also refuses a `%` in the host outside the zone of a
bracketed IPv6 address, a port with no host, an `@` in the decoded path or fragment, a query key redis-py does not read,
and a value from which redis-py cannot build a connection pool, and the banner line for an empty value is gone.
Amended a twenty-fifth time on 2026-12-02 after the review of commit `4d2ff2e`: in D10 a query key of `REDIS_URL` is
accepted when redis-py parses it or when the connection class redis-py uses for the scheme takes it as a keyword
argument in both the sync and the asyncio package, read from the installed classes, so the TLS keys of a `rediss://`
URL such as `ssl_cert_reqs` and `ssl_ca_certs` work again, and the readiness probe and the extraction recipes lose their
branches for an empty `REDIS_URL`, which the settings refuse.
Amended a twenty-sixth time on 2026-12-02 after the review of commit `565b9dc`: in D10 a query key redis-py does not
parse is accepted only when both connection classes of the scheme take a str for it, read from the resolved type
annotations, so a key that needs a Python object, such as `parser_class`, `retry` or `ssl_min_version`, is refused, and
the query keys `host`, `port`, `path` and `db`, which would override what the URL itself names, are refused.
Amended a twenty-seventh time on 2026-12-02 after the review of commit `87ad389`: in D10 the rule also builds one
connection object from each pool without connecting, so a key the connection class does not take, such as `timeout` on
either scheme or `ssl_check_hostname` on a `redis://` URL, is refused, and it refuses the query key `retry_on_error`,
an `encoding_errors` handler Python does not know or that cannot handle a decode error, and a `client_name` with a
space, a control character or a character outside ASCII.
Amended a twenty-eighth time on 2026-12-02 after the security review of commit `e10416c`: in D10 the accepted query
keys of `REDIS_URL` are a written list per scheme with a written value rule for each key instead of a list read from
the installed redis-py, so `encoding`, `encoding_errors`, `protocol` and every other key outside the list are refused,
the rule encodes the user name, the password, the client name and `ssl_password` as UTF-8 and refuses a URL with no
host, the rule and `redis_from_url` raise their fixed error with neither a cause nor a context, and the cookie manager
has no memory store and always builds its Redis client with `redis_from_url`.
Amended a twenty-ninth time on 2026-12-02 after the follow-ups of commit `4a8db9c`: in D10 the NoVNC flow registry
always reads the Redis client of the cookie manager and has no branch for a missing client, every log line of a Redis
failure in the tier memory, the NoVNC flow registry, the read cache purge, the crawl worker and the shutdown of the
crawl Redis client names the exception type and never its text, and the import and the clear of a session raise
`SessionStoreUnavailableError` after their `except` block, so it carries neither a cause nor a context.
Amended a thirtieth time on 2026-12-02 after the follow-ups of commit `92f0ffc`: in D10 the download budget counter and
the download store raise `StorageUnavailableError` with neither a cause nor a context and log only the exception type,
the internal error of a failed cookie manager Redis call carries neither a cause nor a context either, a Redis failure
on the crawl job routes and tools and while closing the NoVNC window of another container answers 503
`storage_unavailable` on REST and `storage_unavailable: ` on MCP instead of 500 `internal` with a traceback that held the
Redis error text, and the read cache purge takes a client factory that always returns a client.
Amended a thirty-first time on 2026-12-03 after the security review of commit `a2a467e`: in D10 a read cache entry is
keyed by the digest of the stored login it was read with and is not stored when that login changed during the read, a
session import or clear drops the cached reads of the site in every reader of the process, the read cache purge
subscriber has its own Redis client that pings a quiet connection, a failed Redis read refuses the session status, the
establish of a login window and the check of a stored login with 503 `storage_unavailable` and only a read goes on
without the stored session, a save the session store refused is reported as not saved and the window polls on, the
settings refuse a `REDIS_URL` with a path other than a database number, port 0 or `redis+unix` anywhere in it,
`REDIS_URL` is a secret value the settings never print, the readiness probe pings through the shared client, and the
startup banner reads the host and port the way redis-py does. ADR-012 records the browser environment and the address
block of the NoVNC window from the same review.
Amended a thirty-second time on 2026-12-03 after the security review of commit `fcc3bb4`: in D10 a read stores its
answer in the read cache only when every stored session replay of the tier that answered named the login of the cache
key, so a page a tier read anonymously because its replay could not reach Redis is never cached under a login. ADR-012
records the locked NoVNC desktop, the empty environment of its programs, the DevTools and print block of the window and
the build check of the Chromium of both drivers from the same review.
Amended a thirty-third time on 2026-12-03 after the security review of commit `eef2e50`: in D10 `REDIS_URL` may be read
from the file `REDIS_URL_FILE` names, and both compose files hand it, the object store keys and `EXTRACTION_LLM_API_KEY`
to the container as compose secret files, so neither uvicorn nor any driver or browser it starts holds one in its
environment. ADR-012 records the secret files and the extension block of the NoVNC window from the same review.
Amended a thirty-fourth time on 2026-12-03 after the security review of commit `a09b55e`: in D10 a stored session
replay that leaves the stored auth entry out, because its lifetime ended or it holds no login state, records no login
for the read, so a page read logged out is never cached under the key of a login, `PROXY_URL` and `CRAWL_PROXY_URL`
reach the service as compose secret files like the other secrets, a secret file must be a regular file of at most 65536
bytes after its symbolic links are followed, and the settings refuse to load while an AWS key variable boto3 reads is
in the environment. ADR-012 records the x11vnc hardening and the wider address block of the NoVNC window from the same
review, and ADR-020 that a download link names the access key ID of the object store.
Amended a thirty-fifth time on 2026-12-03 after the security review of commit `6ea6ae4`: in D10 the replay of a stored
session reads the validity of the login once and records it only when the state it replays still holds login state, a
routed document is never cached under a login, `PROXY_URL` and `CRAWL_PROXY_URL` load in one form only, the fetch of a
routed document and of a download uses the proxy of its path, `AWS_CONTAINER_AUTHORIZATION_TOKEN` joins the refused
variables, and a settings or storage error carries no cause and no context. Xvfb keeps `-ac`, a decided non-change.
ADR-012 records the extension address block, the x11vnc flag and the folder listings the edge proxy refuses from the
same review.
Amended a thirty-sixth time on 2026-12-03: the new D16 runs every Chromium with its sandbox, under a seccomp profile both
compose files set, so a process that runs a page cannot open the secret files under `/run/secrets/`.
Amended a thirty-seventh time on 2026-12-03 after the review of commit `d6bfdd4`: in D10 a page read by a browser that
restored less than its replayed login is not cached, and in D16 the refusal of a Chromium that cannot start its sandbox
carries no cause and no context, and the sandbox is measured on two Ubuntu hosts with AppArmor.
Amended a thirty-eighth time on 2026-12-03 after a security review: in D10 a page an HTTP tier read without the
localStorage or IndexedDB part of the stored login, or without a login cookie of another site, is not cached, and neither
is a page any tier read without a login cookie no browser restores.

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
cost of the live read is bounded these ways. It reads one frame per origin each poll. It skips the Firebase databases
of D3 that hold no login, the Firestore cache among them. A database of more than 500 records (`_LIVE_INDEXED_DB_MAX_RECORDS`)
is counted with `count()` and never read, and one whose records pass 262144 characters of JSON
(`_LIVE_INDEXED_DB_MAX_CHARS`) is dropped from the answer. Such a database is judged as the last whole read left it, so
a change only inside it is seen at the next address change. The live read marks a key or value that is not plain JSON
as encoded instead of copying Playwright's encoding, and the login check marks the encoded parts of a whole read the
same way, so the two reads of one record compare equal. The script opens each database
with an upgrade handler that aborts the upgrade, so a database the site deleted between listing and reading is skipped
and never created again. The login entries of a poll are built off the event loop with `asyncio.to_thread`.

One live read of an origin also has one budget over all its databases, because the bounds per database alone let a
page with many databases answer with any size. The databases are read one after the other. The read spends at most
1048576 characters (`_LIVE_INDEXED_DB_READ_BUDGET_CHARS`), counting the names of databases and stores, the key paths
and the records, reads at most 64 databases (`_LIVE_INDEXED_DB_MAX_DATABASES`), marks a database of more than 64
stores (`_LIVE_INDEXED_DB_MAX_STORES`) or with a store name above 256 characters (`_LIVE_INDEXED_DB_MAX_NAME_CHARS`) as
left out, and skips a database whose name is above 256 characters. It stops at the first database that does not fit
in what is left of the budget. A read that stopped or skipped anything says so with `indexedDBComplete` false, and
every database it did not reach is then judged as last read, so a cap never makes a stored database look deleted. A
frame read that does not answer within `NOVNC_COOKIE_SYNC_POLL_SECONDS` is left running in the page, the poll keeps the
storage it last read, and the origin is not read again until that read ends, so slow reads never pile up in the page.
A late failure of such a read is taken by a done callback, so it is never reported as unretrieved.
The localStorage of the frame spends the same budget first, its names and values counted. A localStorage that alone
passes the budget is answered as `null`, no IndexedDB is read, and the poll keeps the localStorage last read for that
origin. One poll reads each origin once, from its first readable frame, and at most `_LIVE_STORAGE_MAX_ORIGINS_PER_POLL`
(16) origins, an unreadable frame taking its place, so an origin past the cap is judged as last read.

The state the window saves is always a whole read. When the browser cannot serialize the IndexedDB, the window logs a
warning and reads cookies and localStorage only, so an unreadable database never loses a login that worked before. A
login window whose new login entry is only in IndexedDB then saves without replacing the stored login, does not
resolve, and polls on, because the fallback save does not hold that entry. A login the fallback still holds in a
cookie or a localStorage entry resolves as before. A browser gone error is raised as before and is not tried again. The clearance an automatic browser tier saves stays its WAF cookies only (ADR-010,
amendment of 2026-11-09), so it gains no IndexedDB. It is stored with the user agent of D7.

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

Playwright's own capture writes no `value` and no `valueEncoded` for a falsy value (`0`, `false`, an empty string or
`null`), and no `key` and no `keyEncoded` for a falsy key, so a record of a store with no key path may carry neither,
as a NoVNC capture stores it.

The import also refuses, with `validation` and before anything is stored, these shapes, each checked by a fixed model
rule and never by a trial restore in a browser, read in `_restoreDB` of `driver/package/lib/coreBundle.js`:

- An `origin` that is not exactly `scheme://host` or `scheme://host:port` with scheme `http` or `https`.
- A `version` above 9007199254740991, the largest whole number JavaScript holds exactly.
- Two databases of one name in an origin, two stores of one name in a database, two indexes of one name in a store.
  The restore creates each by its name and fails on the second.
- A `key` or `keyEncoded` in a store with `keyPath` or `keyPathArray`, a record with neither in a store with no key
  path and `autoIncrement` false, a record of a store with a key path and `autoIncrement` false whose plain `value`
  holds no valid key at that path, a record of any store with a key path that carries neither `value` nor
  `valueEncoded`, and two records of one store with the same key, all refused by `objectStore.add`. Two keys are the
  same when IndexedDB compares them equal, so `1` and `1.0` are one key. A record that carries `valueEncoded` is not
  read for its in-line key.
- Two records whose plain `value` holds one key of a unique index, read at the index key path, each item of an array
  counting once for a `multiEntry` index. A value at that path that is no valid key indexes nothing. The restore
  fails the second `add` with a uniqueness error.
- A `key` that is not a number, a string or an array of those, and an invalid key path. An empty key path together
  with `autoIncrement`, `autoIncrement` together with `keyPathArray`, and `multiEntry` together with an index
  `keyPathArray` are refused too, because `createObjectStore` and `createIndex` throw for them.
- A `keyEncoded` or `valueEncoded` that is not a value of the serializer the capture writes and
  `parseEvaluationResultValue` reads, and a `keyEncoded` that does not decode to a valid key. `protocol.yml` types both
  fields only as `json`, so the shape was read in the serializer of the utility script: a plain value, `{v}` for the
  special values, `{d}` a date, `{u}` an address, `{bi}` a big integer, `{e}` an error, `{r}` a regular expression,
  `{ta}` a typed array, `{ab}` an array buffer, `{ref}`, `{a, id}` an array and `{o, id}` an object.

A record Playwright's capture writes for a falsy key in a store with no key path and `autoIncrement` false is refused,
because its own restore fails on that record too. Every other record shape the capture writes stays accepted. The
record rules are one function, `unrestorable_records` in `src/session/indexed_db_shape.py`, which the store model
calls with the first refusal as its detail and every save calls (D9). It reads the records in the order the restore
adds them, so the record refused is the later of two. The keys are read from the plain `value`, or from the
`valueEncoded` as `parseEvaluationResultValue` builds it, objects, arrays and references included, with a key path
step `length` reading the length of a string or an array. A date is accepted only in the exact form
`Date.toISOString` writes, or `null`, which the serializer writes for an invalid date and the parser reads as 1970,
and dates compare as milliseconds since 1970. A number too large for a double is no key, where it answered `500`
before. In an `autoIncrement` store a value whose key path yields a value that is no key, and a value its generated
key cannot be written into, are refused. Measured on 2026-11-26 in the installed Playwright Chromium, the restore fails
each of these with `Unable to restore IndexedDB`: `Evaluating the object store's key path did not yield a value`,
`yielded a value that is not a valid key`, `A generated key could not be inserted into the value`, `at least one key
does not satisfy the uniqueness requirements` and `Key already exists in the object store`.
`tests/integration/test_indexed_db_rules_in_chromium.py` checks every rule against that restore. Two rules are
stricter than Playwright: a date not in the exact form, which Playwright parses, and the handle tag `{h}`. Not checked:
a key path step into an object the rules do not model, such as a URL or an Error, and the pattern of a regular
expression. D10 covers them.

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
agent. `cookie_manager.get_replay` (D8) takes the family of the asking tier and hands out only an agent of that family,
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

### D7, a stored user agent fits in one header line

One rule in `src/reader/cloudflare/cookie_manager.py`, `is_sendable_user_agent`, decides whether a user agent may be
stored and sent: printable ASCII from 0x20 to 0x7E, 1 to 512 characters (`USER_AGENT_MAX_CHARS`), and no space at
either end. curl_cffi writes every header as one line with no check, so an agent with a line break would add header
lines of the page's choice to every replayed request. A browser capture whose agent breaks the rule is saved without an
agent and logs a warning, so the login is never lost. An agent saved before the rule that breaks it is never handed
out. The import refuses such an agent with `validation`, and also refuses one that names neither `Chrome/` nor
`Firefox/` (`is_browser_user_agent`), because every tier that replays an agent is a Chromium or a Firefox browser.

The agent a browser tier stores with the clearance it earned is the one it set on its context: the stored agent it
replays, or the fingerprint agent of `4-playwright_stealth`. Only a tier that set none, `4a-patchright` without a
stored agent and `4b-camoufox`, reads `navigator.userAgent` from the page, so a page cannot choose the stored agent of
a tier that set one. The rule above applies either way.

### D8, one replay reads one record

`cookie_manager.get_replay(url, profile, family=...)` loads the session record once and returns a `StoredReplay`, the
storage state and the user agent a browser of that family replays. The WAF cookies of an entry another family saved
are left out together with its agent, so the cookies and the agent of one replay always come from one record and one
family. Every tier, the crawl fetches and both download steps use it, and `get_stored_cookies` and `get_user_agent`
are gone. `get_storage_state` stays for the two checks that only ask whether a session is stored.

### D9, every save keeps only what Playwright restores

`cookie_manager.save_storage_state` passes every capture, a NoVNC save, a tier save and an import alike, through
`restorable_storage_state`, which leaves out each record `unrestorable_records` refuses and keeps every other one. A
whole database is never dropped, because a capture of a real browser always holds valid database and store shapes,
and the import refuses any other shape first. One warning line names the site, the profile and the number of
databases that lost a record, and no value. Measured on 2026-11-26 in the installed Playwright Chromium
(`tests/integration/test_capture_restorable_indexed_db.py`): a store with no key path and no `autoIncrement` holding
the keys `0`, `""` and `login` is captured with no key for the first two, Playwright's own restore of that capture
fails with `Unable to restore IndexedDB: Failed to execute 'add' on 'IDBObjectStore'`, and the saved capture restores
with the `login` record alone.

### D10, a replay goes on without an IndexedDB Playwright cannot restore

Every tier that replays a stored session makes its context through `new_replay_context` in
`src/session/replay_context.py`: `4-playwright_stealth`, `4a-patchright`, `4b-camoufox`, the NoVNC window and the
browser download step. Crawlee makes its context inside the library, so its pre-navigation hook restores the replay with
`BrowserContext.set_storage_state` through `restore_replay`, the same helper. When the restore raises a Playwright or
Patchright error holding `Unable to restore IndexedDB`, the text both drivers write in front of every IndexedDB restore
failure, the helper restores once more with `without_indexed_db`, the same cookies and localStorage and no IndexedDB,
and logs one warning with the site and the error type name. Playwright's restore script rethrows the error as `Unable to
restore IndexedDB: ` and its message, so the name of the DOMException is lost and the helper reads the message, up to
its first line break. Each caller names its browser family. Only when the family is Chromium and the message is one
Chromium 148 was measured to give, on 2026-11-26, for a DataError, a DataCloneError, a ConstraintError, a SyntaxError, a
TypeError or an InvalidAccessError, does the helper look for the origin that failed. Playwright's error names no origin,
so with more than one origin holding IndexedDB the helper restores each origin's IndexedDB alone, hands each context
made that way to `discard`, which `new_replay_context` sets to closing it, and calls
`cookie_manager.forget_unrestorable_indexed_db`, with the URL and profile of the tier, for only the origins that fail
alone on their data. The second restore keeps the IndexedDB of every origin that restored alone, and goes on with no
IndexedDB when it still fails or when no origin failed alone. The capture requirement of the change keeps the full
storage state, meaning cookies, per-origin localStorage and per-origin IndexedDB, the origins of frames of other sites
included, so the failure of a frame origin must not remove the login of the site. That call removes from the stored
login each origin's IndexedDB equal to the one that failed, keeps the cookies, the localStorage and every other field of
the entry, and logs one warning with the site, the profile and the number of origins. Chromium reports a SyntaxError, an
InvalidAccessError and a repeated store or index name in the upgrade handler only as `Version change transaction was
aborted in upgradeneeded event handler.`, the message of an AbortError, measured for each of those layouts. Chromium
gives the same message when the upgrade transaction fails to commit for want of quota, measured with a record added
inside an upgrade under a quota override, so it counts as a data error only when `holds_an_uncreatable_layout` in
`src/session/indexed_db_shape.py` finds a repeated store name, a repeated index name in one store, a key path or key
path array that is no valid key path, an empty key path array, autoIncrement over an empty or array key path, or
multiEntry over an array key path in the stored layout. Playwright's own upgrade creates stores and indexes only, which
a quota of one byte does not stop, a record over the quota is lost without an error, and a full disk gives `Internal
error.`, all measured, so the stored IndexedDB is kept in each case. Of the messages `Cannot read properties of null`
only the fields `m`, `p` and `b` count, which Playwright's parser reads on an error, a regular expression and a typed
array or buffer, measured, because `databases`, read when the page has no `indexedDB`, says nothing about the data. A
value `add` cannot clone, such as the URL object of `tests/integration/test_replay_without_unrestorable_indexed_db.py`,
fails with the DataCloneError `URL object could not be cloned.`, measured, and counts as a data error too. Every other
message, a QuotaExceededError, an UnknownError, an AbortError, an InvalidStateError and an InvalidCharacterError among
them, and every failure in `4b-camoufox`, replays without IndexedDB for that read only, keeps the stored IndexedDB and
logs one warning that says so. The removal is a compare and set in Redis: a Lua script writes the new record with `SET
... KEEPTTL` only while the key still holds the text it read, the pattern of the NoVNC flow registry, so the record
keeps the lifetime it had left, because removing an IndexedDB is no new login. `KEEPTTL` needs Redis 6.0, and the local
Redis and the `redis:8.10.1-alpine` image of both compose files run 8.10.1, measured. It reads again up to
`FORGET_INDEXED_DB_ATTEMPTS`, 3, times and then keeps the record with one warning, so a save of another copy that lands
between the read and the write is never overwritten. An IndexedDB saved since that replay differs from the one
replayed and is kept. When Redis fails during the removal, nothing is removed and one error line names the site,
the profile and the exception type. The next read makes one context. Any other error, and a second failure, is raised.
Measured on 2026-11-26 in `tests/integration/test_replay_without_unrestorable_indexed_db.py`: a stored unique index
break held in `valueEncoded` values fails `4-playwright_stealth`, `4a-patchright` and `5-crawlee_adaptive` with `Unable
to add key to index 'by_email'` without the helper, and with it each read returns the page with the stored cookie and
the stored localStorage value. Since the third amendment the save leaves that break out (D2), so the test stores a store
keyed by the `href` of a URL object, a property the object only inherits, which no rule reads, and the first read of
`4-playwright_stealth` makes two contexts and the next read one.

Playwright's `setStorageState` opens every origin of the state for each restore, about 8.5 ms per origin in Chromium,
measured at 4.25 seconds for one context of 500 origins that hold only localStorage, so each origin restored alone
gets a state of the cookies and its own entry only, and restoring N origins alone opens N origins instead of N whole
states. The helper restores origins alone only while the state holds IndexedDB of at most
`SESSION_REPLAY_MAX_ORIGINS_RESTORED_ALONE` origins, default 8. A larger state, such as an import for `victim.com`
with 500 subdomain origins, replays without IndexedDB for that read, keeps it stored and makes at most that number
plus 2 contexts. `FailedRestores` in the same file then remembers the state of that site, profile and browser family
by the SHA-256 digest of its JSON text, with the origins whose IndexedDB the last restore of that read kept, for
`FAILED_RESTORE_MEMORY_SECONDS`, one hour, and at most `FAILED_RESTORES_MAX_RECORDS`, 1024, records, the least
recently remembered going first. While it holds the digest, a read replays that state in one context with the
IndexedDB of those origins, or without IndexedDB when there are none, and a new save changes the digest and ends it.
When that replay fails on IndexedDB the record keeps no origin, so every later read replays without IndexedDB. The
family is part of the record, because a Camoufox failure says nothing about Chromium and the reverse. The memory lives
in each process, not in Redis. It only saves work, so losing it costs one more round of at most that number plus 2
contexts per copy and hour, while Redis would add a call to every replay and a second key to keep in step with the
record, and one copy never waits on another. The import keeps no limit on the number of origins, because the accepted
requirement says the endpoint does not refuse a storage state for its size. Each restore runs as a task awaited
through `asyncio.shield`, so a read cancelled while the driver makes a context leaves the task running, and a
background task waits for it at most `BACKGROUND_CLOSE_SECONDS`, 30 seconds, and hands the context to `discard` once
it is made, which closes it, instead of leaving it in the long-lived browser of the pool. A context made alone that is
closing when the read is cancelled finishes closing in such a task. Each close there gets at most 30 seconds too, and
a wait that ends or a close that fails with any error logs one warning with the error type, so no task is left behind
and no exception goes unread.

Every replay restores each origin of the session's own site, judged by `belongs_to_site` against the site the record is
keyed by. Of the origins of other sites, such as the frame of a login provider, it restores only the first
`SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS`, default 16, that hold localStorage or IndexedDB or both, each whole. Inside the
cap the origins that hold an IndexedDB database `is_login_state_database` accepts, or a localStorage key
`is_login_state_name` accepts, come first, and the rest after them, in the order the stored session lists them within
each group (owner decision 167), so an origin that holds only analytics or consent keys, or only the databases the
Firebase SDK keeps without a login, does not take the place of a login provider. The replayed state keeps the stored
order of the origins it restores. `replay_origins` in `src/reader/cloudflare/cookie_manager.py` holds the rule, because
the save needs it too. One cap counts them whatever they store, because each costs one navigation of Playwright's
restore page either way. An origin of another site past that number is left out of the replay whole, and one that holds
neither is left out too and not counted, since it restores nothing. `replayed_storage_state` applies the rule.
`restore_replay` applies it once, before any restore and before it takes the digest of `FailedRestores`, so every tier
and every context of one read replays the same origins, the restore of each origin alone and the count against
`SESSION_REPLAY_MAX_ORIGINS_RESTORED_ALONE` see only the origins the replay restores, and a save that changes only an
origin left out keeps the remembered failure, because the replayed state is the same. A state the rule already applied
to passes unchanged and logs nothing. `5-crawlee_adaptive` restores in its pre-navigation hook, which runs for every
page the crawler opens, so it makes the replayed state once per read and hands that to `restore_replay`. The stored
session keeps every origin, and one warning per read names the site, the profile and the number of origins left out,
never a key or a value. Cookies are not affected.

Measured on 2026-12-01 with Chromium 148 on the host, median of 5 contexts each: 500 origins of other sites that hold
only localStorage took 18.81 seconds before the thirteenth amendment (17.03 to 20.62) and 0.69 seconds after it (0.62 to
0.76). 500 origins of other sites that hold only IndexedDB took 13.81 seconds before the fourteenth amendment (13.67 to
13.91) and 0.49 seconds after it (0.46 to 0.56), both measured in one session. The same case took 19.55 seconds in the
run of the thirteenth amendment. 500 origins of the session's own site still take 4.86 seconds, because each origin is
one navigation of Playwright's restore page and a navigation to another site costs about 38 ms against about 10 ms
within one site. The import still refuses no state for its size, as the accepted requirement says.

A NoVNC window replays the capped state too, and the state of the window holds no origin the replay left out. When the
window opens, `window_replay_of` records what the replay gave it as a `WindowReplay`: the `storage_state_digest` of the
stored auth state the replay read, the same digest `FailedRestores` takes, the origins of other sites `replay_origins`
left out, and what the window was made with on every origin, each part by its identity and its value. A cookie is
known by `_cookie_identity`: its name, its host in the form the browsers store it, whether it is a domain cookie, and
its path. A localStorage item is known by origin and name. An IndexedDB record is known by origin, database, store and
the key the store holds it under, read by `record_key_identity` from its `key`, its `keyEncoded`, or its value or
parsed `valueEncoded` at the key path of the store, and by the JSON of the record when no key can be read from it. The
value of each part is the cookie value, the item value or the JSON of the record. It comes from the state of the last
context the window made, so a replay that fell back to no IndexedDB is recorded as it ran. The fields that hold content are left out of
the text form of the record, so no log or error shows a value. Both saves of the window hand the record to
`save_storage_state`, which returns it with the digest of the auth state it stored. A login poll that saves without
replacing the login and polls on hands that record to its next save, so the window's own save does not count as a
change of the stored login. Only the window asks `get_replay` for the digest, through `with_auth_digest`, and the
digest, the window record and the digest a save returns are computed through `asyncio.to_thread`, so a replay of a
browser tier and a save without a window compute no digest at all and a large state does not hold the event loop.
`restore_replay` computes its digest the same way, and only for a state that holds IndexedDB or once a restore failed,
the only two places it reads it.

A login in that window replaces the stored login through `replaces_login`, so the new login does not carry the origins
left out over (owner decision 163), because carrying the old data over could mix a login provider token of an old
account into the new login. For the same reason the save drops what the replay gave the window. On another site it
drops each cookie, localStorage item and IndexedDB record whose identity the replay gave, whatever its value now,
because the login provider of the old account rotates its own state while the window is open, such as the Google
cookies `__Secure-1PSIDTS` and `SIDCC` or a Firebase token refresh record. On the session's own site it drops each one
the replay gave that is unchanged by value, such as a host-only `sid` cookie on `legacy.example.com` or a record of the
old account the new login did not touch, and keeps each one with a new value. Of both, a part whose identity the replay
never gave is kept. A database the drop empties of records, and an origin it empties of items and databases, is
dropped. A database or origin that held nothing before the drop is kept as the window holds it, and the databases keep
the order the window read them in. An origin without an `indexedDB` key had its IndexedDB not read, because the whole
read of the window fell back to cookies and localStorage, and keeps having no `indexedDB` key. Playwright's
`storage_state()` without `indexed_db=True` was measured on 2026-12-02 with Patchright's Chromium on the host in
`tests/integration/test_storage_state_without_indexed_db.py` to give such an origin no `indexedDB` key, while the same
read with `indexed_db=True` gives it its database. An import has no window and keeps everything it is given.

The value rule on the site itself misses a part the old login wrote while the window was open, before the human logged
in. A rotated refresh token of the old account, or a `last_user` key the page rewrote at load, has a new value, so the
value rule keeps it, and the new login would carry it. Since the twentieth amendment the window also remembers the
own-site cookies, localStorage items and IndexedDB records it held, each by identity and value, at its last poll that
still showed the login wall. `at_login_wall` in `src/reader/cloudflare/cookie_manager.py` records them on every such
poll, and each poll replaces the record of the poll before. A save of a new login drops each own-site part whose
identity and value were present at that wall poll, besides each part the replay gave unchanged. A part the login set or
changed after that poll is kept, such as the session cookie the login sets. The rule costs every own-site part that the
site wrote before the login and the login left alone, such as a device id, and a sign-in in steps, where the site sets
its session cookie at the password step and a later poll still shows a wall for a second factor, drops that cookie
when it is unchanged at that later poll. An IndexedDB record whose encoded value the poll reads only as a placeholder
never matches a wall entry and is kept. Other sites keep the identity rule alone, because a part the wall poll
saw there may be the login provider's new state of the new account.

The drop relies on Chromium handing back each part under the identity and with the value it was restored with. That
was measured on 2026-12-02 with Patchright 1.60.0 and Chromium 148.0.7778.96 on the host in
`tests/integration/test_window_replay_round_trip.py`: a state with a domain cookie of another site, a host-only cookie
and a domain cookie of the site itself, a localStorage item on each origin, and on each origin a store with in-line keys
holding a plain record and a record whose `valueEncoded` holds a date, and a store with out-of-line keys holding a plain
key, a `valueEncoded` date value and a `keyEncoded` date key, came back from `storage_state(indexed_db=True)` with every
identity and every value equal. Only the order of the origins and of the records within a store changed, and neither is
part of an identity.

That round trip navigated a page to every origin before it read. Measured on 2026-12-02 with the same versions in the
same file, a read of a context before any navigation names each restored origin as it was written, such as
`https://WWW.Shop-Site.example:443`, while a read after a page reached that origin names it twice, as written and as the
browser serializes it, `https://www.shop-site.example`, and a Unicode host likewise as written and in ASCII. Both reads
give the values in the browser's form: a record restored without a key in a store with a key generator comes back with
`"key": 1`, and a number `1.0` comes back as `1`. A window record built from the state sent to the browser therefore
missed an item or a record of the old login whose form the browser changed, and a new login kept it. Since the
nineteenth amendment the window reads `storage_state(indexed_db=True)` of its context after `install_browser_guard` and
before its first navigation, through `_whole_storage_state`, and builds its cookies, items and records from that read,
and the window record and the save of a new login both compare an origin as `browser_origin` in
`src/session/cookie_shape.py` gives it: scheme and host in lower case, the host in ASCII, and no default port. When that
read falls back to no IndexedDB, the records also come from the state sent to the browser.
`test_a_record_a_window_holds_only_through_the_state_it_was_sent_comes_back_identical` in
`tests/integration/test_window_replay_round_trip.py` checks that path for one record: the record the window takes from
the sent state has the identity and value of the same record read back from the browser. `left_out` still comes from
the replay.

A save that does not replace the login, such as a solved CAPTCHA while the site's own login is still there, keeps the
origins left out (owner decision 165). When such a save replaces a valid stored auth entry whose state still has the
digest the window recorded, and the state of the window still holds every own-site login entry of that entry with its
value, `save_storage_state` adds after the origins of the window each origin the window recorded as left out and does
not hold, as the stored entry holds it at the save, the first `SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS` of them in stored
order, so the origins carried over do not grow with every save of one login. The origins the window holds, the origins
it recorded as left out and the origins of the stored entry are all compared as `browser_origin` gives them, so an
origin imported as `https://IdP.example:443` that the window holds as `https://idp.example` is not added twice. An own-site login entry is a cookie, a
localStorage item or an IndexedDB record the site set on its own registrable domain, as `site_login_entries` reads it.
When the human changed account inside a CAPTCHA window, one of them changed value, and the save carries nothing over,
because the origins left out belong to the old account. When the stored state changed after the window opened, other
than by a save of that window, for example through a removal of IndexedDB a browser could not restore or through
another login, the save carries nothing over, because it cannot tell which origins belong to the login the window
replayed. A save without a recorded window, such as the WAF clearance a browser tier stores, carries nothing over. An
origin the window holds comes from the window, and the origins of the session's own site come from the window only.

A save of a window that does not replace the login compares the digest of the stored auth state, whatever its
validity, with the basis of the window, the same digest of the auth state its replay read, None when no auth entry was
stored. When they differ, or the window is already lost, it keeps the stored session as it is, merges only its WAF
entry, and hands the window back marked lost, so no later save of that window that keeps the login writes an auth
entry. Comparing cookie and storage names alone let such a save write the capture of the window over a login that
landed while the window was open, for example an import of another account under the same cookie names. Comparing the
digest of a valid stored login only, as the eighteenth amendment did, let it write the capture back as the stored login
after `POST /api/v2/web/session/clear`, after the login expired and left Redis, or after a browser tier stored a record of
WAF clearance only, because each of those leaves no valid stored login to compare. The lost mark closes the same gap for
a second save after the first one kept a newer login that was then cleared. A save that stores nothing for the window
hands the window back unchanged, and a save of a new login that stores nothing hands it back lost, because the browser
then holds a login the store does not. A save of a new login writes whatever the window's mark and hands back the
basis of the login it stored. When the window's own replay removes stored IndexedDB Chromium could not restore,
`forget_unrestorable_indexed_db` returns the digest of the auth state it wrote when the record it replaced had the
window's basis, and `restore_replay` moves the window's `ReplayBasis` to it, so that removal does not make every later
save of the window look like a changed login. A save without a window still judges the stored login by names alone,
as before.

Every save is a compare and set like the removal above. A Lua script writes the record only while the key still holds
the text it was built from, with `SET ... EX` and a new lifetime, because a save starts a new lifetime as every save
does. Each attempt reads the record again and builds it
again off the event loop, up to `SAVE_UNCHANGED_ATTEMPTS`, 3, times, so a save that lands in between is merged, not
lost. A browser tier that stores its WAF clearance while a new NoVNC login lands therefore never writes the old login
back. After 3 changed reads a save of a new login writes the record built from its last read over the stored one with
one warning, because a new login must not be lost. Any other save then merges only its WAF entry, again as a compare and
set, and never writes the auth entry, with one warning. A save with no WAF cookie, or whose WAF merge also finds the
record changed 3 times, writes nothing. Since the twenty-eighth amendment the cookie manager has no memory store. It
always builds its Redis client with `redis_from_url`, the settings refuse an empty `REDIS_URL` since the twenty-fourth
amendment, so the service always has Redis, and the unit tests use fakeredis. Since the twentieth amendment a
`REDIS_URL` that is set but is no Redis URL refuses startup with `RuntimeError("REDIS_URL is not a Redis URL:
<type>")`, so no log line or error shows its password or its user name. Since the twenty-eighth amendment the rule and
`redis_from_url` note the failure inside the `except` block and raise their fixed error after it, so the error carries
neither a cause nor a context. `raise ... from None` had hidden the cause but kept the context, and for a value that the
Unicode normalization check of `urlsplit` refuses, or whose port is out of range or no number, the context text holds the
whole password. Since the twenty-ninth amendment `import_login` and `clear_session` do the same with
`SessionStoreUnavailableError`, so a 503 `storage_unavailable` of an import or a clear carries neither the Redis error
nor the internal error that named its type. Since the thirtieth amendment every other refusal built from a Redis
failure does the same: the download budget counter, the download store, the crawl job store and the close of a NoVNC
window of another container raise `StorageUnavailableError` with neither a cause nor a context and log one warning that
names the exception type only, and the internal `_RedisFailedError` of the cookie manager is raised after its `except`
block too. The download store notes the failure inside a context manager, whose exit runs while Python still handles the
caught error, so it clears the context of its error before the error leaves. The crawl job routes and tools and the
close of a window of another container had no catch, so a Redis failure there answered 500 `internal` and the shared
library or `_raise_mapped_error` logged a traceback that held the Redis error text.
Pydantic keeps the error the validator raised in the `ctx` of `errors()`, so
nothing more is reachable there. Pydantic keeps the raw value as `input` of `errors()`, and every place the service
turns a refusal into text, the text of the `ValidationError` under `hide_input_in_errors` and the startup check with
`include_input=False`, leaves it out. Since the
twenty-first amendment the settings also refuse, when they load and so before `src/api/rest/download_endpoints.py` and
`src/main.py` hand `REDIS_URL` to the rate limiter, a `REDIS_URL` that is set and that the rule refuses, with one fixed
message that names no part of the value. Since the twenty-third amendment that message is `REDIS_URL is not a redis://
or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`, because the rule refuses
more than a wrong scheme. Since the twenty-second amendment that rule, `require_readable_redis_url` (named
`require_redis_scheme` before the twenty-third amendment) in `src/storage/readable_redis_url.py`, refuses a value that
does not start with the literal `redis://` or `rediss://`, so an uppercase scheme or a leading space is refused when the
settings load and not first by the rate limiter, and a value that redis-py's `parse_url` or Python's URL parser
refuses, such as a password with an unencoded `/` whose first part the parser reads as the port. Since the
twenty-third amendment it also refuses a value with an `@` in the path, the query or the fragment as `urlsplit` reads
them, such as `redis://:123/abc@redis:6379/0`, `redis://:/abc@host:6379/0` or `redis://us/er:pw@host`. redis-py reads
the first as the host `localhost` and the port 123, so a redis-py connection error would carry `123`, the first part of
the password. A real Redis URL never holds an `@` there. The `limits` package behind the rate limiter reads the raw
value with redis-py: it names the whole address when it refuses a scheme, such as `unix://` with a `password` query
that redis-py accepts, and redis-py names the part of the password it read as the port. Pydantic shows no input of a
refused setting, and `redis_from_url` calls the same rule, as `REDIS_URL is not a Redis URL: ValueError`. Since the
twenty-fourth amendment the rule refuses an empty `REDIS_URL` with its own fixed message, `REDIS_URL is required,
ascend-web-hunter needs Redis`. Crawl jobs, downloads and the rate limit all need Redis, and `src/main.py` always builds
a Redis client from `REDIS_URL`, so the service never started with an empty value, and no mode keeps the sessions of the
service in memory. The same amendment closes three gaps. redis-py unquotes the host, so
`redis://user%3Asecret%40redis.internal:6379/0` would reach a connection error, and the log lines of the crawl worker,
the tier memory, the NoVNC flow registry and the read cache purge, as `user:secret@redis.internal:6379`, and
`redis://:123/abc%40redis:6379/0` has no host and the port 123. The rule therefore refuses a host that holds a `%`,
except the zone of a bracketed IPv6 address such as `[fe80::1%25eth0]`, a value with a port and no host, and an `@` in
the percent-decoded path and fragment. The query stays out of that check, so `?password=p%40ss` was accepted until the twenty-eighth amendment refused
the key `password`. The twenty-fifth to the twenty-seventh amendments read the accepted query keys from the
installed redis-py, from `URL_QUERY_ARGUMENT_PARSERS` and from the keyword arguments and type annotations of both
connection classes. That rule let through values that failed later, such as `?socket_timeout=-1`, or
`?socket_keepalive=off`, which redis-py reads as true, and it would have accepted any key a redis-py upgrade added.
Since the twenty-eighth amendment the accepted keys are a written list per scheme in
`src/storage/readable_redis_url.py`, chosen for what a deployment needs, and each key has a written value rule. On
`redis://` and `rediss://`: `socket_timeout` and `socket_connect_timeout` are a decimal number of seconds above 0 and
at most 86400, `health_check_interval` a whole number of seconds from 0 to 86400, because redis-py parses it with
`int`, `max_connections` a whole number of at least 1, `socket_keepalive` and `retry_on_timeout` a flag, and
`client_name` printable ASCII from `!` to `~`. On `rediss://` only: `ssl_cert_reqs` is `none`, `optional` or
`required`, `ssl_ca_certs`, `ssl_ca_path`, `ssl_certfile` and `ssl_keyfile` a file name that is not empty and holds no
control character, `ssl_password` a text that is not empty, and `ssl_check_hostname` a flag. `ssl_keyfile` and
`ssl_password` need `ssl_certfile`, because redis-py loads a key only together with a certificate. A flag is `true`,
`false`, `yes`, `no`, `1` or `0` in any letter case. Both packages read a flag with the same `to_bool`, which reads
`0`, `f`, `false`, `n` and `no` as false and any other text as true, so `off`, `on` and `disabled` are refused. The
ceiling of 86400 seconds exists because a socket timeout of 10000000000 seconds raises `OverflowError: timestamp out of
range for platform time_t` in the sync client the rate limiter uses, measured on 2026-12-02 with Python 3.12. A number
is written with ASCII digits only, so `+5`, `5_0`, `1e3`, `inf`, `nan` and digits of other scripts are refused, although
`int` and `float` read some of them. A key given twice and a key with no value are refused, because redis-py reads only
the first value and drops an empty one. Every other key is refused, among them `encoding`, `encoding_errors`,
`protocol`, `legacy_responses`, `lib_name`, `lib_version`, `socket_read_size`, `timeout`, `retry_on_error`,
`username`, `password`, `host`, `port`, `path` and `db`, so the service always reads Redis answers as UTF-8 with
strict errors and the user name and the password come only from the URL itself. A unit test pins both lists, and
another proves that every listed key is still a keyword argument of the pool or connection classes of both installed
packages and that every accepted flag text means the same in both, so a redis-py upgrade that changes either fails
the suite. The rule also encodes the user name, the password, the client name and `ssl_password` that redis-py reads
from the URL as UTF-8 with strict errors, so a password that holds a lone surrogate, which is how Python reads a byte
of the environment that is no UTF-8, is refused when the settings load instead of raising a `UnicodeEncodeError` that
shows a password character at the first `AUTH`. It refuses a URL with no host, such as `redis://`, `redis:///0` or
`redis://:pw@/0`, as it refuses a port with no host. The service reads no certificate file and builds no TLS context
when the settings load, so a missing or unreadable certificate file, a wrong key password, or a certificate the server
does not accept fails at the first TLS connection, not at startup. Since the twenty-seventh amendment the rule also builds one connection
object from each of the two pools, with the `connection_class` and the `connection_kwargs` of the pool, the way the
pool's own `make_connection` does it, without calling `make_connection`, which in the sync package counts the
connection against `max_connections` and records a connection metric. In redis-py 8.0.0 the constructors of
`Connection` and `SSLConnection` in both packages only store their arguments, build an encoder, a parser object and a
retry policy, and read the keepalive defaults, and the asyncio `SSLConnection` builds its TLS context only at the first
connect, so the build opens no socket, looks up no address and starts no thread. A unit test patches `socket.socket`,
`socket.getaddrinfo` and `threading.Thread.start` and proves none is called. A parsed key that no connection class
takes therefore fails the build with a `TypeError` and is refused: `timeout`, which only `BlockingConnectionPool`
takes, on either scheme, and the parsed TLS keys `ssl_check_hostname`, `ssl_include_verify_flags` and
`ssl_exclude_verify_flags` on a `redis://` URL. The twenty-sixth amendment had accepted all of them on either scheme,
and each raised a `TypeError` at the first connection. The query key `retry_on_error` is refused, because
redis-py parses it with `list`, so `?retry_on_error=ConnectionError` became a list of single characters and never
exception classes. The twenty-seventh amendment checked the `encoding_errors` handler, and since the twenty-eighth the
key is refused. A `client_name` is accepted only when
every character is printable ASCII from `!` to `~`, as Redis checks the name in `CLIENT SETNAME`, which redis-py sends
at connect time. Measured on 2026-12-02 against the local Redis 8.10.1: it refuses `a b`, `café`, a name with the
control character 0x01 and one with 0x7F with `Client names cannot contain spaces, newlines or special characters.`,
and accepts `a{b}(c)[d]` and `!~`. So the rule does not refuse braces, which `_validate_no_invalid_chars` of the
installed `redis/driver_info.py` refuses only for the library names redis-py sends in `CLIENT SETINFO`. The rule
reads the name as redis-py's `parse_url` gives it, decoded twice, so `?client_name=a%20b` and `?client_name=a%2520b`
are both refused. The query keys `host`,
`port`, `path` and `db` are refused on either scheme. redis-py's `parse_url` reads each of them from the query. `host`
and `port` take effect when the URL names no host or no port, so `redis://?host=other.example` and
`redis://redis.internal/0?port=7000` would reach an address the startup banner does not show, `db` wins over the
database in the path, and `path` is no argument of a connection over TCP. The database belongs in the URL path.
The twenty-fourth amendment had accepted only the parsed keys, `username` and `password`, which refused the TLS keys.
Every other key is refused, and the rule builds a sync and an asyncio connection pool from the value without
connecting, so `?max_connections=-1`, `?cache=1`, `?encoding=bogus` and `?foo=bar` are refused when the settings load and not inside the rate limiter at import or at the first Redis command. A password with `/` or another
reserved character must be percent-encoded. The startup banner shows only the scheme, host and port of a `REDIS_URL` that is
set, read with `url_origin` of `ascend-python-common`, and shows the unreadable address text without a probe when that
gives nothing, because a password with an unencoded `/`, such as `redis://:123/abc@redis:6379/0`, leaves the rest of
the password in what the URL parser takes for the path. The settings already refuse such a value, so this is a second
guard. The promise covers the password and the user name of `REDIS_URL`, not its host: the banner shows
the host and port by design, and a redis-py connection error carries them.
Every other Redis client of the service, the crawl jobs, the downloads, the crawl worker, the extraction recipes and the
readiness probe, is made through the same `redis_from_url` in `src/storage/redis_url.py`. A Redis call that fails during a read
makes the read answer that no session is stored, as when Redis holds no key, and a Redis call that fails during a save,
a write over, a slide, a removal of IndexedDB or a clear writes nothing more and logs one error
line that names the site, the profile and the exception type only, never the exception text, which can hold the Redis
address. Since the twenty-ninth amendment the log lines of a Redis failure in the tier memory, the NoVNC flow
registry, the read cache purge, the crawl worker and the shutdown of the crawl Redis client name the exception type too,
and the read cache purge logs no traceback when its connection is lost. A crawl worker line whose `try` also covers the
object store, a page read or a robots fetch shows the text of such a failure without its queries through
`exception_text_for_log` in `src/observability/safe_address.py`, and only the type name of a `RedisError`. The NoVNC
flow registry reads the Redis client of the cookie manager, which always exists, so it keeps a flow in the process only
after a Redis call failed, never because no client was built. The eighteenth amendment kept a save in the memory store
during a Redis outage and reconciled the two stores by `saved_at` on the next read. Such a memory copy could later
replace a newer login in Redis, or a newer login could be lost, so it is gone. A NoVNC save, a browser tier save and a
slide stay best effort. `POST /api/v2/web/session/import` calls `import_login`, which raises
`SessionStoreUnavailableError` when Redis stored nothing, and a clear raises the
same error when Redis deleted nothing, so both answer 503 `storage_unavailable` on REST, and the MCP tool
`session_clear` fails with `storage_unavailable: `. Before, both answered success, and a caller believed a login stored
or an old login gone. The import purges the read cache only after the store took the login. A save of a new login in
a NoVNC window that stored nothing hands the window back lost, as above, and the login poll then logs one warning and
polls on, so the next poll saves the login again instead of ending the flow with a login the store does not hold. A
Redis text that is no JSON, or holds a number that is not finite, reads as no record with one warning, and the next save
replaces it. Since the twentieth amendment so does a JSON value that is not an object and a text nested too deep for the
parser, whose warning names only the type, and the next save replaces it too. Sliding the lifetime of a login after a read is the same compare and set, so it
never writes an old login back either, and a record that changes 3 times keeps its lifetime. A slide of an auth entry
that no longer authenticates writes nothing, so an expired login is never made valid again by a new date. Like every
other read and write of a stored session, a save writes nothing while `stored_sessions_allowed` refuses. One log line
names the number of origins kept, never a key or a value. `SESSION_AUTH_TTL_SECONDS` is at least 1 and refused at
startup below it, because every save in Redis sets it as the lifetime of the key and Redis refuses a lifetime of 0.

Since the thirty-first amendment only a read treats a failed Redis read as no stored session: `get_replay` and
`has_auth_state`, through `_load_record_for_read`, answer nothing stored, and the read path in
`src/reader/web_reader.py` reads anonymously when the session check or the stored session lookup cannot reach the
store. Every other reader of a stored record, `get_storage_state`, `has_valid_login`, `has_session_record`,
`get_auth_saved_at`, `get_auth_ttl_remaining` and the new `require_session_store`, raises
`SessionStoreUnavailableError` after its `except` block, so `POST /api/v2/web/session/status` and
`POST /api/v2/web/session/establish` answer 503 `storage_unavailable`, the MCP tools `session_status` and
`session_establish` fail with `storage_unavailable: `, and an establish opens no window. Before, a status read during a
Redis outage answered `none`, and a caller believed no login was stored. `save_storage_state` raises the same error when
Redis stored nothing. A browser tier drops it and still answers its read, because the cookie manager already logged
the failure. The captcha poll of a NoVNC window logs one warning that the captcha could not be saved and polls on,
instead of logging a captured session and ending the flow as resolved with nothing stored, and the login poll marks the
window lost when the save carried a new login, logs one warning and polls on. A window whose start cannot read the
stored login opens as not logged in. The read cache in `src/reader/web_reader.py` keys each entry by
`CookieManager.login_digest`, the digest of the stored auth state the read runs with, empty when none is stored, and a
read whose digest cannot be read uses no cache. Before a read stores its answer it reads the digest again and stores
nothing when the stored login changed while it ran, so a page read with one login is never answered to a read of
another, also when the purge did not reach a reader. Since the thirty-second amendment `get_replay` also records, for
the read that runs the tier, the digest of the login it replays, empty for none and for a failed Redis read, through
`recording_replayed_logins`, and the read stores its answer only when every replay of the tier that answered recorded
the digest of the cache key, a tier with no replay counting as no login. Before, a tier whose replay failed read the
page without the login and the read stored it under the key of the stored login, so a later read with that login was
answered with the page of nobody. Since the thirty-fourth amendment a replay that leaves the stored auth entry out,
because its lifetime ended between the session check of the read and the replay or it holds no cookie, localStorage key
or IndexedDB record of login state, records no login as well, so the page that tier read logged out is not cached under
the key of that entry. A read of a site whose stored auth entry holds no login state is therefore never cached.
Since the thirty-fifth amendment `get_replay` reads the validity of the auth entry once and builds the replayed state
from that one answer. Before, it read the clock twice, so a login whose lifetime ended in between was recorded and not
replayed. It also drops the cookies no browser restores first, and an entry that holds no login state after that is not
replayed and records no login. A read that answers with a routed document, the PDF, image or audio file at the address
or the main PDF of the page, is cached only under the key of no login, because that file is fetched without the stored
cookies. Since the thirty-seventh amendment `restore_replay` also records no login, with `record_partial_restore`, when
the browser runs with less than `replayed_storage_state`: after any failed IndexedDB restore, and on each read that
replays a remembered failed state. Before, `get_replay` had already recorded the full login, so a page read without its
IndexedDB login was cached under that login. The origins of other sites above `SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS`
are not part of the replayed state, every replay of that login leaves the same ones out and the site's own login is
whole, so such a read counts as a full replay and is cached. A state above `SESSION_REPLAY_MAX_ORIGINS_RESTORED_ALONE`
loses IndexedDB only after a restore failed, so that read is not cached. Since the thirty-eighth amendment the HTTP tiers,
which send only the stored cookies, call `record_partial_restore` when an origin of the replayed state holds login state
in localStorage or IndexedDB, or when a redirect leaves the site and a login cookie stored for that hop is not sent.
`get_replay` records no login when it drops a login cookie no browser restores. Analytics and consent entries and WAF
clearance do not count, so a login that is only cookies stays cacheable. A session import or clear drops the cached reads of the site in
every `WebReader` of the process with `purge_domain_everywhere`, so the REST and the MCP reader of one container no
longer depend on the purge message to each other, and the message still reaches the other containers. The purge
subscriber reads through its own Redis client built with `health_check_interval`
`READ_CACHE_PURGE_HEALTH_CHECK_SECONDS`, 30, so a connection that died without a word is found and reconnected, after
which the subscriber drops its whole read cache once. A `health_check_interval` in `REDIS_URL` wins over it. The rule
of `REDIS_URL` also refuses a path other than empty, `/`, or `/` and 1 to 5 ASCII digits, port 0, and `redis+unix`
anywhere in the value, because the rate limiter of `limits` rewrites a value that starts with `redis+unix` and
redis-py would read the rest. `REDIS_URL` is a pydantic `SecretStr`, so a repr or a dump of the settings shows
`**********`, and the service unwraps it only where a Redis client or the rate limiter is built. Since the
thirty-third amendment the settings read it from the file `REDIS_URL_FILE` names when that is set, once when they load,
with the same rule, one final line feed dropped, and refuse a value set both ways or a file they cannot read as UTF-8
text with a message that names the setting only. Both compose files mount it as the compose secret file
`/run/secrets/redis_url`, so it is in the environment of no process of the container. Since the thirty-fourth
amendment a secret file must be a regular file after its symbolic links are followed, so the links Kubernetes mounts a
secret through still work, and the settings read at most 65536 bytes of it. They refuse a larger file, a FIFO, a device
or a folder with the message of a file they cannot read, and open nothing that is no regular file, so a FIFO cannot hold
the startup. `PROXY_URL` and `CRAWL_PROXY_URL` follow the same rules through `PROXY_URL_FILE` and
`CRAWL_PROXY_URL_FILE`, are `SecretStr`, and are unwrapped only where the proxy provider builds the proxy of a tier and
where the browser tunnel opens its chained listeners, whose errors name the proxy host only. The settings also refuse
to load while `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`, `AWS_SECURITY_TOKEN` or, since the
thirty-fifth amendment, `AWS_CONTAINER_AUTHORIZATION_TOKEN` is in the process environment, naming the variable only,
because boto3 reads them from there when the object store keys are
empty and every process the service starts would inherit them. With both keys empty boto3 still takes the role-based
credential chain, container credentials and instance metadata. Since the thirty-fifth amendment both proxies load in
one form only, checked by `src/config/proxy_url.py`: `http://` or `https://` in lowercase, a host, a port from 1 to
65535, nothing after the port, and a user name and password of unreserved or percent-encoded characters, with no encoded
control character. Before, `urlsplit` read a part of a password with an unencoded `/` as the port, and the `ValueError`
that showed it reached the log through asyncio, and curl repeated a whole socks5 address in its error text. Measured on
2026-12-03, curl also skips the proxy and connects directly when the user name or password holds an encoded control
character. A socks proxy is refused, because the browser tunnel cannot chain one and every browser tier would fail. The
refusal names the setting only. `src/fetch/byte_fetch.py`, which fetches routed documents and the direct step of a
download, sends the proxy of its path, the crawl proxy inside a crawl read and `PROXY_URL` otherwise. Before, it
connected directly. An error of the settings, of the blocklist file, of the challenge phrase file and of a download list
cursor is raised after its `except` block, so it has no cause and no context that could hold the value.

Xvfb keeps its `-ac` flag, which turns the access control of the X screen off. This is a decided non-change. Every
program of the container runs as the same user, and a program of that user can read the cookie file an access control
would rely on, so removing the flag protects nothing.

The readiness probe
pings through the client of the cookie manager instead of building a client per probe, and logs only the exception
type. The startup banner takes the host and port of its Redis check from redis-py's `parse_url`, so a bracketed IPv6
host with a zone is checked at the address redis-py connects to.
No log line of a NoVNC window, of the browser pool or of the browser guard writes the text of a browser error, because a
Playwright error repeats the address it failed on, query included. Each writes the error type only, and the failed first
navigation of a window writes its address without the query.

`5-crawlee_adaptive` restores the replay with `set_storage_state` in a context Crawlee made. Measured on 2026-12-02 with
Chromium 148.0.7778.96 on the host in `tests/integration/test_set_storage_state_replaces_state.py`: after a second
`set_storage_state` on a live context, no cookie, localStorage key or IndexedDB database of the first state is left, on
an origin only the first state held and on an origin both states held, and the second state is there whole.

### D11, no number that is not finite

Starlette's `json.loads` accepts `NaN`, `Infinity` and `-Infinity`. Playwright for Python writes such a float as the
bare token (`playwright/_impl/_transport.py`), and the Node driver's `JSON.parse` throws on it with no handler, so the
driver process ends and every page it serves is closed. Measured on 2026-11-26 in
`tests/integration/test_non_finite_number_kills_the_driver.py`: a cookie with `expires` NaN ends the driver with
`SyntaxError: Unexpected token 'N'`, and another page of the same driver then answers `Connection closed while reading
from the driver`. Every import model sets `allow_inf_nan=False`, which reaches every nested `JsonValue`, so the body
answers `400 validation`. `_save_record` serializes with `json.dumps(..., allow_nan=False)` before Redis, so no path stores
such a record and the save raises `ValueError`. `_load_record` reads Redis with a
`parse_constant` that refuses the three tokens, so a record an earlier version stored counts as no record.

### D12, the import refuses a cookie or localStorage the browsers cannot restore

Measured on 2026-11-26 with Playwright 1.60 in Chromium and Camoufox 0.5.8, through `new_context(storage_state=...)`
and through `add_cookies`, which fail on the same cookies. Every ASCII character and ten characters outside ASCII were
tried in a name and in a value, inside, first, last and alone. Chromium fails the whole context with `Protocol error
(Storage.setCookies): Invalid cookie fields` for a name or a value holding a control character (U+0000 to U+001F, the
tab included) or U+007F, a `;` in either, a `=` in a name, and a space as the first or last character of either. A
space, a comma, a quote, a backslash and text outside ASCII inside a name or a value restore in both browsers. In any
letter case Chromium fails a `__Secure-`, `__Http-` or `__Host-` name that is not `secure`, a `__Http-` or
`__Host-Http-` name that is not `httpOnly`, a `__Host-` name with a leading dot on its domain or a path other than
`/`, a cookie with no name whose value starts with one of those prefixes, and a cookie with neither a name nor a
value. Its path fails on a NUL, a line break or `;`, on a space or a tab at the end, and without a leading `/`, and
other control characters inside a path restore. A name and value above 4096 bytes of UTF-8 fail. Camoufox fails it
with `NS_ERROR` only for a domain it cannot read, a space among them, and drops without an error a cookie with an
empty name, a name holding a character above U+00FF, a path holding a tab, a cookie that expires more than 400 days
ahead, and the cookies Chromium fails on. Playwright fails both for an `expires` other than `-1` or 0 to 253402300799.

`src/session/cookie_shape.py` refuses what at least one browser fails on. The same holds for a domain, measured on
3362 domains in both browsers. A domain may hold a port of digits up to 65535, one trailing dot, `*`, an IPv4 address
Chromium can read or an IPv6 address in brackets. Chromium fails a larger port, a port after a leading dot, a `:`
anywhere else, an invalid address in brackets, a last label that is a number but no valid IPv4 address, and a `;`
after a leading dot. Camoufox fails a space, a control character, `# % / ? @ \`, an empty label inside the name, a
leading dot before an address, a single label or a public suffix, and an `xn--` label that does not decode to valid
text outside ASCII. Both fail `< > [ ] ^ |`, two trailing dots, and text outside ASCII that the Unicode domain mapping
(Unicode Technical Standard 46) refuses, that breaks the bidirectional rule or a joiner context, or that leaves an
empty label. The rule checks text outside ASCII with the declared package `idna` 3.20, already installed for `httpx`
and `tldextract`, and refuses a code point Python's own Unicode 15.0 tables do not know, because the normal form,
category and direction checks read those tables. `stored_cookie_host` gives the host the browsers store, with no dot
at either end, no port and in ASCII form, and both the site filter of the import and `belongs_to_site` compare it, so
`app.example.com:443`, `example.com.` and `é.com` belong to their sites. Before any mapping or decode the rule refuses
a host longer than 253 characters, the port and one trailing dot not counted, or with a label longer than 63, through
`fits_host_lengths` in `src/session/site.py`, and `is_web_origin` applies the same rule to an origin host.
`registrable_site` and `is_public_suffix` apply it before `tldextract` runs, which decodes `xn--` labels of up to 1024
characters, so a longer host belongs to no site. Both browsers keep such a cookie, but no site can be reached on that
name, and Python's punycode decoder is quadratic: `xn--a-` followed by 200000 characters took about 10 seconds to
decode, measured, and the import validates on the event loop. The import stores each cookie domain as
`canonical_cookie_domain`, the stored host after the leading dot of a domain cookie, and `_cookie_identity` and
`StoredCookie.from_playwright` compare `stored_cookie_host`, so a capture of `example.com` replaces a login imported
for `example.com.`. `_cookie_identity` also holds whether the domain starts with a dot, because the browsers keep a
host-only `sid` for `example.com` and a domain `sid` for `.example.com` as two cookies, and a capture of only the
first must not replace a login holding the second. `StoredCookie.from_playwright` builds no cookie for a domain
`is_cookie_domain` refuses, such as `.github.io` or `.com` in a record stored before these checks, which would
otherwise go to every owner of that suffix, so a redirect from `alice.github.io` to `bob.github.io` carries no cookie
of Alice. A domain holding a deviation character, `ß`, `ς`, a zero width joiner or a zero width non joiner, is stored
by both browsers under the same host, the one `stored_cookie_host` gives, measured, so it needs no rule of its own.
Both browsers allow 5242880 UTF-16 code units of localStorage names and values per origin, counted over all its items,
and fail the context with a quota error above it, separately for each origin of one site.
`LOCAL_STORAGE_MAX_UNITS_PER_ORIGIN` is 5000000. `tests/integration/test_storage_state_limits_in_browsers.py` restores
every accepted cookie and an origin at that limit in both browsers, and checks which refused cookie fails in which
browser.

`save_storage_state` applies the same rules to every capture through `is_restorable_cookie`, leaves out each cookie
that breaks one, keeps the rest, and logs one warning with the site, the profile and the count of cookies left out,
with no value. Camoufox keeps a tab inside a cookie value set by a `Set-Cookie` header or by `document.cookie`, and
`tests/integration/test_camoufox_capture_chromium_cannot_restore.py` shows that such a capture fails Chromium whole
and restores once saved.

`get_replay` leaves out every cookie `is_restorable_cookie` refuses, because a record saved before that rule can still
hold one, and Chromium would fail the whole context with `Invalid cookie fields` in every browser tier of the site.
`StoredCookies.for_url` compares the request host in the form the browsers store a cookie host in, through
`request_cookie_host` in `src/session/stored_cookies.py`: an IPv6 address in brackets and a name in ASCII, so
`http://[::1]/` gets a host-only cookie of `[::1]` and `https://é.com/` a cookie stored for `xn--9ca.com`.
`stored_cookie_host` writes an address as the URL standard does, an IPv6 address in lower case hex pieces with the
first longest run of two or more zero pieces as `::` and an IPv4-mapped address in hex, and an IPv4 address in dotted
decimal, so `[0:0::1]` is `[::1]`, `[::FFFF:1.2.3.4]` is `[::ffff:102:304]` and `0x7f.1`, `127.1`, `0177.0.0.1` and
`2130706433` are `127.0.0.1`. Chromium 148 stores an imported address in that form, and both browsers store the
cookies of a visited address in it, measured on 2026-11-27, while Camoufox keeps an imported address as written, which
no request of a browser matches. `browser_host` in `src/session/cookie_shape.py` gives a URL host in the form a
browser reaches it, the same form with the dot at the end of a name kept, and `CookieManager.registrable_domain` and
the site check of the pinned fetch key by the site of that host, so a login imported for `https://é.com/` is the
session of `xn--9ca.com`. A request host with a trailing dot, or an address with a zone, gets no stored cookie:
Chromium 148 and Camoufox both send no cookie of `example.com` or `.example.com` to `example.com.` or
`www.example.com.`, measured on 2026-11-26, and RFC 6265 section 5.1.3 matches only identical strings. `domain_label`
in `src/observability/domain_label.py` builds its metric label from `registrable_site`, so the site rule and the
length check exist once. The label of a normal host stays the same, a host in capitals is labelled in lower case, a
host under a private suffix such as `alice.github.io` is labelled by its own site instead of `github.io`, and a host
no site can have is labelled `other`. A host with no site is labelled by `urlsplit(url).hostname` alone, so no user,
password or port reaches a label. The read path already refuses a URL with a user or a password before `web_reader.py`
labels it, through `check_fetch_uri` of the library at `rest_endpoints.py` line 591 and through `_checked_url` at
`mcp_server.py` line 160.

### D13, an IndexedDB record nests at most 200 levels

`INDEXED_DB_RECORD_MAX_DEPTH` is 200 levels of arrays and objects in a `key`, `keyEncoded`, `value` or `valueEncoded`,
checked without recursion by `fits_record_depth` in `src/session/indexed_db_shape.py`. The import refuses a deeper
field with `400 validation` at that field, and `_record_key`, the record rule every save shares, refuses it first, so
the recursive readers and `json.dumps` never see a deeper value. Measured on 2026-11-26: before the limit a capture
holding a value 900 levels deep made the save raise `RecursionError`. Pydantic's `JsonValue` refuses 255 levels, and a
body nested about 5000 levels deep fails to parse and answers `400 bad_request`, so no import answers `500`. A raw
import holding `NaN` in a plain `value` answers `400 validation` by D11.

### D14, a key reaches each array once

A `{"ref": n}` of Playwright's encoding is the same array again, so a `keyEncoded` of 60 levels, each an array holding
the one below it in full and by reference, is about 120 levels deep and under 3 KB but has 2 to the power 60 paths,
and the walk of the import and of every save took about 8 seconds for 20 levels, measured. `_node_key` in
`src/session/indexed_db_shape.py` follows the IndexedDB specification's conversion of a value to a key: every array it
reaches joins one seen set for the whole key, and a second visit to any array, shared or in a cycle, makes no key.
Each part of a key path array converts alone, with a seen set of its own, because Chromium 148 and Camoufox both
restore a record whose key path array `["a", "a"]` or `["a", "b"]` reaches one array through two parts, measured on
2026-11-26 for a store key, which both read as `[[1,2],[1,2]]`, and for an index, which both keep the record in, where
the specification's single seen set would refuse it. A multiEntry index converts its entries with one seen set that
starts with the array itself. A key nested more than `INDEXED_DB_RECORD_MAX_DEPTH` levels deep, also through
references D13 cannot see, is no key, so no conversion recurses past 200 levels. Chromium 148 and Camoufox 0.5.8 both
accept a key that holds one array twice and walk it again on each visit, measured at 30 seconds in Chromium for 24
doubling levels of a key and 2 seconds for 20 levels at an index path, so the rule refuses a key both browsers accept,
and `unrestorable_records` also refuses a record whose value reaches one array twice at a key path of its store or of
any index, checked by `_reaches_an_array_twice` without recursion on each part of a key path array alone. Every check
takes time in proportion to the record, so the import of 40 doubling levels answers `400 validation` and a save leaves
that record out, each within one second. A record is read through `_RecordReader`, which evaluates each distinct path,
converts each distinct part to a key and checks each distinct part for an array reached twice once per record. A key
built of such parts still holds each part in full and CPython hashes a tuple again on every use, so a key path array
of k parts that each reach one array of n items costs k times n steps at each lookup. Each record therefore reads
through a `_KeyWalk` of its own, `INDEXED_DB_KEY_STEPS_PER_NODE`, 64, steps for each value it holds and each key path
step of the store and its indexes, and every step it spends comes from the walk of the store as well, which holds 64
steps for each value the records hold and each such key path step once. Every use of a part key costs its size again.
A record that needs a step either walk lacks is refused with that reason. The walk of the record keeps a costly record
from spending the steps of the records after it, measured on 2026-11-27: a first record whose 200 paths reach one
shared array of 20000 items is refused alone, where with the store walk alone 91 of the 100 small records after it
were refused too, and a save dropped them without a word. The walk of the store stays, because every record evaluates
the whole layout again and a walk per record alone lets a long layout over many records cost their product, measured:
5000 small records under a key path array of 50000 parts took 56 seconds with record walks alone and 0.66 seconds with
the store walk, which refuses 4969 of them. No limit is set on the length of a key path array, because the accepted
specification sets none. The import of 200000 parts that each reach one array of 200000 items answered `400
validation` in 1.5 seconds, and up to 5.7 seconds with coverage on, where it did not end within 60 seconds before,
measured on 2026-11-27.

### D15, a pinned hop to a Unicode name

The address check of `ascend-python-common` resolves a Unicode host with Python's IDNA codec and hands back the host
as the URL holds it, and `_resolve_entries` writes the pinned address under that host. libcurl converts a Unicode host
to its ASCII name before its lookup and then ignores an entry under the Unicode name, measured with curl_cffi on
2026-11-26: a request to `http://é.com:port/` with the only entry under `é.com` made its own lookup of `xn--9ca.com`
and timed out on a public address, and with the entry under `xn--9ca.com` it reached the pinned local server. So a hop
to a Unicode name skipped the connect-time pinning of ADR-012 and could reach an address the check never saw.
`make_send_hop` in `src/fetch/pinned_fetch.py` sends every hop to its ASCII name, the form `browser_host` gives, pins
it under that name, and refuses a host with no such form with `unsafe_uri` before anything is sent. `curl_cookies`
binds a host-only cookie to the ASCII name, which libcurl compares, measured: a cookie bound to `é.com` never reached
`xn--9ca.com`, while an IPv6 host-only cookie bound to `::1` without brackets did.
`tests/integration/test_pinned_unicode_hosts.py` checks both with a real curl_cffi session. Python's IDNA codec
follows IDNA 2003, which maps `ß` to `ss` and `ς` to `σ`, while libcurl, Chromium 148 and Camoufox use the Unicode
domain mapping (UTS 46) without those mappings, measured on 2026-11-27: all three reached `xn--fa-hia.de` for
`faß.de`, `FAß.DE` and the name in full width letters with a full width full stop, and `xn--a-xmb.com` for `ςa.com`,
while the codec gave `fass.de` and `xn--a-zmb.com`, so the guard checked another name than the one libcurl reached.
`check_pinned_uri` turns the first address of every pinned fetch, the conditional probe and the robots.txt fetch of
`src/crawl/fetcher.py`, `fetch_with_curl_cffi` and `stream_to_file`, into the address a browser reaches through
`browser_url` before the guard checks it, and `make_send_hop` hands on each redirect location resolved and in the same
form, so the redirect loop of the library checks it as well, with no change to `libs/ascend-python-common`.

Every other check of the guard judges the same form, so there is one way to check an address: the REST read and
establish routes, `_checked_url` of the MCP read and establish tools, the crawl seeds of `src/crawl/job_service.py`,
the crawl links of `src/crawl/worker.py`, the download of `src/download/downloader.py`, the crawlee tier, the browser
route guard and the browser tunnel each pass the address through `browser_url` before `check_fetch_uri`. The REST read
and session routes and a crawl seed already arrive in that form, because their Pydantic URL types `HttpUrl` and
`AnyUrl` write `xn--fa-hia.de` for `faß.de`, measured, and refuse a name holding U+0378 with `400 validation` before
the guard runs. An MCP tool and a download take a plain string, so a Unicode name was judged as `fass.de` and handed
on as written. Where the address is used after the check, the browser form replaces it, so the MCP tools read and key
the session by it, a download keeps it in its record, and a crawl link is queued, marked seen and read in it: the link
`https://FAß.DE/b` of the seed `https://faß.de/` is the page `https://xn--fa-hia.de/b`, and a link back to the seed is
not read twice. A browser already sends the ASCII name, so in the browser tiers and the tunnel the rule changes no
request. Tier memory, recipes, the session record, the NoVNC flow and the crawl frontier key by
`CookieManager.registrable_domain`, which uses `browser_host`, the read cache, the robots.txt origin, the crawl seen
set and the recrawl state key by the address, now in the browser form on every surface, and the rate limits and
download budgets hold no host.

A host with no browser form, ASCII or not, is refused with `unsafe_uri`. Until the review of commit `51aaa71` an ASCII
host no browser reads was left for the guard, and libcurl reads some of those hosts as another name, measured with
curl_cffi 0.15.0 on 2026-11-27, read only and with no container change: it percent-decodes the host, so
`http://%65vil.example/` with its only pin under `%65vil.example` made its own lookup of `evil.example`, and with the
pin under `evil.example` it reached the pinned local server, while the guard had judged `%65vil.example`. It refused
`http://127.0.0.1\.evil.example/` as a bad host name, which Chromium reads as `127.0.0.1` with the backslash as a
slash, and it reached `http://foo.123/` through a pin under that name, which browsers refuse because its last label is
a number that is no address. A URL that does not parse or names no host comes back unchanged and cannot reach a fetch:
`check_fetch_uri` refuses `http://[::1/`, `http:///path`, `http://:80/`, `http://@/` and `mailto:x@y`, measured, and
every caller of `browser_url` calls the guard next or hands the address to the redirect loop, which does.
`browser_url` reads the host as written through `url_host` of `src/session/cookie_shape.py`, the text after the last
at sign without its port, an address in its brackets, because `urlsplit` lower-cases it with `str.lower`, which writes
a capital sigma before a hyphen or at the end of the name as a final sigma, while Chromium 148, Camoufox and Pydantic
map every `Σ` to `σ`, measured on 2026-11-27: all three gave `xn---a-k9b7bby.gr` for `ΟΔΟΣ-a.gr` and `a.xn--pxavbq`
for `a.ΟΔΟΣ`, where `urlsplit` led to `xn---a-k9b7bbs.gr` and `a.xn--pxavbm`. `_cookie_site` and
`CookieManager.registrable_domain` read the host the same way. The name a hop is sent and a host-only cookie is bound
under is `browser_host` as well, so libcurl gets `xn--fa-hia.de` for `faß.de` and never the `fass.de` of the IDNA
codec.

The browser tunnel connects to the host the guard returned, not the one the request wrote, directly and in the CONNECT
line it sends a chained proxy, so `0x08080808:443` reaches the proxy as `8.8.8.8:443` and an allowed host is opened at
the checked address. Session status and clear make no request to the site, so they run no address check. The accepted
specifications, the change deltas and this record set no rule for them, and the import requirement of the accepted
specification, no address lookup because the import makes no request, gives the same answer. The REST clear and
`_reached_url` of the MCP status and clear tools only pass the address through `browser_url`, so a session stored for
a name that no longer resolves is still cleared, and the REST status passes its address through `browser_url` too
(`src/api/rest/rest_endpoints.py` line 650), so a host with a label of 64 characters, which `HttpUrl` accepts, answers
`400 unsafe_uri` on REST status as on REST clear and MCP status, where before the review of commit `f1a0d02` REST
status answered `200` with status `none`. A host in brackets is judged as an IPv6 address only: `url_host` keeps the
brackets and `browser_host` hands a bracketed host to `_address_host`, which refuses anything that is not IPv6. Before
the review of commit `f1a0d02`, `url_host` took any text inside brackets, so `http://[v1.evil.example]/`, an IPvFuture
form that `urlsplit` accepts, was rewritten to `http://v1.evil.example/`, judged and fetched, and a crawl link to it
was read. Chromium 148 refused that address with "Cannot navigate to invalid URL" and Camoufox with "Invalid url",
both threw on `new URL`, and `HttpUrl` and `AnyUrl` refused it, measured on 2026-11-27, while `http://[::1]/` loaded
in both. Session establish keeps the full check. Task 4.8 of the archived change `add-ascend-python-common` had moved
all seven checks of that time to the library guard, and its tests for status and clear now assert that no check runs.

### D16, every Chromium runs with its sandbox

Playwright, Patchright and Crawlee start Chromium with `--no-sandbox` unless the launch asks for the sandbox, so until
2026-12-03 a page that took over its renderer process through a Chromium bug could read `/run/secrets/`. Every Chromium
launch now passes `chromium_sandbox` with the value of `BROWSER_SANDBOX_ENABLED`, default `true`. The browser download
step uses the same launches. Camoufox is a Firefox and has its own sandbox, which it used before as well.

The sandbox makes user namespaces, which the default seccomp profile of Docker refuses to a container without
`SYS_ADMIN`. Both compose files therefore set the profile `chromium-sandbox.json`, kept in `infra/web-hunter-seccomp/`
with a byte-identical copy in `deploy-standalone/seccomp/`. It is the default profile of Docker Engine 29.10.1, the file
`vendor/github.com/moby/profiles/seccomp/default.json` of the moby repository at the tag `docker-v29.10.1`, with one rule
added that allows `clone` and `unshare` and nothing else. `SYS_ADMIN` is not used.

`docker-entrypoint.sh` already runs `python -m src.config.startup_check`. While the setting is `true` that check starts
one sandboxed Chromium and closes it, and refuses to start the container with one message that names the setting when
Chromium cannot start its sandbox. A native run has no entrypoint, so the shared browser pool raises the same message
when the service starts. With `false` the service starts without the sandbox and logs one warning.

Measured on 2026-12-03 with Docker Engine 29.10.1, in throwaway containers of the image built on 2026-11-23 with the new
code and configuration mounted and a dummy value in `/run/secrets/redis_url`:

- Chromium starts its sandbox under the profile. It fails under the default profile, with only `clone` or only `unshare`
  added, and as root.
- The open of `/run/secrets/redis_url` was made inside each browser process, by a debugger that made the process call
  `open` itself. With the sandbox off every Chromium renderer of the pool, of Patchright and of a NoVNC window opened the
  file. With the sandbox on every one of them got `EPERM`, and so did the storage service process. Each renderer then has
  its own user namespace, an empty root folder and a second seccomp filter.
- Every page process of Camoufox got `EACCES`, with the profile and without it. Camoufox starts and reads pages under the
  profile with the launch options of the service.

What stays open: the main process of each browser runs outside the sandbox as the user `webhunter`, like the service
itself, and can read every secret file. So can the network service process, the first zygote, the crash handler, and the
GPU process while it draws in software, because Chromium then starts no GPU sandbox. A page that breaks out of its
renderer into one of these processes reads the secrets. `--gpu-sandbox-start-early` puts the GPU process into its sandbox
but turns WebGL off, which a site can see, so it is not used. Closing the rest needs a browser that runs as another user
than the service.

Ubuntu 23.10 and newer restrict unprivileged user namespaces through AppArmor
(`kernel.apparmor_restrict_unprivileged_userns` is `1`). The restriction does not reach a container under Docker's
`docker-default` profile. Measured on 2026-12-03 in throwaway virtual machines, Ubuntu 26.04.1 with Docker Engine 29.4.2,
the versions of the GitHub runner `ubuntu-latest`, and Ubuntu 24.04.5 with Docker Engine 28.0.4 and 29.10.1, with the
`headless-shell` build of Chromium as user 10001 under `chromium-sandbox.json`:

- Under `docker-default`, with the setting at `1`, Chromium started and its renderer had its own user namespace, a second
  seccomp filter and an empty root folder, the same as with the setting at `0`.
- With `apparmor=unconfined` and the setting at `1` it stopped with `No usable sandbox!`, and it started with the setting
  at `0`.

The kernel restricts unconfined processes, and a confined one only when its profile was written for an AppArmor version
that controls user namespaces. `docker-default` is not, so no host setting and no step of `.github/workflows/e2e.yaml` is
needed. The service image itself and the Azure kernel of the runner were not run there.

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
- The live check of 2026-12-03 used the `indexeddb` area of the e2e fake site, which keeps its login where Firebase
  Authentication keeps it. No login of a real Firebase project was checked.
- A page whose database list holds a name of 10 MB makes Chromium's own `indexedDB.databases()` take 8.9 seconds and
  the whole page read 14.9 seconds, measured on 2026-11-26 in the installed Patchright Chromium with 1000 small
  databases beside it. Such an origin is read at most once in that time and its IndexedDB login is seen that much
  later. The answer stays under the budget and the poll is not held up.
- A cleared wall in `4-playwright_stealth` now stores its fingerprint agent, which the browser sends, and no longer the
  agent the page reports.
- A saved login loses only the records Playwright cannot restore, and a falsy value in a store with no key path is
  restored as `undefined`, because Playwright's capture never wrote it.
- A replay that falls back to D10 on a Chromium data error removes from the stored login the IndexedDB of each origin
  that fails alone, and makes one more context per origin holding IndexedDB to find it, at most
  `SESSION_REPLAY_MAX_ORIGINS_RESTORED_ALONE` plus 2 contexts, so a login kept only there is lost and the site asks
  for a new login, and the failure is paid once. Any other failure is paid on every read until it stops, and a
  Chromium message that changes in a later release counts as such a failure until the list is measured again.
- A stored login that changes on every one of the 3 removal attempts keeps the IndexedDB that failed, and the next
  failed replay tries again.
- A cookie of a host longer than 253 characters or with a label longer than 63 is refused at the import and left out
  at every save, though both browsers keep it.
- An IndexedDB record nested more than 200 levels deep is refused at the import and left out at every save.
- A key that holds one array twice and a record that reaches one array twice at a key path of its store or of an index
  are refused at the import and left out at every save, though both browsers accept them.
- A stored cookie of a domain `is_cookie_domain` refuses is no longer sent by any fetch tier.
- A cookie domain holding a code point added to Unicode after version 15.0 is refused, even where the browsers already
  know it. A browser capture stores a name outside ASCII as `xn--`, so a capture of such a site loses that cookie at
  the save.
- A capture that loses a cookie to the rules of D12 reads without it in every tier, `4b-camoufox` included, which
  restores a cookie with a tab inside its value.
- An origin past the cap of 16 origins in one NoVNC poll, or whose localStorage passes the live budget, is judged as
  last read until the next address change.
- The Crawlee tier restores the stored session after its context is made and before its navigation, inside the
  navigation time limit of Crawlee.
- A state with IndexedDB of more origins than `SESSION_REPLAY_MAX_ORIGINS_RESTORED_ALONE` keeps a stored IndexedDB a
  browser cannot restore until a new save, and replays without it.
- A failed restore for another reason, such as a full disk, replays that stored state without IndexedDB in each copy
  for up to an hour, even when the cause is gone.
- A key path array whose parts reach one array is accepted, as both browsers restore it.
- A request to a host with a trailing dot carries no stored cookie, as in both browsers.
- A metric label of a host under a private suffix, or of a host in capitals, differs from the label of an earlier
  release.
- A state with many origins costs one navigation per origin for every context Chromium makes from it, about 10 ms for
  an origin of the session's own site and about 38 ms for an origin of another site, measured. 500 origins of the own
  site cost 4.86 seconds on every replay, and the import does not refuse them for their size. Origins of other sites
  that hold localStorage or IndexedDB beyond `SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS` are left out of the replay
  whole, so a login kept there is not restored.
- A NoVNC save of a new login after a capped replay stores no origin the replay left out, so the stored session loses
  them (owner decision 163). A solved CAPTCHA keeps at most `SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS` of them (owner
  decision 165), and none when the stored login changed while the window was open.
- A NoVNC save of a new login stores no cookie of another site, localStorage item, IndexedDB database or IndexedDB
  record it holds as the replay of the old login gave it, also when the new account needed it unchanged. When the
  IndexedDB of the window could not be read, the new login stores no IndexedDB of other sites at all.
- A solved CAPTCHA after the human changed account in the window keeps no origin the replay left out.
- A save of a new login that finds the stored session changed on each of its 3 reads saves the record built from its
  last read over the stored one, so the save of another copy in that moment is lost. Any other save that gives up
  keeps only its WAF clearance, or nothing, so a solved CAPTCHA can be lost under heavy contention.
- While Redis fails, no session is saved and none is read: a solved CAPTCHA or a new NoVNC login is not stored, and
  the human has to solve or log in again once Redis is back. Every read in that time runs as if no session was stored.
- A NoVNC window whose stored login changed, was cleared, expired out of Redis or was replaced by a record of WAF
  clearance only after it opened saves only its WAF clearance for the rest of its life, also when the human then
  solved a CAPTCHA on a login that would have been fine to keep.
- An item or a record stored under two forms of one origin, such as `https://App.example.com` and
  `https://app.example.com`, counts as one for the save of a new login.
- A save of a new login drops a part of another site the replay gave even when the new account set it to a new value
  under the same identity, so a login provider shared by both accounts is logged in again on the next window.
- A save of a new login drops a part of the site itself the old login left unchanged, so a site that keeps one session
  cookie across a login, without a new value, loses it, and a long-lived device cookie the login did not change is
  dropped too.
- A window whose stored login changed while it was open, also through a removal of IndexedDB a browser could not
  restore, saves only its WAF clearance.
- With more origins of other sites than `SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS`, an origin that holds only analytics or
  consent keys, or only the databases the Firebase SDK keeps without a login, is left out before one that holds login
  state.
- A store whose layout is long and whose records hold few values can spend its key budget and lose its later records,
  at the import and at every save.
- A save of a new login drops each own-site part the window held with the same value at its last poll that still showed
  the login wall, so a device id the site set before the login is dropped, and in a sign-in in steps a session cookie
  set at the password step and unchanged at a later wall poll for a second factor is dropped too.
- While Redis fails, `POST /api/v2/web/session/import` and `POST /api/v2/web/session/clear` answer 503 `storage_unavailable`
  and the MCP tool `session_clear` fails with `storage_unavailable: `, and a NoVNC window with a new login polls on
  until its save succeeds or the window times out.
- While Redis fails, every crawl job route and tool, and the close of a NoVNC window that another container owns, answers
  503 `storage_unavailable` on REST and `storage_unavailable: ` on MCP. A close whose request reached Redis before a later
  call failed still closes the window at the owner's next poll, although it answered 503.
- A `REDIS_URL` that is set but is no Redis URL, or whose scheme is not `redis` or `rediss`, stops the service at
  startup. A Redis reached through a Unix socket (`unix://`) is not supported. A `REDIS_URL` that does not start with
  the lowercase `redis://` or `rediss://`, or whose password holds an unencoded `/` or another reserved character that
  redis-py cannot read or that leaves an `@` after the host, stops it too, so such a password must be percent-encoded.
  The startup banner shows the host and port of Redis, never its password or user name.
- The service needs Redis and keeps no session in memory. An empty `REDIS_URL` stops it at startup, and so does a URL
  with no host.
- `REDIS_URL` takes only the query keys of the written list, `socket_timeout`, `socket_connect_timeout`,
  `socket_keepalive`, `health_check_interval`, `max_connections`, `retry_on_timeout` and `client_name`, and on a
  `rediss://` URL also `ssl_cert_reqs`, `ssl_ca_certs`, `ssl_ca_path`, `ssl_certfile`, `ssl_keyfile`, `ssl_password` and
  `ssl_check_hostname`, each with a value its rule accepts. Any other key, a value out of range, a key given twice, and a
  user name, password or client name that is no UTF-8 stop the service at settings load, never at the first
  connection. A key redis-py adds in a later version stays refused until the list names it.
- A missing certificate file, a wrong key password or a TLS value only the TLS layer reads fails at the first TLS
  connection, because the service reads no certificate file when the settings load.
- While Redis fails, `POST /api/v2/web/session/status` and `POST /api/v2/web/session/establish` answer 503
  `storage_unavailable`, the MCP tools `session_status` and `session_establish` fail with `storage_unavailable: `, a
  solved CAPTCHA in a NoVNC window is not reported as resolved and the window polls on until its save succeeds or the
  window times out, and a read still runs as if no session was stored.
- Every read that may use the read cache reads the stored session record of its site twice more, once for its cache key
  and once before it stores its answer, and computes the digest of the stored auth state each time off the event loop,
  and once more for each stored session replay of its tiers.
- A `REDIS_URL` with a path such as `/0/extra` or `/abc`, a database number of more than 5 digits, port 0, or
  `redis+unix` anywhere in it stops the service at settings load.
- Under compose `REDIS_URL` reaches the service only as the file `/run/secrets/redis_url`, which needs Docker Compose
  2.6.0 or newer. `REDIS_URL` and `REDIS_URL_FILE` set together, or a `REDIS_URL_FILE` the service cannot read, stop it
  at settings load. A native run keeps reading the variable.
- Under compose `PROXY_URL` and `CRAWL_PROXY_URL` reach the service only as files as well. A secret file above 65536
  bytes, or a secret setting that names a FIFO or a device, stops the service at settings load.
- An AWS key variable in the environment of the service stops it at settings load, an empty one too. The object store
  then takes its keys from `OBJECT_STORE_S3_ACCESS_KEY_FILE` and `OBJECT_STORE_S3_SECRET_KEY_FILE`, or with both empty
  from the role-based credential chain of boto3.
- In the development compose file `MINIMAX_API_KEY` stands in for an empty `EXTRACTION_LLM_API_KEY` only while
  `EXTRACTION_LLM_BASE_URL` is unset, so a custom extraction endpoint never receives the MiniMax key.
- A read of a site whose stored auth entry holds no login state, or whose login expired between its session check and
  the tier replay, is not cached.
- A read of a site whose stored IndexedDB failed to restore is not cached while that process remembers the failure, at
  most one hour.
- A read an HTTP tier answers is not cached while the stored login of its site holds login state in localStorage or
  IndexedDB.
- Every NoVNC window of a container draws on one display and x11vnc runs with `-shared`, so a person helping in one
  window sees every other window open at that moment, and the sites and profiles they show. This is fine while one
  operator owns every profile, and it needs a display per window once profiles belong to different people.
- A container without the seccomp profile `chromium-sandbox.json`, one with `apparmor=unconfined` on Ubuntu 23.10 or newer,
  or a host that lets no unprivileged user create a user namespace, stops the service at start while `BROWSER_SANDBOX_ENABLED` is `true`.
- The profile is a copy of one Docker version's default, so a system call a later Docker default allows stays refused until
  the copy is renewed. The profile allows `clone` and `unshare` to every process of the container, which gives the kernel's
  user namespace code to a process that is already taken over.
- The start of a container takes about half a second longer, for the Chromium the startup check starts.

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
