# Changelog: ascend-web-hunter

All notable changes to the ascend-web-hunter project are documented in this file. The
format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project
adheres to [Semantic Versioning](https://semver.org/). Newest entry on top; the topmost
`## [x.y.z]` version is the current one. The release workflow reads it for the image tag
and to guard against re-publishing an already-released version, so keep it at the top and
bump it before every release. The `version` in `pyproject.toml` is a cosmetic label the
release workflow does not read; if the two ever disagree, this file wins for release
purposes.

## [0.0.17] - <release date>

### Changed
- The standalone bundle `deploy-standalone/` runs no edge proxy, by owner order of 2026-12-07. The service runs as one
  container with the fixed container name and host name `ascend-web-hunter`, publishes
  `${WEB_HUNTER_HOST_PORT:-7021}:${WEB_HUNTER_API_PORT:-7021}` itself, and trusts `X-Forwarded-For` only from its own
  loopback address (`FORWARDED_ALLOW_IPS` defaults to `127.0.0.1,::1`). Ngrok runs `http ascend-web-hunter:7900` on the
  network `web-hunter-ngrok`, which only the service shares with it. The service `ascend-web-hunter-edge`,
  `WEB_HUNTER_REPLICAS`, `NOVNC_PUBLIC_URL`, the four `WEB_HUNTER_EDGE_` settings and the copy
  `deploy-standalone/edge/Caddyfile` are gone from the bundle, so the Caddyfile leaves the sync rule. The edge proxy
  and several copies stay in the development stack and in the Kubernetes deployment. The bundle keeps the image pin
  `v0.0.16`, which runs this way, and its memory ceilings drop from 3968M to 3808M. A deployment that ran the bundle
  with the edge proxy moves over with `docker compose up -d --remove-orphans`, as its README describes.

### Fixed
- A download of a public file on a Cloudflare site no longer fails with `download_failed`. Cloudflare answers a
  managed challenge (403 with `cf-mitigated: challenge`) to every request whose User-Agent claims to be a browser,
  which the direct fetch did through its Chrome impersonation. When the direct fetch meets that challenge and no
  stored or replayed session is in use, it now runs once more at once, without browser impersonation and with the
  User-Agent `ascend-web-hunter/<version>`, and a file it gets is stored with `fetch_path` `direct`. A refused
  redirect, the deadline, a refused file type and the byte limit end the download after the retry as they do after
  the first fetch, and every other answer goes on to the browser tiers. With a stored session the impersonation
  stays, because a `cf_clearance` cookie is bound to the browser user agent. The byte fetch takes the impersonation
  as a parameter whose default is the former one, so routed documents are unchanged.
- The browser download step no longer misses a file the browser shows instead of saving it. A headed Chromium shows a
  PDF sent without `Content-Disposition: attachment` in its built-in viewer and starts no download, so the step waited
  30 seconds and failed. Reading the bytes of that answer does not work: the viewer replaces the answer with its own
  page of 536 bytes, and Chromium drops the body of an answer above about 10 to 25 MB. The step now opens a Chrome
  DevTools Protocol session on its page and pauses every document answer at its headers. A main-frame answer that is
  2xx, not HTML and not already an attachment goes on with its `Content-Disposition` replaced by an attachment that
  names the server's own file name, cleaned and percent-encoded, so Chromium saves it as a download under the same
  tunnel cap, watchdog, byte limit and deadline as any other. A 2xx main-frame answer with no `Content-Type`, or an
  empty one, counts as such a file too, because Chromium sniffs a PDF in it and shows it, and a stored body that is
  HTML is still refused with `not_a_file`. The stored file keeps the name the server gave, else the name from the
  address. An answer with a header that is no valid HTTP field, with two `Content-Disposition` headers whose values
  differ (in either order), one the browser does not let go on, or one any other error stops, is failed with one log
  line that names the error type only, and the step answers `download_failed`. When the browser cannot open the
  DevTools session or pause the answers, the step answers `download_failed` too, never a raw browser error. When the
  step ends, it stops listening for paused answers and detaches the session before it cancels the answers still
  pending. The PDF viewer stays on. See the amendment of 2026-12-08 in ADR-020.
- A browser tier is remembered for a domain only once the download stored its file or found it already stored. A
  tier that passed while the retried direct fetch and the browser download step then gave no file no longer makes
  later downloads of that domain skip the direct fetch.

## [0.0.16] - 2026-12-07

This entry is shared by `add-file-download`, `scale-web-hunter-across-containers`,
`separate-automatic-browsers-from-novnc-display` and `save-indexeddb-login-state`, which ship together as 0.0.16
after the last of them.

### Added
- File downloads, on while `ASCEND_MODULES` holds `web-download`, recorded as ADR-020. The REST routes
  `POST /api/v2/web/downloads`, `GET /api/v2/web/downloads`, `GET` and `DELETE /api/v2/web/downloads/{download_id}`,
  `POST /api/v2/web/downloads/{download_id}/keep`, `GET /api/v2/web/downloads/kept`, and `GET` and
  `DELETE /api/v2/web/downloads/kept/{download_id}`, and the MCP tools `web_download_file`, `web_download_get`,
  `web_download_list`, `web_download_delete`, `web_download_keep`, `web_download_kept_get`,
  `web_download_kept_list` and `web_download_kept_delete`. A download is checked by its first bytes, stored per
  tenant in `DOWNLOAD_S3_BUCKET`, answered with a presigned link, and deleted 24 hours after its last download. A
  kept file lives in `DOWNLOAD_KEPT_S3_BUCKET` with no expiry. A `download_id` that is not 64 lower case hex
  characters is unknown on every route and tool that takes one, delete and kept delete included, and answers
  `download_not_found` (404), so `DELETE /api/v2/web/downloads/kept` deletes nothing. A delete of a well formed
  unknown id still answers 204.
- The settings `ASCEND_MODULES`, `DOWNLOAD_MAX_BYTES`, `DOWNLOAD_TIMEOUT_SECONDS`, `DOWNLOAD_MAX_CONCURRENT`,
  `DOWNLOAD_BUSY_RETRY_AFTER_SECONDS`, `DOWNLOAD_LIST_DEFAULT_LIMIT`, `DOWNLOAD_LIST_MAX_LIMIT`,
  `DOWNLOAD_FILE_NAME_MAX_LENGTH`, `DOWNLOAD_ZIP_MAX_ENTRIES`, `DOWNLOAD_WATCHDOG_INTERVAL_SECONDS`,
  `DOWNLOAD_BUDGET_COUNTER_EXPIRY_DAYS`, `DOWNLOAD_LINK_TTL_SECONDS`, `DOWNLOAD_TEMP_DIR`,
  `DOWNLOAD_ALLOWED_FAMILIES`, `DOWNLOAD_S3_BUCKET`, `DOWNLOAD_KEPT_S3_BUCKET`, `DOWNLOAD_SCAN_MODE`, `CLAMAV_HOST`,
  `CLAMAV_PORT`, `CLAMAV_TIMEOUT_SECONDS`, `DOWNLOAD_MONTHLY_BUDGET_BYTES`, `DOWNLOAD_BUDGET_TIME_ZONE`,
  `DOWNLOAD_RETENTION_SECONDS`, `DOWNLOAD_RETENTION_SWEEP_SECONDS`, `DOWNLOAD_EXPIRY_RULE_DAYS` and
  `DOWNLOAD_STORE_LOCK_SECONDS`.
- Two first downloads of the same new file in one tenant are serialised by the Redis lock
  `download_lock:{tenantId}:{sha256}`, whose lease and longest wait are `DOWNLOAD_STORE_LOCK_SECONDS` (default `300`).
  The second one deduplicates at no budget cost, and a failed budget count deletes the half stored file only while
  the lock is still held, so a file another download already answered is never deleted.
- `RATE_LIMIT_DOWNLOAD` (default `60/minute`), one budget per caller that `POST /api/v2/web/downloads` and
  `web_download_file` share across every instance.
- The optional `clamav` service under the `clamav` profile of the development compose file, image
  `clamav/clamav:1.5.4`, with its clamd `StreamMaxLength` taken from `DOWNLOAD_MAX_BYTES`, `MaxFileSize` taken from
  `DOWNLOAD_ZIP_MAX_ENTRY_BYTES` and `MaxScanSize` left at clamd's default of 400 MiB. It sets `AlertExceedsMax`, `AlertEncrypted` and
  `AlertEncryptedArchive`, so a file clamd could not check whole, because it passes a scan limit or is encrypted,
  is refused with `malware_detected` like a found signature. The standalone bundle README lists the same three
  lines for a clamd run elsewhere. At rest it used 955 MiB, measured on 2026-11-17.
- The standalone bundle runs downloads and ships its own Floci as the service `floci` (image `floci/floci:2.4.0`)
  with the volume `flocidata`, published on `FLOCI_HOST_PORT` (default `4566`).
- The dependency `filetype` pinned to `1.2.0` (MIT licence) for the first bytes check of a download.
- `/ready` shows the advisory components `object_store` (both download buckets answer `HeadBucket`) and, while
  `DOWNLOAD_SCAN_MODE` is `clamav`, `download_scanner` (clamd answers `PING`) under `advisory`, only while
  `ASCEND_MODULES` holds `web-download`. Neither changes the status or the HTTP code.
- `DOWNLOAD_ZIP_MAX_ENTRY_BYTES` (default `419430400`, 400 MiB): a downloaded zip with an entry that declares a
  larger unpacked size is refused with `file_type_not_allowed` before the scan, and the `clamav` service takes its
  clamd `MaxFileSize` from it instead of `DOWNLOAD_MAX_BYTES`. clamd cut a 150 MiB zip member to its `MaxFileSize`
  of 100 MiB and answered `OK`, so a signature after the first 100 MiB went unseen.
- `DOWNLOAD_ZIP_MAX_DIRECTORY_BYTES` (default `8388608`, 8 MiB): a downloaded zip whose central directory is larger
  is refused with `file_type_not_allowed` before its entry list is read.
- While `DOWNLOAD_SCAN_MODE` is `clamav`, every zip entry that is not encrypted is unpacked in a stream before the
  scan, and a zip is refused with `file_type_not_allowed` when an entry unpacks to more than
  `DOWNLOAD_ZIP_MAX_ENTRY_BYTES`, to another size than it declares, or when all entries together pass 419430400
  bytes. clamd 1.5.4 never reached an EICAR file hidden in such an entry after the first 400 MiB.
- `DOWNLOAD_MONTHLY_TOTAL_BUDGET_BYTES` (default `50000000000`): the bytes all tenants together may store through
  downloads in one calendar month, refused with `download_budget_exceeded` and a detail that names it.
- `DOWNLOAD_KEPT_MAX_BYTES` (default `10000000000`): the most bytes one tenant may keep. A keep above it is refused
  with `download_budget_exceeded` and no `Retry-After`, until kept files are deleted.
- The edge proxy `ascend-web-hunter-edge` (Caddy 2.11.9, Alpine variant, pinned by digest) in the development compose
  file and the standalone bundle, recorded as ADR-021. It is the only service that publishes the API port, spreads
  requests round robin over every copy it finds under the service name, keeps the caller's `Host` header, writes
  `X-Forwarded-For`, routes `/novnc/<host name>/` to the desktop of that copy and answers 404 for any other `/novnc/`
  path. Its second listener on 7900, never published, carries only NoVNC and is the Ngrok target. Its configuration is
  `infra/web-hunter-edge/Caddyfile`, with a byte identical copy in `deploy-standalone/edge/Caddyfile`. It runs with a
  read only root, every capability dropped except `NET_BIND_SERVICE`, at most 64 processes, on its own network
  `web-hunter-edge` that only the copies and Ngrok join, so it reaches only the copies, with 0.25 CPU. Its memory
  limit is 160M, set from the 77.0 MiB peak it reached after the one copy and two copy checks. Its name lookups never
  leave Docker (`dns_search: .` and `ndots:1`), so a `/novnc/<name>/` name that is no container answers 502 instead of
  reaching a device the host's DNS knows. A request that already passed the proxy answers 404 on the `/novnc/` route,
  so the route cannot loop through the proxy itself. It waits for request headers at most
  `WEB_HUNTER_EDGE_READ_HEADER_TIMEOUT_SECONDS`, and writes one access line per request on its NoVNC listener with the
  `X-Forwarded-For` of Ngrok.
- `WEB_HUNTER_REPLICAS` (default `1`), the number of ascend-web-hunter copies in both compose files.
- `FORWARDED_ALLOW_IPS`, `*` in both compose files behind the edge proxy, so the rate limit keys on the caller in front
  of the proxy. A native run keeps uvicorn's own default `127.0.0.1,::1`.
- `WEB_HUNTER_EDGE_DNS_REFRESH_SECONDS` and `WEB_HUNTER_EDGE_TRY_DURATION_SECONDS` (default `5` each), how often the
  edge proxy looks up the copies and how long it tries other copies for one request.
- `WEB_HUNTER_EDGE_STREAM_TIMEOUT_SECONDS` (default `900`), after which the edge proxy closes a NoVNC WebSocket on its
  `/novnc/` routes and its NoVNC listener. The API listener has no such limit.
- `WEB_HUNTER_EDGE_READ_HEADER_TIMEOUT_SECONDS` (default `10`), how long the edge proxy waits for the request headers
  of one request before it closes the connection.
- `NGROK_DOMAIN`, optional: a fixed ngrok domain the tunnel starts on with `--url https://<NGROK_DOMAIN>`, so
  `NOVNC_PUBLIC_URL=https://<NGROK_DOMAIN>` serves the window of every copy across restarts.
- Part B, "Two copies", of the e2e spec `20-concurrent-interventions-test.md`, with the Bruno requests
  `edge-mcp-initialize-stateless.yml`, `edge-mcp-session-interventions.yml`, `edge-novnc-page.yml`,
  `edge-novnc-unknown-name.yml` and `edge-ready.yml`.
- A second virtual screen in each container, with its own Xvfb and fluxbox and no viewer, no websockify and no
  port. The automatic browser tiers `4-playwright_stealth`, `4a-patchright`, `4b-camoufox` and
  `5-crawlee_adaptive`, and the screenshots, crawl jobs and browser download step that use them, draw on it, headed
  as before. The screen the human sees in NoVNC carries only intervention windows, so an automatic read can no
  longer cover a human's window, take the input focus or receive the keys the human types, and a person on the
  viewer no longer sees pages an automatic browser opened. Recorded as the 2026-11-18 amendment of ADR-013.
- The settings `NOVNC_DISPLAY` and `AUTOMATIC_BROWSER_DISPLAY` (empty in the code, `:99` and `:98` in the image and
  in both compose files) and `AUTOMATIC_BROWSER_DISPLAY_SIZE` (default `1920x1080`). The service refuses to start
  when a screen name is not a colon and a number, when both name one screen, when only one is set, or when the size
  is not `<width>x<height>`.
- The startup banner line `Automatic browser display`, with the screen the service process draws on and its size,
  and a warning when that screen is not `AUTOMATIC_BROWSER_DISPLAY`. The `NoVNC display` line keeps its format.
- The development dependency `python-xlib` pinned to `0.33` (LGPL 2 or later, tests only, not in the image) for
  the integration test `tests/integration/test_automatic_browser_display.py`.
- A saved login keeps the site's IndexedDB (a Firebase Authentication login lives there): a NoVNC window and a
  session import save it, every browser tier restores it, a record the site stored on its own origin counts as login
  state except in the Firebase databases that hold no login, a NoVNC login window sees such a login on every poll
  without a new address, and the NoVNC window and the `5-crawlee_adaptive` tier now send the stored user agent,
  recorded as ADR-022.

### Changed
- The `ascend-web-hunter` service of both compose files has no fixed container name, no fixed host name and no
  published port. Each copy's host name is its short container ID. Commands inside it use `docker compose exec`,
  `cp`, `logs` and `ps` with the service name, and `--index <n>` for one copy.
- `WEB_HUNTER_HOST_PORT` is the host port of the edge proxy, and `WEB_HUNTER_API_PORT` also sets the edge proxy's API
  listener.
- The Ngrok tunnel points at `ascend-web-hunter-edge:7900` instead of the one container's port 7900.
- The Ngrok container is on the network `web-hunter-edge` only, no longer on the default network, so only the copies
  and the edge proxy reach its agent API on port 4040, which can open a public tunnel to any address.
- Prometheus finds every copy through DNS service discovery on the service name and scrapes each as its own target
  with its own `instance` label.
- The service follows `ascend-python-common==2.2.0`, which adds advisory readiness probes. Through 2.1.1 the MCP
  endpoint is counted under `handler="/mcp"` instead of `handler="none"` in the request metrics. Since 2.2.0 the rules
  of `REDIS_URL` and of the secret files live in the library, unchanged, and log lines and spans show every secret
  setting and the user part of any URL as `****`.
- `OBJECT_STORE_S3_PUBLIC_ENDPOINT` is also the address download links are signed for. With `web-download` in
  `ASCEND_MODULES` and the setting empty, the service refuses to start.
- The object store defaults `OBJECT_STORE_S3_ENDPOINT` and `OBJECT_STORE_S3_PUBLIC_ENDPOINT` moved from
  `http://localhost:9070` to `http://localhost:4566`, the port the local Floci listens on.
- The object store lifecycle rule takes its rule id as an argument, so the crawl results keep the rule
  `ascend-web-hunter-retention` and the downloads bucket gets `ascend-web-hunter-download-expiry`.
- The tenant resolution of REST and MCP lives in one module, `src/tenant.py`.
- Stored logins serve only the tenant `default` until tenant isolation lands. A download or crawl job of another
  tenant sends no stored cookie or user agent, finds no stored login, saves no session and gets no human help. A
  download of another tenant that meets a wall no automated step passes answers `download_failed`.
- A stored file name keeps its extension only when it is on the allow list of the family the content was found to
  be, for example `docx`, `xlsx` and `pptx` for office files and the KiCad, Gerber, drill, STEP and SPICE extensions
  for text. Any other extension is replaced by the found one, for a server name, a caller name, a keep and a
  rename, so a text file served as `a.url` is stored as `a.txt`.
- An XML file is stored with the `.txt` extension, because `xml` left the allow list of the text family.
- Keeping or renaming a file whose stored content type is unknown gives it the usual extension of its family, for
  example `.pdf`, instead of keeping the caller's extension.
- `DOWNLOAD_TEMP_DIR` is the parent folder: the service works only in its own subfolder
  `ascend-web-hunter-downloads` of it and never writes or deletes anything else there. Empty means the system temp
  path.
- The `clamav` service of the development compose file runs with a read-only root file system, only the
  capabilities `CHOWN`, `DAC_OVERRIDE`, `SETGID` and `SETUID`, no new privileges, 1 CPU, 128 processes, and its own
  network `clamav-scan` that only `ascend-web-hunter` shares. Its `clamd.conf` is mounted from the compose config
  `clamd-conf` instead of being written from `CLAMD_CONF_` variables.
- The `/ready` advisory results `object_store` and `download_scanner` are reused for 5 seconds.
- A download that finds every `DOWNLOAD_MAX_CONCURRENT` slot taken answers `too_many_downloads` before it reads the
  budget.
- The refusal of a zip entry that is too large says the entry declares an unpacked size above
  `DOWNLOAD_ZIP_MAX_ENTRY_BYTES`.
- `too_many_downloads` is logged as one WARNING line without a traceback, like `download_failed`.
  `scanner_unavailable` and `storage_unavailable` stay at ERROR.
- Stored logins under a shared suffix such as `github.io` are no longer found and must be done once more. The site
  of a host now counts the private part of the public suffix list, so `alice.github.io` and `bob.github.io` are two
  sites for stored sessions, the tier memory, the NoVNC windows, the extraction recipes, the read cache purge and
  the same-site rule of crawl jobs.
- The image no longer sets `DISPLAY`. supervisord gives the service process the screen `AUTOMATIC_BROWSER_DISPLAY`,
  and only the NoVNC launch names `NOVNC_DISPLAY`. `NOVNC_DISPLAY_SIZE` is the size of the screen the human sees
  only.
- `docker-entrypoint.sh` checks every setting with `python -m src.config.startup_check` before supervisord starts.
  A setting the service refuses, or both screen names empty, now stops the container with a message that names the
  setting and never its value, before Xvfb or uvicorn starts, instead of leaving uvicorn failing under supervisord.
- Upgrade note: an operator who changed `NOVNC_DISPLAY_SIZE` sees the automatic browsers back at `1920x1080` until
  `AUTOMATIC_BROWSER_DISPLAY_SIZE` is set to the same size.
- The standalone bundle pulls `v0.0.16`. An older image ignores `VNC_PASSWORD_FILE` and would run the NoVNC
  desktop with no password under the new compose file, so the bundle refuses to start with an image not found
  error until `v0.0.16` is published, rather than run open.

### Fixed
- Stored login cookies are sent per request after RFC 6265 on the first address and on every redirect hop: a
  host-only cookie only to its own host, a cookie with a path only under that path, and a Secure cookie never over
  http. Before, every stored cookie went to every hop on the site, and a session stored for one owner of a shared
  suffix such as `victim.github.io` was sent to another owner such as `attacker.github.io`. This covers downloads,
  the curl read tiers and crawl fetches. ADR-012 records it.
- A host-only stored cookie of a host without a dot, such as `localhost` or a compose service name, is sent again.
  curl_cffi added `.local` to such a host, so the cookie never matched.
- The monthly budget counter gets its expiry in the same atomic step that raises it, so a crash between the two
  steps can no longer leave a counter that never expires.
- A boto3 upload failure of a download answers `storage_unavailable` and removes the half stored file, instead of
  an internal error.
- A download whose store lock ran out during the scan answers `storage_unavailable` and stores nothing, instead of
  storing without the lock.
- A downloaded zip answers `file_type_not_allowed` instead of an internal error when the scan is on and an LZMA
  entry's properties are cut short or unpacking runs out of memory, and, scan on or off, when a name flagged as
  UTF-8 is not UTF-8. The LZMA dictionary is never larger than the unpacked size the entry declares.
- A keep that fails or is cancelled removes what it copied and frees the bytes it counted against
  `DOWNLOAD_KEPT_MAX_BYTES`. Reading the kept files while a keep runs no longer frees the bytes of that keep, and a
  rename can no longer bring back a kept file a delete removed at the same time. A kept file whose record is gone
  counts until it is deleted.
- Crawl results on the standalone bundle. Its object store address pointed at `host.docker.internal:4566`, where
  a bundle host runs no store, and now defaults to the bundled `floci`.
- A NoVNC captcha window that was never polled now records the outcome `timeout` instead of `rejected`.
- An automatic browser read no longer opens a window over the human's NoVNC window or takes its keys. Every
  automatic browser tier draws on a second screen that no viewer shows, so the screen of NoVNC carries only the
  intervention windows.
- The VNC password is no longer on a process command line or in the environment of supervisord, uvicorn and the
  browsers. `docker-entrypoint.sh` writes it into a file only the service user can read, x11vnc reads that file
  with `-passwdfile` instead of `-rfbauth`, and the entrypoint unsets `VNC_PASSWORD` before anything else starts.
  A `VNC_PASSWORD` that starts with `#`, holds a line break, `__SKIP__`, `__COMM__`, `__EMPTY__` or
  `__BEGIN_VIEWONLY__`, is only spaces, starts or ends with a space or a tab, or holds more than 1000 bytes now stops
  the container with a message that shows no part of it. Recorded as the 2026-11-18 amendment of ADR-003.
- Both compose files hand `VNC_PASSWORD` to the container as a compose secret mounted at
  `/run/secrets/vnc_password`, so `docker inspect` and `docker compose exec` sessions no longer show it, and keep
  `/run/vnc` on a memory-only file system. This needs Docker Compose 2.6.0 or newer. `.env` is unchanged, and an
  empty or unset `VNC_PASSWORD` still means no password. The entrypoint also reads the new `VNC_PASSWORD_FILE`,
  drops one final line feed from it, and refuses any other line break and a null byte.
- A refused `NOVNC_PUBLIC_URL` no longer shows its `user:password@` part, path or query in the error, only its
  scheme, host and port, and names the rule it broke. Through `ascend-python-common==2.1.0` no refused setting
  shows its value at all. A user part, a query or a fragment in `NOVNC_PUBLIC_URL`, an empty `?` or `#`
  included, is now refused like a path.
- Successful answers of rate limited routes no longer carry a `Retry-After` header, through
  `ascend-python-common==2.1.0`. A `Retry-After` a refusal sets on purpose, such as on `novnc_busy`,
  `too_many_downloads` or `download_budget_exceeded`, is kept exactly as set. The `rate_limited` refusal answers
  the real seconds until the window resets as `Retry-After`, no longer a fixed `60`, together with
  `X-RateLimit-Limit`, `X-RateLimit-Remaining` and `X-RateLimit-Reset`. A `download_budget_exceeded` refusal of a
  keep now answers with no `Retry-After`, as documented.
- A NoVNC captcha window whose human passes the wall and lands on a file, such as a PDF in the browser viewer, now
  clears and saves the session, so a download behind a human gate finishes. The window clears when the main frame
  answered 2xx with a media type other than HTML and the page is no wall. A window opened on a stored login that
  lands on such a file ends as already authenticated. Read tiers still never take the empty markup of a shown file
  as page content.
- A second noVNC viewer of the same copy now joins the screen instead of staying Disconnected: x11vnc runs with
  `-shared`, so opening the link on a second device does not lock it out. All viewers share one mouse and keyboard.
- A Chromium tier no longer sends the Firefox user agent of a clearance `4b-camoufox` earned. The stored login and the
  stored clearance keep their browser family, `chromium` or `firefox`, next to their user agent, every tier gets only
  an agent of its own family, and while the clearance is valid its agent wins over the agent of the login. A record
  saved before 0.0.16, and an imported session, count as `firefox` when the agent names `Firefox/` and not `Chrome/`.
- A refused `NOVNC_DISPLAY`, `AUTOMATIC_BROWSER_DISPLAY`, `NOVNC_DISPLAY_SIZE` or `AUTOMATIC_BROWSER_DISPLAY_SIZE`
  no longer shows its value in the error, only the setting and the form it must have.
- `POST /api/v2/web/session/import` refuses with `validation` an IndexedDB database whose `version` is below 1 and
  an explicit null in `keyPath`, `keyPathArray`, `keyEncoded` or `valueEncoded`, which Playwright cannot restore.
- `POST /api/v2/web/session/import` refuses an unknown field of an origin or a localStorage item, so a misspelt
  `indexedDb` answers `validation` instead of being dropped.
- A stored user agent can no longer add header lines to a replayed request. A user agent is stored and sent only
  when it is printable ASCII of 1 to 512 characters with no space at either end. A browser capture whose agent breaks
  this is saved without an agent, and an agent saved before 0.0.16 that breaks it is never sent.
  `POST /api/v2/web/session/import` refuses such an agent, and one that names neither `Chrome/` nor `Firefox/`,
  with `validation`. ADR-022 D7 records it.
- A page that clears a wall can no longer choose the user agent stored with the clearance. A browser tier stores the
  agent it set on its context and reads the agent of the page only when it set none.
- `POST /api/v2/web/session/import` refuses with `validation` an IndexedDB that Playwright cannot restore, which
  made every later browser read fail: an origin that is not `scheme://host[:port]` with scheme http or https, a
  `version` above 9007199254740991, repeated database, store or index names, a key the store's key path forbids or
  a missing one it needs, a value that lacks the key its store's key path names, two records of one key, a key that is not a number, a string or an array of those, an
  invalid key path, and an encoded key or value outside Playwright's own format.
- The live IndexedDB read of a NoVNC login window has one budget of 1048576 characters over all databases of an
  origin, reads at most 64 databases of at most 64 stores, skips names above 256 characters, and no longer reads an
  origin again while its last read still runs in the page, so a page with many or huge databases cannot make the
  answer grow or the reads pile up.
- The cookies and the user agent of one replay come from one load of the stored record and one browser family, so a
  record that changed between two loads, or a clearance of the other family, can no longer mix them.
- A site that keeps a falsy IndexedDB key, `0` or an empty string, in a store with no key path no longer breaks every
  browser read after its own login. Playwright's capture writes no key for it and its restore then fails, so every
  save now leaves out each IndexedDB record Playwright cannot restore, keeps the rest, and logs one warning with the
  site and the number of databases. ADR-022 D9 records it.
- A stored IndexedDB that Playwright still cannot restore no longer fails a read. Every tier that replays a stored
  session, the NoVNC window and the browser download step included, makes its context once more with the same
  cookies and localStorage and no IndexedDB, and logs one warning with the site and the error type name. ADR-022 D10
  records it.
- `POST /api/v2/web/session/import` also refuses with `validation` two records whose plain values share a key of a
  unique index, and a record with no value in a store with a key path.
- A `NaN`, `Infinity` or `-Infinity` anywhere in `POST /api/v2/web/session/import` answers `validation` and stores
  nothing. Before, it reached Redis and ended the shared Playwright driver with every page it served on the next
  replay. No session record holding such a number is stored any more, and one stored before reads as no record.
  ADR-022 D11 records it.
- `POST /api/v2/web/session/import` refuses with `validation` a cookie Chromium or Camoufox cannot restore, which
  failed every browser tier: a name or value with a control character, a `;` or a space at either end, a name with
  `=`, a `__Secure-`, `__Http-` or `__Host-` name without the attributes its prefix needs, a nameless cookie with an
  empty or prefixed value, a name and value above 4096 bytes, a domain one of the browsers fails on, a path without a
  leading `/` or with a NUL, a line break or `;`, and an `expires` outside `-1` or 0 to 253402300799. A space, a
  comma, a quote, a backslash and text outside ASCII inside a name or value are accepted, as both browsers restore
  them, and so are a domain with a port up to 65535, a trailing dot, `*`, an IP address or text outside ASCII. A
  cookie belongs to the imported site by the host the browsers store, with no port, no trailing dot and in ASCII
  form. It also refuses an origin with more than 5000000 UTF-16 code units of localStorage, under the 5242880 both
  browsers allow. ADR-022 D12 records it.
- Every saved session leaves out a cookie Chromium or Camoufox cannot restore, by the import rules, and logs one
  warning with the site, the profile and the count. Before, a Camoufox capture with a tab inside a cookie value was
  saved and failed every Chromium tier of that login. ADR-022 D12 records it.
- `POST /api/v2/web/session/import` reads the in-line and unique index keys of an encoded value as Playwright parses
  it, accepts a date only in the form `Date.toISOString` writes, compares dates by their moment, and refuses an
  `autoIncrement` value that holds no valid key at its key path or cannot take its generated key. A key of 400 digits
  answers `validation` instead of `500`.
- After one IndexedDB restore failure a tier removes that IndexedDB from the stored login and keeps its cookies and
  localStorage, so the next read makes one context instead of failing and retrying every time. It removes it only when
  a Chromium tier failed on the stored data, with a DataError, DataCloneError, ConstraintError, SyntaxError, TypeError
  or InvalidAccessError message Chromium was measured to give, and an aborted upgrade only when the stored store and
  index layout is one Chromium cannot create. With several origins it restores each origin's IndexedDB alone and
  removes only the IndexedDB of the origins that fail alone, so a frame of another site no longer removes the login of
  the site. A quota or other browser failure, and every Camoufox failure, reads without IndexedDB once and keeps it
  stored. The removal writes only while the stored record is the one it read, so it never overwrites a newer save from
  another copy, and keeps the remaining lifetime of the record instead of starting a new one. ADR-022 D10 records it.
- `POST /api/v2/web/session/import` refuses with `validation` a cookie domain or an origin host longer than 253
  characters or with a label longer than 63, before any label is decoded. Before, a cookie domain or origin host of
  `xn--` and 200000 characters held the event loop of that copy for about 10 seconds in Python's punycode decoder, on
  every import and again on every save. Every save leaves such a cookie out. ADR-022 D12 records it.
- The import stores a cookie domain as the browsers store it, the ASCII host with no port and no trailing dot after
  the leading dot of a domain cookie, and stored cookies are compared by that host. Before, a capture never replaced
  a login imported for `example.com.` or `Example.com:443`.
- A `key`, `keyEncoded`, `value` or `valueEncoded` of an IndexedDB record nests at most 200 levels of arrays and
  objects. The import refuses a deeper one with `validation`, and every save leaves it out. Before, a capture holding
  a value 900 levels deep failed its save with `RecursionError`. ADR-022 D13 records it.
- An IndexedDB key reaches each array once, as the IndexedDB specification converts a value to a key, and nests at
  most 200 levels also through references, and a record whose value reaches one array twice at a key path of its store
  or of an index is refused at the import and left out at every save. Before, a `keyEncoded` whose levels each held
  the level below twice by reference held the event loop of the copy on the import and on every save for about 8
  seconds at 20 levels, measured, and twice as long for each level more, and a key reached through 3000 references
  answered `500`. ADR-022 D14 records it.
- A cookie with a host longer than 253 characters or a label longer than 63 belongs to no site, checked before the
  public suffix lookup decodes any label. ADR-022 D12 records it.
- A host-only cookie and a domain cookie of one name, host and path are two cookies, as in the browsers, so a capture
  of only the host-only `sid` no longer replaces a stored login holding the domain `sid`. ADR-022 D12 records it.
- A cookie stored before the cookie domain checks for a domain both browsers would not restore, such as `.github.io`,
  goes with no request. Before, a redirect from `alice.github.io` to `bob.github.io` sent the cookie of Alice to Bob.
  ADR-022 D12 records it.
- A NoVNC login poll counts the localStorage of a frame toward the live read budget and reads at most 16 origins, each
  once, so a page with a huge localStorage or many site frames cannot make a poll grow.
- A replay that fails on IndexedDB data restores origins alone only while the state holds IndexedDB of at most
  `SESSION_REPLAY_MAX_ORIGINS_RESTORED_ALONE`, default 8, origins, and each copy remembers for one hour that a stored
  state failed, so the next read makes one context. Before, an import with 500 origins made about 500 contexts and
  250000 page loads on every read. ADR-022 D10 records it.
- A read cancelled while a replay context is being made closes that context once it is made. Before, the context
  stayed open in the pooled browser. ADR-022 D10 records it.
- An IndexedDB key path array whose parts reach one array, such as `["a", "a"]`, is accepted, because both browsers
  restore it, measured. Before, the import refused it and every save left the record out. ADR-022 D14 records it.
- The domain metric label comes from the same site rule as a stored session, so a host under a private suffix such as
  `alice.github.io` has its own label and a host no site can have is labelled `other`.
- A replay leaves out a cookie of an older record that no browser restores. Before, such a cookie failed the whole
  Chromium context. ADR-022 D12 records it.
- A fetch tier sends a stored cookie of an IPv6 address or of a Unicode name to that host, compared in the form the
  browsers store it, and a host with a trailing dot gets no stored cookie, as in both browsers. ADR-022 D12 records
  it.
- A pinned fetch to a Unicode name connects to the address the guard checked, and a host with no ASCII form is refused
  with `unsafe_uri`. Before, libcurl ignored the pinned address of a Unicode name and made its own lookup. ADR-022 D15
  records it.
- A pinned fetch checks its first address and every redirect location in the form a browser reaches, so `faß.de` is
  checked as `xn--fa-hia.de`, the name Chromium, Camoufox and libcurl reach, and no longer as `fass.de`. ADR-022 D15
  records it.
- The import of an IndexedDB key whose many parts each reach one large array answers `400 validation` within seconds.
  Before, 200000 parts that each reach an array of 200000 items held the copy for hours. ADR-022 D14 records it.
- A stored IPv6 or IPv4 address cookie is kept in the form the browsers write it, so `[0:0::1]` is `[::1]` and
  `0x7f.1` is `127.0.0.1`, a capture replaces it, and a request written either way carries it. ADR-022 D12 records it.
- A login imported for a Unicode or full width address is the session of its ASCII name, so a read of `xn--9ca.com`
  replays a login imported for `é.com`. ADR-022 D12 records it.
- A failed IndexedDB restore is remembered per browser family, and the next read replays the IndexedDB of the origins
  that restored. Each origin restored alone carries only its own state, and a context a cancelled read leaves behind
  is closed within 30 seconds, with any error logged by its type. ADR-022 D10 records it.
- The metric label of a host with no site carries no user, password or port of the URL. ADR-022 D12 records it.
- Every address check, on REST, on MCP, for crawl seeds and links, for downloads and in the browser tiers, judges the
  address a browser reaches and hands that form on, so an MCP read, a download or a crawl link of `faß.de` is checked
  and keyed as `xn--fa-hia.de`, and a Unicode spelling of a crawled page is not read a second time. ADR-022 D15
  records it.
- A costly IndexedDB record no longer uses up the key budget of the records after it: each record has a budget of its
  own beside the budget of the store. Before, one costly first record made 91 of 100 small valid records after it
  fail, and a save left them out without a word. ADR-022 D14 records it.
- A capital sigma in a host is mapped as the browsers map it, so `ΟΔΟΣ-a.gr` is checked as `xn---a-k9b7bby.gr`, the
  name Chromium and Pydantic give, and no longer as `xn---a-k9b7bbs.gr`. ADR-022 D15 records it.
- An ASCII host no browser reaches, such as `foo.123`, `%65vil.example` or `127.0.0.1\.evil.example`, is refused with
  `unsafe_uri` on every plain string field and redirect. Before, it was handed to the guard as written, and libcurl
  read `%65vil.example` as `evil.example`, a name the guard never checked. ADR-022 D15 records it.
- A pinned hop and a host-only cookie use the name a browser reaches, so libcurl gets `xn--fa-hia.de` for `faß.de` and
  no longer `fass.de`. ADR-022 D15 records it.
- The browser tunnel connects to the host the guard checked, so a CONNECT to `0x08080808:443` asks a chained proxy for
  `8.8.8.8:443`. ADR-022 D15 records it.
- Session status and clear make no address lookup, on REST and MCP, so a session stored for a name that no longer
  resolves can still be cleared. ADR-022 D15 records it.
- REST session status passes its address through the same browser form as REST clear and MCP status, so a host with a
  label of 64 characters answers `400 unsafe_uri` there too. Before, REST status answered `200` with status `none`.
  ADR-022 D15 records it.
- A host in brackets is judged as an IPv6 address only, so `http://[v1.evil.example]/` is refused with `unsafe_uri`,
  as Chromium and Camoufox refuse it. Before, it was rewritten to `http://v1.evil.example/` and fetched, also as a
  redirect or a crawl link. ADR-022 D15 records it.
- Five NoVNC tests run on a fake clock, so a slow machine no longer fails them.
- A replay restores the localStorage of every origin of the session's own site and of the first
  `SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS`, default 16, origins of other sites only, in stored order, and logs one
  warning with the number skipped. The stored session keeps every origin. Before, a login with 500 origins of other
  sites that hold only localStorage added 18.8 seconds to every read in Chromium, and now 0.7 seconds. ADR-022 D10
  records it.
- `SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS` counts every origin of another site that holds localStorage or IndexedDB,
  and a replay leaves an origin past it out whole, so its IndexedDB is not restored either. An origin of another site
  that holds neither is left out too. Before, an origin that held only IndexedDB was not counted, and a login with 500
  such origins added 13.8 seconds to every read in Chromium, and now 0.5 seconds. ADR-022 D10 records it.
- `5-crawlee_adaptive` logs the warning about origins of other sites left out once per read. Before, it logged it for
  every page the crawler opened. ADR-022 D10 records it.
- A solved CAPTCHA, and any other save that does not replace the login, keeps the origins of other sites a replay left
  out. Before, the save of a NoVNC window after a capped replay dropped them. A new login still drops them. In Redis the
  save merges as a compare and set, so a save of another copy at the same moment is not lost. ADR-022 D10 records it.
- Under `SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS` a replay takes first the origins of other sites that hold IndexedDB or
  a localStorage key of login state. Before, an origin with only analytics or consent keys could take the place of a
  login provider. ADR-022 D10 records it.
- A solved CAPTCHA in a NoVNC window keeps only the origins of other sites the replay of that window left out, at most
  `SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS` of them, and none when the stored login changed while the window was open.
  Before, it took them from the stored session at the save, so a removal of IndexedDB or another login that landed in
  between could drop an origin or carry one of another login, and the origins kept grew with every save. ADR-022 D10
  records it.
- A save that merges in Redis and finds the record changed on every attempt, or meets a Redis failure, saves the
  record built from its last read. Before, it saved the record built from its first read, which could write an old
  login over a newer one. ADR-022 D10 records it.
- A new login in a NoVNC window no longer saves an origin of another site it holds exactly as the replay of the old
  login gave it, such as the localStorage of the old account's login provider. An origin the new login created or
  changed is still saved. ADR-022 D10 records it.
- An origin of another site that holds only the IndexedDB databases the Firebase SDK keeps without a login no longer
  ranks first under `SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS`. ADR-022 D10 records it.
- The merge of a save in Redis writes nothing for a tenant other than `default`, as every other read and write of a
  stored session. ADR-022 D10 records it.
- `SESSION_AUTH_TTL_SECONDS` below 1 is refused at startup. Before, 0 was accepted and every save to Redis then
  failed. ADR-022 D10 records it.
- A new login in a NoVNC window compares what it holds on other sites with what the replay of the old login gave it
  item by item: it saves no cookie of another site, localStorage item, IndexedDB database or IndexedDB record that is
  unchanged, and keeps only what changed. Before, it compared whole origins, so a session cookie of the old account's
  login provider, an unchanged token next to one changed key, and an origin whose IndexedDB the window could not read
  were saved into the new login. ADR-022 D10 records it.
- Every save of a stored session, and the slide of its lifetime, is a compare and set in Redis. A save that is not a new login and finds the record changed on all 3 attempts
  merges only its WAF clearance, or writes nothing. Before, a save that carried nothing over wrote the record it read
  first, so a browser tier storing its WAF clearance while a new NoVNC login landed could write the old login back.
  ADR-022 D10 records it.
- A solved CAPTCHA keeps no origin the replay left out after the human changed account in the window, judged by the
  own-site login entries of the stored login and their values. ADR-022 D10 records it.
- The digest of a stored auth state is computed only for a NoVNC window, its saves and a restore that needs it, off
  the event loop. Before, every replay of every tier and every save computed it on the event loop. ADR-022 D10
  records it.
- A record of what a NoVNC window replayed shows no cookie or storage value in its text form, and an IndexedDB
  database with an empty name no longer counts as login storage. ADR-022 D10 records it.
- A NoVNC window save that keeps the login, such as a solved CAPTCHA, keeps a stored login that changed since the
  window opened and saves only its WAF clearance. Before, it compared only cookie and storage names, so a window
  opened on one login could write its capture over another login imported meanwhile under the same names. ADR-022
  D10 records it.
- A new login in a NoVNC window drops each cookie, localStorage item and IndexedDB record of another site the replay
  of the old login gave, by identity, whatever its value now, and each one of the site itself the replay gave that is
  unchanged by value. Before, a part of another site the old login provider rotated in the window, such as `SIDCC`
  or a token refresh record, and an untouched part of the site itself, such as a host-only `sid` cookie, were saved
  into the new login. An IndexedDB record is known by the key its store holds it under, read from a `valueEncoded`
  value too. ADR-022 D10 records it.
- The service keeps no session in memory. A Redis failure during a read answers that no session is stored, and a failure during a save, a slide, a removal of IndexedDB or a
  clear writes nothing anywhere and logs one error line with the site, the profile and the type of the error. So
  during a Redis outage a solved CAPTCHA or a new NoVNC login is not saved. Before, a failed Redis call moved the
  session to the memory of one copy, which another copy never saw and which could be served or written back into
  Redis later, and the error line could show the address of Redis with its password. ADR-022 D10 records it.
- A NoVNC window save that keeps the login writes no auth entry after the stored login was cleared or expired, or
  after an earlier save of that window found a newer login, and saves only its WAF clearance. Before, a solved
  CAPTCHA after a clear wrote the old login the window still held back into the store. ADR-022 D10 records it.
- A NoVNC window records what its replay gave from one read of its own context before its first navigation, and
  names each origin in the form the browser writes it. Before, it read the state it sent, so an item imported under
  `https://App.Example.com:443`, or a record whose key the browser generated, was not known again and was saved into
  a new login. ADR-022 D10 records it.
- A NoVNC window whose own restore removes an IndexedDB the browser cannot restore counts the record that removal
  wrote as the one it replayed. Before, its solved CAPTCHA found the stored login changed and saved only its WAF
  clearance. ADR-022 D10 records it.
- The slide of a login's lifetime writes nothing for an auth entry that has expired. Before, it gave an expired
  login a new date and made it valid again. ADR-022 D10 records it.
- A record of what a NoVNC window replayed no longer shows the origins its replay left out in its text form.
- `POST /api/v2/web/session/import` answers 503 `storage_unavailable` when Redis did not store the login, and purges no
  read cache. `POST /api/v2/web/session/clear` answers 503 `storage_unavailable`, and the MCP tool `session_clear` fails
  with `storage_unavailable: `, when Redis did not delete the session. Before, both answered success while Redis
  stored or deleted nothing. A NoVNC window whose save of a new login stored nothing polls on and saves again at the
  next poll, instead of ending the flow with a login the store does not hold. ADR-022 D10 records it.
- A NoVNC save of a new login also drops each own-site cookie, localStorage item and IndexedDB record the window held
  with the same value at its last poll that still showed the login wall. Before, a token the old login rotated in the
  window, or a `last_user` key the page rewrote before the login, was saved into the new login. A part the site set
  before the login and the login left alone, such as a device id, is dropped too. ADR-022 D10 records it.
- A `REDIS_URL` that is set but is no Redis URL stops the service at startup with `REDIS_URL is not a Redis URL:`
  and the type of the parse failure. Before, the session store fell back to memory and the log line could show the
  address with its password. No Redis client of the service shows the password or the user name of `REDIS_URL` in a
  log line or an error.
- No log line of a Redis failure in the tier memory, the NoVNC flow registry, the read cache purge, the crawl worker or
  the shutdown of the crawl Redis client shows the Redis error text, which can name the Redis address. Each names the
  exception type, and a crawl worker line that also covers the object store, a page read or a robots fetch keeps the
  text of such a failure without its queries. The read cache purge logs no traceback when its connection is lost. The
  `storage_unavailable` refusal of a session import or clear carries neither a cause nor a context. ADR-022 D10 records
  it.
- A Redis failure on a crawl job route or tool, or while closing the NoVNC window of another container, answers 503
  `storage_unavailable` on REST and `storage_unavailable: ` on MCP. Before, it answered 500 `internal` and the log held
  a traceback with the Redis error text, which can carry the password of `REDIS_URL`. The `storage_unavailable` refusal
  of the download budget counter and the download store carries neither a cause nor a context either, and logs one
  warning that names the failure type only. ADR-022 D10 and ADR-019 record it.
- A stored session text that is a JSON value other than an object, or nests too deep for the parser, reads as no
  session with one warning that names the type, instead of failing the read.
- A solved CAPTCHA compares the origins its replay left out in the form the browser writes them, so an origin
  imported as `https://IdP.example:443` is not added a second time.
- No log line of a NoVNC window, the browser pool or the browser guard shows the text of a browser error, which can
  repeat the address with its query. The failed first navigation of a window logs its address without the query.
- A `REDIS_URL` whose scheme is not `redis` or `rediss`, such as `unix:///run/redis.sock?password=...`, or that
  Python's URL parser refuses, stops the service when the settings load with a fixed message that names no part of it. Before,
  the rate limiter refused the scheme with an error that showed the whole address with its password. `redis_from_url`
  refuses the same schemes. A Redis reached through a Unix socket is not supported. ADR-022 D10 records it.
- A `REDIS_URL` that does not start with the lowercase `redis://` or `rediss://`, such as `REDIS://redis:6379/0` or
  one with a leading space, or that redis-py cannot read, such as a password with an unencoded `/` like
  `redis://:pa55/word@redis:6379/0`, stops the service when the settings load with the same message. Before, the
  settings let it through and the rate limiter refused it later, and for the unencoded `/` only the import order kept
  the rate limiter from showing the part of the password redis-py read as the port. A password with `/` or another reserved character must be percent-encoded.
  The startup banner shows only the scheme, host and port of `REDIS_URL`. Before, a password with an unencoded `/` that
  redis-py still reads, such as `redis://:123/abc@redis:6379/0`, showed its rest in the banner line. The promise
  covers the password and the user name of `REDIS_URL`: the banner shows its host and port by design. ADR-022 D10
  records it.
- A `REDIS_URL` with an `@` after the host, such as `redis://:123/abc@redis:6379/0` with an unencoded `/` in the
  password, stops the service when the settings load and is refused by every Redis client. Before, redis-py read it
  as `localhost` port 123, so a connection error could show `123`, the first part of the password. The refusal now
  reads `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in
  the password`, for a wrong scheme and an unreadable value alike. Before, it read `REDIS_URL must use the scheme
  redis or rediss` for a value whose scheme was right. ADR-022 D10 records it.
- An empty `REDIS_URL` stops the service when the settings load with `REDIS_URL is required, ascend-web-hunter needs
  Redis`. Crawl jobs, downloads and the rate limit all need Redis, and the service never started with an empty value,
  so no mode keeps sessions in memory. A `REDIS_URL` with a `%` in the host, such as
  `redis://user%3Asecret%40redis.internal:6379/0`, with a port and no host, such as `redis://:123/abc%40redis:6379/0`,
  or with a `%40` in the path or fragment, stops it too. Before, the banner showed the encoded user name and password,
  and a redis-py connection error logged them decoded as `user:secret@redis.internal:6379`. Only the zone of a
  bracketed IPv6 address, such as `[fe80::1%25eth0]`, may hold a `%`. A query key redis-py does not read, such as
  `?foo=bar` or `?cache=1`, and a value redis-py cannot build a connection pool from, such as `?max_connections=-1`,
  also stops it when the settings load. Before, they failed inside the rate limiter at import or at the first Redis
  command. ADR-022 D10 records it.
- `REDIS_URL` accepts only the query keys of a written list, `socket_timeout`, `socket_connect_timeout`,
  `socket_keepalive`, `health_check_interval`, `max_connections`, `retry_on_timeout` and `client_name`, and on a
  `rediss://` URL also `ssl_cert_reqs`, `ssl_ca_certs`, `ssl_ca_path`, `ssl_certfile`, `ssl_keyfile`, `ssl_password`
  and `ssl_check_hostname`, each once, with a value its rule accepts: seconds above 0 and at most 86400 for the two
  timeouts, whole seconds from 0 to 86400 for `health_check_interval`, 1 or more for `max_connections`, `true`,
  `false`, `yes`, `no`, `1` or `0` for the three flags, printable ASCII with no space for `client_name`, `none`,
  `optional` or `required` for `ssl_cert_reqs`, a printable path for the four file keys, and `ssl_keyfile` and
  `ssl_password` only next to `ssl_certfile`. Every other key, such as `encoding`, `encoding_errors`, `protocol`,
  `timeout`, `password`, `host`, `db` or `ssl_min_version`, and a value such as `?socket_timeout=-1`,
  `?max_connections=0` or `?socket_keepalive=off`, which redis-py reads as true, stops the service when the settings
  load with `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters
  in the password`. Before, the allowed keys followed the installed redis-py, so an upgrade could add a key nobody
  reviewed. The service still builds both connection pools and one unconnected connection of each from the value.
  ADR-022 D10 records it.
- A `REDIS_URL` with no host, such as `redis://` or `redis://:pw@/0`, and one whose user name, password, `client_name`
  or `ssl_password` is no UTF-8, such as a password Python read from the environment as a lone surrogate, stop the
  service when the settings load. Before, redis-py connected to `localhost` for a URL with no host, and text that did
  not encode failed at the first command. The service always sends text to Redis as UTF-8 with strict errors. ADR-022
  D10 records it.
- The refusal of a `REDIS_URL` carries neither a cause nor a context, so no traceback and no pydantic error context
  holds the exception that named the password. Before, the refusal was raised with `from None` inside the failing
  check, which hid that exception from the printed traceback but kept it as the context of the refusal. ADR-022 D10
  records it.
- The service keeps no stored session and no tier memory in process memory. The session store always
  builds its Redis client from `REDIS_URL`, and a failed tier memory save logs one warning and remembers nothing.
  Before, a failed tier memory save kept the tier in the memory of one copy. ADR-022 D10 records it.
- The service reads no certificate file of a `rediss://` URL when the settings load. A missing or unreadable
  `ssl_ca_certs`, `ssl_certfile` or `ssl_keyfile`, a wrong `ssl_password` and a server certificate that does not match
  fail at the first TLS connection, and `/ready` reports `redis: error`. ADR-022 D10 records it.
- A NoVNC window no longer shows a local file, a browser page or the service secrets: the image installs a Chromium
  policy that blocks `file://`, `chrome://`, `view-source:` and `devtools://` addresses and the file dialog, and every
  browser starts with a short list of environment variables instead of the service environment. Before,
  `file:///proc/self/environ` in the window showed `REDIS_URL` and the object store keys. A read cache entry is keyed
  by the stored login it was read with and is not stored when that login changed during the read, and a session import
  or clear drops the cached reads of the site in every reader of the process, so a read never answers the page of a
  replaced login. A session status or establish whose Redis read failed answers 503 `storage_unavailable` instead of
  `none`, and a NoVNC captcha whose save failed polls on instead of ending as resolved. `REDIS_URL` is a secret value,
  and the settings refuse a path that is not a database number, port 0 and `redis+unix`. The readiness probe pings
  through the shared Redis client, the read cache purge subscriber pings its own connection, and the crawl worker and
  shutdown log lines show no exception text. ADR-012 and ADR-022 D10 record it.
- The linux/arm64 image installs the window's Chromium policy too. Playwright and Patchright ship Chrome for Testing,
  which reads `/etc/opt/chrome_for_testing/policies`, only on linux/amd64, and on linux/arm64 a Chromium build that
  reads `/etc/chromium/policies`, so the image installs the policy in both folders. The build refuses an image whose
  bundled Chromium binary names no policy folder, or more than one, or a folder without the policy. ADR-012 records it.
- The NoVNC desktop no longer lets the human start a program. fluxbox ran with its stock keys and menus, so Alt+F2
  opened `fbrun` and a right click on the desktop opened a menu, and from there any command could read the service
  secrets. Both fluxbox now read the read-only configuration of `novnc/fluxbox/`, which binds no key, click or menu
  entry that starts a program, the image no longer has `fbrun`, and supervisord starts Xvfb, x11vnc, websockify and
  fluxbox with an empty environment, `HOME` only for fluxbox. The window's Chromium policy also turns printing off,
  and the `devtools://` entry it already had is now proven to close F12, Ctrl+Shift+I, Ctrl+Shift+J, Ctrl+Shift+C and
  the Inspect entry. The build checks the Chromium that Patchright and Playwright launch, not a folder pattern. A read
  no longer caches a page under a stored login when the tier that read it replayed no login because Redis failed.
  ADR-012 and ADR-022 D10 record it.
- No process of the container holds a secret of the service in its environment. Both compose files hand `REDIS_URL`,
  `OBJECT_STORE_S3_ACCESS_KEY`, `OBJECT_STORE_S3_SECRET_KEY` and `EXTRACTION_LLM_API_KEY` to the container as compose
  secret files, the way `VNC_PASSWORD` already arrived, and the settings read them through the new
  `REDIS_URL_FILE`, `OBJECT_STORE_S3_ACCESS_KEY_FILE`, `OBJECT_STORE_S3_SECRET_KEY_FILE` and
  `EXTRACTION_LLM_API_KEY_FILE`. A secret set both ways, or a file the service cannot read as UTF-8 text, stops it at
  startup with a message that names the setting only. The four values are secret values the settings never print.
  Before, uvicorn and every Playwright and Patchright driver held all four in `/proc/<id>/environ`, which any process
  of the service user could read. A native run keeps reading the plain variables. The managed Chromium policy also
  sets `ExtensionInstallBlocklist` to `*`, so the NoVNC window installs no extension. Before, the Chrome Web Store
  offered its Add to Chrome button there, because Patchright starts Chromium with extensions on. ADR-012 and ADR-022
  D10 record it.
- `PROXY_URL` and `CRAWL_PROXY_URL` reach the container as compose secret files through the new `PROXY_URL_FILE`
  and `CRAWL_PROXY_URL_FILE`, with the empty default file while unset, and are secret values unwrapped only where the
  proxy is built. Before, a proxy password sat in the environment of every process. A secret file must now be a
  regular file of at most 65536 bytes after its links are followed, so a FIFO, a device or a larger file stops the
  service at startup with the same message as a missing file, and a Kubernetes secret link keeps working. The service
  refuses to start, naming the variable only, while `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`
  or `AWS_SECURITY_TOKEN` is in its environment, and keeps the role-based credential chain when no key is given. The
  development compose file passes `MINIMAX_API_KEY` as the extraction key only while `EXTRACTION_LLM_BASE_URL` is
  unset, so a custom extraction endpoint never receives the MiniMax key. A read whose tier left out a stored login
  whose lifetime ended, or one that holds no login state, now counts as a read with no login and is never cached
  under that login. x11vnc runs with `-safer -nocmds`, so a program on the NoVNC screen can neither query nor steer
  it nor make it connect out, and the window's Chromium policy blocks `chrome-untrusted://` pages, which opened the
  Lens page before, and turns the guest profile and a new person off. ADR-012, ADR-020 and ADR-022 D10 record it.
- `PROXY_URL` and `CRAWL_PROXY_URL` load only as an `http://` or `https://` URL with a host and a port, nothing after
  it, and reserved characters of the user name and password percent-encoded. A socks proxy, a missing port or a
  trailing `/` now stops the service at startup, with a message that never shows the value. Before, a password with an
  unencoded `/` and a socks5 address could reach the log. The fetch of a routed PDF, image or audio file and the direct
  fetch of a download now use the proxy of their path instead of connecting directly. The service also refuses
  `AWS_CONTAINER_AUTHORIZATION_TOKEN` in its environment. A stored login that holds only cookies no browser restores is
  no longer replayed or counted as a login, and a routed document is never cached under a login. Settings errors carry
  no inner error. The window's Chromium policy blocks `chrome-extension://` pages except the built-in PDF viewer, x11vnc
  reads no `~/.x11vncrc`, and the edge proxy answers no folder listing of the NoVNC files. ADR-012, ADR-021 and ADR-022
  D10 record it.
- Every Chromium runs with its sandbox, so a page that takes over its renderer process cannot read `/run/secrets/`.
  Before, every Chromium ran with `--no-sandbox`. Both compose files set the seccomp profile `chromium-sandbox.json`, and
  a plain `docker run` needs it through `--security-opt`. The new `BROWSER_SANDBOX_ENABLED` (default `true`) stops the
  service at startup when Chromium cannot start its sandbox, and `false` turns the sandbox off with one warning. The main
  browser process still runs outside the sandbox as the service user. ADR-022 D16 records it.
- A page read by a browser that could not restore the whole stored login is no longer cached under that login, nor is a
  page an HTTP tier read with only the cookies of a login that also needs localStorage or IndexedDB, without a login
  cookie stored for the other site of a redirect, or any tier read without a login cookie no browser restores. The
  refusal of a Chromium that cannot start its sandbox carries no inner error. An Ubuntu host needs no change for the
  sandbox while the container keeps Docker's default AppArmor profile. ADR-022 D10 and D16 record it.
- A PDF opened in an intervention window renders. Before, the request guard refused the files of Chromium's built-in PDF
  viewer and the window showed a small empty frame. Every other `chrome://` and `chrome-extension://` request stays
  refused. ADR-012 records it.
- A PDF is converted by docling-serve whatever its address, such as `https://arxiv.org/pdf/2301.00001`, also in a read
  with links and in a crawl. Before, only a read without links of an address ending in `.pdf` was. A PDF that could not
  be converted, for example because `DOCLING_SERVE_URL` is empty, answers `all_tiers_failed` with a `routing_error` and
  asks for no human help. Before, the read could succeed with the menu of a browser's PDF viewer or the raw source of
  the file as the page text.
- The Markdown of a converted PDF holds the placeholder `<!-- image -->` for each picture. Before, docling-serve ignored
  the format options of the request and put every picture into the text as base64.
- A crawl worker renews the claim of a page three times per `CRAWL_CLAIM_LEASE_SECONDS` while it reads the page. Before,
  a page that took longer than the lease, such as a long PDF, was read again by another worker and could count as failed
  while its first worker was still reading it. ADR-019 records it.

## [0.0.15] - <release date>

### Added
- Polling crawl jobs (`POST /api/v1/crawl/jobs`, status, list, cancel, plus the `crawl_submit`,
  `crawl_job_status`, `crawl_list_jobs` and `crawl_cancel_job` MCP tools) over a shared Redis
  frontier, recorded as ADR-019 (design D14): several instances share one crawl through Lua claim
  scripts with per-domain politeness, results land in Floci under `tenant/<tenantId>/`, recrawls
  copy unchanged pages forward server-side.
- `DELETE /api/v2/session/interventions/{flow_id}` and the MCP tool `session_cancel_intervention`
  close one NoVNC window (`204`, or `404 flow_not_found`).
- `last_window` in the session status answer, on REST and MCP.
- Ctrl+V (Cmd+V on a Mac), or a paste on a phone, on the NoVNC page types the viewer's clipboard text into the remote browser as key presses through `novnc/paste-clipboard.js`, which the image adds to noVNC at build time. A newline is a real Return key, so multi-line text pasted into a one-line field can submit the form, and a browser tab opened before an update needs a reload.
- A paste above 10000 characters on the NoVNC page is refused with a status message before any key is sent, because up to four windows share one display and the remaining keys could land in another window.
- The startup banner shows one External services row each for docling-serve, ascend-ocr and ascend-audio-scribe, saying whether its `/health` answers or that the route is off, and none of them is a `/ready` probe.
- `OCR_DELETE_DRAIN_SECONDS` (default `5`). Shutdown now waits up to that many seconds for the background ascend-ocr job deletes, cancels the rest and closes the shared HTTP client of the document routes.
- `READ_RESPONSE_MAX_BYTES` (default `52428800`) limits one page answer of the fast read tiers, on the wire bytes and on the inflated bytes alike. A value below `1` is refused at startup.

### Changed
- Unit tests run on fakeredis, an in-memory Redis, so they need no running Redis and parallel runs
  no longer delete each other's keys.
- Spans carry the package version as `service.version`, and compose no longer writes it.
- The development compose file reads `EXTRACTION_LLM_API_KEY` from `.env` first, where it used to pass `MINIMAX_API_KEY` alone.
- The standalone deployment no longer requires `VNC_PASSWORD`. Unset means the NoVNC desktop accepts any client and the container logs a warning at boot, as in the development stack.
- The development compose file gives the object store the local Floci keys.
- The `redis` and `ngrok` image digests are updated.
- Browser requests reuse pinned connections.
- The read cache purge tests that need a real Redis moved to tests/integration and run against the
  local Redis, database 15.
- The three browser tiers share one module, `src/reader/strategies/browser_read.py`, for the navigation, the poll, the render and the verdict, and keep only their own browser launch, context and protections.
- A selector recipe is written with `SET` and an expiry instead of the `SETEX` command redis-py 8 deprecates.
- Crawl jobs ignore the rules of robots.txt unless the caller sends `respect_robots` true, by owner decision. `respect_robots` now defaults to false on `POST /api/v1/crawl/jobs` and on the MCP tool `crawl_submit`, and false is accepted for every site, so the setting `CRAWL_ROBOTS_OPT_OUT_DOMAINS` is removed. A job that ignores the rules skips no page for them and applies no `Crawl-delay`, and it still fetches robots.txt once per origin to use the sitemaps it names. A robots.txt or sitemap that cannot be loaded is logged and does not stop the job reading its pages. `CRAWL_DEFAULT_DELAY_SECONDS` applies to every job. A caller who sends true gets the robots.txt behaviour as before.
- `brotli==1.2.1` and `zstandard==0.25.0` are declared dependencies, so a page or file sent with the `br` or `zstd` coding is inflated in Python. `brotli` was not installed before, and `zstandard` came only through `fpgen`.

### Removed
- The unused `requirements.txt`.

### Fixed
- The `vnc_url` of an intervention window carries the service version and `vnc.html` loads the paste script by a hash of its content, so a browser cannot keep running a saved page after an update.
- Ctrl+V on the NoVNC page now types the viewer's text as key events through `novnc/paste-clipboard.js`, so Polish letters and other text above Latin-1 arrive unchanged. The clipboard path it replaced corrupted those letters, served the previous value on every second paste into Chromium and lost a paste made before x11vnc created its selection window.
- Right Ctrl+V on the NoVNC page releases and restores the right Control key, so the text no longer arrives as Ctrl+letter and no Control key stays held down.
- A Chromium page load is forwarded with explicit headers, which changes the header order on the wire, and that made Reddit serve its page to the browser tiers instead of a reCAPTCHA. Chromium still sends `pragma` and `cache-control`, because any route makes the driver turn the cache off and a route cannot change those two headers.
- The `discarding data: None` warning of `trafilatura.core` no longer fills the log.
- A browser tier that clears a Cloudflare challenge now saves the clearance, so the next read of the site reaches the page without solving it again.
- `4a-patchright` keeps the user agent of its own browser unless a stored session names one, so a Cloudflare challenge that clears by itself no longer ends in a 428 and a NoVNC link.
- A refused navigation of a sub-frame no longer fails the read with `unsafe_uri`. It is aborted, the frame loads nothing and the page is still returned, on every browser tier and on the screenshot path. A third-party frame on a blocked host, such as `li.protechts.net` resolving to `0.0.0.0`, used to end the whole read of a public page. A refused navigation of the main frame, by address, by redirect or by script, still answers `unsafe_uri`.
- Closing a NoVNC window no longer logs `Future exception was never retrieved` or leaves work running. The browser calls of a window run in a task of their own that has ended before the browser closes, so Playwright drops a call still in flight instead of failing it after nobody waits for it. The browser now closes before the Playwright driver stops, which fires the context close that ends the pinned curl sessions, and a window closed while the driver is still starting waits for the start and stops that driver.
- A browser request whose page or browser went away first no longer leaves its Playwright route dispatch pending, which logged `Task was destroyed but it is pending`, and is logged at debug level instead of as a failed fetch. The route is handed back with `route.fallback`, only when the abort itself reports the target gone.
- A NoVNC captcha window no longer ends as solved on a clearance cookie it opened with. The stored session of an earlier window carried `cf_clearance` into the new window, so its first poll declared the wall solved.
- A NoVNC captcha window counts as solved only on an accepted page verdict. A `cf_clearance` cookie alone no longer ends the window or saves the session, because Cloudflare set one about 125 seconds in with nobody clicking, the page stayed its 403 challenge, and the cookie opened nothing when it was reused.
- A refused navigation of a popup the page opened no longer fails the read with `unsafe_uri`. It is aborted and the page is still returned. A refused navigation of the main frame of the page being read still answers `unsafe_uri`.
- A popup opened straight to an address loads again, through the same address check and pinned tunnel as every other request. Its first navigation has no frame yet, and reading the frame used to abort it, so a login popup never opened.
- The redirect hop budget no longer restarts when the browser asks for the next hop under a rewritten address, such as a default port, encoded dot segments or a non-ASCII host name.
- The debug line for a failed redirect hop navigation no longer carries the query of the address.
- A crawl job no longer lets a robots.txt build millions of rule objects. A file whose user-agent lines times its other lines exceeds the new `CRAWL_ROBOTS_MAX_RULES` (default `1000000`) is not parsed and disallows every page of its origin. A byte-order mark at the start of a robots.txt no longer hides its first group.
- A `Crawl-delay` too large for an integer no longer aborts the worker sweep. The new `CRAWL_MAX_DELAY_SECONDS` (default `60`) cuts the delay, and one failing job no longer stops the jobs after it.
- robots.txt rules and `Crawl-delay` are read for the agent `ascend-web-hunter-crawl`, so a group naming the crawler applies.
- A robots.txt whose host does not resolve, or that answers later than the new `CRAWL_ROBOTS_TIMEOUT_SECONDS` (default `30`), counts as unreachable. It disallows every page of its origin.
- An instance that did not end a job drops the parsed rules and sitemap state of that job on its next sweep. The parsed files are limited by the new `CRAWL_ROBOTS_CACHE_MAX_ORIGINS` (default `256`) with least recently used eviction.
- A page skipped for robots.txt no longer spends page budget. The job status answer holds the new count `robots_skipped`, apart from `failed`.
- Sitemaps are parsed as a stream with expat. A sitemap with a DOCTYPE yields no addresses, an address longer than the longest allowed URL is dropped, parsing stops at the address limit, nested sitemaps waiting never outnumber the documents left, and the event loop gets a turn during large files. Gzip inflation no longer copies the remaining input at every step.
- `CRAWL_SITEMAP_MAX_DOCUMENTS` and the addresses a sitemap queues are counted per job in each instance, not per origin, so many subdomains do not multiply them.
- With `same_domain_only` true a sitemap on another registrable domain is dropped, and a sitemap on another registrable domain than the robots.txt that named it is fetched with no stored session.
- Sitemap work of one page stops at the new `CRAWL_SITEMAP_TIMEOUT_SECONDS` (default `60`), is logged and the page is still read. Startup refuses a value at or above `CRAWL_CLAIM_LEASE_SECONDS`.
- Crawl warnings no longer log a page address with its query or an exception text with a query.
- A file that declares more than `DOCUMENT_MAX_BYTES` is now refused for its size when the server closes without sending a body. curl failed that transfer with error 18 before the declared length was read, so the file counted as a failed download.
- A direct read of a document refused for its size now ends at once with HTTP 200, `reason` `routing_error` and `routing_error` `file_too_large`. It used to fall through the HTML tiers, each fetching the file again, and ended in the human tier with a 428. A page whose main link is such a file still keeps its own text with a `routing_error`, and every other routing failure still falls back to the HTML tiers.
- A NoVNC window whose page never loaded no longer resolves and saves nothing. The monitor judged the browser's error page after a failed navigation, took it for a solved captcha and stored a session for about 14 days. The window now stays open until the human reloads a page, which is judged as usual, or until it times out with the outcome `timeout`.
- The image route reads the OCR result from `OBJECT_STORE_S3_ENDPOINT`. It still accepts only an address on
  `OBJECT_STORE_S3_PUBLIC_ENDPOINT`, then sends the same path and query to the container-side address with the signed
  host and port in the `Host` header and follows no redirect. Inside the container `localhost` was the container itself,
  so the route answered `result_failed` in the default stack.
- A stored crawl job with an old bad profile now reads as not found, is skipped by the tenant list and is removed by the
  worker, where it used to answer `400` and be logged on every sweep.
- A bad profile on MCP no longer writes an ERROR line with a traceback. The tool error and the REST body are unchanged.
- The `5-crawlee_adaptive` tier judges a 403, 429 or 503 answer itself. Crawlee took a 403 or 429 for a blocked
  session and a 503 for a server error before the request handler ran, then fetched the page again (16 fetches of
  one 403 wall page in place of one), and the read counted no crawlee verdict and failed with
  `502 extraction_failed`. Crawlee's own block handling is now off and these statuses reach the handler once, so
  the read records one verdict under `crawlee` and a wall raises the challenge exception and escalates.
- A NoVNC window judges each check with the status and headers of the latest main-frame response of its page. The
  checks used status 200 and no headers, so a wall known only by its `cf-mitigated: challenge` header ended the
  window with the verdict `no_content` instead of `wall`.
- The crawl workers of one instance share one robots.txt fetch per job and origin, so the first job no longer fetches `/robots.txt` once per worker task (`CRAWL_WORKER_CONCURRENCY`). A fetch that is cancelled or raises is not kept, and the next waiting worker fetches again.
- The development compose file falls back to `MINIMAX_API_KEY` when `EXTRACTION_LLM_API_KEY` is unset, so a `.env` that holds only `MINIMAX_API_KEY` keeps schema extraction working.
- The `5-crawlee_adaptive` tier reads a URL again on every call. Each read now opens its own
  in-memory Crawlee request queue and drops it when the crawl ends, because the shared default
  queue on disk came back with the URL already handled, so the crawl processed zero requests and
  answered an empty page. The reader treats an empty page as "escalate", so a navigation the guard
  refused (the 302 to a non-allowlisted host) could open a NoVNC window instead of answering
  `400 unsafe_uri`. A crawl that handles no request now raises `ExtractionFailedError`
  (`502 extraction_failed`) on both the read and the read-with-links path, and the tier always
  takes the browser path, where the navigation guard is installed, never the unguarded static
  sub-crawler.
- The startup banner's REST endpoints section lists the routes the service serves. It named
  `GET /v1/search`, `GET /v1/read` and `POST /v2/search`, which do not exist, and now prints one
  line per route of the REST routers the app mounts, built from the same router tuple, so the list
  cannot drift from the OpenAPI document again.
- The `text` output format and the `content` field of the `structured` format are plain text on
  every tier when readability-lxml wins the ensemble. Both returned readability's HTML markup
  (`<html><body><div><body id="readabilityBody">...`), and both now return the same text, one line
  per block element with tags removed, entities decoded and script and style text left out, the
  same shape trafilatura returns. The ensemble still scores readability's HTML, so the winner is
  unchanged, and the content validator now counts the visible words instead of tokens with markup
  attached.
- A read of a URL whose redirect the fetch guard refuses sends the first request to the site once.
  The `1-beautifulsoup` and `2-trafilatura` tiers answered the refusal with an empty page, so the
  ladder moved to the next tier and fetched the same URL again (three requests from a read starting
  at `1-beautifulsoup`, two from `2-trafilatura`). Both tiers now end the read with
  `400 unsafe_uri` at once. Crawl jobs still read a refused robots.txt or sitemap redirect as an
  absent file. The `5-crawlee_adaptive` tier retried a refused navigation three times, and now stops
  the crawl after the first refusal. Each crawl runs one task at a time (it reads one URL), so no
  second worker picks up the retry before the stop is seen. Other navigation failures keep
  Crawlee's retries.
- The read cache purge subscriber keeps its subscription while the channel is quiet. redis-py's
  5-second socket timeout ended every quiet listen as a lost connection, so each container
  reconnected about every 10 seconds and dropped its whole read cache each time. The subscriber now
  waits for messages with its own timeout, which answers "no message" instead of an error. A real
  connection loss still reconnects and drops the cache once, and its warning now carries the
  exception.
- The `6-novnc` captcha monitor counts a flow as solved by a `cf_clearance` cookie only when the
  cookie's domain matches the host being read. A leading dot covers the domain and its subdomains,
  a domain without one covers that host alone. A clearance cookie of another site no longer ends
  the flow and saves the session.
- A browser request whose fetch fails inside the guarded route handler is aborted. An unreachable
  address (`ENETUNREACH`, `EHOSTUNREACH`) aborts with `addressunreachable`, any other Playwright or
  Patchright error (a closed page, a certificate error) with `failed`, and the failure is logged as
  one warning naming the URL and the error. The handler raised instead, which left the route
  unanswered and logged an "Error occurred in event listener" traceback. An abort on a page that is
  already closed no longer raises.
- Gzip sitemaps are recognised by their `1f 8b` bytes.
- A login stored only in localStorage counts as a saved login, is restored by the browser tiers,
  and is accepted by session import.
- `challenge_verdicts_total`, `challenge_score` and `challenge_signals_fired_total` record a NoVNC
  window once, from its last check.
- Browser tiers show a redirected page at its final address, with the right cookie domains and
  form-post methods.
- `link_filter` is part of the read cache key.
- Search result titles and snippets, and annotated link text, keep the spaces around inline markup
  such as SearXNG highlight spans, with no double spaces.
- Every read tier now applies one login title rule: a page whose title matches a login title pattern is a login wall only when it has no rich content (the `rich_content` signal, `CHALLENGE_RICH_CONTENT_WORDS` extracted words). The browser tiers `4-playwright_stealth`, `4a-patchright` and `4b-camoufox` returned a "Sign in" page with an email-first form as content and now escalate it with the intervention type `login`. The static tiers `1-beautifulsoup`, `2-trafilatura` and `5-crawlee_adaptive` no longer treat an article such as "Login - Wikipedia" as a login wall.
- A crawl job no longer sends a HEAD request after it writes a new page. When no conditional request supplied them, the recrawl state keeps the `ETag` and `Last-Modified` of the GET answer the page was read from, on every tier, so they match the stored content, and a redirected page keeps the validators of its final answer.
- A crawl job with an `output_format` other than `text` reads each page once. It read the page for its links and then a second time for the formatted content, so the site got two requests for one page and the stored content came from the second request while the stored `ETag` and `Last-Modified` came from the first. One tier read now gives the links, the formatted content and the validators, and a `screenshot` crawl takes all three from its one browser capture.
- The 4-playwright_stealth, 4a-patchright and 4b-camoufox tiers count one verdict, one score and one set of signals per read in `challenge_verdicts_total`, `challenge_score` and `challenge_signals_fired_total`, the check that decided the read, instead of one for every check while they waited for a wall to clear and a second one for a content page. A read refused before navigation because its address is a login address now counts its verdict too.
- The orchestrator's second look at a tier's page counts one verdict, one score and one set of signals under the tier `reader` for every page it judges. It counted the score and the signals of a rejected page twice and the verdict of an accepted page never.
- A screenshot read through `4-playwright_stealth`, `4a-patchright` or `4b-camoufox` is now judged by the tier and counts one verdict under the tier's name. A login wall or a wall escalates to the next tier before a PNG is taken.
- A page larger than `CHALLENGE_SHAPE_MAX_BYTES` is no longer a login wall only because its title holds a login word. The shape signals, `rich_content` among them, never run on such a page, so every large article with a title such as "Log in to read more" was a login wall. A scored wall of type `login` is still a login wall at any size.
- A browser read that checked its page and then failed, in the wait, the scroll, the last `page.content()` or the judgement of the rendered page, now counts the verdict of its last check once. It counted no verdict.
- Schema extraction stores a selector recipe only when its selectors, replayed on the page they came from, give exactly the values the model returned. The model is now given the cleaned markup of the page (the title and the body, without scripts, styles, comments and the attributes a selector does not need, cut to `EXTRACTION_LLM_MAX_INPUT_CHARS`) instead of its main text, so it can name selectors that exist. It used to guess selectors that matched nothing, so every later read failed the replay, deleted the recipe and called the model again.
- Crawl recrawls now store the ETag and Last-Modified of the same response as the stored content: a new or unchanged page takes the validators of its own read, and a 304 updates each validator it carries and keeps the other. The conditional probe streams every hop and stops it without reading a body, sends the stored cookies and user agent of the job's profile, and logs a failed probe without the URL's userinfo.
- A crawl job reads every page from the site itself. It used to read through the in-process read cache, so a job could report a page as `fetched` that another tenant's read had put in the cache up to `READ_CACHE_TTL_SECONDS` earlier. Crawl reads now neither read from nor write to that cache.
- A crawl job reads robots.txt as RFC 9309 says. A 4xx answer other than 429 allows every page of the origin. A 5xx answer, a 429, or a network or connection error disallows every page of the origin for the rest of the job, where it used to allow every page. A page that robots.txt disallows is listed in `pages.ndjson` with `status` `skipped` and `reason` `robots_disallowed`.
- A crawl job reads at most `CRAWL_ROBOTS_MAX_BYTES` (default `512000`, the 500 KiB RFC 9309 requires) of one robots.txt and stops the download there. It used to read the whole file into memory, so a site could send a huge robots.txt. The whole lines before the cap are parsed and the rest is ignored.
- The robots.txt and sitemap fetches of a crawl job carry the cookies and user agent of the job's `profile`, where they used the default profile, and the first robots.txt fetch of an origin goes through `CRAWL_PROXY_URL` like every other crawl fetch, where it left from the instance's own address.
- Every instance that sees a crawl job ended or gone forgets its robots.txt verdicts, where only the instance that finished the job did, and a robots.txt fetch still running when its job ends keeps nothing. A robots.txt address with userinfo is logged without it.
- A read that a site redirects to its login page is now a login wall in every read tier and the NoVNC monitor, and answers 428 with the intervention type `login`. Reading `https://old.reddit.com/r/programming/` ended on `https://old.reddit.com/login/`, a page titled "Welcome to Reddit" that scored below the threshold, and was returned as content. A read whose final address has a login path segment (`login`, `log-in`, `signin`, `sign-in` or `logon`, from the new `login_path_segments` list in `challenge_dictionary.json`) that the requested address does not have is now a login wall at any size and whatever its title or score, when a second login sign holds: a return address in the query (`next`, `dest`, `return_to`, `returnTo`, `redirect`, `redirect_uri`, `continue` or `from`, from the new `login_return_parameters` list) or a password input on the page. A redirect to a help page such as `/en/login/reset-password` stays content.
- A read that lands on a login page this way no longer runs every remaining tier into the same login page. It goes straight to `6-novnc` and answers 428 with the intervention type `login`, and a crawl read, which may not ask a human, ends at once with `reason` `login_required`. The NoVNC monitor counts such a page, and an address that matches a login redirect pattern, as a login page until the window has seen a login wall, and after that only on a login address the window already saw as a wall, so a finished login that ends on a callback such as `/login/callback?next=...` or `/signin/callback` is saved.
- Reddit's 403 page "You've been blocked by network security" is now a wall and escalates. The challenge corpus held it as a 403 with real content. The new body phrase `generic_blocked_by_network_security` catches it, and the phrase and structure checks now read the page after emptying inline style bodies and cutting inline `data:` images, which pushed the page's text beyond the first `CHALLENGE_DETECTION_MAX_BYTES`.
- An image read deletes its ascend-ocr job (`DELETE /v1/ocr/jobs/{job_id}`) in the background once it has its answer: the OCR text, a failed or cancelled job, a poll that runs out of `OCR_ROUTE_TIMEOUT_SECONDS`, or a cancelled read. It never deleted the job, so the record and the stored page text stayed in ascend-ocr for `OCR_JOB_RETENTION_SECONDS` (default `3600`). The read answers as soon as the OCR text is in hand, so a caller never waits up to `OCR_ROUTE_TIMEOUT_SECONDS` for the delete. A delete answered 404 is accepted, any other failed delete is logged as a warning naming the job identifier and never fails the read.
- A NoVNC login window no longer marks itself resolved while the login page still shows. On `https://old.reddit.com/login/?reason=lor2&dest=...` the window saved `session:reddit.com:default` about 8 seconds after it opened, with nobody logged in, because a cookie Reddit set by itself counted as a new login. After the first login wall, an address with the origin and path of a login address the window already saw as a wall is still a login page, and a password input inside an open shadow root, as in Reddit's web component login form, now makes a login page too.
- A read through the `5-crawlee_adaptive` tier no longer changes the service logging. Crawlee replaced the root logger's handler with its own colored one when the tier built its crawler, so every later log line of the process, access lines included, lost the JSON format, `correlation_id` and `trace_id`. The tier now turns Crawlee's logging setup off, and Crawlee's own records go through the service's handler.
- The session status answers `last_window` null once the Redis record `novnc_window_result:<domain>:<profile>` is deleted. The container answered from its own copy whenever Redis had no record, and now reads its own copy only when Redis is not configured or the Redis read fails.
- The NoVNC desktop no longer leaves a dead `sh` process under fluxbox at boot. The fluxbox style called `fbsetbg` to set its wallpaper, found no wallpaper tool, tried to start the missing `xmessage`, and supervisord logged `reaped unknown pid ... (exit status 127)`. The image now sets `background: unset` in `/etc/X11/fluxbox/overlay`, so styles no longer set a background, and the build fails if that line is missing. The value is `unset` and not `none`, because on first load fluxbox 1.3.7 still runs `fbsetbg -z` for `none`, which calls the missing `xmessage` and leaves the dead `sh`.
- A read cancelled while the image is being sent to ascend-ocr now lets the send finish and deletes the job it created. The spool file is removed only after the upload ends, which avoids a `PermissionError` on Windows.
- A crawl page whose read failed with a reason, for example `login_required`, now has a line in `pages.ndjson` with `status` `failed` and that reason.
- `SESSION_DEFAULT_PROFILE` is checked at startup and must be 1 to 64 letters, digits, `_` or `-`.
- A read that ended on a login page after the page already scored as a login wall is now marked as a login landing. The ladder stops at the login page, and a crawl read ends as `login_required`.
- The NoVNC window now counts only visible password inputs. A finished login whose page keeps a hidden password field now resolves.
- The `5-crawlee_adaptive` tier reads the status and all headers, `set-cookie` included, of the last main frame response, and no longer hides a failed header read as a 200.
- A window result whose Redis write failed is still shown by the session status in the same container, until a later write succeeds.
- The human NoVNC window launches Patchright instead of stock Playwright, the same way as the `4a-patchright` tier.
- The human NoVNC window leaves through `PROXY_URL` like a read, and both compose files now pass `PROXY_URL` to the container.
- A later navigation refused on a page judged a wall or without content now answers `unsafe_uri` on every browser tier and on screenshots.
- A NoVNC window whose main frame is sent to a refused address closes at once with the outcome `unsafe_uri` in `last_window`.
- A rendered page whose markup is above `BROWSER_RESPONSE_MAX_BYTES` fails that tier without being copied out of the browser.
- A temporary lookup failure no longer turns later good reads of that host into `unsafe_uri`.
- New `BROWSER_TUNNEL_MAX_CONNECTIONS` (default `256`). A browser connection above it answers 503.
- `FETCH_MAX_REDIRECT_HOPS` no longer limits browser tiers. A browser follows redirects up to its own limit and each hop is still checked.
- A page answered 200 whose only challenge evidence is a vendor's script or presence is no longer judged a wall, through the new `served_page` guard signal and `CHALLENGE_WEIGHT_SERVED_PAGE` (default `-30`). The cleared Cloudflare page is in the corpus.
- The standalone deployment turns the PDF, image and audio routes off by default, because it runs none of those services. `DOCLING_SERVE_URL`, `ASCEND_OCR_URL` and `AUDIO_SCRIBE_URL` are empty there unless set in `.env`.
- The normal page read of the fast tiers no longer inflates in libcurl. It streams with libcurl decoding off, keeps the impersonated request headers, inflates gzip, deflate, brotli and zstd in Python and stops at `READ_RESPONSE_MAX_BYTES`, so a compression bomb ends that tier as a failure with a warning.
- A routed PDF, image or audio download no longer inflates in libcurl. A compressed body is inflated in Python and a body that inflates past `DOCUMENT_MAX_BYTES` raises `DocumentTooLargeError`.
- A robots.txt success that arrives compressed although `identity` was asked for is inflated within `CRAWL_ROBOTS_MAX_BYTES`, where it counted as unreachable. A success that cannot be decoded still counts as unreachable.
- A `.xml.gz` sitemap also sent with `Content-Encoding: gzip` is unpacked twice, the Content-Encoding layer and then the file layer, both within `CRAWL_SITEMAP_MAX_BYTES`, where it was unpacked once and failed as broken.
- Stored login cookies no longer cross between two sites under one private suffix such as `foo.github.io` and `bar.github.io`, because the redirect cookie check now uses the private suffix list. The Redis session keys are unchanged.
- The parse of a robots.txt that passes `CRAWL_ROBOTS_MAX_RULES` runs in a worker thread, where it held the event loop for up to 1.62 s.
- The crawl warning about a failed recrawl write carries no query string, in the page address or in the exception text.
- A server-declared charset can no longer select a slow or unsafe text codec. Page reads use an allowlist of web charsets and sitemap reads are always UTF-8.
- Capped sitemap and robots.txt fetches no longer inflate in libcurl, where a 64 KiB capped read reached 269 MB of memory on a compression bomb.
- Stored login cookies go only to redirect hops on the registrable domain of the first URL, and only over https when the first URL was https.
- A redirect answer is stopped before the next hop is sent, so its body is not read.
- A robots.txt whose lines end only in carriage returns is no longer emptied at the size cap.
- robots.txt log lines carry no query string.
- A streamed read now has a total deadline of `EXTRACT_TIMEOUT` on the curl tiers, the browser guard delivery and the recrawl probe, so a body sent one byte at a time cannot hold a reader.
- A crawl request that lists a seed twice queues it once, so two claims of the same page no longer overlap.
- Page reads accept the Korean labels `ks_c_5601-1987`, `euc_kr`, `cp949`, `windows-949`, plus `iso-8859-11` and the `iso_8859-1`, `iso_8859-2` and `iso8859-N` spellings of the charsets already allowed.
- An unreadable `Content-Length` counts as absent, and a request the browser guard cannot serve is aborted and logged and no longer raises inside the route handler.
- The file download and the browser guard stop a redirect answer before they send the next hop.
- A body labelled gzip that holds a zlib stream is now inflated.
- Stopping a streamed answer waits at most one second, so a stuck close cannot hold the reader.
- The rule count of a robots.txt is now an exact upper bound, with starred agent names, `$` rules and allowed index pages counted as the parser expands them.
- `CRAWL_ROBOTS_CACHE_MAX_RULES` (default `2000000`) limits the rule objects the kept robots.txt files of one instance hold together.
- The password field check of the challenge detector reads only the first `CHALLENGE_SHAPE_MAX_BYTES` of a page.
- A sitemap with a start tag so long that one parse step delivers no `<` while inside it yields nothing and spends nothing, and addresses completed by the last parse step are no longer lost.
- `CRAWL_ROBOTS_SKIP_FACTOR` (default `10`) ends a job once its pages skipped for robots.txt reach `page_budget` times that number.
- A cancelled file download removes its partial file.
- A compressed file that stops before its content coding ends is a failed download. Page reads still accept a truncated body.
- The challenge verdict runs in a worker thread, because `trafilatura.extract` took up to 3.7 s on a 500 KB hostile page.
- A NoVNC poll no longer calls `context.storage_state()` on every pass, which opened a helper tab for each cross-origin frame every 5 seconds and made the windows flicker and lose focus. A poll reads cookies and live site frames, a login window reads the whole state once per address, and a save still reads the whole state.
- `DOCUMENT_FETCH_TIMEOUT_SECONDS` (default `300`) limits one routed PDF, image or audio download, so a server that sends its body one byte at a time ends in `download_failed`, and a written file the caller does not receive is deleted.

### Security
- A read URL is limited to the 2083 characters REST reads already have (pydantic `HttpUrl`) on every MCP tool that takes an
  address and on crawl seeds. A longer one is refused with `validation`.
- A pydantic validation error no longer puts the refused input in its detail, in the tool error or in the log. The detail
  is built from the field and the message only.
- Read addresses in logs show scheme, host, port and path only: never the query, the fragment, user info or path
  parameters after `;`. This covers the document routes, the NoVNC lines, the verdict line, the byte fetch, the read
  tiers, the session lines and the browser guard. The verdict line keeps the same address at each tier.
- The byte fetch failure line prints the exception type only. The strategy failure lines, the curl_cffi failure line, the
  screenshot failure line and the crawl conditional probe line keep the reason, with every address in the text cut to
  scheme, host, port and path and the text capped at 1000 characters.
- The startup banner shows the Redis address without its query, and the crawl result expiry status prints the exception
  type only.
- `is_login_required` reads title elements in one forward pass, so a page of many unclosed `<title>` tags can no longer
  block the service.
- Browser tiers reach the network only through a local pinned tunnel (`src/reader/pinned_tunnel.py`), which resolves a
  host once, refuses what the SSRF guard refuses and connects only to the checked address, which closes DNS rebinding
  and leaves the browser its own TLS. A Patchright read in a visible window now passes a Cloudflare challenge that the
  earlier pinned fetch kept it on. WebSockets are closed. New settings `BROWSER_RESPONSE_MAX_BYTES` (per connection, on the bytes a site
  sends), `BROWSER_TUNNEL_CONNECT_TIMEOUT_SECONDS` and `BROWSER_TUNNEL_IDLE_TIMEOUT_SECONDS`.
- Document route warnings no longer print the error text. They name the error type and, for an HTTP
  error, the status code, so a password in a service address and the signature of a presigned result
  address never reach the log. The document address is logged without its user part.
- The OCR result is read as a stream capped at `DOCUMENT_MAX_BYTES`. A larger result is the routing
  error `result_failed`.
- A job id from ascend-ocr must be 22 letters, digits, `_` or `-` before it is put into a request
  path. Any other answer is the routing error `submit_failed`.
- The startup banner debug lines no longer print a password or the error text. A document route
  address with a user part is now checked without that part, so its row no longer always shows
  `FAILED`.
- x11vnc now listens on the loopback address only. Other containers on the network can no longer
  reach port 5900. The desktop is reached through websockify on port 7900.
- The challenge detector now reads style bodies and password inputs in one linear pass. Very large
  or broken pages can no longer block the service for minutes.
- The NoVNC log line for a finished login shows the scheme, host and path only. One-time codes and
  tokens in the query or fragment are never logged.
- Read logs, verdict logs, session logs and the `5-crawlee_adaptive` tier error text no longer show
  user info from the read address.
- The 409 busy answer and the open window list show another caller's address as scheme, host and
  path only.
- Sessions are keyed by the real host of the address, and every session REST call and MCP tool
  refuses an address with user info.
- The read cache key is now built from separate fields, so two different reads can no longer share
  one cache entry.
- Every REST field and MCP tool parameter that takes a profile checks it against the limit
  `[A-Za-z0-9_-]{1,64}`, and a bad profile answers `invalid_profile`. An empty profile means the default.
- The OCR result is fetched only from the address in OBJECT_STORE_S3_PUBLIC_ENDPOINT. Any other address is the routing error result_failed.
- The httpx, httpx2 and httpcore loggers stay at WARNING, so request addresses with a password or a signature never reach the log.

## [0.0.14] - <release date>

### Added
- `POST /api/v2/web/session/import` stores a captured Playwright storage state for the URL's
  registrable domain under `session:{domain}:{profile}` with provenance value `import`, dropping
  cookies of other domains and purging the domain read cache on every instance, so the next read
  uses the new session. Refusals are problem bodies with codes `invalid_profile` and
  `no_cookies_for_domain`. The e2e harness `seed_authenticated_session.py` now seeds over HTTP
  through this endpoint and no longer imports service code (design D5).

## [0.0.13] - <release date>

### Removed
- The `3-flaresolverr` tier, its strategy, its `FLARESOLVERR_URL` and `FLARESOLVERR_ENABLED`
  settings, its `flaresolverr` container in both compose files, and its readiness probes, banner
  entry, circuit breaker, proxy branch and cookie producer constant. Passing `3-flaresolverr`
  is refused like any value outside the allowed set, and no future tier reuses the name or the
  number 3 (ADR-018).

## [0.0.12] - <release date>

### Added
- Structured extraction on `output_format` `structured`: JSON-LD, OpenGraph and microdata parsed by
  `extruct` into a `metadata` object; a parse error leaves it empty and never fails the read.
- Scored ensemble: trafilatura and readability-lxml both run on every extraction and the higher scoring
  result wins, ties to trafilatura (ADR-016, superseding the ADR-009 recall pass).
- Schema-guided extraction on `output_format` `schema` with `extraction_schema`, produced by a
  configurable OpenAI-compatible endpoint (`EXTRACTION_LLM_*`), with per-domain self-healing CSS
  selector recipes in Redis (ADR-017).
- Non-HTML routing: PDFs convert through docling-serve, images read through the ascend-ocr job API and
  audio transcribes through ascend-audio-scribe, every file fetched by the shared `stream_to_file`
  capped at `DOCUMENT_MAX_BYTES`. A routing failure returns the HTML extraction with a `routing_error`.
- Two more output formats: `tables` (HTML tables as rows) and `screenshot` (base64 PNG from the
  browser tier that served the read). Four new problem codes: `extraction_not_configured`,
  `screenshot_unavailable`, `bad_request` (for `include_links` with any format but `text`) and the
  expected upstream `extraction_failed`.
- Cross-container read-cache purge: clearing a session publishes the domain on the `read_cache_purge`
  Redis channel and every container's subscriber drops that domain's cached reads.

## [0.0.11] - <release date>

### Added
- Two automated browser tiers in the ladder, both free and self-hosted: `4a-patchright` drives a
  patched Chromium through the Patchright drop-in for the Playwright API, and `4b-camoufox` drives a
  hardened Firefox, tried when `4a-patchright` is detected or fails and only while `CAMOUFOX_ENABLED`
  is true (default `true`). The ladder is `1-beautifulsoup`, `2-trafilatura`, `3-flaresolverr` (only
  while enabled), `4-playwright_stealth`, `4a-patchright`, `4b-camoufox`, `5-crawlee_adaptive` and
  `6-novnc`, and both new values are accepted by the REST `tier` field and the MCP `web_read` `tier`
  argument.
- Per-domain tier memory: the tier that last succeeded for a registrable domain is kept in Redis and
  the next read starts there, decaying back to the start of the ladder after `TIER_MEMORY_TTL_SECONDS`
  (default `86400`). A caller-selected `tier` always wins over the memory.
- The guarded route handler every browser tier installs: each page load, redirect hop and subresource
  request is checked against the shared URI guard before the browser connects, and a request that
  fails is blocked (ADR-015, with a dated amendment to ADR-011 listing the two new public values).

### Changed
- FlareSolverr stays for one release behind `FLARESOLVERR_ENABLED` (default `false`). While it is off
  the `3-flaresolverr` tier is skipped by the ladder, a caller that names it gets `409`
  `tier_disabled`, readiness does not probe it, and a session it produced earlier is replayed by the
  browser tiers.
- The two waits `playwright_strategy.py` held as code are settings now, `NETWORKIDLE_POLL_MS`
  (default `1000`) and `SCROLL_PAUSE_MS` (default `200`), read by every browser tier.
- Image size grew from 5.6 GB to 10.4 GB with the two patched browser tiers, measured on
  linux/amd64 on 2026-11-02 by building the commit before this change and the current tree.

## [0.0.10] - <release date>

### Added
- One scored challenge verdict in place of four booleans: `ChallengeDetector.assess(status_code,
  headers, html)` returns a `ChallengeVerdict` carrying the score, every signal that fired with its
  weight, the vendor the signals point at when they point at one, and the intervention type, while
  `is_blocked`, `has_real_content` and `is_content_accepted` keep their names as thin readers of it.
- Wall detection that does not depend on language. The evidence is what a wall cannot translate: a
  definitive vendor response header, vendor script, cookie and header signatures, the HTTP status,
  the shape of the page, and the ratio of extracted words to bytes, links and article structure. A
  page is a wall at `CHALLENGE_SCORE_THRESHOLD` (default `100`) or on a definitive signal, which
  carries twice the threshold so no guard can cancel it, and a page carrying
  `CHALLENGE_RICH_CONTENT_WORDS` of extracted article text is pulled back below the threshold unless
  a definitive signal says otherwise.
- `challenge_dictionary.json` as the one maintained catalogue file, holding each vendor marker and
  each phrase translation with the source it was taken from, so a marker with no source or a
  translation with no provenance fails a test. Phrases are normalised before matching and stay a
  supplement only, sixteen canonical phrases over thirty BCP 47 languages.
- A counter per signal and per verdict, a histogram of scores, and one log line per verdict at or
  above half the threshold carrying the score, the signals, the vendor, the tier and the URL. The
  exception carries the verdict, so the line a tier writes when it escalates says why (ADR-014, with
  a dated amendment to ADR-001).

## [0.0.9] - <release date>

### Added
- Concurrent NoVNC intervention windows. Each flow owns its own Chromium process, browser context,
  page and monitor task, nothing is shared except the X display and the Redis the session store lives
  in, and every launch uses `--remote-debugging-port=0` with `--remote-debugging-address=127.0.0.1`,
  so the operating system assigns a free port and two launches never contend for one.
- `NOVNC_MAX_CONCURRENT_FLOWS` (default `4`) replaces the global single-flow lock. Each window sits at
  its own deterministic cascade position on the shared display, a second request for a site and
  profile that already has a live window joins that window and receives the same `vnc_url` and flow
  identifier, and a flow's lease runs from its own start for `NOVNC_TIMEOUT_SECONDS` plus
  `NOVNC_FLOW_LEASE_GRACE_SECONDS` (default `30.0`), with a sweep every
  `NOVNC_FLOW_SWEEP_INTERVAL_SECONDS` (default `30.0`) that cancels a dead flow and takes its window
  off the display.
- `GET /api/v2/session/interventions` on REST and `session_interventions` on MCP list the live flows
  of every container with their windows and remaining lease. The 428 answer gains `flow_id`, `joined`
  and `window` (slot index and pixel rectangle), and the 409 answer gains `active_flows`,
  `max_concurrent_flows` and a `flows` array, with `holder_url` and `holder_profile` now describing
  the oldest live flow (ADR-013, with a dated amendment to ADR-003).

### Changed
- A 409 is answered only when the cap is reached. A flow that raises, times out, is cancelled or loses
  its browser closes its own browser, frees its own slot and records its own outcome without touching
  a sibling, shutdown cancels every live monitor and waits bounded for each to close, and setting
  `NOVNC_MAX_CONCURRENT_FLOWS` to `1` restores one window at a time without a code change.

## [0.0.8] - <release date>

### Changed
- The service follows the shared library version set through `ascend-python-common==2.0.0`
  (FastAPI 0.147.0, Starlette 1.9.0, uvicorn 0.54.0, FastMCP 4.1.1, MCP SDK 2.3.0,
  httpx2 2.14.0).
- The MCP server reports the service name and version in `initialize`.
- The `/mcp` endpoint accepts only allowed `Host` headers (`ascend-web-hunter,localhost,127.0.0.1`)
  and no `Origin` header; a refused `Host` answers 421, a refused `Origin` answers 403.

## [0.0.7]

### Changed
- The service is built on `ascend-python-common==1.0.0` via `create_service_app`: shared problem bodies, settings
  base, logging, request correlation, tracing, readiness aggregation, rate limiting, security headers, and the
  startup banner frame. `Settings` subclasses `ServiceSettings`; the error registry maps `ValueError` to
  `validation`, `UnsafeUriError` to `unsafe_uri`, and everything unexpected to `internal`.
- REST errors are problem bodies (`application/problem+json`) with `code` and `traceId`. Request validation
  failures answer `400` with code `validation` and an `errors` array sorted by `field`. A refused URL answers
  `400` with code `unsafe_uri`, including URIs with user info. The 428 and 409 answers are problem bodies too:
  code `human_intervention_required` with `intervention_type` and `vnc_url`, and code `novnc_busy` with
  `holder_url`, `holder_profile` and the `Retry-After` header. Unknown paths answer a problem `404` and wrong
  methods a problem `405` with `Allow`. Unexpected failures answer `500` with code `internal` and a fixed generic
  detail.
- MCP refusals are tool errors whose text starts with `<code>: ` (`validation: `, `unsafe_uri: `, `internal: `).
  The MCP status objects (`human_intervention_required`, `novnc_busy`, `session_expired`) are successful tool
  results, not errors, and keep their `status`-keyed shape.
- `/health` answers `{"status": "ok", "service": "ascend-web-hunter", "version": ...}`. `/ready` aggregates the
  `redis`, `searxng`, `flaresolverr`, `searxng_breaker` and `flaresolverr_breaker` probes and answers `200`
  `{"status": "ready", ...}` or `503` `{"status": "not-ready", ...}`.
- Logging comes from the library: `LOG_LEVEL` is honoured, `LOG_FORMAT` selects `json` or `color`, lines start
  with `[ascend-web-hunter]`. `src/config/logging_config.py` and `src/observability/request_context.py` are
  deleted.
- `RATE_LIMIT_DEFAULT` defaults to `1200/minute` on REST routes and MCP tools, with no stricter limit;
  `/health`, `/ready`, `/metrics` and `tools/list` are never limited.
- OpenTelemetry comes from the library (1.45.0 and 0.66b0); the service's own 1.42.1 and 0.63b1 pins are gone.
- The URL guard lives in the library: the REST endpoints and MCP tools call `check_fetch_uri` with the
  `ALLOWED_PRIVATE_HOSTS` policy (empty by default, only an e2e sweep sets it), and the curl_cffi tier follows
  redirects through `follow_guarded_redirects` with address pinning. `is_safe_external_url`, `pin_safe_host`
  and their helpers left `src/validator/url_validator.py`, which keeps `URLValidator` and the `url_validator`
  singleton for the ad blocklist.
- `Dockerfile` installs the library from the `ascend-python-common` named build context before the service; the
   compose service declares `additional_contexts` and sets `LOG_FORMAT=json` and `OTEL_EXPORTER_OTLP_ENDPOINT` with no rate
   limit line, so the code default applies.
- Docs updated: `AGENTS.md`, `README.md`, `docs/configuration.md`, `docs/api-examples.md`, `docs/running.md`,
  arc42 pages 04, 05, 06, 08, 10 and 12, the container diagram, the ADR-003 amendment (428 and 409 body shape
  superseded), and e2e specs 7, 11 and 12 with their Bruno requests and the spec 11 template now asserting `code`.
- The shared library is cut at `1.0.0` now that all four services are migrated. The service pin moves to
  `ascend-python-common==1.0.0`; this entry stays the one version of this change.

### Fixed
- The standalone `docker run` in `docs/running.md` joins the stack network and calls SearXNG by name, with the host gateway mapping for the host's Redis. `fix-linux-docker-host-access`.
- The IDE Docker run configuration sets `SEARXNG_BASE_URL` and `REDIS_URL` and joins the stack network with the host gateway mapping. `fix-linux-docker-host-access`.
- The configuration reference names `OTEL_SERVICE_NAME`, `OTEL_RESOURCE_ATTRIBUTES`, `BREAKER_FAILURE_THRESHOLD`, `BREAKER_RECOVERY_TIMEOUT_SECONDS`, `CHALLENGE_CLEAR_WAIT_SECONDS`, `CHALLENGE_DETECTION_MAX_BYTES`, `CHALLENGE_WALL_MAX_BYTES`, `CRAWLEE_MEMORY_MBYTES`, `CRAWLEE_STORAGE_DIR`, `DOMAIN_METRIC_CARDINALITY_CAP`, `NOVNC_COOKIE_SYNC_POLL_SECONDS`, `PROXY_URL`, `READ_CACHE_TTL_SECONDS`, `SESSION_AUTH_TTL_SECONDS`, `SESSION_DEFAULT_PROFILE` and `SESSION_WAF_TTL_SECONDS`. `fix-linux-docker-host-access`.

## [0.0.6] - 2026-10-01

### Fixed
- Dashes in comments, docstrings, test assertion messages, documentation, the architecture decisions, the
  agent skill file, the end-to-end specs, templates and harness, the pyproject.toml lint comments and the
  standalone deployment's .env.example are plain hyphens or commas now. No service code, configuration
  value or log message changed.
- The end-to-end README points at this module's own entry under the service suites of
  docs/E2E_RUN_SCENARIOS.md.

## [0.0.5]

### Changed
- End-to-end spec 11 keeps only the human captcha solve and its capture, and the new automated spec 12
  proves a stored Cloudflare clearance is reused on a second read of the same site.
- End-to-end spec 7 mixed two automated parts with a human captcha part that asserted only that a
  session was saved. The human part is spec 11 now: it reads the democaptcha hCaptcha demo form to
  get the NoVNC intervention, has the human solve it, checks the captured hmt_id cookie, then reads
  the same page again and requires HTTP 200 with status success, so the saved session is proven
  reused and a second 428 is a product defect. Spec 7 keeps the real-world matrix and the saucedemo
  login reuse and is fully automated.

### Fixed
- A stored WAF clearance forced every later read straight to the browser tiers, so a clearance
  FlareSolverr earned was handed to Playwright instead, which a Cloudflare challenge does not
  recognise, and the read ended at the human window. Every session record now names the tier that
  produced it (`produced_by`, written by the FlareSolverr strategy and the NoVNC monitor), and the
  reader replays a FlareSolverr-produced clearance through FlareSolverr first before falling back to
  the browser tiers as before. A record with no producer (written before this change, or by a caller
  that has not adopted the field yet) keeps today's behaviour: browser tiers first. See
  [ADR-010](docs/architecture/decisions/ADR-010-producer-aware-session-replay.md).
- The text reader returned prices and stock lines and no book titles from `https://books.toscrape.com/`:
  trafilatura's default precision pass yielded 319 characters of a page whose plain text is 1851. When the
  precision pass is shorter than `CONTENT_RECALL_FALLBACK_RATIO` (default 0.75) of the page's plain text, a
  second pass now runs with `favor_recall=True` and the longer result is returned, 1143 characters with every
  title on that page. Article pages, measured at 0.90 of the plain text or more, stay on the single pass. The
  derivation is in [ADR-009](docs/architecture/decisions/ADR-009-recall-pass-for-thin-precision-extractions.md).
- End-to-end spec 7 treated a `409` `novnc_busy` answer on a Part 1 row as a verdict, though it only
  means another row's NoVNC intervention still holds the shared browser. The spec, its template and
  the suite README now have the runner wait the response's `Retry-After` seconds and re-run the row,
  up to 3 attempts in total, recording each attempt and each 409 body's `holder_url`, with the row
  failing only on its third 409.
- End-to-end spec 7 ran the Part 1 matrix as a plain folder run, whose console output shows only pass or
  fail per request and never a response body or header, so a `409` `novnc_busy` row's `Retry-After` and
  `holder_url` could not be read without re-running the request by hand. The folder run now writes its
  full results with Bruno's `-o <file> -f json`, the retry rule reads both values from that file and
  re-runs only the busy row's own request file after the wait, and the template's retry line matches.
- End-to-end spec 6 stripped script blocks with a sed flag GNU sed does not have. The Unix form
  uses perl now.
- End-to-end spec 8 reset Redis only, so the in-process read cache spec 3 fills survived into the
  call under test, and its docker cp path did not resolve from the Bruno collection root. The
  reset primes the clear endpoint first, and the path is relative to the collection root.
- End-to-end spec 10 named the default-profile session key while the request sends the
  e2e-establish profile, which the service forwards, so its reset and cleanup never touched the
  key the run created. The spec, its template and the request comment now name the e2e-establish
  key.
- The MCP specs and templates described the session id as a UUID. The value is a 32 character
  hexadecimal id without hyphens, and the wording now says so.
- The PowerShell form of the MCP specs' JSON-body curl.exe blocks failed on pwsh 7.6.5 with a
  nested brace error and HTTP 400. Those blocks pass the body single-quoted now.
- End-to-end specs 8 and 10 still said both mutate the default-profile key. They name the real
  keys now, and state that spec 8's before-and-after scan of session:* is why the two must not run
  together.
- End-to-end spec 1 claimed each rejection returns in under 200 milliseconds. Bruno measured 325
  to 362 milliseconds on 2026-09-10, so the spec states that range and keeps the 2 second gate.
- The MCP tools/list, MCP web_search, read and session-clear Bruno requests asserted less than
  their specs: an envelope with any result or error, any object with a status key, and a clear
  without its cache count. They assert the tool schemas spec 4 lists, the 1 to 3 result entries
  with title, http(s) url and content spec 5 lists, the url, success status, content length and
  canary phrase spec 3 lists, and the four session-clear fields spec 8 lists.
- End-to-end spec 8's own Concurrency section said it was safe to run in parallel with everything
  else in the suite, contradicting that same section's test 10 conflict and the suite README's
  test 3 conflict. It now names both.
- The version in pyproject.toml, AGENTS.md and the constraints document lagged this changelog at
  0.0.3. All three say 0.0.5.
- The development compose file still exported service.version=0.0.3 in OTEL_RESOURCE_ATTRIBUTES.
  It says 0.0.5 now.
- The REDIS_URL default was redis://localhost:6379/0. On a Windows host localhost resolves to IPv6
  first, the asyncio Redis client timed out, and the cookie store fell back to memory without a
  word. The default and every documented example say redis://127.0.0.1:6379/0 now. Both compose
  files set REDIS_URL themselves, so containers are unaffected.
- End-to-end spec 7 Part 3 targeted Google's reCAPTCHA v2 demo, whose script stays in the DOM after
  the solve so the NoVNC monitor could never declare that address cleared, and asserted a
  _GRECAPTCHA cookie that appears on a bare load. Part 3, its template and the Bruno request target
  the democaptcha hCaptcha demo form, and the capture check asserts the hmt_id cookie, which proves
  a human acted in the window and not that the image task was solved.

## [0.0.4]

### Fixed
- Establishing a session persisted nothing. An earlier expiry fix had added a condition requiring
  a page to be seen blocked at least once before the monitor would treat it as cleared, and for a
  site that is never challenged, which is exactly the case session establishment exists for, that
  can never become true. The condition is gone, so an ordinary never-challenged page records a
  session again. A genuinely blocked page is still not treated as accepted.
- A session record with an empty cookie jar was reported as a live authenticated session with a
  fortnight of life remaining, because an empty jar carries no expiry and the remaining time fell
  back to the configured ceiling. One such record pushed every later read of that domain onto the
  heavier browser tiers for no benefit. The emptiness check now lives in the single remaining-time
  helper that the status endpoint and the tier chooser both read through.

## [0.0.3]

### Added
- Unified scraping strategies into a cohesive Orchestrator loop.
- Enforced identical `ContentValidator` rule boundaries (with default of 10 words) across `read` and `read_with_links` HTTP flows.
- Global HTTP 428 Precondition Required exception mapping natively into FastAPI.
- Re-architected NoVNC tracking to utilize an unconditional, persistent Redis-backed 5-second polling loop to prevent heuristic misfires.
- VNC authentication. `VNC_PASSWORD` is turned into an encrypted x11vnc password file by a new container entrypoint; unset falls back to the previous open desktop with a warning at boot.
- `deploy-standalone/` bundle for running this stack on a host of its own, with pinned images, its own `.env.example` and SearXNG overlay, and no build context.
- Healthchecks on SearXNG and FlareSolverr with `condition: service_healthy` gating, so the service no longer starts against a cold upstream and opens its circuit breaker.
- Resource limits and bounded container logs across the scrapper stack.

### Changed
- SearXNG `secret_key` moved out of the committed settings overlay and into the `SEARXNG_SECRET` environment variable. The previously committed value is public and compromised.
- SearXNG upgraded to `2026.8.14`, FlareSolverr to `v3.5.0`.

Note on numbering: this entry was drafted as `[0.1.0]` while the manifest carried a version that never matched any published image. It is renumbered to `0.0.3` so that the changelog, the manifest and the registry tags all agree. Images `v0.0.1` and `v0.0.2` correspond to the two entries below.

## [0.0.2]

### Added
- Complete network stack including Playwright `headless=False` browser execution rendering inside Docker via `fluxbox` and `Xvfb`.
- `NoVNC` tunnel integration allowing live human intervention for captchas and login walls directly inside the containerized browser.
- `FlareSolverr` integration proxy for bypassing Cloudflare bot protections heuristically.
- Global `ChallengeDetector` utilizing dictionary string mapping against `<title>` tags for bot-wall identification.

## [0.0.1]

### Added
- Simple HTML web scraping API wrapper built on `BeautifulSoup` and `Trafilatura`.

### Note
- Excluded the heavy network infrastructure (VNC, FlareSolverr) and fallback loops found in later system versions.
