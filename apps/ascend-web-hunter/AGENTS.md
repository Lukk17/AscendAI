# AGENTS.md - ascend-web-hunter

## Project Overview

ascend-web-hunter is an MCP server and REST API for web search and content extraction. It integrates SearXNG for meta-search, implements multi-tiered content extraction with Cloudflare WAF bypass, and supports human intervention for CAPTCHAs via NoVNC/Ngrok.

## Tech Stack

- **Language**: Python 3.12
- **Framework**: FastAPI + Uvicorn, FastMCP
- **Version**: 0.0.17
- **Docker Base**: `mcr.microsoft.com/playwright/python:v1.60.0-noble`

## Build & Run Commands

Every command below runs through this module's own virtual environment at `.venv/` (created via
`python -m venv .venv`, see docs/running.md) - never the system Python or pip. Windows interpreter:
`.venv/Scripts/python.exe`; Linux/macOS: `.venv/bin/python`.

Install dependencies, Windows:

```powershell
# Install the shared library first, then the service
.venv/Scripts/python.exe -m pip install -e ../../libs/ascend-python-common
.venv/Scripts/python.exe -m pip install -e ".[dev]"
```

Linux/macOS:

```bash
# Install the shared library first, then the service
.venv/bin/python -m pip install -e ../../libs/ascend-python-common
.venv/bin/python -m pip install -e ".[dev]"
```

Install the Playwright Chromium build, Windows:

```powershell
.venv/Scripts/python.exe -m playwright install chromium
```

Linux/macOS (`--with-deps` also installs the system libraries Chromium needs, and may ask for sudo):

```bash
.venv/bin/python -m playwright install --with-deps chromium
```

Run the server (port 7021), Windows:

```powershell
.venv/Scripts/python.exe -m uvicorn src.main:app --host 0.0.0.0 --port 7021 --reload
```

Linux/macOS:

```bash
.venv/bin/python -m uvicorn src.main:app --host 0.0.0.0 --port 7021 --reload
```

Run tests with the configured 100% branch-coverage gate, Windows:

```powershell
.venv/Scripts/python.exe -m pytest --cov=src --cov-branch --cov-report=term-missing --cov-fail-under=100
```

Linux/macOS:

```bash
.venv/bin/python -m pytest --cov=src --cov-branch --cov-report=term-missing --cov-fail-under=100
```

The default run leaves out `tests/integration`. Those tests drive the real Playwright, Patchright and Camoufox browsers, and the read cache purge tests in `tests/integration/test_cache_purge_redis.py` need the local Redis at `REDIS_URL` (default `redis://127.0.0.1:6379`), where they use database 15 only and close every connection they open. They are outside the coverage gate, so run them with `--no-cov`. Windows:

```powershell
.venv/Scripts/python.exe -m pytest tests/integration -q --no-cov
```

Linux/macOS:

```bash
.venv/bin/python -m pytest tests/integration -q --no-cov
```

Docker, identical on every platform:

```bash
docker build -t ascend-web-hunter:latest .
```

## Architecture

**Dual API surface**:
- REST API: Endpoints for web search, page reading, and content extraction
- MCP Server: FastMCP tools exposed via Streamable HTTP at `/mcp`.

**Platform behavior** (via `ascend-python-common`, wired in `src/main.py` with `create_service_app`):
- REST errors are RFC 7807 problem bodies (`application/problem+json`) with `code` and `traceId`. Request
  validation failures answer `400` with code `validation` and an `errors` list sorted by `field`. A URL the
  fetch guard refuses answers `400` with code `unsafe_uri`. A URL whose host has no form a browser reaches, such
  as `https://foo.123/`, answers by the type of its field: a field typed as a URL (the `url` of the REST read
  and session routes and every crawl seed, on both surfaces) answers `400` with code `validation`, a plain
  string field (the `url` of a download and of the MCP read and session tools) answers `400` with code
  `unsafe_uri`. A client treats both as "fix the address". Session status and clear make no request, so they
  run no address lookup. The NoVNC answers are problem bodies too: `428`
  with code `human_intervention_required` and extension members `intervention_type` and `vnc_url`, and `409`
  with code `novnc_busy`, extension members `holder_url` and `holder_profile`, and a `Retry-After` header.
  Closing an intervention window whose `flow_id` is unknown or already finished answers `404` with code
  `flow_not_found`. A session import that Redis did not store, and a session clear that Redis did not delete,
  answer `503` with code `storage_unavailable`, and so does a session status or establish, a crawl job route, or the
  close of an intervention window another container owns, whose Redis call failed. An establish then opens no
  window. Such an error carries no Redis error text, in the
  answer, a log line or a traceback. Unexpected failures answer `500` with code `internal` and a fixed
  detail. MCP refusals are tool errors whose text starts with `<code>: ` (`validation: `, `unsafe_uri: `,
  `flow_not_found: `, `invalid_profile: `, `storage_unavailable: `, `internal: `). The MCP status objects
  (`human_intervention_required`, `novnc_busy`, `session_expired`) are successful tool results, not errors, and
  keep their `status`-keyed shape.
- `/health` answers `200 {"status": "ok", "service": "ascend-web-hunter", "version": ...}` without touching a
  dependency. `/ready` aggregates the `redis`, `searxng`, and `searxng_breaker` probes and answers
  `200 {"status": "ready", ...}` or `503 {"status": "not-ready", ...}`. While `ASCEND_MODULES` holds
  `web-download` it also shows the advisory probes `object_store` (both download buckets answer `HeadBucket`) and,
  while `DOWNLOAD_SCAN_MODE` is `clamav`, `download_scanner` (clamd answers `PING`) under `advisory`. They never
  change the status or the HTTP code, and each result is reused for 5 seconds, so a burst of `/ready` calls
  reaches the store and clamd at most once per probe in that time.
- Logging comes from the library (`LOG_LEVEL` honoured, `LOG_FORMAT` selects `json` or `color`, lines start with
  `[ascend-web-hunter]`). There is no service `logging_config.py` and no `log_config` argument on `uvicorn.run`.

**Multi-tiered extraction strategy** (escalation order):
1. `1-beautifulsoup` - fast, lightweight HTTP client
2. `2-trafilatura` - fast, lightweight HTTP client
3. `4-playwright_stealth` - headless browser automation
4. `4a-patchright` - patched Chromium build
5. `4b-camoufox` - Firefox-family fingerprint (only while `CAMOUFOX_ENABLED=true`, default `true`)
6. `5-crawlee_adaptive` - adaptive crawler
7. `6-novnc` - human intervention for complex CAPTCHAs (via Ngrok tunnel)

A domain that succeeded at a tier before restarts at the remembered tier for `TIER_MEMORY_TTL_SECONDS`
(default `86400`). Browser waits `NETWORKIDLE_POLL_MS` (default `1000`) and `SCROLL_PAUSE_MS` (default
`200`) come from the same settings every browser tier reads.

**Key Features**:
- SearXNG integration for privacy-respecting meta-search
- HTTP 428 asks for human intervention (NoVNC), HTTP 429 rate-limits flooded callers
- Open NoVNC windows are listed by `GET /api/v2/session/interventions` (MCP `session_interventions`) and closed by
  `DELETE /api/v2/session/interventions/{flow_id}` (answers `204`, MCP `session_cancel_intervention`), which frees
  the slot at once, saves nothing and ends the flow with the outcome `cancelled`. A window of another container is
  closed by its owner within one `NOVNC_COOKIE_SYNC_POLL_SECONDS`
- A saved login counts while it holds a cookie, a localStorage entry or an IndexedDB record the site set on its own
  origin (analytics and consent cookie and localStorage keys, and the Firebase databases that hold no login, such as
  `firebase-heartbeat-database`, excluded), and the browser tiers restore all three. A NoVNC login window reads the
  IndexedDB of the live site frames on every poll, so a login kept only there resolves it without a new address, see
  [ADR-022](docs/architecture/decisions/ADR-022-save-indexeddb-login-state.md). The session status answer carries
  `last_window` (`flow_id`, `intervention_type`, `outcome`, `finished_at`, or `null`), how the last window for the
  site and profile ended
- Session persistence in Redis. Only a page read goes on as if no session was stored when Redis fails, and a read
  cache entry is keyed by the digest of the stored login it was read with and stored only when the tier that answered
  replayed that whole login, so a read never answers the page of another login or a page read
  without its login
- Every Chromium runs with its sandbox while `BROWSER_SANDBOX_ENABLED` is `true` (default), so a process that runs a
  page cannot open `/run/secrets/`. The main browser process runs outside the sandbox as the service user, see the
  thirty-sixth amendment of [ADR-022](docs/architecture/decisions/ADR-022-save-indexeddb-login-state.md)
- Every browser starts with a short list of environment variables (`src/reader/browser_environment.py`), never the
  service environment, and the image installs the managed Chromium policy `novnc/chromium-policy.json`, which blocks
  `file://`, `chrome://`, `chrome-untrusted://`, `chrome-extension://`, `view-source:` and `devtools://` addresses,
  DevTools, printing, the file dialog, the guest profile, a new person and every extension install in the NoVNC window.
  Only the address of the built-in PDF viewer the browser tiers use stays open. Both fluxbox read the read-only configuration of `novnc/fluxbox/`, which binds no key or menu entry
  that starts a program, the image has no `fbrun`, and supervisord starts Xvfb, x11vnc, websockify and fluxbox with an
  empty environment, `HOME` only for fluxbox. x11vnc runs with `-norc -safer -nocmds`, so it reads no `~/.x11vncrc` and no X client of the NoVNC screen can
  steer it or make it open a connection. Every NoVNC window of a container shares that one screen, so a human helping
  in one window sees the others. Both compose files hand `REDIS_URL`, `OBJECT_STORE_S3_ACCESS_KEY`,
  `OBJECT_STORE_S3_SECRET_KEY`, `EXTRACTION_LLM_API_KEY`, `PROXY_URL` and `CRAWL_PROXY_URL` to the container as compose
  secret files the settings read through their `_FILE` settings, so neither uvicorn nor any driver or browser it starts
  holds one in its environment, and the settings refuse to load while an AWS key variable boto3 reads is in the
  environment. See the four 2026-12-03 amendments of
  [ADR-012](docs/architecture/decisions/ADR-012-connect-time-address-pinning.md)
- Ad/annoyance blocklist filtering
- Every browser tier request passes the SSRF guard (`src/reader/browser_guard.py`) and the browser then makes its
  own connection through one local tunnel per process (`src/reader/pinned_tunnel.py`), the only way out a browser
  has. The tunnel resolves each host once, refuses what the guard refuses, connects only to the checked address and
  copies bytes, so a rebound name is never connected to and the browser keeps its own TLS. A refused redirect hop of
  the read's own main frame still ends the read with `unsafe_uri`. Tier code navigates with `guarded_goto`, never a
  bare `page.goto`. Page WebSockets are closed. See the 2026-11-09 amendment of
  [ADR-012](docs/architecture/decisions/ADR-012-connect-time-address-pinning.md)
- Content validation (minimum word count)
- Polling crawl jobs (`POST /api/v1/crawl/jobs`, status, list, cancel, plus the `crawl_submit`,
  `crawl_job_status`, `crawl_list_jobs` and `crawl_cancel_job` MCP tools) over a shared Redis frontier:
  several instances share one crawl through Lua-claimed URLs with per-domain politeness, results land in
  Floci under `tenant/<tenantId>/`, recrawls copy unchanged pages forward. Every seed, discovered link,
  redirect hop, robots.txt and sitemap fetch passes the same SSRF guard and connect-time pinning as a
  single read. A crawl job ignores the rules and `Crawl-delay` of robots.txt unless the caller sends
  `respect_robots` true, it uses the sitemaps robots.txt names either way, and the
  `CRAWL_DEFAULT_DELAY_SECONDS` delay per domain applies either way. Honest ceiling: the
  hundreds-of-thousands-of-pages class per job across several workers.
  See [ADR-019](docs/architecture/decisions/ADR-019-crawl-jobs.md).
- File downloads, on only while `ASCEND_MODULES` holds `web-download`. Without it the tools and routes below are
  not registered at all. `POST /api/v2/web/downloads` (MCP `web_download_file`) fetches one file, checks its
  type from its first bytes, scans it when `DOWNLOAD_SCAN_MODE` is `clamav`, and stores it in
  `DOWNLOAD_S3_BUCKET` under `tenant/<tenantId>/`. It answers `201` with `Location` for a new file and `200`
  with `deduplicated` true for content the tenant already holds. `GET /api/v2/web/downloads` and
  `GET`/`DELETE /api/v2/web/downloads/{download_id}` list, read and delete (MCP `web_download_list`,
  `web_download_get`, `web_download_delete`). `POST /api/v2/web/downloads/{download_id}/keep` (MCP
  `web_download_keep`) copies a download into `DOWNLOAD_KEPT_S3_BUCKET`, which has no expiry, and
  `GET /api/v2/web/downloads/kept`, `GET`/`DELETE /api/v2/web/downloads/kept/{download_id}` (MCP
  `web_download_kept_list`, `web_download_kept_get`, `web_download_kept_delete`) manage the kept files. Every
  answer carries a presigned `download_url` valid for `DOWNLOAD_LINK_TTL_SECONDS`. A download is deleted
  `DOWNLOAD_RETENTION_SECONDS` after its last download, and the bucket lifecycle rule
  `ascend-web-hunter-download-expiry` is the safety net. The fetch runs in up to six steps: validation, the
  session gate, the direct fetch with stored cookies, the browser tiers, a browser download, and the human
  help of the read path. Stored logins serve only the tenant `default` until tenant isolation lands: another
  tenant's download or crawl job uses, saves and clears no stored session and gets no human help. The tenant
  header is not authenticated, so tenants are no security boundary until then. One tenant may store
  `DOWNLOAD_MONTHLY_BUDGET_BYTES` a month, all tenants together `DOWNLOAD_MONTHLY_TOTAL_BUDGET_BYTES`, and one
  tenant may keep `DOWNLOAD_KEPT_MAX_BYTES`. Refusals are problem
  bodies with the codes `invalid_file_name`, `not_a_file`, `file_type_not_allowed`, `type_mismatch`,
  `file_too_large`, `malware_detected`, `download_not_found`, `session_expired`, `download_failed`,
  `download_timeout`, `too_many_downloads`, `download_budget_exceeded`, `scanner_unavailable` and
  `storage_unavailable`. See [ADR-020](docs/architecture/decisions/ADR-020-file-downloads.md).

## Key Dependencies

- SearXNG (port 9020 via docker-compose)
- Redis (port 6379) for session persistence. External prerequisite in the development stack; bundled and runs unconditionally in `deploy-standalone/` (no published ports either way)
- Floci (port 4566) as the S3-compatible store of crawl results, downloads and kept files. The local-dev Floci on the host in the development stack; bundled as the service `floci` with the volume `flocidata` in `deploy-standalone/`, published on `FLOCI_HOST_PORT`
- clamd (port 3310) for the malware scan of downloads, only while `DOWNLOAD_SCAN_MODE` is `clamav`. The `clamav` service under the `clamav` profile in the development stack, absent from `deploy-standalone/`
- Ngrok for NoVNC tunnel (optional, for CAPTCHA intervention)
- Playwright for browser automation

## Environment Variables

- `SEARXNG_BASE_URL` - SearXNG endpoint (default: `http://searxng:8080`)
- `API_HOST` - Bind address, read by supervisord (default: `0.0.0.0`)
- `API_PORT` - Service port (default: 7021). Compose passes `WEB_HUNTER_API_PORT`, which in the development stack also sets the API listener of the edge proxy `ascend-web-hunter-edge`
- `WEB_HUNTER_HOST_PORT` - Host port of the service, published by the edge proxy `ascend-web-hunter-edge` in the development stack and by the one service container in `deploy-standalone/` (default: 7021)
- `WEB_HUNTER_REPLICAS` - Number of ascend-web-hunter copies behind the edge proxy, consumed by the development compose file as `deploy.replicas`, absent from `deploy-standalone/` (default: `1`)
- `FORWARDED_ALLOW_IPS` - Addresses whose `X-Forwarded-For` header uvicorn trusts, so the rate limit keys on the caller in front of the edge proxy, consumed by uvicorn (default: `127.0.0.1,::1` natively and in `deploy-standalone/`, which publishes the service directly, `*` in the development compose file behind the edge proxy)
- `LOG_LEVEL` - Logging level (default: `INFO`)
- `LOG_FORMAT` - Log format, `json` or `color` (default: `json`)
- `OTEL_EXPORTER_OTLP_ENDPOINT` - OTLP trace export endpoint, export whenever it is set, unset by default
- `OTEL_SDK_DISABLED` - OpenTelemetry's standard switch, `true` turns the SDK off
- `RATE_LIMIT_DEFAULT` - Flood-protection rate limit for REST routes and MCP tools (default: `1200/minute`)
- `RATE_LIMIT_DOWNLOAD` - Rate limit of `web_download_file` and `POST /api/v2/web/downloads`, one budget per caller across both surfaces and every instance (default: `60/minute`)
- `READINESS_PROBE_TIMEOUT_SECONDS` - Seconds each readiness probe may take (default: `3`)
- `STARTUP_PROBE_TIMEOUT_SECONDS` - Seconds each startup banner check may take (default: `2`)
- `SECURITY_HSTS_MAX_AGE_SECONDS` - Max age of the strict-transport-security header (default: `63072000`)
- `FETCH_MAX_REDIRECT_HOPS` - Redirect hops the URI fetch guard follows (default: `10`)
- `ALLOWED_PRIVATE_HOSTS` - Hosts the URI fetch guard may reach even at a private address (default: empty)
- `MCP_ALLOWED_HOST_HEADERS` - Host names the `/mcp` endpoint accepts in the `Host` header, inbound check on the MCP endpoint only (default: `ascend-web-hunter,localhost,127.0.0.1`). `ALLOWED_PRIVATE_HOSTS` is the outbound direction and one does not replace the other.

`API_HOST`, `API_PORT`, `LOG_LEVEL`, `LOG_FORMAT`, `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_SDK_DISABLED`, and `RATE_LIMIT_DEFAULT` are defined in the
`ascend-python-common` `ServiceSettings` base class and subclassed in `src/config/config.py`.
- `BROWSER_SANDBOX_ENABLED` - Run every Chromium with its sandbox, which keeps a page process away from the files of the container, `/run/secrets/` among them. A container needs the seccomp profile `../../infra/web-hunter-seccomp/chromium-sandbox.json`, which both compose files set. While it is `true` and Chromium cannot start its sandbox, the service refuses to start with a message that names the setting. `false` turns the sandbox off and logs one warning at startup (default: `true`)
- `CAMOUFOX_ENABLED` - Route reads through the 4b-camoufox tier (default: `true`)
- `TIER_MEMORY_TTL_SECONDS` - TTL in seconds for the per-domain tier memory (default: `86400`)
- `SESSION_REPLAY_MAX_ORIGINS_RESTORED_ALONE` - Most origins whose IndexedDB a Chromium replay restores one at a time after a restore fails on the stored data. A stored session with more such origins replays without IndexedDB for that read and keeps it (default: `8`)
- `SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS` - Most origins of other sites, such as the frame of a login provider, whose localStorage and IndexedDB a replay restores, counting each origin that holds either, those that hold an IndexedDB database or a localStorage key of login state first, each group in the order the stored session lists them. Every origin of the session's own site is always restored. The replay leaves out the rest whole and logs one warning with the count. The save of a NoVNC window that does not replace the login, such as a solved CAPTCHA, keeps at most this many of the origins its replay left out, and none when the stored login changed while the window was open. A save of a new login keeps none of them (default: `16`)
- `EXTRACTION_SCHEMA_MAX_BYTES` - Maximum size in bytes of the caller-supplied extraction schema (default: `16384`)
- `EXTRACTION_LLM_BASE_URL` - Base URL of the OpenAI-compatible endpoint schema extraction calls; empty turns the schema format off (default: empty)
- `EXTRACTION_LLM_MODEL` - Model name sent to the extraction endpoint (default: empty)
- `EXTRACTION_LLM_API_KEY` - API key for the extraction endpoint, a secret value the settings never print (default: empty). Both compose files hand it over as the compose secret file `/run/secrets/extraction_llm_api_key` and never as a variable: `../../compose.ascend-web-hunter.yaml` takes `EXTRACTION_LLM_API_KEY` from the repository `.env` and falls back to `MINIMAX_API_KEY` when it is unset or empty only while `EXTRACTION_LLM_BASE_URL` is unset, so a custom endpoint never gets the MiniMax key, `deploy-standalone/` has no fallback
- `EXTRACTION_LLM_API_KEY_FILE` - Path of a file holding `EXTRACTION_LLM_API_KEY`, read once when the settings load. One final line feed is dropped. Setting both is refused, and so is a file the service cannot read, that is no regular file once its symbolic links are followed (a FIFO, a device or a folder, never opened), that holds more than 65536 bytes, or that holds no UTF-8 text, naming the setting and never the value or the path. Both compose files set it to `/run/secrets/extraction_llm_api_key` (default: unset)
- `EXTRACTION_LLM_MAX_INPUT_CHARS` - Characters of the cleaned page markup sent to the extraction endpoint before the cap cuts them (default: `60000`)
- `EXTRACTION_LLM_TIMEOUT_SECONDS` - Timeout in seconds for one extraction model call (default: `60`)
- `RECIPE_TTL_SECONDS` - TTL in seconds for a stored extraction recipe (default: `604800`)
- `RECIPE_SELECTOR_MAX_CHARS` - Maximum characters of one stored CSS selector (default: `512`)
- `DOCUMENT_MAX_BYTES` - Maximum bytes fetched for one routed PDF, image or audio file (default: `52428800`)
- `DOCUMENT_FETCH_TIMEOUT_SECONDS` - Longest time one routed PDF, image or audio download may take, redirects included. A slower download is a failed download. (default: `300`)
- `BROWSER_RESPONSE_MAX_BYTES` - Maximum bytes the browser tunnel carries from a site on one connection. A connection above it is closed. The limit is per connection (default: `52428800`)
- `BROWSER_TUNNEL_CONNECT_TIMEOUT_SECONDS` - Longest wait for a browser request head and for one connection of the browser tunnel (default: `10.0`)
- `BROWSER_TUNNEL_IDLE_TIMEOUT_SECONDS` - Longest time a browser tunnel connection may carry no bytes in either direction (default: `60.0`)
- `BROWSER_TUNNEL_MAX_CONNECTIONS` - Most connections the browser tunnel carries at once. A connection above it answers 503 (default: `256`)
- `READ_RESPONSE_MAX_BYTES` - Maximum bytes of one page answer the fast read tiers take, counted on the wire bytes and on the inflated bytes alike. A larger answer ends that tier as a failure (default: `52428800`)
- `DOCLING_SERVE_URL` - Base URL of the docling-serve document conversion service; empty turns the PDF route off (default: `http://docling-serve:5001`)
- `ASCEND_OCR_URL` - Base URL of the ascend-ocr service; empty turns the image route off (default: `http://ascend-ocr:7022`)
- `OCR_ROUTE_TIMEOUT_SECONDS` - Timeout in seconds polling one ascend-ocr job (default: `300`)
- `OCR_DELETE_DRAIN_SECONDS` - Seconds shutdown waits for the background ascend-ocr job deletes before it cancels them (default: `5`)
- `AUDIO_SCRIBE_URL` - Base URL of the ascend-audio-scribe service; empty turns the audio route off (default: `http://ascend-audio-scribe:7017`)
- `READ_CACHE_PURGE_RECONNECT_SECONDS` - Wait in seconds between two connection attempts of the read cache purge subscriber (default: `5`)
- `NETWORKIDLE_POLL_MS` - Page-quiet poll interval in milliseconds for browser tiers (default: `1000`)
- `SCROLL_PAUSE_MS` - Pause in milliseconds between two scroll steps (default: `200`)
- `REDIS_URL` - Shared storage for the rate limit windows, one budget per caller under the key prefix `ascend-web-hunter`, and for clearance-cookie persistence. The service needs Redis and keeps no session in memory: an empty value stops the service when the settings load with `REDIS_URL is required, ascend-web-hunter needs Redis`. It also stops when the settings load, with `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`, on a value that does not start with the lowercase `redis://` or `rediss://`, a Unix socket (`unix://`) and an uppercase scheme included, a value that holds `redis+unix` anywhere, a URL with no host, such as `redis://` or `redis://:pw@/0`, port 0, a path other than empty, `/`, or `/` and 1 to 5 ASCII digits, a value redis-py cannot read or build its sync and asyncio connection pools and one unconnected connection from, an `@` after the host (a `%40` in the path or fragment included), a `%` in the host other than the zone of a bracketed IPv6 address such as `[fe80::1%25eth0]`, a user name, password, `client_name` or `ssl_password` that is no UTF-8, and a query key that is not on the written list below, that appears twice, or whose value its rule refuses. A `redis://` URL accepts only the query keys `socket_timeout`, `socket_connect_timeout`, `socket_keepalive`, `health_check_interval`, `max_connections`, `retry_on_timeout` and `client_name`. A `rediss://` URL accepts those and `ssl_cert_reqs`, `ssl_ca_certs`, `ssl_ca_path`, `ssl_certfile`, `ssl_keyfile`, `ssl_password` and `ssl_check_hostname`. Every other key is refused, among them `host`, `port`, `path`, `db`, `username`, `password`, `encoding`, `encoding_errors`, `protocol`, `timeout`, `retry_on_error` and `ssl_min_version`, and the TLS keys on a `redis://` URL. Put the database in the URL path. `socket_timeout` and `socket_connect_timeout` take seconds written with ASCII digits, such as `5` or `2.5`, above 0 and at most `86400`. `health_check_interval` takes whole seconds from `0` to `86400`. `max_connections` takes a whole number of `1` or more. `socket_keepalive`, `retry_on_timeout` and `ssl_check_hostname` take `true`, `false`, `yes`, `no`, `1` or `0` in any letter case, because redis-py reads every other text, `off` included, as true. `client_name` takes printable ASCII from `!` to `~` with no space, as Redis checks it in `CLIENT SETNAME`. `ssl_cert_reqs` takes `none`, `optional` or `required` in lowercase. `ssl_ca_certs`, `ssl_ca_path`, `ssl_certfile` and `ssl_keyfile` take a path of printable characters that is not empty. `ssl_password` takes text that is not empty. `ssl_keyfile` and `ssl_password` need `ssl_certfile` in the same URL. The refusal shows no part of the value and carries no inner error. A password with `/` or another reserved character must be percent-encoded, `/` as `%2F`. The service reads no certificate file when the settings load, so a missing or unreadable `ssl_ca_certs`, `ssl_certfile` or `ssl_keyfile`, a wrong key password and a certificate the server does not match fail at the first TLS connection to Redis, which then counts as a Redis failure. The service holds the value as a secret that a dump of the settings shows as `**********`. The startup banner shows only its scheme, host and port. The full rules are in [docs/configuration.md](docs/configuration.md) (default: `redis://127.0.0.1:6379/0`) Both compose files hand it over as the compose secret file `/run/secrets/redis_url` and never as a variable, with the default `redis://host.docker.internal:6379/0` in `../../compose.ascend-web-hunter.yaml` and `redis://redis:6379/0` in `deploy-standalone/` when it is unset
- `REDIS_URL_FILE` - Path of a file holding `REDIS_URL`, read once when the settings load, with the same rules as the variable. One final line feed is dropped. Setting both is refused, and so is a file the service cannot read, that is no regular file once its symbolic links are followed (a FIFO, a device or a folder, never opened), that holds more than 65536 bytes, or that holds no UTF-8 text, naming the setting and never the value or the path. Both compose files set it to `/run/secrets/redis_url` (default: unset)
- `BLOCKLIST_URL` - Ad blocklist source. Only reached by `POST /api/v1/blocklist/refresh`; never fetched at startup
- `BLOCKLIST_PATH` - Path to the vendored blocklist file (default `src/assets/fanboy-annoyance.txt`), loaded at
  startup and overwritten in place by a refresh
- `VALIDATION_MIN_WORDS` - Minimum words for valid content
- `CHALLENGE_DETECTION_MAX_BYTES` - Prefix length scanned by the vendor, structure and phrase families (default: `50000`)
- `CHALLENGE_WALL_MAX_BYTES` - Page size under which a 403, 429 or 503 body counts as small, and under which the word floor is computed (default: `50000`)
- `CHALLENGE_SCORE_THRESHOLD` - Score at or above which a page is a wall (default: `100`)
- `CHALLENGE_RICH_CONTENT_WORDS` - Extracted words at or above which the rich-content guard fires (default: `150`)
- `CHALLENGE_FORM_DOMINANCE_RATIO` - Share of visible text inside forms at or above which form dominance fires (default: `0.6`)
- `CHALLENGE_MIN_WORDS_PER_KB` - Extracted words per kilobyte of HTML under which thin text fires (default: `2.0`)
- `CHALLENGE_THIN_LINK_COUNT` - Fewer anchors with href than this fires few links (default: `5`)
- `CHALLENGE_RICH_LINK_COUNT` - At least this many anchors with href fires the many-links guard (default: `20`)
- `CHALLENGE_SHAPE_MAX_BYTES` - Bounds the extraction the shape family uses (default: `500000`)
- `CHALLENGE_WEIGHT_DEFINITIVE_HEADER` - Weight of the definitive_header signal (default: `200`)
- `CHALLENGE_WEIGHT_INTERSTITIAL_STRUCTURE` - Weight of the interstitial_structure signal (default: `80`)
- `CHALLENGE_WEIGHT_VENDOR_SCRIPT` - Weight of the vendor_script signal (default: `60`)
- `CHALLENGE_WEIGHT_VENDOR_PRESENCE` - Weight of the vendor_presence signal (default: `30`)
- `CHALLENGE_WEIGHT_STATUS_EMPTY_BODY` - Weight of the status_empty_body signal (default: `200`)
- `CHALLENGE_WEIGHT_STATUS_SMALL_BODY` - Weight of the status_small_body signal (default: `50`)
- `CHALLENGE_WEIGHT_STATUS_LARGE_BODY` - Weight of the status_large_body signal (default: `20`)
- `CHALLENGE_WEIGHT_CAPTCHA_INPUT` - Weight of the captcha_input signal (default: `50`)
- `CHALLENGE_WEIGHT_CAPTCHA_ELEMENT` - Weight of the captcha_element signal (default: `40`)
- `CHALLENGE_WEIGHT_FORM_DOMINANCE` - Weight of the form_dominance signal (default: `40`)
- `CHALLENGE_WEIGHT_SCRIPT_ONLY_BODY` - Weight of the script_only_body signal (default: `40`)
- `CHALLENGE_WEIGHT_THIN_TEXT` - Weight of the thin_text signal (default: `20`)
- `CHALLENGE_WEIGHT_FEW_LINKS` - Weight of the few_links signal (default: `20`)
- `CHALLENGE_WEIGHT_NO_ARTICLE` - Weight of the no_article signal (default: `20`)
- `CHALLENGE_WEIGHT_RICH_CONTENT` - Weight of the rich_content guard signal (default: `-70`)
- `CHALLENGE_WEIGHT_MANY_LINKS` - Weight of the many_links guard signal (default: `-20`)
- `CHALLENGE_WEIGHT_SERVED_PAGE` - Weight of the served_page guard signal (default: `-30`)
- `CHALLENGE_WEIGHT_PHRASE_TITLE` - Weight of the phrase_title signal (default: `60`)
- `CHALLENGE_WEIGHT_PHRASE_BODY` - Weight of the phrase_body signal (default: `30`)
- `NOVNC_MAX_CONCURRENT_FLOWS` - Maximum concurrent intervention windows per container, a memory constraint as much as a display one (default: `4`)
- `NOVNC_DISPLAY_SIZE` - Size of the screen the human sees in NoVNC as `<width>x<height>`, read by Xvfb and the service. The Dockerfile also sets it for a container started without compose (default: `1920x1080`)
- `NOVNC_DISPLAY` - X screen the NoVNC windows draw on and x11vnc shows, a colon and a number. Only the NoVNC launch names it (default: empty, which keeps the display of the process, `:99` in the image and both compose files)
- `AUTOMATIC_BROWSER_DISPLAY` - X screen the automatic browser tiers draw on, which no viewer shows and no port reaches. supervisord makes it the `DISPLAY` of the service process. The service refuses to start when it equals `NOVNC_DISPLAY`, when only one of the two is set, or when either is malformed, and `docker-entrypoint.sh` runs the same check before supervisord starts and also refuses both names empty (default: empty, `:98` in the image and both compose files)
- `AUTOMATIC_BROWSER_DISPLAY_SIZE` - Size of the automatic browser screen as `<width>x<height>`, read by Xvfb and the startup banner. Changing `NOVNC_DISPLAY_SIZE` does not change it (default: `1920x1080`)
- `NOVNC_WINDOW_WIDTH_PX` - Width in pixels of each intervention window (default: `1280`)
- `NOVNC_WINDOW_HEIGHT_PX` - Height in pixels of each intervention window (default: `800`)
- `NOVNC_WINDOW_CASCADE_OFFSET_PX` - Cascade step in pixels between intervention windows (default: `48`)
- `NOVNC_FLOW_LEASE_GRACE_SECONDS` - Teardown grace added on top of the flow timeout before a held flow is reclaimed (default: `30.0`)
- `NOVNC_FLOW_SWEEP_INTERVAL_SECONDS` - Interval in seconds between lease-sweeper runs (default: `30.0`)
- `NOVNC_FLOW_CANCEL_GRACE_SECONDS` - Bounds reclamation, shutdown and a window close (default: `10.0`)
- `NOVNC_BUSY_RETRY_AFTER_SECONDS` - Short poll interval answered in the 409 Retry-After header (default: `30`)
- `NOVNC_PUBLIC_URL` - One base address shared by every container, the address of the web-hunter edge proxy, with no user part, path, query or fragment. Unset keeps `PUBLIC_VNC_URL` and the one Ngrok tunnel. `deploy-standalone/` runs no edge proxy and never sets it (default: unset)
- `VNC_PASSWORD` - Password for the NoVNC desktop, set in `.env`. Consumed by `docker-entrypoint.sh`,
  not by `config.py`. Unset or empty means x11vnc runs with `-nopw` and the container logs a warning at boot. Optional
  in the standalone deployment too. Without a password anyone who reaches the NoVNC address can control the browser,
  so set one on a deployment reachable beyond a trusted network. The VNC protocol truncates it to 8 characters. Both
  compose files hand it over as the compose secret `vnc_password_from_env` with the source `environment: VNC_PASSWORD`
  (Docker Compose 2.6.0 or newer), mounted at `/run/secrets/vnc_password`, so it is not in the configured environment
  of the container, and neither `docker inspect` nor a `docker compose exec` session shows it. Unset or empty, compose
  mounts the empty file `../../infra/web-hunter-vnc/no-password` (`deploy-standalone/vnc/no-password` in the bundle)
  there instead. The entrypoint writes the password to `/run/vnc/passwd`, on a memory-only file system (tmpfs) only
  the service user can open, hands x11vnc that file with `-passwdfile`, and removes the variable from the environment
  before supervisord starts, so it is on no command line and in no other process. It refuses the value, and the
  container does not start, when it holds more than 1000 bytes, is only spaces, starts or ends with a space or a tab,
  starts with `#`, or holds a line break, `__SKIP__`, `__COMM__`, `__EMPTY__` or `__BEGIN_VIEWONLY__`, which that file
  reads differently. The refusal shows no part of the value.
- `VNC_PASSWORD_FILE` - Path of a file holding the NoVNC password, read by `docker-entrypoint.sh` with the same rules
  as `VNC_PASSWORD`. One final line feed, which editors add, is dropped. Any other line break and a null byte are
  refused. An empty file, or one holding only a line feed, means no password. A missing file, or a file with content
  the service user cannot read, is refused. Both compose files set it to `/run/secrets/vnc_password`. A plain `docker run` may set
  `VNC_PASSWORD` or `VNC_PASSWORD_FILE`, and setting both is refused (default: unset)
- `CRAWL_MAX_SEEDS` - Most seeds in one crawl request (default: `20`)
- `CRAWL_MAX_PATTERNS` - Most include patterns and most exclude patterns in one crawl request (default: `50`)
- `CRAWL_MAX_DEPTH` - Largest `max_depth` a crawl request may ask for (default: `5`)
- `CRAWL_DEFAULT_DEPTH` - `max_depth` when the request has none, refused at startup above `CRAWL_MAX_DEPTH` (default: `2`)
- `CRAWL_MAX_PAGES` - Largest `page_budget` a crawl request may ask for (default: `10000`)
- `CRAWL_DEFAULT_PAGE_BUDGET` - `page_budget` when the request has none, refused at startup above `CRAWL_MAX_PAGES` (default: `100`)
- `CRAWL_RESULT_S3_BUCKET` - Bucket of the crawl results (default: `web-hunter-crawls`)
- `CRAWL_RESULT_S3_PREFIX` - Key prefix of the crawl results after the tenant prefix (default: `crawl-results/`)
- `CRAWL_JOB_RETENTION_SECONDS` - Lifetime of job records, frontier keys and recrawl state in Redis. Result objects expire within one day after it through a bucket lifecycle rule in whole days, which needs `s3:GetLifecycleConfiguration` and `s3:PutLifecycleConfiguration` (default: `604800`)
- `CRAWL_DOMAIN_CONCURRENCY` - Pages of one domain read at once, all instances together (default: `2`)
- `CRAWL_DEFAULT_DELAY_SECONDS` - Least time between two fetches of one domain (default: `1`)
- `CRAWL_PROXY_URL` - Customer proxy for crawl fetches only, in the form of `PROXY_URL`, empty turns it off, a secret value the settings never print, because it may hold a user name and password (default: empty). Both compose files hand it over as the compose secret file `/run/secrets/crawl_proxy_url` and never as a variable, an empty file while it is unset
- `CRAWL_PROXY_URL_FILE` - Path of a file holding `CRAWL_PROXY_URL`, read once when the settings load, with the rules of `REDIS_URL_FILE` (default: unset, `/run/secrets/crawl_proxy_url` in both compose files)
- `PROXY_URL` - Outbound proxy of every fetch tier, of routed documents and of the direct fetch of a download, empty turns it off. It must be an `http://` or `https://` URL in lowercase with a host and a port and nothing after it, for example `http://user:pass@host:3128`, with every reserved character of the user name and password percent-encoded, `/` as `%2F`. Any other value, a socks proxy included, is refused when the settings load, with a message that names the setting and never the value. It is a secret value the settings never print, unwrapped only where a tier proxy or a chained tunnel listener is built, and named in a log line or an error by its host only (default: empty). Both compose files hand it over as the compose secret file `/run/secrets/proxy_url` and never as a variable, an empty file while it is unset
- `PROXY_URL_FILE` - Path of a file holding `PROXY_URL`, read once when the settings load, with the rules of `REDIS_URL_FILE` (default: unset, `/run/secrets/proxy_url` in both compose files)
- `CRAWL_CLAIM_LEASE_SECONDS` - Lifetime of a page claim, renewed while its worker reads the page (default: `120`)
- `CRAWL_CLAIM_MAX_EXPIRIES` - Claim expiries after which a URL counts as failed (default: `2`)
- `CRAWL_WORKER_CONCURRENCY` - Crawl worker tasks each instance starts (default: `4`)
- `CRAWL_WORKER_IDLE_SECONDS` - Wait of a worker that found nothing to claim (default: `1`)
- `CRAWL_POLL_AFTER_SECONDS` - The `poll_after_seconds` hint of a crawl submission (default: `5`)
- `CRAWL_SITEMAP_MAX_DOCUMENTS` - Most sitemap files one instance fetches per job, over all its origins, sitemap indexes included (default: `50`)
- `CRAWL_SITEMAP_MAX_BYTES` - Most bytes read from one sitemap file, before and after gzip inflation, a larger file is skipped and logged. A body that starts with the gzip signature bytes `1f 8b` is inflated whatever its address or Content-Type (default: `52428800`)
- `CRAWL_ROBOTS_MAX_BYTES` - Most bytes read from one robots.txt, at least the 500 KiB RFC 9309 requires. Reading stops there, the whole lines before it are parsed and the rest is ignored and logged. A value below `512000` is refused at startup (default: `512000`)
- `CRAWL_ROBOTS_MAX_RULES` - Most rule objects one robots.txt may expand to, counted as the rule sets of its user-agent lines times the rules of its other lines. A file above it disallows every page of its origin. (default: `1000000`)
- `CRAWL_ROBOTS_CACHE_MAX_ORIGINS` - Most parsed robots.txt files one instance keeps. The least recently used is evicted and fetched again when needed. (default: `256`)
- `CRAWL_ROBOTS_CACHE_MAX_RULES` - Most rule objects the parsed robots.txt files of one instance may hold together. The least recently used files are evicted until the total is back under it. A value below `CRAWL_ROBOTS_MAX_RULES` is refused at startup. (default: `2000000`)
- `CRAWL_ROBOTS_SKIP_FACTOR` - A job ends once its pages skipped for robots.txt reach `page_budget` times this number. (default: `10`)
- `CRAWL_ROBOTS_TIMEOUT_SECONDS` - Longest wait for one robots.txt. A file that takes longer counts as unreachable. (default: `30`)
- `CRAWL_SITEMAP_TIMEOUT_SECONDS` - Longest sitemap work of one page. Over it the work is logged and dropped and the page is still read. Refused at startup at or above `CRAWL_CLAIM_LEASE_SECONDS`. (default: `60`)
- `CRAWL_MAX_DELAY_SECONDS` - Largest `Crawl-delay` a robots.txt can ask for. A larger value is cut to this. (default: `60`)
- `OBJECT_STORE_S3_ENDPOINT` - Address of the S3-compatible store (default: `http://localhost:4566`, `deploy-standalone/` sets `http://floci:4566`, its bundled Floci)
- `OBJECT_STORE_S3_PUBLIC_ENDPOINT` - The address ascend-ocr signs its result addresses with and download links are signed for. An OCR result on any other scheme, host or port, or an empty value, is the routing error `result_failed`. With `web-download` in `ASCEND_MODULES` an empty value refuses startup (default: `http://localhost:4566`, `deploy-standalone/` leaves it empty and requires it while downloads are on)
- `OBJECT_STORE_S3_ACCESS_KEY` - Access key of the store, a secret value the settings never print (default: empty, `../../compose.ascend-web-hunter.yaml` sets the local Floci key `admin` when unset, `deploy-standalone/` sets none). Both compose files hand it over as the compose secret file `/run/secrets/object_store_s3_access_key` and never as a variable. Every presigned `download_url` names this access key ID in `X-Amz-Credential`, as signature version 4 does, and the secret key never leaves the service, see ADR-020 D10. With both keys empty boto3 uses its role-based credential chain, and the settings refuse to load while `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`, `AWS_SECURITY_TOKEN` or `AWS_CONTAINER_AUTHORIZATION_TOKEN` is in the environment, naming the variable only
- `OBJECT_STORE_S3_ACCESS_KEY_FILE` - Path of a file holding `OBJECT_STORE_S3_ACCESS_KEY`, read once when the settings load, with the rules of `REDIS_URL_FILE` (default: unset, `/run/secrets/object_store_s3_access_key` in both compose files)
- `OBJECT_STORE_S3_SECRET_KEY` - Secret key of the store, a secret value the settings never print (default: empty, `../../compose.ascend-web-hunter.yaml` sets the local Floci key `password` when unset, `deploy-standalone/` sets none). Both compose files hand it over as the compose secret file `/run/secrets/object_store_s3_secret_key` and never as a variable
- `OBJECT_STORE_S3_SECRET_KEY_FILE` - Path of a file holding `OBJECT_STORE_S3_SECRET_KEY`, read once when the settings load, with the rules of `REDIS_URL_FILE` (default: unset, `/run/secrets/object_store_s3_secret_key` in both compose files)
- `ASCEND_MODULES` - Comma-separated switched-on modules. `web-download` turns file downloads on (default: empty, `../../compose.ascend-web-hunter.yaml` fills it from `COMPOSE_PROFILES`, `deploy-standalone/` sets `web-download`)
- `DOWNLOAD_MAX_BYTES` - Largest downloaded file in bytes, on the direct fetch and on the browser route. The `clamav` service takes its clamd `StreamMaxLength` from it too, while `MaxScanSize` keeps clamd's default of 400 MiB (default: `104857600`)
- `DOWNLOAD_TIMEOUT_SECONDS` - Wall clock of one download, all automated steps together (default: `300`)
- `DOWNLOAD_MAX_CONCURRENT` - Downloads running at once in one process. One more answers 503 `too_many_downloads` (default: `2`)
- `DOWNLOAD_BUSY_RETRY_AFTER_SECONDS` - The `Retry-After` of a `too_many_downloads` refusal (default: `10`)
- `DOWNLOAD_LIST_DEFAULT_LIMIT` - Page size of the download and kept file lists when the call names no limit (default: `20`)
- `DOWNLOAD_LIST_MAX_LIMIT` - Largest limit of the download and kept file lists (default: `100`)
- `DOWNLOAD_FILE_NAME_MAX_LENGTH` - Longest file name in characters. A longer caller name is refused, a server name is cut (default: `200`)
- `DOWNLOAD_ZIP_MAX_ENTRIES` - Most entries a downloaded zip may hold. A zip with more is refused with `file_type_not_allowed` before its entry list is read (default: `10000`)
- `DOWNLOAD_ZIP_MAX_ENTRY_BYTES` - Largest unpacked size in bytes one entry of a downloaded zip may declare. A zip with a larger entry is refused with `file_type_not_allowed` before the scan. While `DOWNLOAD_SCAN_MODE` is `clamav`, every entry is unpacked in a stream and a zip is also refused when an entry really unpacks to more, to another size than it declares, or when all entries together pass 419430400 bytes. The `clamav` service takes its clamd `MaxFileSize` from it (default: `419430400`)
- `DOWNLOAD_ZIP_MAX_DIRECTORY_BYTES` - Largest central directory of a downloaded zip in bytes. A zip with a larger one is refused with `file_type_not_allowed` before its entry list is read (default: `8388608`)
- `DOWNLOAD_WATCHDOG_INTERVAL_SECONDS` - How often the size watchdog of the browser download step reads the partial file (default: `0.5`)
- `DOWNLOAD_BUDGET_COUNTER_EXPIRY_DAYS` - Days after the start of its month that a monthly budget counter expires, at least 31 (default: `40`)
- `DOWNLOAD_LINK_TTL_SECONDS` - Lifetime of a presigned download link, at most 86400 (default: `86400`)
- `DOWNLOAD_TEMP_DIR` - Folder under which the download streams land. The service works only in its own subfolder `ascend-web-hunter-downloads` of it and never writes or deletes anything else there. Empty means the system temp path (default: empty)
- `DOWNLOAD_ALLOWED_FAMILIES` - File families a download may store (default: `pdf,image,archive,text,office`)
- `DOWNLOAD_S3_BUCKET` - Bucket of the temporary downloads and nothing else, with the lifecycle rule `ascend-web-hunter-download-expiry` (default: `web-hunter-downloads`)
- `DOWNLOAD_KEPT_S3_BUCKET` - Bucket of the kept files and nothing else, no lifecycle rule, refused at startup when equal to `DOWNLOAD_S3_BUCKET` (default: `web-hunter-files`)
- `DOWNLOAD_SCAN_MODE` - Malware scan of new downloads, `off` or `clamav` (default: `off`)
- `CLAMAV_HOST` - Host of clamd, read only while `DOWNLOAD_SCAN_MODE` is `clamav` (default: `clamav`)
- `CLAMAV_PORT` - Port of clamd, read only while `DOWNLOAD_SCAN_MODE` is `clamav` (default: `3310`)
- `CLAMAV_TIMEOUT_SECONDS` - Longest time one clamd scan may take (default: `60`)
- `DOWNLOAD_MONTHLY_BUDGET_BYTES` - Bytes one tenant may store through downloads in one calendar month (default: `10000000000`)
- `DOWNLOAD_MONTHLY_TOTAL_BUDGET_BYTES` - Bytes all tenants together may store through downloads in one calendar month (default: `50000000000`)
- `DOWNLOAD_KEPT_MAX_BYTES` - Most bytes one tenant may keep. A keep above it is refused with `download_budget_exceeded` and no `Retry-After` (default: `10000000000`)
- `DOWNLOAD_BUDGET_TIME_ZONE` - Time zone of the month boundary of the download budget (default: `Europe/Warsaw`)
- `DOWNLOAD_RETENTION_SECONDS` - How long after its last download a downloaded file is deleted, at most 86400 (default: `86400`)
- `DOWNLOAD_RETENTION_SWEEP_SECONDS` - Interval of the download retention sweep (default: `900`)
- `DOWNLOAD_EXPIRY_RULE_DAYS` - Days after its last write that the bucket lifecycle rule deletes an object of `DOWNLOAD_S3_BUCKET`, at least 2 (default: `2`)
- `DOWNLOAD_STORE_LOCK_SECONDS` - Lease of the Redis lock that lets one download at a time find and store one new file, and the longest wait of a second download for it, above `CLAMAV_TIMEOUT_SECONDS` while scanning is on (default: `300`)
- `FLOCI_HOST_PORT` - Host port of the bundled Floci of `deploy-standalone/`, read by that compose file only (default: `4566`)

Two more are consumed by sibling containers rather than by this service, and both are mandatory for the scrapper stack:
`SEARXNG_SECRET` (SearXNG's session key, which is why `infra/searxng/settings.yml` carries no `secret_key`) and
`NGROK_AUTHTOKEN`.

Five optional ones are consumed by sibling containers too. The four `WEB_HUNTER_EDGE_` settings exist only in the development stack, because `deploy-standalone/` runs no edge proxy:

- `NGROK_DOMAIN` - Fixed ngrok domain the ngrok account holds, host name only. Set, the tunnel starts on `https://<NGROK_DOMAIN>` and keeps it across restarts. Consumed by the Ngrok container (default: unset, a random address)
- `WEB_HUNTER_EDGE_DNS_REFRESH_SECONDS` - Seconds between two lookups of the copies by the edge proxy, consumed by `ascend-web-hunter-edge` (default: `5`)
- `WEB_HUNTER_EDGE_TRY_DURATION_SECONDS` - Seconds the edge proxy tries other copies for one request when a copy cannot be reached, consumed by `ascend-web-hunter-edge` (default: `5`)
- `WEB_HUNTER_EDGE_STREAM_TIMEOUT_SECONDS` - Seconds after which the edge proxy closes a NoVNC WebSocket on its NoVNC routes and its NoVNC listener, counted from when the WebSocket opened. A WebSocket opened when a flow starts outlives the flow, and a noVNC tab opened earlier may be closed during a later flow and needs a reload. It must stay above `NOVNC_TIMEOUT_SECONDS` plus `NOVNC_FLOW_LEASE_GRACE_SECONDS` whenever either of them changes. Consumed by `ascend-web-hunter-edge` (default: `900`)
- `WEB_HUNTER_EDGE_READ_HEADER_TIMEOUT_SECONDS` - Seconds the edge proxy waits for the request headers of one request before it closes the connection, consumed by `ascend-web-hunter-edge` (default: `10`)

The full reference, including every timeout and threshold, is [docs/configuration.md](docs/configuration.md).

## Deployment

Two compose files run this service and they are deliberately different:

- `../../compose.ascend-web-hunter.yaml` at the repo root. Development. Builds from source, publishes the edge
  proxy on `127.0.0.1:7021` and SearXNG on loopback so the service can run natively against it, and leaves `OTEL_EXPORTER_OTLP_ENDPOINT` empty by
  default, so run alone (project `ascend-scrapper`) it exports no telemetry. The main stack includes it together
  with `../../compose.ascend-web-hunter.platform.yaml`, which sets the endpoint to the platform collector
  `http://otel-collector:4317`. A value in the root `.env` wins in both projects.
- [`deploy-standalone/compose.yaml`](deploy-standalone/README.md). Standalone single-host deployment. Pulls published images pinned to
  a version tag, runs the service as one container named `ascend-web-hunter` with no edge proxy, publishes port 7021 of
  that container and `FLOCI_HOST_PORT` (default 4566) for its bundled Floci on every interface and nothing else, no
  telemetry. It runs downloads (`ASCEND_MODULES` defaults to `web-download` there) and has no
  `clamav` service.

Both files hand the service its secrets the same way: `REDIS_URL`, `OBJECT_STORE_S3_ACCESS_KEY`, `OBJECT_STORE_S3_SECRET_KEY`,
`EXTRACTION_LLM_API_KEY`, `PROXY_URL`, `CRAWL_PROXY_URL` and `VNC_PASSWORD` are compose secrets with an `environment:` source, mounted under `/run/secrets/`,
and the container sees only their `_FILE` settings (Docker Compose 2.6.0 or newer). An unset variable mounts its default file
instead, from `../../infra/web-hunter-secret-defaults/` in the development file and from `deploy-standalone/secret-defaults/` in
the standalone file. `docker compose config` shows the variable names of the secrets and never their values. The service
refuses to start when a secret and its `_FILE` setting are both set, when a secret file is no regular file of at most 65536
bytes, and when an AWS key variable is in its environment. A native run without Docker keeps reading the plain
variables.

The full list of intended differences is in [deploy-standalone/README.md](deploy-standalone/README.md). Anything not on that list should be
identical in both files.

In the development file the service runs as `WEB_HUNTER_REPLICAS` copies (default 1) of one compose service, with no fixed container name,
no fixed host name and no published port. Each copy has its short container ID as host name. The edge proxy
`ascend-web-hunter-edge` (Caddy, configuration in `../../infra/web-hunter-edge/Caddyfile`) is the only entry point: it spreads
every request over the copies it finds under the service name and routes `/novnc/<host name>/` to the NoVNC server of that copy, except a NoVNC path that ends in `/`, which answers 404 because websockify would list the folder.
Its second listener, port 7900, never published, carries only NoVNC and is the target of the Ngrok tunnel. It sits on its own
network `web-hunter-edge`, which only the copies (beside their other networks) and Ngrok (on no other network, so the rest of the stack cannot
reach its agent API on port 4040) join, and it never resolves a name outside Docker, so it reaches only the copies. Several copies need
`NOVNC_PUBLIC_URL`. A command inside the service names it, `docker compose exec ascend-web-hunter <command>`, with
`--index <n>` for one copy. See [ADR-021](docs/architecture/decisions/ADR-021-several-containers-behind-an-edge-proxy.md).

`deploy-standalone/` runs no edge proxy and no copies (owner order of 2026-12-07). Its service is one plain container with
the fixed container name and host name `ascend-web-hunter`, publishes port 7021 itself, trusts `X-Forwarded-For` only from
its own loopback address (`FORWARDED_ALLOW_IPS` defaults to `127.0.0.1,::1`), and is the Ngrok target on its port 7900
over the network `web-hunter-ngrok`, which only the service and Ngrok join. The edge proxy is for the development stack and
the Kubernetes deployment only.

The development file and the main stack (`../../compose.yaml`, project `ascend-ai`, which pulls the development file in through
`include:`) create the same containers with fixed names, `searxng` and `ngrok-ascend-web-hunter`, plus `ascend-scrapper-redis` and
`clamav` while their profiles are on, and publish the same host ports 7021 and 9020, so only one of the two projects runs at a time. Switching means `docker compose down` on the project you leave, which removes its
containers. `stop` is not enough, because a stopped container still holds its name and the other project then refuses to create
its containers with a name conflict. Running the development file alone (project `ascend-scrapper`) on a host without its own
Redis also needs `COMPOSE_PROFILES=redis` and `REDIS_URL=redis://redis:6379/0` in the root `.env`, which the root `.env.example`
documents as commented-out lines. To leave the main stack and start this stack alone, from the repo root:

```bash
docker compose down
```

```bash
docker compose -f compose.ascend-web-hunter.yaml up -d
```

To go back to the main stack:

```bash
docker compose -f compose.ascend-web-hunter.yaml down
```

```bash
docker compose up -d
```

**Sync rule.** [`deploy-standalone/searxng/settings.yml`](deploy-standalone/searxng/settings.yml) is a byte-identical copy of
`../../infra/searxng/settings.yml`, and [`deploy-standalone/vnc/no-password`](deploy-standalone/vnc/no-password) is a
byte-identical copy of `../../infra/web-hunter-vnc/no-password`, an empty file, and
[`deploy-standalone/secret-defaults/empty`](deploy-standalone/secret-defaults/empty) is a byte-identical copy of
`../../infra/web-hunter-secret-defaults/empty`, an empty file, and
[`deploy-standalone/seccomp/chromium-sandbox.json`](deploy-standalone/seccomp/chromium-sandbox.json) is a byte-identical copy of
`../../infra/web-hunter-seccomp/chromium-sandbox.json`, so a `diff` of each pair is the whole check. The
`redis-url` default files differ on purpose, because each names the Redis of its own stack. When you change one file of a pair,
change the other in the same commit. The same applies to environment variables: a new variable in the scrapper stack goes into the root
`.env.example`, into [`deploy-standalone/.env.example`](deploy-standalone/.env.example), and into the configuration table in
[deploy-standalone/README.md](deploy-standalone/README.md).

## Code Conventions

- Absolute imports from `src`
- Type hints (PEP 484) on all function signatures
- Pydantic models for data validation
- Async/await for I/O-bound operations
- FastMCP for MCP tool definitions
- When instrumenting new code (metrics, logs, or spans), follow [../../docs/OBSERVABILITY.md](../../docs/OBSERVABILITY.md)

## Relevant Skills

- `/python-patterns`
- `/api-design`, `/docker-patterns`
- `/security-review` (web scraping, input validation)
