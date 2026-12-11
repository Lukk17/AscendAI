# web-search-authenticated-sessions Specification

## Purpose

Defines how ascend-web-hunter captures a browser session for a site, stores it under a domain and a named profile with independent auth and WAF lifetimes, and replays it into whichever fetch tier can carry it, so a login completed once by a human is reused headlessly on later reads instead of being discarded. Also covers the session management API (establish, status, clear), the validation that slides an actively used auth lifetime, and the routing rule that a stored session is replayed by the tier that earned it.

## Requirements

### Requirement: Captured session includes full browser storage state

When a session is captured by the NoVNC login monitor, the service SHALL persist the full Playwright `storage_state`, meaning cookies including httpOnly cookies, per-origin localStorage AND per-origin IndexedDB, not only `context.cookies()`. The persisted blob SHALL be sufficient to reconstruct an authenticated browser context. The Firebase databases that hold no login are still saved and restored.

#### Scenario: Human logs in to a site via NoVNC

- **WHEN** a user completes a login for `linkedin.com` in the NoVNC browser
- **THEN** the stored session for that domain contains the httpOnly auth cookies (e.g. `li_at`)
- **AND** it contains the page's localStorage entries and IndexedDB databases captured via `context.storage_state(indexed_db=True)`

### Requirement: Stored session is replayed into every fetch tier

Every fetch tier that can carry a session SHALL load the stored session for the target domain/profile and inject it before fetching: curl_cffi via request cookies, Playwright, Patchright, Camoufox, the NoVNC window and the browser download step via `new_context(storage_state=...)`, and Crawlee via `set_storage_state` before its navigation, with cookies, localStorage and IndexedDB. A tier MUST NOT start an anonymous context when a session exists for the target.

#### Scenario: Authenticated headless read after login

- **WHEN** a session exists for `linkedin.com` and a read for a `linkedin.com` URL escalates to the Playwright tier
- **THEN** the Playwright context is created with the stored `storage_state`
- **AND** the response is the authenticated page, not the logged-out/anonymous version

#### Scenario: Authenticated read on a patched-browser tier

- **WHEN** a session exists for `linkedin.com` and a read for a `linkedin.com` URL reaches `4a-patchright` or `4b-camoufox`
- **THEN** that tier's context is created with the stored `storage_state`

#### Scenario: No session present

- **WHEN** no session exists for the target domain/profile
- **THEN** each tier fetches anonymously exactly as before
- **AND** no error is raised for the missing session

### Requirement: Auth and WAF cookies expire independently

A stored session SHALL separate long-lived auth state from short-lived WAF clearance into two record sets with independent, configurable TTLs (auth default 14 days and sliding on a successful authenticated read; WAF default 30 minutes). Both sets SHALL be merged when injected.

#### Scenario: WAF clearance expires but login survives

- **WHEN** more than the WAF TTL but less than the auth TTL has elapsed since login
- **THEN** the auth cookies are still returned by the session store
- **AND** the expired WAF cookies are not returned

### Requirement: Single-user named session profiles

The session store SHALL be keyed by domain and an optional `profile` label (default `"default"`), so a single local user can hold multiple accounts per site. The `profile` label matches `[A-Za-z0-9_-]{1,64}` and implies no authentication or cross-caller isolation. A bad profile answers `invalid_profile` on every entry point, and an empty profile means the default.

#### Scenario: Two profiles for one domain

- **WHEN** a session is established for `linkedin.com` with profile `work` and another with profile `personal`
- **THEN** the two sessions are stored independently and neither overwrites the other
- **AND** a read specifying `profile=work` injects the `work` session

### Requirement: Session validation slides the auth TTL

The service SHALL expose a validation operation that reports whether a stored session for a domain and profile is still usable. Validation SHALL check that the auth TTL has not lapsed and that the stored record still carries login state, meaning a cookie, a localStorage entry or an IndexedDB record the site set on its own origin. On success validation SHALL slide the auth TTL so an actively used login does not expire under a caller.

#### Scenario: Valid session is validated

- **WHEN** validation runs for a domain and profile whose stored record is within the auth TTL and carries cookies
- **THEN** validation succeeds
- **AND** the auth TTL for that record is slid forward

#### Scenario: A login kept only in localStorage is valid

- **WHEN** validation runs for a domain and profile whose stored record is within the auth TTL, carries no cookie and
  carries a localStorage entry of the site's own origin
- **THEN** validation succeeds, the status operation reports `active`
- **AND** a later read in a browser tier starts from that localStorage entry

#### Scenario: Lapsed or empty session is validated

- **WHEN** validation runs for a domain and profile whose auth TTL has lapsed, or whose stored record carries no
  cookie, no localStorage entry and no IndexedDB record of the site's own origin
- **THEN** validation fails
- **AND** the auth TTL is not slid

#### Scenario: A read of a target with a live login

- **WHEN** a read targets a domain and profile whose stored record carries auth cookies within the auth TTL
- **THEN** validation runs before the tier chain, succeeds, and slides the auth TTL
- **AND** the tier chain runs as it otherwise would

#### Scenario: A read of a target with no stored session

- **WHEN** a read targets a domain and profile with no stored record, or one whose record carries only WAF
  cookies
- **THEN** no validation gate applies
- **AND** the tier chain runs as it otherwise would

### Requirement: A logged-out page is never accepted as extracted content

Because validation is not a network probe, the guarantee that a read does not silently return a logged-out page rests on detection rather than on session state. Every response SHALL be scanned for login and challenge signatures before it is accepted as content, and a URL that is itself a known login redirect SHALL be routed to the human-intervention tier without being fetched by the cheap tiers first.

#### Scenario: Read lands on a login wall

- **WHEN** a fetched page carries a login signature
- **THEN** the orchestrator escalates or raises the human-intervention signal
- **AND** the login page is not returned as successfully extracted content

#### Scenario: Requested URL is itself a login redirect

- **WHEN** the requested URL matches a known login-redirect pattern
- **THEN** the read goes straight to the human-intervention tier

### Requirement: A redirect onto a login path with a second login sign is a login wall

A read whose final address has a path segment from the catalogue's `login_path_segments` (`login`, `log-in`, `signin`, `sign-in`, `logon`, compared without a file extension) while the requested address has none, and that carries a second login sign, SHALL be a login wall in every read tier, whatever the page's title, score, rich content or size.

#### Scenario: Read redirected to a login page

- **WHEN** an anonymous read of `https://old.reddit.com/r/programming/` is redirected to `https://old.reddit.com/login/?reason=lor2&dest=...`, which answers 200 with the title `Welcome to Reddit`, no password input outside shadow roots and a score below the threshold
- **THEN** every read tier raises a login wall with the intervention type `login`
- **AND** the read answers HTTP 428 with `code` `human_intervention_required` and `intervention_type` `login`, never a successful read of the login page

#### Scenario: A login path with no second login sign stays content

- **WHEN** a read is redirected to `/en/login/reset-password` or `/docs/login/sso-setup`, and the final address carries no return parameter and the page no password input
- **THEN** the landing rule does not make it a login wall and the page is judged by the other rules

#### Scenario: An article that links to its login page stays content

- **WHEN** a read of an article ends at the article's own address and the article carries a link to the site's login page
- **THEN** the link does not make it a login wall and the article is returned as content

### Requirement: The second login sign, and a login landing stops the tier ladder

The second sign SHALL be a query parameter of the final address named in the catalogue's `login_return_parameters` (`next`, `dest`, `return_to`, `returnTo`, `redirect`, `redirect_uri`, `continue`, `from`, compared without case) or a password input on the page. When the login wall came from this rule, the read SHALL stop climbing the tier ladder: it SHALL go straight to the human-intervention tier when that tier is allowed, and SHALL end with `reason` `login_required` when it is not.

#### Scenario: A login landing skips the remaining anonymous tiers

- **WHEN** the first tier of a read lands on a login page through the landing rule
- **THEN** no further anonymous tier runs
- **AND** the read goes straight to the human-intervention tier when it is allowed, or ends with `reason` `login_required` when it is not

### Requirement: The NoVNC monitor counts login pages by address and by visible password input

The NoVNC monitor SHALL count such a page, and an address that matches a known login-redirect pattern, as a login page until the window has seen a login wall, and after that only while its origin and path equal a login address the window already saw as a wall, whatever its query. The NoVNC monitor SHALL also count a page with a visible password input as a login page, also when that input sits inside an open shadow root, found with Playwright's locator `input[type=password]:visible`.

#### Scenario: A finished login that ends on a login path resolves

- **WHEN** a NoVNC login window has seen the login wall and the site, after the login, ends on `/login/callback?next=...` or `/signin/callback` with content and a new login cookie
- **THEN** neither the landing rule nor the login-redirect address check keeps that page a login page, and the window saves the login

#### Scenario: A window whose page never loaded saves nothing and does not count as solved

- **WHEN** the first navigation of a NoVNC window fails and the page is not an `http` or `https` address
- **THEN** no session is stored and no solved result is recorded
- **AND** a page that loads later in the same window is judged as usual

#### Scenario: A window waiting for a person opens no extra tab

- **WHEN** a NoVNC window waits for a person on a page that embeds a frame of another origin
- **THEN** no poll opens an extra tab and the window focus does not change while it waits

#### Scenario: A password input inside a shadow root keeps the page a login page

- **WHEN** a NoVNC login window shows a page whose only visible password input sits inside an open shadow root of a web component
- **THEN** the page is a login page, and a new site cookie while it shows does not resolve the window

### Requirement: A hidden password input or a cookie set on a login page resolves nothing

A hidden password input SHALL NOT make the page a login page. A cookie or localStorage entry the site sets while the window shows a login page SHALL NOT resolve the window.

#### Scenario: A window that stays on the login address does not resolve

- **WHEN** a NoVNC login window saw `https://old.reddit.com/login/?reason=lor2&dest=...` as a login wall, still shows that origin and path, and the site sets a new cookie of its own
- **THEN** the page is still a login page, the window does not resolve and no session is saved

### Requirement: Session management API and per-request profile

The service SHALL expose, over both REST and MCP, a proactive operation to establish a login for a domain (optionally a
profile) that opens the NoVNC flow and returns the VNC URL.

#### Scenario: Proactively establish a login

- **WHEN** the establish operation is called for `linkedin.com` with profile `work`
- **THEN** the response returns a usable NoVNC URL for the user to complete login
- **AND** after login the captured session is stored under domain `linkedin.com`, profile `work`

### Requirement: The session-status query reports the state, the auth TTL and the last window

The service SHALL expose, over both REST and MCP, a session-status query returning `active | expired | none`, remaining
auth TTL, last-validated time, and `last_window`, the result of the last intervention window for that domain and profile
(`flow_id`, `intervention_type`, `outcome` and `finished_at`), or null when no window ended within the auth TTL.

#### Scenario: Query session status

- **WHEN** the status operation is called for a domain with a valid stored session
- **THEN** the response reports `active` with a positive remaining auth TTL

#### Scenario: The status names a window that closed because the site was already logged in

- **WHEN** an establish opens a window on a site where the stored login is still valid, and the window closes at once
- **THEN** the status operation for that domain and profile reports `last_window` with the window's `flow_id` and the
  `outcome` `already_authenticated`

### Requirement: An idempotent clear operation deletes a stored session

The service SHALL expose, over both REST and MCP, an idempotent clear operation that deletes the stored session for a
domain and profile and purges that domain's cached read results.

#### Scenario: Clear a session that was never stored

- **WHEN** the clear operation is called for a domain and profile that carry no stored session
- **THEN** the call succeeds and reports that no session existed, rather than failing

### Requirement: The read operation takes optional profile, output format and starting tier fields

The service SHALL expose, over both REST and MCP, on the read operation, an optional `profile` field, an optional
`output_format` field, and an optional starting `tier` field.

`output_format` SHALL accept `text` or `structured` and SHALL default to `text`. `tier` SHALL accept one of the named
strategy tiers and SHALL be unset by default, in which case `heavy_mode` and a stored session decide where the chain
starts, unchanged. Both fields SHALL be part of the read cache key.

#### Scenario: Read with neither new field

- **WHEN** a read is requested over REST or MCP with neither `output_format` nor `tier`
- **THEN** the response is the flat content shape and the chain starts where it started before those fields existed

### Requirement: The last window result is read from shared storage first

The window result behind `last_window` SHALL be read from shared storage, so `last_window` is null once its record there
was deleted. The copy kept in the process SHALL be read only when shared storage is not configured or its read fails.

#### Scenario: A deleted window result clears last_window

- **WHEN** the shared-storage record `novnc_window_result:<domain>:<profile>` of a finished window is deleted while the container runs
- **THEN** the status operation for that domain and profile reports `last_window` null

#### Scenario: The process copy answers while shared storage cannot be read

- **WHEN** a window finished and the next read of its shared-storage record fails
- **THEN** the status operation reports `last_window` from the copy kept in the process

### Requirement: An expired stored session is reported, not used blindly

When a read targets a domain and profile whose stored record carries auth login state and validation fails, the read
SHALL return a `session_expired` outcome without running any tier. The outcome SHALL name the domain, the profile,
and the operation that re-establishes the session. It SHALL NOT be reported as a generic failure and the read SHALL
NOT fall back to an anonymous fetch of the same URL.

#### Scenario: Read against a lapsed login

- **WHEN** a read targets a domain and profile whose stored auth cookies have lapsed
- **THEN** the caller receives the `session_expired` outcome naming the domain and the profile
- **AND** no extraction tier runs

#### Scenario: The outcome is not a generic failure

- **WHEN** a read returns `session_expired`
- **THEN** the outcome is distinguishable from the all-tiers-failed and budget-exhausted outcomes
- **AND** it carries the next step the caller can take

### Requirement: The expired-session gate runs before the read cache

The gate SHALL be applied before any cached result for the request is served, so the outcome does not depend on whether
an earlier read of the same URL is still cached.

#### Scenario: A cached read does not mask an expired session

- **WHEN** a read whose result is still cached is repeated after its stored session has lapsed
- **THEN** the caller receives the `session_expired` outcome rather than the cached content

### Requirement: Import a captured browser storage state through the REST API

ascend-web-hunter SHALL expose `POST /api/v2/web/session/import` accepting `url`, an optional `profile`, a Playwright `storage_state` (`cookies` and `origins`, each origin with its `localStorage` and an optional `indexedDB` in Playwright's own shape) and an optional `user_agent`. The endpoint SHALL NOT refuse a storage state for its size or for its number of cookies.

#### Scenario: The read cache of every instance is cleared

- **WHEN** two ascend-web-hunter instances hold a cached anonymous read of `https://www.example.net/` and a caller imports a session for that URL through the first instance
- **THEN** the import triggers the same domain purge a session clear triggers
- **AND** a following read of that URL on the second instance is not answered from its cache

#### Scenario: Imported session is replayed on the next read

- **WHEN** a caller imports a storage state holding a valid `saucedemo.com` login cookie for `https://www.saucedemo.com/inventory.html` with profile `e2e`
- **THEN** the answer is `200` with `domain` `saucedemo.com` and `profile` `e2e`
- **AND** a following read of `https://www.saucedemo.com/inventory.html` with `profile=e2e` returns the logged-in page instead of the login wall

#### Scenario: Private address is refused

- **WHEN** a caller imports a storage state for `http://127.0.0.1/admin`
- **THEN** the answer is `400` with code `unsafe_uri`
- **AND** nothing is written to the session store
- **AND** no address lookup is made

#### Scenario: Every refusal is a problem body

- **WHEN** an import is refused with `unsafe_uri`, `invalid_profile` or `no_cookies_for_domain`
- **THEN** the answer has media type `application/problem+json`, `type` `https://ascend.ai/errors/` followed by the code with every `_` replaced by `-`, the `code` and a `traceId` of 32 lower case hex characters

#### Scenario: Imported session is reported active

- **WHEN** a caller imports a storage state for `https://www.example.net/` with profile `e2e-import` and then asks `POST /api/v2/web/session/status` for that URL and profile
- **THEN** the status answer is `active`
- **AND** the stored record names `import` as its provenance

#### Scenario: Large storage state is accepted

- **WHEN** a caller imports a storage state holding 1000 cookies for the URL's registrable domain
- **THEN** the answer is `200`
- **AND** all 1000 cookies are stored

#### Scenario: A login held only in localStorage is accepted

- **WHEN** the storage state holds no cookie and one localStorage entry on the origin `https://www.saucedemo.com` and the URL is on `saucedemo.com`
- **THEN** the answer is `200`
- **AND** the localStorage entry is stored for that site

#### Scenario: Cookies for another site only

- **WHEN** every cookie in the storage state belongs to `example.org` and the URL is on `saucedemo.com`
- **THEN** the answer is `400` with code `no_cookies_for_domain`
- **AND** nothing is written to the session store

#### Scenario: Foreign cookies are dropped

- **WHEN** the storage state holds two `saucedemo.com` cookies and one `example.org` cookie
- **THEN** the answer is `200` with `dropped_cookies` equal to `1`
- **AND** the stored record holds no `example.org` cookie

#### Scenario: Invalid profile is refused

- **WHEN** a caller imports with profile `../work`
- **THEN** the answer is `400` with code `invalid_profile`

### Requirement: A stored session of any producer starts the read at the browser tiers

When a session is stored for the target domain and profile, the URL is no known login redirect, and the caller sent no `tier`, the orchestrator SHALL start the chain at the first browser tier, `4-playwright_stealth`, whatever tier produced the session. The orchestrator SHALL NOT read the producer to choose where the chain starts, and every browser tier SHALL replay the stored session, whatever browser family earned it.

#### Scenario: Stored session captured by a browser

- **WHEN** a read targets a domain whose stored session was produced by a browser tier
- **THEN** the read starts at `4-playwright_stealth`

### Requirement: The store records every producer, and only `import` and `login-seed` mark a login

The store SHALL still record the producer on every save, in the auth entry and in the WAF entry. Of the producers, only `import` and `login-seed` SHALL mark the auth entry a login on their own.

#### Scenario: Stored session from an import

- **WHEN** a read targets a domain whose stored session was imported through the REST API
- **THEN** the read starts at `4-playwright_stealth`
- **AND** the stored auth entry counts as a valid login while its auth TTL lasts

### Requirement: A replayed session carries the stored user agent

Every tier that replays a stored session SHALL send the user agent a browser of the same browser family saved with the session, because a pass cookie such as `cf_clearance` is valid only with the user agent that earned it. A tier SHALL NOT send a user agent that a browser of the other family saved. `4b-camoufox` is the one exception and keeps its drawn Firefox identity. For a read with a stored user agent the Crawlee tier SHALL NOT draw a fingerprint of its own.

#### Scenario: The stored user agent travels with the session

- **WHEN** a session saved by a Chromium browser with a user agent exists and a read reaches the fast tiers, `4-playwright_stealth`, `4a-patchright`, `5-crawlee_adaptive`, the browser download step or the NoVNC window
- **THEN** that tier sends the stored user agent

#### Scenario: A clearance earned in Firefox is not replayed by a Chromium tier

- **WHEN** `4b-camoufox` earned `cf_clearance` and saved it with its Firefox user agent, and a read then reaches a Chromium tier
- **THEN** that tier does not send the Firefox user agent
- **AND** it sends the user agent a Chromium browser saved for the login, or its own when there is none

#### Scenario: Camoufox keeps its own user agent

- **WHEN** a session saved with a user agent exists and a read reaches `4b-camoufox`
- **THEN** the tier restores the stored cookies, localStorage and IndexedDB and sends its own drawn user agent

### Requirement: The stored user agent is kept with its browser family

The service SHALL store the browser family, `chromium` or `firefox`, next to the user agent of the stored login and of the stored WAF clearance. While the WAF clearance is valid, its user agent SHALL win over the user agent of the login. The fast tiers, the crawl fetches and the direct step of a download impersonate Chromium and SHALL count as `chromium`.

#### Scenario: The user agent of a valid clearance wins over the login

- **WHEN** a stored login was saved with one Chromium user agent, a newer `cf_clearance` that is still valid was saved with another, and a read reaches a Chromium tier
- **THEN** that tier sends the user agent the clearance was saved with

### Requirement: A user agent with no stored family is classified by its text

A record saved before the family was stored, and an imported session, SHALL count as `firefox` when the user agent names `Firefox/` and not `Chrome/`, and as `chromium` otherwise.

#### Scenario: A record saved before the family was stored

- **WHEN** a stored record carries a user agent that names `Firefox/` and not `Chrome/`, and no browser family
- **THEN** only a Firefox tier gets that user agent

### Requirement: An unreadable IndexedDB never loses a captured login

When the NoVNC monitor saves a window and the browser cannot serialize its IndexedDB, the monitor SHALL save the cookies and the localStorage of the window and log a warning. A browser that is gone SHALL end the window as before.

#### Scenario: An IndexedDB the browser cannot serialize

- **WHEN** the window is saved and the browser fails to serialize its IndexedDB
- **THEN** the stored session holds the cookies and the localStorage of the window

### Requirement: A fallback save never replaces a stored login with less

When a login window saw the login only in IndexedDB and the save then falls back to cookies and localStorage, the monitor SHALL save without replacing the stored login, SHALL NOT report the window resolved, and SHALL keep polling. A login the fallback still holds in a cookie or a localStorage entry SHALL resolve the window as before.

#### Scenario: A login seen only in IndexedDB that the save cannot capture

- **WHEN** a login window saw a new IndexedDB record of the site and no new cookie or localStorage entry, and the save falls back to no IndexedDB
- **THEN** the stored login stays, the window is not resolved, and the next poll looks again

#### Scenario: A cookie login with an unreadable IndexedDB

- **WHEN** a login window saw a new login cookie of the site, and the save falls back to no IndexedDB
- **THEN** the window resolves and the stored login is replaced by the saved cookies and localStorage

### Requirement: A stored user agent fits in one header line

The service SHALL store and send a user agent only when it is printable ASCII, 0x20 to 0x7E, of 1 to 512 characters, with no space at either end. A browser capture whose user agent breaks this rule SHALL still be saved, without a user agent. A stored user agent that breaks the rule, saved before the rule existed, SHALL NOT be sent, and the tier SHALL send its own user agent instead.

#### Scenario: A capture whose user agent holds a line break

- **WHEN** a browser tier saves a session whose user agent holds `\r\n`
- **THEN** the session is saved with its cookies and without a user agent

#### Scenario: A stored user agent with a line break on the fast tier

- **WHEN** a record saved before the rule holds a user agent with `\r\n` followed by a header line, and a read reaches the curl_cffi tier
- **THEN** the request carries the drawn user agent and no extra header line

### Requirement: The import accepts only a browser user agent

`POST /api/v2/web/session/import` SHALL refuse with `400 validation`, before it stores anything, a `user_agent` that breaks the one header line rule or that names neither `Chrome/` nor `Firefox/`. An import without a `user_agent` SHALL stay accepted.

#### Scenario: A user agent the import refuses

- **WHEN** an import carries a `user_agent` with `\r\n` inside, with `\n` at the end, of only spaces, of more than 512 characters, or of Safari
- **THEN** the answer is `400` with code `validation`
- **AND** the stored record is unchanged

#### Scenario: A Chrome user agent of exactly 512 characters

- **WHEN** an import carries a `user_agent` of exactly 512 characters that names `Chrome/`
- **THEN** the answer is `200` and the user agent is stored

### Requirement: A cleared wall keeps the user agent the tier set

When a browser tier saves the clearance it earned, the user agent stored with it SHALL be the one the tier set on its browser context. Only a tier that set none SHALL read the user agent its page reports. The one header line rule SHALL apply either way, so a page cannot choose the stored user agent of a tier that set one.

#### Scenario: A page that reports another user agent

- **WHEN** a `4-playwright_stealth` read meets a Cloudflare wall whose page overrides `navigator.userAgent`, sets `cf_clearance` and moves on to content
- **THEN** the stored WAF entry holds the user agent the tier set on its context, never the one the page reported

### Requirement: One replay reads one record of one browser family

A tier SHALL take the cookies, the localStorage, the IndexedDB and the user agent it replays from one load of the stored record. WAF cookies a browser of the other family saved SHALL be left out together with their user agent, so the cookies and the user agent of one replay always come from one record and one family.

#### Scenario: A Firefox clearance beside a Chromium login

- **WHEN** the record holds a `cf_clearance` saved by `4b-camoufox` and a login saved by a Chromium browser, and a Chromium tier replays it
- **THEN** the tier gets the login cookies and the login user agent and no `cf_clearance`
- **AND** the record is loaded once

### Requirement: The import refuses an IndexedDB structure Playwright cannot restore

An imported `origin` SHALL be exactly `scheme://host` or `scheme://host:port` with scheme `http` or `https`. A database `version` SHALL be at most 9007199254740991. Database names in one origin, store names in one database and index names in one store SHALL be unique. A break of any of these SHALL answer `400 validation` and store nothing.

#### Scenario: Two stores of one name

- **WHEN** a database of the import holds two stores named `items`
- **THEN** the answer is `400` with code `validation`
- **AND** the stored record is unchanged

#### Scenario: An origin with a path

- **WHEN** an imported origin is `https://www.example.net/account`
- **THEN** the answer is `400` with code `validation`

### Requirement: The import refuses an IndexedDB key Playwright cannot restore

A record SHALL NOT carry a key in a store with a key path, and SHALL carry one in a store with no key path and no `autoIncrement`. In a store with a key path and no `autoIncrement`, a plain `value` SHALL hold a valid key at that path. No two records of a store SHALL share a key. A `key` SHALL be a number, a string or an array of those, a key path SHALL be valid, and `autoIncrement` SHALL NOT go with `keyPathArray`. A break SHALL answer `400 validation`.

#### Scenario: Two records of one key

- **WHEN** two records of one store carry the key `1`
- **THEN** the answer is `400` with code `validation`
- **AND** the stored record is unchanged

#### Scenario: A key in a store with a key path

- **WHEN** a record carries `key` in a store whose `keyPath` is `id`
- **THEN** the answer is `400` with code `validation`

#### Scenario: A value without its key

- **WHEN** a store has the `keyPath` `fbase_key` and no `autoIncrement`, and a record's `value` holds no `fbase_key`
- **THEN** the answer is `400` with code `validation`

### Requirement: The import refuses an encoded IndexedDB value Playwright cannot read

A `keyEncoded` or `valueEncoded` SHALL be a value in the format of the serializer Playwright's capture writes and its restore parses, and a `keyEncoded` SHALL also decode to a valid IndexedDB key. A break SHALL answer `400 validation` and store nothing. Every record shape Playwright's capture writes and its restore accepts SHALL stay accepted.

#### Scenario: An encoded value of an unknown shape

- **WHEN** a record carries `valueEncoded` `{"h": 1}`
- **THEN** the answer is `400` with code `validation`

#### Scenario: Every shape Playwright writes

- **WHEN** a record carries an encoded date, an encoded array, a typed array or a plain value, as Playwright's capture writes them
- **THEN** the answer is `200` and the record is stored as sent

### Requirement: A live IndexedDB read has one budget per origin

One live read of an origin in a NoVNC login window SHALL spend at most 1048576 characters over its localStorage first and then its databases, names counted, read at most 64 databases of 64 stores, and skip a name above 256 characters. What it did not reach SHALL be judged as last read. One poll SHALL read each origin once and at most 16 origins, and not read an origin whose last read still runs in the page.

#### Scenario: A thousand databases and a ten megabyte name

- **WHEN** a frame of the site holds 1000 small databases and one database with a name of 10 MB
- **THEN** the poll answers within `NOVNC_COOKIE_SYNC_POLL_SECONDS` and the origin is not read twice at once
- **AND** the read returns 64 databases, never the long name, in under 1048576 characters

#### Scenario: Databases above the budget together

- **WHEN** a frame holds eight databases of 200000 characters each
- **THEN** the read stops before the eighth and stays within its budget

#### Scenario: A localStorage above the budget

- **WHEN** a frame of the site holds 1048577 characters of localStorage
- **THEN** the read returns neither its localStorage nor its IndexedDB
- **AND** the localStorage of the origin is judged as last read

#### Scenario: More site origins than one poll reads

- **WHEN** the window shows frames of 18 origins of the site
- **THEN** one poll reads the first 16 of them

### Requirement: A saved session holds only IndexedDB records Playwright can restore

Every save of a session, a NoVNC capture, a tier capture and an import alike, SHALL check each IndexedDB record with the record rules of the import, in the order Playwright adds them, and SHALL leave out each record Playwright cannot restore while keeping every other one. One warning line SHALL name the site and the number of databases that lost a record, and never a value.

#### Scenario: A falsy key in a real Chromium capture

- **WHEN** a real Chromium capture holds a store with no key path and no `autoIncrement` whose keys are `0`, `""` and `login`, and the capture is saved
- **THEN** the saved session holds only the record of `login`
- **AND** a context restored from it opens and holds that record

### Requirement: The import refuses a record that breaks a unique index or has no value

In a store with a key path, every record SHALL carry a `value` or a `valueEncoded`. Two records of one store SHALL NOT share a key of a unique index, read from the plain `value` or from the `valueEncoded` as Playwright parses it, each item of an array counting once for a `multiEntry` index. A break SHALL answer `400 validation` and store nothing.

#### Scenario: Two records of one unique index key

- **WHEN** a store has a unique index on `uid` and two records whose plain values both hold the `uid` `u`
- **THEN** the answer is `400` with code `validation`
- **AND** the stored record is unchanged

#### Scenario: A unique index key repeated inside encoded values

- **WHEN** two records carry `valueEncoded` objects that both hold the `uid` `u`
- **THEN** the answer is `400` with code `validation`

### Requirement: The import reads the keys of an encoded value as Playwright parses it

A key SHALL be read from a `valueEncoded` object or array as Playwright parses it. A date SHALL be in the exact form `Date.toISOString` writes, or `null`, and dates SHALL compare as milliseconds since 1970. A number too large for a double SHALL be no key. In an `autoIncrement` store a value SHALL NOT hold a value at its key path that is no key, and SHALL take its generated key. A break SHALL answer `400 validation`.

#### Scenario: An encoded value without its in-line key

- **WHEN** a store has the `keyPath` `fbase_key` and no `autoIncrement`, and a record holds only `{"valueEncoded": {"o": [], "id": 1}}`
- **THEN** the answer is `400` with code `validation`

#### Scenario: Two date keys of one moment

- **WHEN** two records carry the `keyEncoded` dates `null` and `1970-01-01T00:00:00.000Z`
- **THEN** the answer is `400` with code `validation`

#### Scenario: A key of 400 digits

- **WHEN** a record carries a `key` of 400 digits
- **THEN** the answer is `400` with code `validation`, never `500`

### Requirement: The import refuses a number that is not finite

An imported storage state SHALL NOT hold `NaN`, `Infinity` or `-Infinity` anywhere, in a cookie, a key, a value or an encoded field, nested or not. Such a body SHALL answer `400 validation` and store nothing. No session record holding such a number SHALL be stored, and one read back from Redis SHALL count as no record, because Playwright's driver ends with every page it serves when it receives one.

#### Scenario: A cookie expiry of NaN

- **WHEN** the raw import body holds `"expires": NaN`
- **THEN** the answer is `400` with code `validation`
- **AND** the stored record is unchanged

### Requirement: The import refuses a cookie or localStorage the browsers cannot restore

A cookie domain SHALL be one both browsers restore, and a cookie domain or origin host SHALL have at most 253 characters, the port and one trailing dot not counted, and no label of more than 63, checked before any decode. A longer host belongs to no site. Its path SHALL start with `/`, hold no NUL, line break or `;`, end in no space or tab, and `expires` SHALL be `-1` or 0 to 253402300799. An origin SHALL hold at most 5000000 UTF-16 code units of localStorage. A break answers `400 validation`.

#### Scenario: A host of 200000 characters

- **WHEN** an imported cookie domain or origin host is `xn--` followed by 200000 characters
- **THEN** the answer is `400` with code `validation` within one second

#### Scenario: An origin over the localStorage limit

- **WHEN** an imported origin holds 5000001 UTF-16 code units of localStorage names and values
- **THEN** the answer is `400` with code `validation`

#### Scenario: The limit stays under the browser quota

- **WHEN** a real Chromium and a real Camoufox restore an origin of 5000000 code units of localStorage
- **THEN** both contexts open, under the 5242880 code units both browsers allow per origin

### Requirement: The import accepts every cookie name and value both browsers restore

A cookie name SHALL hold no control character, `;` or `=`, and a value no control character or `;`. Neither SHALL start or end with a space, and together they SHALL take at most 4096 bytes of UTF-8. A space, a comma, a quote, a backslash or text that is not ASCII inside a name or a value SHALL be accepted, because Chromium and Camoufox both restore it. A break SHALL answer `400 validation`.

#### Scenario: A cookie value with a line break

- **WHEN** an imported cookie value holds a carriage return and a line feed
- **THEN** the answer is `400` with code `validation`
- **AND** the stored record is unchanged

#### Scenario: A cookie value real sites set is accepted

- **WHEN** an imported cookie value holds a space, a comma, a backslash, a quote inside and Polish letters
- **THEN** the answer is `200`
- **AND** the cookie is stored as it was sent

### Requirement: The import refuses a cookie prefix Chromium cannot restore

A cookie name that starts with `__Secure-`, `__Http-` or `__Host-` in any letter case SHALL be `secure`, a `__Http-` or `__Host-Http-` name SHALL also be `httpOnly`, and a `__Host-` name SHALL have a domain with no leading dot and the path `/`. A cookie with no name SHALL have a value, and that value SHALL start with none of these prefixes. A break SHALL answer `400 validation`.

#### Scenario: A host prefix on a domain cookie

- **WHEN** an imported cookie named `__Host-session` has the domain `.example.net`
- **THEN** the answer is `400` with code `validation`
- **AND** the stored record is unchanged

### Requirement: A saved session holds only cookies both browsers restore

Every save of a captured session SHALL leave out each cookie the import refuses, keep every other cookie, the localStorage and the IndexedDB, and log one warning with the site, the profile and the count of cookies left out, with no value. Camoufox keeps a cookie with a tab inside its value, and Chromium fails the whole context on it.

#### Scenario: A Camoufox capture with a tab in a cookie value

- **WHEN** Camoufox captures a login whose cookies include one with a tab inside its value
- **THEN** the saved session holds every other cookie and not that one
- **AND** a Chromium tier restores the saved session

### Requirement: A replay goes on without an IndexedDB Playwright cannot restore

Every tier that replays a stored session SHALL make its browser context through one helper. When Playwright answers that it cannot restore the IndexedDB, the helper SHALL restore once more without it, keeping the cookies and localStorage, and log one warning with no value. Any other failure SHALL be raised without a retry.

#### Scenario: A stored IndexedDB no rule reads

- **WHEN** the stored IndexedDB keys its store by the `href` of a URL object, which the object only inherits, and a Chromium tier reads a page of the site
- **THEN** the read succeeds and the page request carries the stored cookies
- **AND** the page sees the stored localStorage
- **AND** the next read makes one context

#### Scenario: Another context failure

- **WHEN** the context fails for a reason other than the IndexedDB restore
- **THEN** the failure is raised and the context is not made a second time

### Requirement: A failed restore removes the stored IndexedDB only for its data

The stored login SHALL lose an origin's IndexedDB only when a Chromium tier fails on its data alone, with a DataError, DataCloneError, ConstraintError, SyntaxError, TypeError or InvalidAccessError message Chromium was measured to give, or an aborted upgrade of a layout Chromium cannot create. Every other failure, and every Camoufox failure, SHALL keep it stored. The removal SHALL write only while the stored record still holds the replayed IndexedDB, and keep its remaining lifetime.

#### Scenario: A quota failure

- **WHEN** a stored record is larger than the quota of its origin in Chromium
- **THEN** the read goes on and the stored IndexedDB stays

#### Scenario: A frame origin of another site fails

- **WHEN** a Chromium restore fails on the data of a frame origin of another site and the site's own origin restores alone
- **THEN** only the frame origin loses its stored IndexedDB, and the read restores the IndexedDB of the site

#### Scenario: An aborted upgrade of a layout Chromium creates

- **WHEN** Chromium aborts the upgrade of a stored layout with no repeated name, no invalid key path and no autoIncrement or multiEntry over a path it refuses
- **THEN** the read goes on without IndexedDB and the stored IndexedDB stays

#### Scenario: A Camoufox failure

- **WHEN** a Camoufox restore fails on the stored IndexedDB
- **THEN** the read goes on without IndexedDB and the stored IndexedDB stays

#### Scenario: A save between the read and the write

- **WHEN** a newer save lands after the removal read the stored record and before it writes
- **THEN** the newer save stays

### Requirement: A failed restore makes a bounded number of contexts

After a Chromium restore fails on the stored data, the helper SHALL restore each origin alone, with only its own state beside the cookies, while the state holds IndexedDB of at most `SESSION_REPLAY_MAX_ORIGINS_RESTORED_ALONE` origins, default 8. Each copy SHALL replay a state that failed in one browser family in one context, with the IndexedDB of the origins that restored or none, for an hour or until a new save. A context a cancelled read leaves SHALL be closed within 30 seconds.

#### Scenario: A login of 500 subdomain origins

- **WHEN** an imported login for `victim.com` holds IndexedDB of 500 subdomain origins and one record a Chromium restore fails on
- **THEN** the read makes at most 10 contexts and the stored IndexedDB stays
- **AND** the next read makes one context

#### Scenario: A cancelled read

- **WHEN** a read is cancelled while a restore makes its context
- **THEN** that context is closed once it is made

#### Scenario: A restore or a close that never ends

- **WHEN** a read is cancelled and the restore or the close it leaves behind never ends
- **THEN** it is given up after 30 seconds, one warning names the error type, and no task is left

#### Scenario: The origins that restored

- **WHEN** a Chromium restore fails, the frame origin fails alone for another reason and the site's own origin restores alone
- **THEN** the next read makes one context with the IndexedDB of the site's origin
- **AND** once that fails too, every later read makes one context without IndexedDB

#### Scenario: Another browser family

- **WHEN** a restore of a stored state failed in Camoufox
- **THEN** the next Chromium read of that state restores it whole, and the same holds the other way round

### Requirement: A replay restores few origins of other sites

Every replay SHALL restore each origin of the session's own site, and of the origins of other sites that hold localStorage or IndexedDB only the first `SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS`, default 16, whole, those with an IndexedDB database of login state or a login state localStorage key first, leaving the rest out whole. One warning per read SHALL name the site, the profile and the number left out, and no key or value.

#### Scenario: A login with 500 frame origins of other sites

- **WHEN** an imported login for `example.com` holds localStorage of 500 origins of other sites and a Chromium tier replays it
- **THEN** the context holds the localStorage of every `example.com` origin and of the first 16 other origins only
- **AND** the stored session still holds all 500 origins
- **AND** one warning names 484 origins left out

#### Scenario: A login with 500 origins of other sites that hold only IndexedDB

- **WHEN** an imported login for `example.com` holds IndexedDB of 500 origins of other sites and a Chromium tier replays it
- **THEN** the context holds the IndexedDB of the first 16 other origins only
- **AND** one warning names 484 origins left out

#### Scenario: A login with 500 origins of its own site

- **WHEN** an imported login for `example.com` holds localStorage of 500 `example.com` origins
- **THEN** a replay restores the localStorage of all 500

#### Scenario: A crawl tier read that opens several pages

- **WHEN** `5-crawlee_adaptive` replays a stored session with more origins of other sites than the cap and opens three pages in one read
- **THEN** one warning names the origins left out

#### Scenario: Origins of other sites with login state come first

- **WHEN** a stored login for `example.com` holds 20 origins of other sites with only analytics keys, followed by 16 with a login state key
- **THEN** a replay restores the 16 with a login state key and none of the 20

#### Scenario: Firebase databases do not rank an origin first

- **WHEN** a stored login for `example.com` holds an origin of another site with only Firebase databases that hold no login, followed by one with a login state key, and the cap is 1
- **THEN** a replay restores the origin with the login state key

### Requirement: A solved CAPTCHA keeps the origins its replay left out

A NoVNC save that does not replace the login SHALL keep the origins of other sites the replay of its window left out and the window lacks, as stored, the first `SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS` in stored order. It SHALL keep none when the stored login is no longer valid, or the window lacks an own-site login entry of the stored login with its value.

#### Scenario: A solved CAPTCHA after a capped replay

- **WHEN** a human solves a CAPTCHA in the NoVNC window on a replay that left out origins of other sites, and the site's own login is still stored
- **THEN** the saved session holds the origins of the window and each origin left out that the window does not hold, up to the cap
- **AND** a save of another copy that lands at the same moment is merged, not lost

#### Scenario: The origins a save keeps are capped

- **WHEN** a window replays a stored login whose replay left out 4 origins of other sites under a cap of 2, and a human solves a CAPTCHA there
- **THEN** the saved session holds the first 2 of the 4 in stored order and not the other 2

#### Scenario: The stored login changes while the window is open

- **WHEN** a removal of IndexedDB a browser could not restore, made by another read, changes the stored login after the window opened, and a human then solves a CAPTCHA there
- **THEN** the stored login stays as the removal left it and holds no origin of the window

#### Scenario: A login window that saves twice

- **WHEN** a login window saves without replacing the login, polls on and saves again without replacing it
- **THEN** the second save keeps the origins left out as the first did

#### Scenario: A merge that never finds the record unchanged

- **WHEN** the stored record changes during each of the 3 attempts to merge a solved CAPTCHA, and the second change is the import of another login
- **THEN** the stored record keeps that other login and no origin the replay of the window left out

#### Scenario: The human changes account inside a CAPTCHA window

- **WHEN** the session cookie of the site changes value in the window before the human solves the CAPTCHA
- **THEN** the saved session holds the origins of the window and no origin the replay left out

### Requirement: A window save that keeps the login never writes over a newer login

A NoVNC save that does not replace the login SHALL write no auth entry when the stored auth entry is not the one the replay of its window read, other than by a save or an IndexedDB removal of that window, also when it was cleared or expired. It SHALL then save only its WAF clearance, or nothing without one. Every later save of that window that does not replace the login SHALL do the same until a save of a new login stores one.

#### Scenario: An import lands while a CAPTCHA window is open

- **WHEN** a window opens on login L1, an import stores login L2 under the same cookie names, and a human then solves a CAPTCHA in the window that still holds the cookies of L1
- **THEN** the stored login is L2
- **AND** the WAF clearance of the window is saved

#### Scenario: The window saves again

- **WHEN** that window saves a second time without replacing the login
- **THEN** the stored login is still L2

#### Scenario: A CAPTCHA solved after a clear

- **WHEN** a window opens on login L1, the session is cleared, and a human then solves a CAPTCHA in the window that still holds the cookies of L1
- **THEN** the stored record holds no login
- **AND** the WAF clearance of the window is saved

#### Scenario: The newer login is cleared before a second save

- **WHEN** a window opens on login L1, an import stores login L2, the window saves a solved CAPTCHA, L2 is then cleared, and the window saves again without replacing the login
- **THEN** the stored record holds no login

### Requirement: A new NoVNC login keeps nothing of the old login on other sites

A NoVNC save that replaces the login SHALL keep no origin the replay of its window left out. Of other sites it SHALL keep no cookie, localStorage item or IndexedDB record whose identity the replay gave, whatever its value now. A part whose identity the replay never gave SHALL be kept. An origin or database this empties SHALL be dropped. An origin without an `indexedDB` key SHALL keep none.

#### Scenario: A new NoVNC login after a capped replay

- **WHEN** a human logs in through the NoVNC window on a replay that left out origins of other sites
- **THEN** the new saved login replaces the stored one and holds none of the origins left out

#### Scenario: Two login providers of the old login

- **WHEN** the replay gave the window the localStorage of two login providers of the old login, and the human logs in to a new account that changes the localStorage of one of them
- **THEN** the saved login holds neither provider origin

#### Scenario: The IndexedDB of the window cannot be read

- **WHEN** the replay gave the window a login provider origin with localStorage and IndexedDB, the whole read of the new login falls back to no IndexedDB, and that localStorage is unchanged
- **THEN** the saved login holds no origin of that provider

#### Scenario: The old login provider rotates its state

- **WHEN** the provider of the old login rotates the value of a cookie the replay gave, such as `SIDCC`, and of an IndexedDB record the replay gave under the same key, such as a token refresh record
- **THEN** the saved login holds neither the cookie nor the record

#### Scenario: Only what the replay never gave

- **WHEN** a provider origin the replay restored gains a localStorage item and an IndexedDB record under a key the replay never gave
- **THEN** the saved login holds of that origin only the new item and the new record

### Requirement: A new NoVNC login keeps of the site itself only what changed

A NoVNC save that replaces the login SHALL keep no cookie, localStorage item or IndexedDB record of the site itself that the replay of its window gave and that is unchanged by value. One with a new value, and one whose identity the replay never gave, SHALL be kept.

#### Scenario: A host-only cookie of the old login

- **WHEN** the replay gave the window a host-only `sid` cookie on `legacy.example.com` and the new login leaves it unchanged
- **THEN** the saved login holds no `sid` cookie

#### Scenario: A record of the old account

- **WHEN** the replay gave the window two IndexedDB records of the site, and the new login changes one of them and leaves the other unchanged
- **THEN** the saved login holds the changed record and not the unchanged one

### Requirement: A NoVNC window names what it holds as its browser holds it

A NoVNC window SHALL record what its replay gave from one read of its own context after its browser guard is installed and before its first navigation. An origin SHALL be named in the form the browser writes it, so an item or record stored under another form of its origin, or with a key the browser generated, SHALL be named as the browser holds it.

#### Scenario: An item imported under an origin in capitals

- **WHEN** an import stores a localStorage item of the site under the origin `https://App.Example.com:443`, a window opens on that login, and a human logs in there without changing the item, which the browser then holds under `https://app.example.com`
- **THEN** the saved login holds no such item

#### Scenario: A record with a key the browser generated

- **WHEN** an import stores a record of the site without a key in a store that generates keys, a window opens on that login, and a human logs in there without changing the record
- **THEN** the saved login holds no such record

### Requirement: The IndexedDB removal of a window is no change of its stored login

When the restore of a NoVNC window removes a stored IndexedDB the browser cannot restore, and the record that removal replaced is the one the replay of the window read, the window SHALL count the record the removal wrote as the one its replay read.

#### Scenario: A solved CAPTCHA after the removal of the window

- **WHEN** the restore of a window fails on the IndexedDB data of an origin, removes it from the stored login, and a human then solves a CAPTCHA there
- **THEN** the stored login holds the cookies of the window, not only its WAF clearance

#### Scenario: A removal over a record the window did not read

- **WHEN** another save lands before the removal of the window, so the removal replaces a record the replay of the window did not read
- **THEN** a solved CAPTCHA in the window saves only its WAF clearance

### Requirement: Every save of a stored session is a compare and set

Every save of a stored session, the slide of its lifetime included, SHALL write only while the store still holds the record it was built from, reading and building again up to 3 times. After 3 changed reads a save of a new login SHALL write the record built from its last read, and any other save SHALL merge only its WAF entry the same way and SHALL never write the auth entry.

#### Scenario: A WAF save racing a new NoVNC login

- **WHEN** a browser tier stores its WAF clearance while a new NoVNC login lands
- **THEN** the stored record holds the new login and that WAF clearance, never the old login

#### Scenario: A slide racing a new login

- **WHEN** the lifetime of a login is slid while a new login lands
- **THEN** the stored record holds the new login

### Requirement: A Redis failure never moves a session to memory

A session SHALL be read and written in Redis only, and the service SHALL keep no session in memory. A Redis failure during the read of a page SHALL answer that no session is stored, and the read SHALL go on without one. A Redis failure during a save, a slide, a removal of IndexedDB or a clear SHALL write nothing and log one error line naming only the site, the profile and the type of the error.

#### Scenario: A save during a Redis outage

- **WHEN** Redis fails while a solved CAPTCHA or a new NoVNC login is saved
- **THEN** Redis does not hold it
- **AND** one error line names the site, the profile and the type of the error, and never the address of Redis

#### Scenario: A slide or a removal during a Redis outage

- **WHEN** Redis fails while the lifetime of a login is slid or an IndexedDB is removed from it
- **THEN** Redis holds the record it held

#### Scenario: A read during a Redis outage

- **WHEN** Redis fails while the read of a page looks up its stored session
- **THEN** the read has no stored session and answers the page it reads anonymously

#### Scenario: A read after Redis is back

- **WHEN** a save of login L2 failed during a Redis outage, Redis still holds login L1, and Redis is back
- **THEN** the read serves L1

### Requirement: A save Redis refused is reported as not saved

A save that wrote nothing because Redis failed SHALL raise `SessionStoreUnavailableError` with neither a cause nor a context, and a browser tier SHALL still answer its read.

#### Scenario: A clearance save during a Redis outage

- **WHEN** a browser tier clears a wall and Redis fails while its clearance is saved
- **THEN** the tier answers the page it read

### Requirement: An import or a clear that Redis could not complete is refused

With a Redis client, a session import that Redis did not store and a clear that Redis did not delete SHALL answer 503 with the code `storage_unavailable` on REST, and the MCP tool `session_clear` SHALL fail with `storage_unavailable: `. A failed import SHALL purge no read cache. A NoVNC save of a new login that stored nothing SHALL be tried again at the next login poll.

#### Scenario: An import during a Redis outage

- **WHEN** Redis fails while `POST /api/v2/web/session/import` stores a login
- **THEN** the response is 503 `application/problem+json` with `code` `storage_unavailable`
- **AND** no read cache is purged

#### Scenario: A clear during a Redis outage

- **WHEN** Redis fails while `POST /api/v2/web/session/clear` or the MCP tool `session_clear` deletes a session
- **THEN** REST answers 503 with `code` `storage_unavailable` and the MCP tool fails with a text that starts with `storage_unavailable: `

#### Scenario: A new NoVNC login during a short Redis outage

- **WHEN** a human logs in inside a NoVNC window, the first save fails on Redis, and Redis is back at the next login poll
- **THEN** the next login poll saves the login and the flow ends resolved

### Requirement: A session status or establish that Redis could not read is refused

A session status, the establish of a login window and every other answer about a stored session except the read of a page SHALL raise `SessionStoreUnavailableError` with neither a cause nor a context when its Redis read fails, so REST answers 503 with the code `storage_unavailable` and the MCP tools `session_status` and `session_establish` fail with `storage_unavailable: `. An establish SHALL open no window then.

#### Scenario: A status during a Redis outage

- **WHEN** Redis fails while `POST /api/v2/web/session/status` or the MCP tool `session_status` reads the stored session
- **THEN** REST answers 503 with `code` `storage_unavailable` and the MCP tool fails with a text that starts with `storage_unavailable: `
- **AND** the answer is never `none`

#### Scenario: An establish during a Redis outage

- **WHEN** Redis fails while `POST /api/v2/web/session/establish` or the MCP tool `session_establish` reads the stored session
- **THEN** REST answers 503 with `code` `storage_unavailable` and the MCP tool fails with `storage_unavailable: `
- **AND** no NoVNC window opens

### Requirement: A NoVNC window whose save Redis refused polls on

A NoVNC window whose save failed on Redis SHALL log one warning that it could not be saved, SHALL never be reported as resolved for that save, and SHALL poll on. A window whose start cannot read the stored login SHALL open as not logged in.

#### Scenario: A solved CAPTCHA during a Redis outage

- **WHEN** a human clears a CAPTCHA in a NoVNC window and its save fails on Redis
- **THEN** the poll logs one warning that the captcha could not be saved and polls on
- **AND** no log line says a session was captured

### Requirement: A cached read belongs to the stored login it was read with

The read cache SHALL key every entry by the digest of the stored auth state of the read's site and profile, empty when none is stored. A read whose digest cannot be read SHALL use no cache. A read SHALL store its answer only while the stored login is the one its key names. A session import or clear SHALL drop the cached reads of the site in every reader of the process before it publishes the purge to the other instances. The purge subscriber SHALL ping its own quiet Redis connection.

#### Scenario: An import whose purge message failed

- **WHEN** the MCP reader holds a cached page read with login A, a REST import stores login B, and the publish of the purge fails
- **THEN** a following read through the MCP reader answers the page read with login B, never the cached page of login A

#### Scenario: A login that changes during a read

- **WHEN** the stored login changes while a read runs
- **THEN** the read answers and stores nothing in the read cache

### Requirement: A page a tier read without the login of its cache key is not cached

A read SHALL store its answer in the read cache only when every stored session replay of the tier that answered named the login of its cache key. A tier that replayed nothing, whose replay failed on Redis, or whose replay left out a stored login whose lifetime ended or one that holds no login state once the cookies no browser restores are dropped, SHALL count as having replayed no login. A read that answers with a routed document SHALL be cached only under the key of no login.

#### Scenario: A tier whose replay failed on Redis

- **WHEN** login A is stored, the read reads the digest of A for its key, and the replay of the tier that answers fails on Redis
- **THEN** the read answers the page the tier read without the login
- **AND** nothing is stored in the read cache under the key of A

#### Scenario: A tier whose replay left out an expired login

- **WHEN** login A is stored, the read reads the digest of A for its key, and the lifetime of A ends before the tier that answers replays it
- **THEN** the replay records no login
- **AND** nothing is stored in the read cache under the key of A

#### Scenario: A routed document of a site with a stored login

- **WHEN** login A is stored and a read of the site answers with a PDF that was fetched without the stored cookies
- **THEN** nothing is stored in the read cache under the key of A

### Requirement: A page read with a partly restored login is not cached

A read SHALL store nothing in the read cache when the browser of the tier that answered restored less than the replayed login, because an IndexedDB restore failed in that read or an earlier one. An origin of another site a replay leaves out above `SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS` is not part of the replayed login.

#### Scenario: A browser that could not restore the whole login

- **WHEN** login A is stored with IndexedDB and the browser of the tier that answers fails to restore it for a reason other than its data
- **THEN** the read answers the page the tier read with the cookies and localStorage of A
- **AND** nothing is stored in the read cache under the key of A

#### Scenario: Origins of other sites above the cap

- **WHEN** a replay leaves out origins of other sites above `SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS` and the browser restores the rest
- **THEN** the answer is stored in the read cache under the key of that login

### Requirement: A page read with only part of the stored login is not cached

A read SHALL store nothing in the read cache when the tier that answered sent only the cookies of a login that also holds login state in localStorage or IndexedDB, followed a redirect to another site without a login cookie stored for that site, or replayed the login without a login cookie no browser restores. Analytics, consent and WAF clearance entries SHALL not count as login state.

#### Scenario: An HTTP tier that sends only the cookies of a login

- **WHEN** login A is stored with a cookie and a localStorage token and an HTTP tier answers the read
- **THEN** nothing is stored in the read cache under the key of A

#### Scenario: An HTTP tier with a login that is only cookies

- **WHEN** login A is stored with cookies and an analytics localStorage key only and an HTTP tier answers the read
- **THEN** the answer is stored in the read cache under the key of A

#### Scenario: A login cookie no browser restores

- **WHEN** login A is stored with two login cookies, one of which no browser restores, and a tier answers the read
- **THEN** nothing is stored in the read cache under the key of A

#### Scenario: A redirect to another site with a stored login cookie

- **WHEN** login A holds a login cookie of another site and an HTTP tier follows a redirect to that site without it
- **THEN** nothing is stored in the read cache under the key of A

### Requirement: A new NoVNC login drops what the site held at the login wall

A NoVNC save that replaces the login SHALL also keep no cookie, localStorage item or IndexedDB record of the site itself that the window held with the same identity and value at its last poll that still showed the login wall. One the login set or changed after that poll SHALL be kept.

#### Scenario: A token the old login rotated in the window

- **WHEN** the old login rotates its own-site refresh token while the login wall is shown, and the human then logs in to another account
- **THEN** the saved login holds no such token

#### Scenario: A key the page rewrote before the login

- **WHEN** the page rewrites its `last_user` localStorage key while the login wall is shown, and the login leaves it as it was
- **THEN** the saved login holds no `last_user` key

#### Scenario: The session cookie the login sets

- **WHEN** the login sets a session cookie, or gives one a new value, after the last poll that showed the login wall
- **THEN** the saved login holds that session cookie

### Requirement: A REDIS_URL that is no Redis URL stops the service

Before the rate limiter, the settings SHALL refuse with a fixed message an empty `REDIS_URL` and one not starting with `redis://` or `rediss://`, with no host, that redis-py cannot read or build pools and unconnected connections from, with an `@` after the host or a `%` in the host outside an IPv6 zone, or whose user name or password is no UTF-8. No log, banner or error, nor its cause or context, SHALL show its password or user name.

#### Scenario: A password with a slash

- **WHEN** `REDIS_URL` is `redis://:pa55/word@redis.internal:6379/0`
- **THEN** the service stops at startup, before it builds the rate limiter, with `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`
- **AND** no log line and no error holds `pa55`

#### Scenario: An uppercase scheme

- **WHEN** `REDIS_URL` is `REDIS://:pa55word@redis.internal:6379/0`
- **THEN** the service stops at startup, before it builds the rate limiter, with `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`
- **AND** no log line and no error holds `pa55`

#### Scenario: An at sign in the path

- **WHEN** `REDIS_URL` is `redis://:123/abc@redis:6379/0`, which redis-py reads as `localhost` port 123
- **THEN** the service stops at startup, before it builds the rate limiter, with `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`
- **AND** no log line and no error holds `123` or `abc`

#### Scenario: A REDIS_URL read from a file

- **WHEN** `REDIS_URL_FILE` names a file holding `http://:pa55word@redis.internal:6379/0`
- **THEN** the service stops at startup, before it builds the rate limiter, with `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`
- **AND** no log line and no error holds `pa55` or the path of the file

### Requirement: A REDIS_URL path, port or prefix redis-py misreads stops the service

The settings SHALL refuse with the same fixed message a `REDIS_URL` holding `redis+unix` anywhere, with port 0, or with a path other than empty, `/` or `/` and 1 to 5 ASCII digits, and SHALL hold `REDIS_URL` as a secret value.

#### Scenario: A path that is no database number

- **WHEN** `REDIS_URL` is `redis://:pa55word@redis.internal:6379/0/extra`
- **THEN** the service stops at startup, before it builds the rate limiter, with the same fixed message
- **AND** no log line and no error holds `pa55`

#### Scenario: A dump of the settings

- **WHEN** the settings are printed
- **THEN** `REDIS_URL` shows as `**********`

#### Scenario: An empty REDIS_URL

- **WHEN** `REDIS_URL` is empty
- **THEN** the service stops at startup, before it builds the rate limiter, with `REDIS_URL is required, ascend-web-hunter needs Redis`
- **AND** no session is kept in memory

#### Scenario: A URL with no host

- **WHEN** `REDIS_URL` is `redis://`, `redis:///0` or `redis://:pw@/0`
- **THEN** the service stops at startup, before it builds the rate limiter, with `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`

#### Scenario: A password that is no UTF-8

- **WHEN** `REDIS_URL` holds a password with a byte that is no UTF-8, which Python reads from the environment as a lone surrogate
- **THEN** the service stops at startup, before it builds the rate limiter, with `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`
- **AND** no log line and no error holds a character of the password

#### Scenario: A refusal carries no inner error

- **WHEN** `REDIS_URL` is `redis://:s3cret@redis.internal:99999999/0`, whose port error names the whole password
- **THEN** the service stops at startup, before it builds the rate limiter, with `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`
- **AND** the refusal has neither a cause nor a context, and no error holds `s3cret`

#### Scenario: A percent-encoded separator

- **WHEN** `REDIS_URL` is `redis://user%3Asecret%40redis.internal:6379/0` or `redis://:123/abc%40redis:6379/0`
- **THEN** the service stops at startup, before it builds the rate limiter, with `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`
- **AND** no log line and no error holds `secret`, `user` or `123/abc`

#### Scenario: A Unix socket address with a password

- **WHEN** `REDIS_URL` is `unix:///run/redis.sock?password=s3cret`
- **THEN** the service stops at startup, before it builds the rate limiter, with `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`
- **AND** no log line and no error holds `s3cret`

### Requirement: REDIS_URL takes only the query keys of a written list

`REDIS_URL` SHALL accept only `socket_timeout`, `socket_connect_timeout`, `socket_keepalive`, `health_check_interval`, `max_connections`, `retry_on_timeout` and `client_name`, and on `rediss://` also `ssl_cert_reqs`, `ssl_ca_certs`, `ssl_ca_path`, `ssl_certfile`, `ssl_keyfile`, `ssl_password` and `ssl_check_hostname`, once each, with a value its rule accepts. Any other key or value SHALL stop the service at settings load.

#### Scenario: An unknown query key

- **WHEN** `REDIS_URL` is `redis://redis.internal:6379/0?foo=bar`, `?encoding=utf-8`, `?protocol=3`, `?timeout=5`, `?retry_on_error=ConnectionError` or `?password=p`, or `redis://redis.internal:6379/0?ssl_cert_reqs=required` on the plain scheme
- **THEN** the service stops at startup, before it builds the rate limiter, with `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`
- **AND** no socket is opened and no thread is started to find it out

#### Scenario: A host query key

- **WHEN** `REDIS_URL` is `redis://redis.internal/0?port=7000`, `redis://redis.internal:6379?db=3` or `redis://redis.internal:6379/0?path=/run/redis.sock`, whose address or database redis-py takes from the query
- **THEN** the service stops at startup, before it builds the rate limiter, with `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`

#### Scenario: A value out of range

- **WHEN** `REDIS_URL` is `redis://redis.internal:6379/0?socket_timeout=-1`, `?socket_timeout=inf`, `?max_connections=0`, `?health_check_interval=1.5` or `?socket_keepalive=off`, which redis-py reads as true
- **THEN** the service stops at startup, before it builds the rate limiter, with `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`

#### Scenario: A client name Redis refuses

- **WHEN** `REDIS_URL` is `redis://redis.internal:6379/0?client_name=a%20b`
- **THEN** the service stops at startup, before it builds the rate limiter, with `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`

#### Scenario: A key password without a certificate

- **WHEN** `REDIS_URL` is `rediss://redis.internal:6380/0?ssl_password=k3y` or `rediss://redis.internal:6380/0?ssl_keyfile=/k.pem`
- **THEN** the service stops at startup, before it builds the rate limiter, with `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`

#### Scenario: Allowed keys with accepted values

- **WHEN** `REDIS_URL` is `redis://redis.internal:6379/0?client_name=webhunter&socket_timeout=5&socket_keepalive=true` or `rediss://redis.internal:6380/0?ssl_cert_reqs=required&ssl_ca_certs=/etc/ssl/ca.pem`
- **THEN** the settings load, and the asyncio client and the rate limit storage build from it and pack `AUTH` and `GET` without connecting

#### Scenario: A certificate file that does not exist

- **WHEN** `REDIS_URL` is `rediss://redis.internal:6380/0?ssl_ca_certs=/missing/ca.pem`
- **THEN** the settings load, because the service reads no certificate file at settings load
- **AND** the first TLS connection to Redis fails

### Requirement: A stored session text that is no JSON object reads as no session

A stored session text that is not JSON, holds a number that is not finite, is a JSON value that is not an object, or nests too deep for the parser SHALL read as no stored session with one warning, and the next save SHALL replace it. For a value that is not an object, and for a text nested too deep, the warning SHALL name only the type.

#### Scenario: A JSON list is stored

- **WHEN** Redis holds `[]` under the key of a session
- **THEN** a read has no stored session and one warning names `list`
- **AND** the next save stores its record over it

#### Scenario: A text nested too deep is stored

- **WHEN** Redis holds a text nested deeper than the parser can read under the key of a session
- **THEN** a read has no stored session and one warning names `RecursionError`

### Requirement: A slide never makes an expired login valid again

The slide of the auth TTL SHALL write nothing when the stored auth entry no longer authenticates.

#### Scenario: A login that expired before its slide

- **WHEN** the lifetime of a login is slid after its auth entry expired
- **THEN** the stored record is unchanged and the login stays expired

### Requirement: An IndexedDB record nests at most 200 levels

A `key`, `keyEncoded`, `value` or `valueEncoded` SHALL nest at most 200 levels of arrays and objects. The import SHALL refuse a deeper one with `400 validation`, also when the body nests too deep to parse, and SHALL never answer `500`. Every save SHALL leave such a record out instead of failing.

#### Scenario: A value nested 900 or 5000 levels deep

- **WHEN** an imported `valueEncoded` nests 900 or 5000 levels deep
- **THEN** the answer is `400` and the stored record is unchanged

### Requirement: An IndexedDB key reaches each array once

A key SHALL reach each array once, as the IndexedDB specification converts a value to a key, and nest at most 200 levels, also through references. Each part of a key path array SHALL convert alone, as both browsers do. No part of a key path of a store or an index SHALL reach an array twice, because both browsers walk it again on each visit. The import SHALL refuse a break with `400 validation`, a save SHALL leave the record out, and each check SHALL take time in proportion to the record.

#### Scenario: A key of 40 doubling levels

- **WHEN** an imported `keyEncoded`, or a `valueEncoded` at the key path of its store, holds an array that holds the one below it twice, 40 levels deep
- **THEN** the answer is `400` with code `validation` within one second

#### Scenario: A capture of 40 doubling levels

- **WHEN** a capture holds a `keyEncoded` of 40 doubling levels
- **THEN** it is saved without that record within one second

#### Scenario: Two parts of a key path array reach one array

- **WHEN** a store keyed by `["a", "b"]` holds a record whose `b` is the array at `a`
- **THEN** the record is kept, as Chromium 148 and Camoufox restore it

### Requirement: Reading the keys of a store takes time in proportion to the store

Each distinct path, part key and array check SHALL be worked out once per record. Reading one record's keys SHALL take at most 64 steps per value it holds and per key path step of its store and indexes, all records together 64 per value they hold and per such step once. Each use of a part key SHALL cost its size again. A record that needs a step either budget lacks SHALL be refused, with `400 validation` at the import, and left out of every save. A key path array SHALL have no length limit.

#### Scenario: A key path array of 200000 parts

- **WHEN** an imported store keyed by `"a"` 200000 times holds one record whose `a` is an array of 200000 items
- **THEN** the answer is `400` with code `validation` within ten seconds and the stored record is unchanged

#### Scenario: A large store of ordinary records

- **WHEN** a store of 5000 records with a key path and four indexes is read
- **THEN** every record is kept

#### Scenario: A costly record before small ones

- **WHEN** a store keyed by 200 paths holds first a record whose paths all reach one shared array of 20000 items and then 100 small records
- **THEN** only the first record is refused

### Requirement: Session status and clear make no address lookup

Session status and clear SHALL make no request to the site and SHALL run no address check, on REST and MCP. They SHALL key the session by the address a browser reaches and refuse a host with no such form, with `400 validation` where the URL type of a REST body refuses it and `unsafe_uri` otherwise, on both surfaces. Session establish SHALL keep the full address check. An MCP status SHALL answer what the REST status answers.

#### Scenario: Clearing a session whose name no longer resolves

- **WHEN** a session is stored for `https://www.example.net/` and the name no longer resolves
- **THEN** a REST clear and an MCP clear answer with `existed` true and the session is gone

#### Scenario: Status of a host with a label too long for a browser

- **WHEN** a REST or an MCP status names a host with a label of 64 characters
- **THEN** both refuse it with `unsafe_uri`

### Requirement: A cookie domain is stored as the browsers store it

The import SHALL store each cookie domain in the form the browsers store it, the ASCII host with no port and no trailing dot, an address in the form the URL standard writes it, after its leading dot when it has one. Two stored cookies SHALL be one cookie only when their names, hosts and paths match and both or neither have a leading dot, so a capture replaces a login imported in another form. A stored cookie of a domain both browsers would not restore SHALL go with no request.

#### Scenario: An imported trailing dot

- **WHEN** a login imported for the domain `example.com.` is followed by a capture of the same cookie for `example.com`
- **THEN** the capture replaces the login

#### Scenario: An address written another way

- **WHEN** a login imported for `[0:0::1]` is followed by a capture of the same cookie for `[::1]`
- **THEN** the capture replaces the login, and `0x7f.1` is stored as `127.0.0.1`

#### Scenario: A host-only cookie beside a domain cookie of one name

- **WHEN** the stored login holds the cookie `sid` for `.example.com` and a capture holds only `sid` for `example.com`
- **THEN** the stored login keeps its cookie for `.example.com`

#### Scenario: A stored cookie of a private suffix

- **WHEN** a record stored before these checks holds a cookie for `.github.io`
- **THEN** a request to `alice.github.io` or `bob.github.io` carries no such cookie

### Requirement: A request host is compared in the form the browsers store

A stored cookie SHALL go with a request only when its host matches the request host in the form the browsers store a cookie host in, an address in the form the URL standard writes it and a name in ASCII. A session SHALL be keyed by the site of that host. A request to a host with a trailing dot, or to an address with a zone, SHALL carry no stored cookie, as Chromium 148 and Camoufox send none. A replay SHALL leave out every stored cookie the save rule refuses.

#### Scenario: An IPv6 address

- **WHEN** the stored login holds a host-only cookie for `[::1]`
- **THEN** a request to `http://[::1]/` carries it

#### Scenario: A name in Unicode

- **WHEN** the stored login holds a cookie for `xn--9ca.com`
- **THEN** a request to `https://é.com/` carries it

#### Scenario: An address written in full

- **WHEN** the stored login holds a host-only cookie for `[::1]`
- **THEN** a request to `http://[0:0::1]/` carries it

#### Scenario: An import for a Unicode address

- **WHEN** a login is imported for `https://é.com/`
- **THEN** a read of `https://xn--9ca.com/` replays it

#### Scenario: A trailing dot

- **WHEN** the stored login holds a cookie for `example.com`
- **THEN** a request to `https://example.com./` carries no stored cookie

#### Scenario: An older record with a cookie no browser restores

- **WHEN** a record saved before the save rule holds a cookie whose value holds a tab
- **THEN** the replay leaves that cookie out and the browser tier makes its context

### Requirement: A browser tier saves only the WAF clearance it earned

The Playwright, Patchright and Camoufox tiers replay a stored session. When a read of one of them was judged a wall, ends on an accepted verdict and holds a `cf_clearance` cookie of the site, that tier SHALL save only the WAF cookies, with the user agent the tier set on its context, else the one its page reports, and the browser family of the tier, and SHALL NOT write login state. A stored login stays.

#### Scenario: A browser tier saves the clearance it earned

- **WHEN** a read of `4a-patchright` was judged a Cloudflare wall, ends on an accepted verdict and the context holds `cf_clearance`
- **THEN** the tier saves `cf_clearance` as WAF state with the user agent it set on its context, or the one its page reports when it set none, and the family `chromium`
- **AND** no site cookie, localStorage entry or IndexedDB record is written as login state

### Requirement: A NoVNC login poll reads the live storage of the site

While a NoVNC login window waits, every poll SHALL read the localStorage and the IndexedDB of each live frame on the site, the IndexedDB once per origin. A database of more than 500 records, or whose read records pass 262144 characters of JSON, SHALL be left out of that poll and judged as last read whole. A frame whose read does not answer within `NOVNC_COOKIE_SYNC_POLL_SECONDS` SHALL be judged as last read.

#### Scenario: A login kept only in IndexedDB resolves the window

- **WHEN** a user logs in to a site that keeps its login only in IndexedDB, as Firebase Authentication does, and the window then shows a page of that site that is not a login wall
- **THEN** the window resolves and the stored session holds that IndexedDB record

### Requirement: A live storage read creates no database and opens no tab

The live read SHALL never create a database: a database the site deleted after it was listed SHALL be left out. The whole state SHALL still be read only once per main-frame address, so a poll opens no extra tab.

#### Scenario: An IndexedDB login on the same address resolves the window

- **WHEN** a NoVNC login window saw a login wall at `https://app.example.com/home`, the person signs in inside a frame of `https://auth.example.com` that writes only to `firebaseLocalStorageDb`, and the page at the same address then shows content
- **THEN** the next poll reads that record from the live frame and the window resolves without a new address and without an extra tab

### Requirement: Firebase databases that hold no login are no login state

A database the Firebase JavaScript SDK keeps that holds no login SHALL NOT count as login state: `firebase-heartbeat-database`, `firebase-installations-database`, `firebase-messaging-database`, `fcm_token_details_db`, `fcm_vapid_details_db`, `firebase-app-check-database`, `firebase_remote_config`, `validate-browser-context-for-indexeddb-analytics-module`, and every database whose name starts with `firestore/`. `firebaseLocalStorageDb`, where Firebase Authentication keeps its login, counts.

#### Scenario: Only Firebase's own non-login databases are no login

- **WHEN** a captured or imported state of a site holds only `firebase-heartbeat-database` and `firebase-installations-database` records and no cookie
- **THEN** it holds no login state and no session is stored for the site

### Requirement: Only the site's own browser storage counts as login state

A localStorage entry or IndexedDB record of another site's origin, or a known analytics or consent cookie or localStorage key, SHALL NOT count as login state. A login held only in localStorage or IndexedDB has no hard expiry and lives for the auth TTL alone. Validation is a store-side check, not a network probe against the target site. Every browser tier SHALL restore the cookies, the localStorage and the IndexedDB of a valid stored login.

#### Scenario: A login kept only in IndexedDB is valid

- **WHEN** validation runs for a domain and profile whose stored record is within the auth TTL, carries no cookie and
  no localStorage entry, and carries an IndexedDB record of the site's own origin
- **THEN** validation succeeds, the status operation reports `active`
- **AND** a later read in a browser tier starts from that IndexedDB record

### Requirement: Only a target with a stored login is gated on validation

The read path SHALL invoke validation before it runs any tier, and only for a target whose stored record carries auth login state, meaning a login was captured for it at some point. A target with no stored record, or one whose record only ever carried WAF-clearance cookies, SHALL NOT be gated on validation and SHALL read exactly as an unauthenticated target does.

#### Scenario: A read of a target with a live login

- **WHEN** a read targets a domain and profile whose stored record carries auth cookies within the auth TTL
- **THEN** validation runs before the tier chain, succeeds, and slides the auth TTL
- **AND** the tier chain runs as it otherwise would

### Requirement: The import refuses a URL without a registrable domain

Before storing anything the import SHALL refuse, with no address lookup because the import makes no request to the URL, a URL whose host has no registrable domain (an IP address literal or a name with no public suffix) with `400 unsafe_uri`. Every later request that uses the imported session SHALL still pass the `check_fetch_uri` guard of the `ascend-python-common` library when it is made.

#### Scenario: Private address is refused

- **WHEN** a caller imports a storage state for `http://127.0.0.1/admin`
- **THEN** the answer is `400` with code `unsafe_uri`
- **AND** nothing is written to the session store
- **AND** no address lookup is made

### Requirement: The import refuses an invalid profile

Before storing anything the import SHALL refuse a profile outside `^[A-Za-z0-9_-]{1,64}$` with `400 invalid_profile`.

#### Scenario: Invalid profile is refused

- **WHEN** a caller imports with profile `../work`
- **THEN** the answer is `400` with code `invalid_profile`

### Requirement: The import refuses an unknown field and an incomplete IndexedDB

Before storing anything the import SHALL refuse an origin or a localStorage item that carries an unknown field, and an `indexedDB` that lacks a field Playwright needs to restore it, carries an unknown field, names a database `version` below 1, or carries a null `keyPath`, `keyPathArray`, `keyEncoded` or `valueEncoded`, with `400 validation`.

#### Scenario: A malformed IndexedDB is refused

- **WHEN** an `indexedDB` database in the storage state lacks its `stores`, or a store lacks `autoIncrement` or `indexes`, or a database carries an unknown field
- **THEN** the answer is `400` with code `validation`
- **AND** nothing is written to the session store

#### Scenario: An IndexedDB Playwright cannot restore is refused

- **WHEN** a database names `version` 0, or a store or an index sets `keyPath` or `keyPathArray` to null, or a record sets `keyEncoded` or `valueEncoded` to null
- **THEN** the answer is `400` with code `validation`
- **AND** nothing is written to the session store

#### Scenario: A record Playwright wrote for a falsy value is accepted

- **WHEN** a record carries only `key`, or nothing at all in a store with a key path or `autoIncrement`, as Playwright's own capture writes a record whose value is `0`, `false` or an empty string
- **THEN** the answer is `200` and the record is stored as sent

#### Scenario: A misspelt origin field is refused

- **WHEN** an origin carries `indexedDb` in place of `indexedDB`, or a localStorage item carries a field other than `name` and `value`
- **THEN** the answer is `400` with code `validation`
- **AND** nothing is written to the session store

### Requirement: The import needs login state the site set on its own origin

Before storing anything the import SHALL refuse a storage state that holds neither a cookie for the URL's registrable domain nor a localStorage entry or IndexedDB record the site set on its own origin with `400 no_cookies_for_domain`, by the same rule that decides whether a saved login is valid.

#### Scenario: A login held only in IndexedDB is accepted

- **WHEN** the storage state holds no cookie, no localStorage entry and one IndexedDB record on the origin `https://www.example.net` and the URL is on `example.net`
- **THEN** the answer is `200` and the status answer is `active`
- **AND** the IndexedDB of that origin is stored as it was sent, and the IndexedDB of another site's origin is dropped

### Requirement: A successful import stores the site and purges every read cache

On success the import SHALL drop cookies and origins of other domains, store the rest under the URL's registrable domain and the effective profile with provenance `import` in the same record shape a NoVNC capture produces, clear the read cache for that domain on every running ascend-web-hunter instance through the same purge a session clear runs, and answer `200` with the domain, the profile and the counts of stored and dropped cookies.

#### Scenario: The read cache of every instance is cleared

- **WHEN** two ascend-web-hunter instances hold a cached anonymous read of `https://www.example.net/` and a caller imports a session for that URL through the first instance
- **THEN** the import triggers the same domain purge a session clear triggers
- **AND** a following read of that URL on the second instance is not answered from its cache
