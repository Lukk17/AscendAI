# ascend-web-hunter standalone deployment

Everything needed to run the web-search, scraping and file download stack on its own host, without the rest of the AscendAI platform. Copy this directory to the target machine, fill in its secrets, and start it.

---

### What this is

The AscendAI repository runs this stack as part of a larger platform. That development setup builds images from source, wires services into a shared observability stack, and assumes Docker Desktop on Windows.

This directory is the deployment counterpart. It pulls published images instead of building, drops everything that depends on services which are not here, and is written for Docker Engine on Linux. The two are kept deliberately different, and every difference is listed under [Differences from the development stack](#differences-from-the-development-stack) below.

Six containers run by default, and one more per extra copy when `WEB_HUNTER_REPLICAS` is above 1:

| Container | Purpose | Reachable from |
|---|---|---|
| ascend-web-hunter-edge | Edge proxy and the only entry point. Spreads every request over the ascend-web-hunter copies and routes `/novnc/<host name>/` to the NoVNC desktop of that copy. | Host, on port 7021 |
| ascend-web-hunter | The service itself. REST API and MCP server. One container per `WEB_HUNTER_REPLICAS` (default 1), each with its short container ID as host name and no fixed container name. | Inside the stack only |
| searxng | Meta-search engine the service queries. | Inside the stack only |
| ngrok-ascend-web-hunter | Public tunnel to the NoVNC desktop for CAPTCHA solving. | Outbound only. Its agent API on port 4040 only from the network `web-hunter-edge` |
| redis | Session/cookie cache, so a solved Cloudflare challenge stays solved across requests. | Inside the stack only |
| floci | S3-compatible object store for crawl results, downloads and kept files. | Host, on `FLOCI_HOST_PORT` (default 4566) |

---

### Prerequisites

| Requirement | Detail |
|---|---|
| Docker Engine | 20.10 or newer, with the Compose plugin 2.6.0 or newer, the first that reads a secret from an environment variable |
| Redis | Bundled and starts automatically with the stack. Point at your own instead; see below. |
| Free RAM | Roughly 3.9 GiB free, on top of whatever the host already uses. See [Resource footprint](#resource-footprint) |
| CPU | 2 cores is enough. CPU contention costs scraping speed, not stability. |
| Free ports | 7021 for the edge proxy `ascend-web-hunter-edge`, which publishes the service, and `FLOCI_HOST_PORT` (default 4566) for the bundled object store, both on the host. Nothing else is published. Neither has a login, so keep both ports reachable only from trusted devices. |
| Ngrok account | Free tier, for the CAPTCHA-intervention tunnel |

Redis holds authentication cookies and Cloudflare clearance tokens between requests, so that a challenge solved once keeps working afterwards. Without it the service still runs, but every request starts from a cold session and `/ready` answers `not-ready` with the `redis` check reading `error`.

This bundle ships its own Redis as a container of its own, on by default, so the bundle stays self-contained without requiring you to run one yourself. `REDIS_URL` already defaults to this bundled instance, so nothing else needs setting: the plain quick-start command below is enough. Where Redis actually lives determines what `REDIS_URL` must be if you want something other than the bundled default:

| Redis location | REDIS_URL | Note |
|---|---|---|
| Bundled in this stack (default) | `redis://redis:6379/0` | The compose file's own default. Starts automatically with the stack, no flag needed. |
| On the Docker host | `redis://host.docker.internal:6379/0` | Works because the file declares `host.docker.internal:host-gateway`. Redis must listen on an address other than loopback, since the container arrives through the bridge gateway rather than through 127.0.0.1. The bundled Redis still starts by default; scale it to zero if you don't want it running unused: `docker compose up -d --scale redis=0`. |
| Another machine | `redis://<host>:6379/0` | Add a password to the URL if that Redis has one, with `/`, `@`, `:` and `%` percent-encoded. Scale the bundled Redis to zero as above if you don't want it running unused. |

The service needs Redis. Left empty in `.env`, `REDIS_URL` takes the compose default above, and an empty value that still reaches the service stops it at startup with `REDIS_URL is required, ascend-web-hunter needs Redis`. It also stops at startup, with `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`, on a value that does not start with the lowercase `redis://` or `rediss://`, a Unix socket (`unix://`) and an uppercase scheme included, a value that holds `redis+unix` anywhere, a URL with no host, such as `redis://` or `redis://:pw@/0`, port 0, a path other than empty, `/`, or `/` and 1 to 5 ASCII digits, a value redis-py cannot read or build its sync and asyncio connection pools and one unconnected connection from, an `@` after the host (a `%40` in the path or fragment included), a `%` in the host other than the zone of a bracketed IPv6 address such as `[fe80::1%25eth0]`, a user name, password, `client_name` or `ssl_password` that is no UTF-8, and a query key that is not on the written list below, that appears twice, or whose value its rule refuses. A `redis://` URL accepts only the query keys `socket_timeout`, `socket_connect_timeout`, `socket_keepalive`, `health_check_interval`, `max_connections`, `retry_on_timeout` and `client_name`. A `rediss://` URL accepts those and `ssl_cert_reqs`, `ssl_ca_certs`, `ssl_ca_path`, `ssl_certfile`, `ssl_keyfile`, `ssl_password` and `ssl_check_hostname`. Every other key is refused, among them `host`, `port`, `path`, `db`, `username`, `password`, `encoding`, `encoding_errors`, `protocol`, `timeout`, `retry_on_error` and `ssl_min_version`, and the TLS keys on a `redis://` URL. Put the database in the URL path. The value rules are in [docs/configuration.md](../docs/configuration.md). The refusal shows no password or user name, and the service never falls back to keeping sessions in memory. A password with `/` or another reserved character must be percent-encoded, `/` as `%2F`. The service reads no certificate file when the settings load, so a missing or unreadable `ssl_ca_certs`, `ssl_certfile` or `ssl_keyfile`, a wrong key password and a certificate the server does not match fail at the first TLS connection to Redis, which then counts as a Redis failure. The startup banner shows only the scheme, host and port of `REDIS_URL`. While Redis fails, a session status or establish answers 503 `storage_unavailable` and a page read goes on as if no session was stored.

---

### Quick start

Copy this whole directory to the host. It needs all nine files, including `searxng/settings.yml`, which SearXNG will not start without, `edge/Caddyfile`, which the edge proxy will not start without, `seccomp/chromium-sandbox.json`, which compose cannot create the ascend-web-hunter container without, the empty file `vnc/no-password`, which compose mounts as the VNC password while VNC_PASSWORD is empty, and the two files of `secret-defaults/`, which compose mounts as REDIS_URL, the object store keys and EXTRACTION_LLM_API_KEY while those are empty.

Updating an existing deployment that still has the old `docker-compose.yaml` from before this bundle was renamed to `compose.yaml`? Delete that old file after copying the new one. Compose prefers `compose.yaml` and silently ignores `docker-compose.yaml` when both are present, so a leftover copy is not read, and edits made to it do nothing.

Create the secrets file from the example.

```bash
cp .env.example .env
```

Fill in the values. SEARXNG_SECRET, NGROK_AUTHTOKEN, OBJECT_STORE_S3_ACCESS_KEY and OBJECT_STORE_S3_SECRET_KEY are required, OBJECT_STORE_S3_PUBLIC_ENDPOINT is required while downloads are on, and VNC_PASSWORD is optional. What each one has to satisfy:

| Variable | Must be |
|---|---|
| SEARXNG_SECRET | At least 32 characters, unique to this deployment, and not the literal `ultrasecretkey`, which SearXNG rejects. Nothing ever types this by hand. |
| VNC_PASSWORD | Optional. When set, 8 characters or fewer. The VNC protocol truncates anything longer, so only the first 8 count. The container refuses to start, and shows no part of the value, when it holds more than 1000 bytes, is only spaces, starts or ends with a space or a tab, starts with `#`, or holds a line break, `__SKIP__`, `__COMM__`, `__EMPTY__` or `__BEGIN_VIEWONLY__`. See [NoVNC and CAPTCHA solving](#novnc-and-captcha-solving). |
| NGROK_AUTHTOKEN | Your account token from [the ngrok dashboard](https://dashboard.ngrok.com/get-started/your-authtoken). |
| OBJECT_STORE_S3_ACCESS_KEY, OBJECT_STORE_S3_SECRET_KEY | Random values for the bundled Floci, which checks neither. An external store needs its own keys. |
| OBJECT_STORE_S3_PUBLIC_ENDPOINT | `http://<address the owner's browser reaches this host at>:4566`, for example `http://192.168.1.20:4566`. Download links are signed for this address, and the service refuses to start without it while downloads are on. |

Write a random value for each of the two store keys with this command, once per key.

```bash
openssl rand -hex 16
```

Start the stack.

```bash
docker compose up -d
```

SEARXNG_SECRET and NGROK_AUTHTOKEN are required. Compose refuses to start and names the missing variable if either is blank, so a typo fails immediately instead of producing a half-working stack. VNC_PASSWORD may stay empty, see [NoVNC and CAPTCHA solving](#novnc-and-captcha-solving).

---

### Verifying it works

Containers come up in order. SearXNG, Redis and Floci must report healthy before ascend-web-hunter is allowed to start, and ascend-web-hunter must report healthy before the edge proxy `ascend-web-hunter-edge` starts. That takes about 30 seconds from cold. Redis and Floci report healthy well before that.

Watch the status until every container is up and all but ngrok show healthy (ngrok has no healthcheck): `searxng`, `redis`, `floci`, `ascend-web-hunter-edge` and as many `ascend-web-hunter` copies as `WEB_HUNTER_REPLICAS` sets.

```bash
docker compose ps
```

Then ask the service itself. The readiness endpoint probes Redis and SearXNG and reports each one separately.

```bash
curl -s http://localhost:7021/ready
```

A healthy response has `"status": "ready"` and every check reading `ok`. Anything reading `error` names the dependency that is not working. The `advisory` section shows `object_store`, whether the bundled `floci` holds both download buckets. It reads `error` when downloads cannot store files, but it never makes the service not ready, because searches and reads still work. Its result is reused for 5 seconds, so a fix shows within that time. Redis showing `error` with the defaults untouched should not happen, since ascend-web-hunter waits for the bundled Redis to report healthy before it starts. It usually means REDIS_URL was overridden to point somewhere unreachable, see [Prerequisites](#prerequisites).

Run a real search to confirm the whole chain works end to end.

```bash
curl -s "http://localhost:7021/api/v1/web/search?query=test"
```

The interactive API documentation at [http://localhost:7021/docs](http://localhost:7021/docs) lists every endpoint, including the page-reading and session-management routes.

---

### Configuration

Three secrets live in `.env` and nothing else should, plus one optional connection override. Everything else is set directly in `compose.yaml`, because it is configuration rather than credentials and belongs in version control where changes are visible.

| Variable | Required | What it does |
|---|---|---|
| SEARXNG_SECRET | Yes | SearXNG session-signing key. Read by SearXNG from the environment, which is why `searxng/settings.yml` has no `secret_key` entry. Generate a fresh one per deployment. |
| VNC_PASSWORD | No | Password for the NoVNC desktop. Compose hands it to the container as the secret `vnc_password_from_env` with the source `environment: VNC_PASSWORD`, which needs Docker Compose 2.6.0 or newer, so it is not in the configured environment of the container and neither `docker inspect` nor a `docker compose exec` session shows it. Empty or unset, compose mounts the empty file `vnc/no-password` instead. At container start the password is written to a file on a memory-only file system (tmpfs) only the service user can open, then removed from the environment, so it is on no command line and in no other process. Empty or unset means x11vnc runs with `-nopw`, the desktop accepts any client, and the container logs a warning at boot. |
| NGROK_AUTHTOKEN | Yes | Authenticates the ngrok tunnel. |
| REDIS_URL | No | Where ascend-web-hunter's cookie/session cache lives. Defaults to the bundled Redis (`redis://redis:6379/0`). Override it to point at an external Redis instead. A value that does not start with the lowercase `redis://` or `rediss://`, that holds `redis+unix`, that has no host or port 0, whose path is not a database number, that redis-py cannot read or build a connection pool from, that holds an `@` after the host or a `%` in the host name, whose user name or password is no UTF-8, or that holds a query key outside the written list in [Prerequisites](#prerequisites) or a value its rule refuses, stops the service at startup. Percent-encode a `/` or another reserved character in the password. Certificate files are read at the first TLS connection, not at startup. Compose hands it to the container as a secret file, never as a variable, so no process of the container holds it in its environment, and mounts `secret-defaults/redis-url` while it is empty. |
| WEB_HUNTER_API_PORT | No | Service port of every ascend-web-hunter copy and of the API listener of the edge proxy. Code default `7021` applies when unset. |
| WEB_HUNTER_HOST_PORT | No | Host port of the edge proxy `ascend-web-hunter-edge`, the only published port of the service. Default `7021` applies when unset. |
| WEB_HUNTER_REPLICAS | No | Number of ascend-web-hunter copies behind the edge proxy. Each copy adds its own 2560M memory limit, see [Resource footprint](#resource-footprint), and several copies need `NOVNC_PUBLIC_URL`. Default `1` applies when unset. |
| FORWARDED_ALLOW_IPS | No | Addresses whose `X-Forwarded-For` header each copy trusts, so the rate limit counts the caller in front of the edge proxy and not the proxy. Compose default `*` applies when unset. No copy publishes a port, but a process on this host or another container of the stack that reaches a copy directly can send its own `X-Forwarded-For` and choose the address its rate limit counts under, a risk the owner accepted (ADR-021 D3). |
| WEB_HUNTER_EDGE_DNS_REFRESH_SECONDS | No | Seconds between two lookups of the copies by the edge proxy, so a new copy gets requests within that time. Default `5` applies when unset. |
| WEB_HUNTER_EDGE_TRY_DURATION_SECONDS | No | Seconds the edge proxy tries other copies for one request when a copy cannot be reached. Default `5` applies when unset. |
| WEB_HUNTER_EDGE_STREAM_TIMEOUT_SECONDS | No | Seconds after which the edge proxy closes a NoVNC WebSocket, on its `/novnc/<host name>/` routes and on its NoVNC listener. The time counts from when the WebSocket opened. Keep it above `NOVNC_TIMEOUT_SECONDS` (600) plus `NOVNC_FLOW_LEASE_GRACE_SECONDS` (30) whenever either of them changes, so a window opened when a flow starts outlives the flow. A tab opened earlier may be closed during a later flow and needs a reload. The API on port 7021 has no such limit. Default `900` applies when unset. |
| WEB_HUNTER_EDGE_READ_HEADER_TIMEOUT_SECONDS | No | Seconds the edge proxy waits for the request headers of one request before it closes the connection, so a slow client cannot hold a connection open by sending headers slowly. Default `10` applies when unset. |
| NGROK_DOMAIN | No | Optional fixed ngrok domain your ngrok account holds, host name only, no `https://`. Set, the tunnel starts on `https://<NGROK_DOMAIN>` and keeps that address across restarts. Empty keeps a random address that changes on every restart. |
| API_HOST | No | Bind address. Code default `0.0.0.0` applies when unset. |
| LOG_LEVEL | No | Logging level. Code default `INFO` applies when unset. |
| LOG_FORMAT | No | Log format, `json` or `color`. Code default `json` applies when unset. |
| WEB_HUNTER_RATE_LIMIT_DEFAULT | No | Flood-protection rate limit for REST routes and MCP tools. Code default `1200/minute` applies when unset. |
| READINESS_PROBE_TIMEOUT_SECONDS | No | Seconds each readiness probe may take. Code default `3` applies when unset. |
| STARTUP_PROBE_TIMEOUT_SECONDS | No | Seconds each startup banner check may take. Code default `2` applies when unset. |
| SECURITY_HSTS_MAX_AGE_SECONDS | No | Max age of the strict-transport-security header. Code default `63072000` applies when unset. |
| WEB_HUNTER_FETCH_MAX_REDIRECT_HOPS | No | Redirect hops the URI fetch guard follows. Code default `10` applies when unset. |
| WEB_HUNTER_MCP_ALLOWED_HOST_HEADERS | No | Host names the `/mcp` endpoint accepts in the `Host` header, filling `MCP_ALLOWED_HOST_HEADERS` of the container. Default `ascend-web-hunter,localhost,127.0.0.1` applies when unset. Set it when callers reach the service under another host name. |
| NOVNC_PUBLIC_URL | No | One base address shared by every ascend-web-hunter copy, with no user part, path, query or fragment: the edge proxy, `http://<this host>:7021`, or `https://<NGROK_DOMAIN>` from the internet. Several copies need it. Empty works with one copy only, through the ngrok tunnel's random address. |
| NOVNC_MAX_CONCURRENT_FLOWS | No | Maximum concurrent intervention windows per container. Code default `4` applies when unset. |
| NOVNC_DISPLAY_SIZE | No | Size of the screen the human sees in NoVNC as `<width>x<height>`, read by Xvfb and the service. Code default `1920x1080` applies when unset. |
| NOVNC_DISPLAY | No | X screen the NoVNC windows draw on and the remote viewer shows, a colon and a number, different from `AUTOMATIC_BROWSER_DISPLAY`. Default `:99` applies when unset. |
| AUTOMATIC_BROWSER_DISPLAY | No | X screen the automatic browser tiers draw on, which no viewer shows and no port reaches, a colon and a number, different from `NOVNC_DISPLAY`. Default `:98` applies when unset. The service refuses to start when both name the same screen or only one is set. |
| AUTOMATIC_BROWSER_DISPLAY_SIZE | No | Size of the automatic browser screen as `<width>x<height>`, read by Xvfb and the startup banner. Changing `NOVNC_DISPLAY_SIZE` does not change it. Code default `1920x1080` applies when unset. |
| NOVNC_WINDOW_WIDTH_PX | No | Width in pixels of each intervention window. Code default `1280` applies when unset. |
| NOVNC_WINDOW_HEIGHT_PX | No | Height in pixels of each intervention window. Code default `800` applies when unset. |
| NOVNC_WINDOW_CASCADE_OFFSET_PX | No | Cascade step in pixels between intervention windows. Code default `48` applies when unset. |
| NOVNC_FLOW_LEASE_GRACE_SECONDS | No | Teardown grace added on top of the flow timeout before a held flow is reclaimed. Code default `30.0` applies when unset. |
| NOVNC_FLOW_SWEEP_INTERVAL_SECONDS | No | Interval in seconds between lease-sweeper runs. Code default `30.0` applies when unset. |
| NOVNC_FLOW_CANCEL_GRACE_SECONDS | No | Bounds reclamation, shutdown and a window close. Code default `10.0` applies when unset. |
| NOVNC_BUSY_RETRY_AFTER_SECONDS | No | Short poll interval answered in the 409 Retry-After header. Code default `30` applies when unset. |
| CHALLENGE_DETECTION_MAX_BYTES | No | Prefix length scanned by the vendor, structure and phrase families. Code default `50000` applies when unset. |
| CHALLENGE_WALL_MAX_BYTES | No | Page size under which a 403, 429 or 503 body counts as small, and under which the word floor is computed. Code default `50000` applies when unset. |
| CHALLENGE_SCORE_THRESHOLD | No | Score at or above which a page is a wall. Code default `100` applies when unset. |
| CHALLENGE_RICH_CONTENT_WORDS | No | Extracted words at or above which the rich-content guard fires. Code default `150` applies when unset. |
| CHALLENGE_FORM_DOMINANCE_RATIO | No | Share of visible text inside forms at or above which form dominance fires. Code default `0.6` applies when unset. |
| CHALLENGE_MIN_WORDS_PER_KB | No | Extracted words per kilobyte of HTML under which thin text fires. Code default `2.0` applies when unset. |
| CHALLENGE_THIN_LINK_COUNT | No | Fewer anchors with href than this fires few links. Code default `5` applies when unset. |
| CHALLENGE_RICH_LINK_COUNT | No | At least this many anchors with href fires the many-links guard. Code default `20` applies when unset. |
| CHALLENGE_SHAPE_MAX_BYTES | No | Bounds the extraction the shape family uses. Code default `500000` applies when unset. |
| CHALLENGE_WEIGHT_DEFINITIVE_HEADER | No | Weight of the definitive_header signal. Code default `200` applies when unset. |
| CHALLENGE_WEIGHT_INTERSTITIAL_STRUCTURE | No | Weight of the interstitial_structure signal. Code default `80` applies when unset. |
| CHALLENGE_WEIGHT_VENDOR_SCRIPT | No | Weight of the vendor_script signal. Code default `60` applies when unset. |
| CHALLENGE_WEIGHT_VENDOR_PRESENCE | No | Weight of the vendor_presence signal. Code default `30` applies when unset. |
| CHALLENGE_WEIGHT_STATUS_EMPTY_BODY | No | Weight of the status_empty_body signal. Code default `200` applies when unset. |
| CHALLENGE_WEIGHT_STATUS_SMALL_BODY | No | Weight of the status_small_body signal. Code default `50` applies when unset. |
| CHALLENGE_WEIGHT_STATUS_LARGE_BODY | No | Weight of the status_large_body signal. Code default `20` applies when unset. |
| CHALLENGE_WEIGHT_CAPTCHA_INPUT | No | Weight of the captcha_input signal. Code default `50` applies when unset. |
| CHALLENGE_WEIGHT_CAPTCHA_ELEMENT | No | Weight of the captcha_element signal. Code default `40` applies when unset. |
| CHALLENGE_WEIGHT_FORM_DOMINANCE | No | Weight of the form_dominance signal. Code default `40` applies when unset. |
| CHALLENGE_WEIGHT_SCRIPT_ONLY_BODY | No | Weight of the script_only_body signal. Code default `40` applies when unset. |
| CHALLENGE_WEIGHT_THIN_TEXT | No | Weight of the thin_text signal. Code default `20` applies when unset. |
| CHALLENGE_WEIGHT_FEW_LINKS | No | Weight of the few_links signal. Code default `20` applies when unset. |
| CHALLENGE_WEIGHT_NO_ARTICLE | No | Weight of the no_article signal. Code default `20` applies when unset. |
| CHALLENGE_WEIGHT_RICH_CONTENT | No | Weight of the rich_content guard signal. Code default `-70` applies when unset. |
| CHALLENGE_WEIGHT_MANY_LINKS | No | Weight of the many_links guard signal. Code default `-20` applies when unset. |
| CHALLENGE_WEIGHT_SERVED_PAGE | No | Weight of the served_page guard signal. Code default `-30` applies when unset. |
| CHALLENGE_WEIGHT_PHRASE_TITLE | No | Weight of the phrase_title signal. Code default `60` applies when unset. |
| CHALLENGE_WEIGHT_PHRASE_BODY | No | Weight of the phrase_body signal. Code default `30` applies when unset. |
| BROWSER_SANDBOX_ENABLED | No | Run every Chromium with its sandbox, which keeps a page process away from the files of the container, `/run/secrets/` among them. The compose file gives the container the seccomp profile `seccomp/chromium-sandbox.json`, which the sandbox needs. While it is `true` and Chromium cannot start its sandbox, the service refuses to start with a message that names the setting. `false` turns the sandbox off and logs one warning at startup. Default `true` applies when unset. |
| CAMOUFOX_ENABLED | No | Route reads through the 4b-camoufox tier. Code default `true` applies when unset. |
| TIER_MEMORY_TTL_SECONDS | No | TTL in seconds for the per-domain tier memory. Code default `86400` applies when unset. |
| SESSION_REPLAY_MAX_ORIGINS_RESTORED_ALONE | No | Most origins whose IndexedDB a Chromium replay restores one at a time after a restore fails on the stored data. A stored session with more such origins replays without IndexedDB for that read and keeps it. Code default `8` applies when unset. |
| SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS | No | Most origins of other sites, such as the frame of a login provider, whose localStorage and IndexedDB a replay restores, counting each origin that holds either, those that hold an IndexedDB database or a localStorage key of login state first, each group in the order the stored session lists them. Every origin of the session's own site is always restored. The replay leaves out the rest whole and logs one warning with the count. The save of a NoVNC window that does not replace the login, such as a solved CAPTCHA, keeps at most this many of the origins its replay left out, and none when the stored login changed while the window was open. A save of a new login keeps none of them. Code default `16` applies when unset. |
| NETWORKIDLE_POLL_MS | No | Page-quiet poll interval in milliseconds for browser tiers. Code default `1000` applies when unset. |
| SCROLL_PAUSE_MS | No | Pause in milliseconds between two scroll steps. Code default `200` applies when unset. |
| EXTRACTION_SCHEMA_MAX_BYTES | No | Maximum size in bytes of the caller-supplied extraction schema. Code default `16384` applies when unset. |
| EXTRACTION_LLM_BASE_URL | No | Base URL of the OpenAI-compatible endpoint schema extraction calls. Empty turns the schema format off. |
| EXTRACTION_LLM_MODEL | No | Model name sent to the extraction endpoint. Empty until the operator names one. |
| EXTRACTION_LLM_API_KEY | No | API key for the extraction endpoint. Empty when unset. Compose hands it to the container as a secret file, never as a variable, and mounts the empty `secret-defaults/empty` while it is empty. |
| EXTRACTION_LLM_MAX_INPUT_CHARS | No | Characters of the cleaned page markup sent to the extraction endpoint before the cap cuts them. Code default `60000` applies when unset. |
| EXTRACTION_LLM_TIMEOUT_SECONDS | No | Timeout in seconds for one extraction model call. Code default `60` applies when unset. |
| RECIPE_TTL_SECONDS | No | TTL in seconds for a stored extraction recipe. Code default `604800` applies when unset. |
| RECIPE_SELECTOR_MAX_CHARS | No | Maximum characters of one stored CSS selector. Code default `512` applies when unset. |
| DOCUMENT_MAX_BYTES | No | Maximum bytes fetched for one routed PDF, image or audio file. Code default `52428800` applies when unset. |
| DOCUMENT_FETCH_TIMEOUT_SECONDS | No | Longest time one routed PDF, image or audio download may take, redirects included. A slower download is a failed download. Code default `300` applies when unset. |
| BROWSER_RESPONSE_MAX_BYTES | No | Maximum bytes the browser tunnel carries from a site on one connection. A connection above it is closed. Code default `52428800` applies when unset. |
| BROWSER_TUNNEL_CONNECT_TIMEOUT_SECONDS | No | Longest wait for a browser request head and for one connection of the browser tunnel. Code default `10.0` applies when unset. |
| BROWSER_TUNNEL_IDLE_TIMEOUT_SECONDS | No | Longest time a browser tunnel connection may carry no bytes in either direction. Code default `60.0` applies when unset. |
| BROWSER_TUNNEL_MAX_CONNECTIONS | No | Most connections the browser tunnel carries at once. A connection above it answers 503. Code default `256` applies when unset. |
| READ_RESPONSE_MAX_BYTES | No | Maximum bytes of one page answer the fast read tiers take, the compressed bytes and the inflated bytes alike. A larger answer ends that tier as a failure. Code default `52428800` applies when unset. |
| DOCLING_SERVE_URL | No | Base URL of the docling-serve document conversion service. Empty turns the PDF route off. Empty when unset, because this stack runs no docling-serve. |
| ASCEND_OCR_URL | No | Base URL of the ascend-ocr service. Empty turns the image route off. Empty when unset, because this stack runs no ascend-ocr. |
| OCR_ROUTE_TIMEOUT_SECONDS | No | Timeout in seconds polling one ascend-ocr job. Code default `300` applies when unset. |
| OCR_DELETE_DRAIN_SECONDS | No | Seconds shutdown waits for the background ascend-ocr job deletes before it cancels them. Code default `5` applies when unset. |
| AUDIO_SCRIBE_URL | No | Base URL of the ascend-audio-scribe service. Empty turns the audio route off. Empty when unset, because this stack runs no ascend-audio-scribe. |
| READ_CACHE_PURGE_RECONNECT_SECONDS | No | Wait in seconds between two connection attempts of the read cache purge subscriber. Code default `5` applies when unset. |
| FLOCI_HOST_PORT | No | Host port the bundled Floci object store publishes. Default `4566` applies when unset. |
| OBJECT_STORE_S3_ENDPOINT | No | Address of the S3-compatible store as the ascend-web-hunter container reaches it. Default `http://floci:4566`, the bundled Floci, applies when unset. |
| OBJECT_STORE_S3_PUBLIC_ENDPOINT | Yes, while downloads are on | The address ascend-ocr signs its result addresses with and download links are signed for, in the form `http://<address the owner's browser reaches this host at>:4566`. An OCR result on any other address is the routing error `result_failed`. The OCR download itself goes to the same path and query on `OBJECT_STORE_S3_ENDPOINT`, with the signed host and port in the `Host` header. Empty when unset, and the service refuses to start with it empty while `ASCEND_MODULES` holds `web-download`. |
| OBJECT_STORE_S3_ACCESS_KEY | Yes | Access key ID of the S3-compatible store. The bundled Floci checks no key, an external store needs its own. Empty when unset. Compose hands it to the container as a secret file, never as a variable, and mounts the empty `secret-defaults/empty` while it is empty. Every download link names this key ID in its `X-Amz-Credential` query parameter, as signature version 4 does. A key ID is an identifier, and the secret key never leaves the service. Do not set `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`, `AWS_SECURITY_TOKEN` or `AWS_CONTAINER_AUTHORIZATION_TOKEN` for the service: it refuses to start while one of them is in its environment. With both keys empty it uses the role-based credential chain of boto3. |
| OBJECT_STORE_S3_SECRET_KEY | Yes | Secret key of the S3-compatible store. The bundled Floci checks no key, an external store needs its own. Empty when unset. Compose hands it to the container as a secret file, never as a variable, and mounts the empty `secret-defaults/empty` while it is empty. |
| CRAWL_MAX_SEEDS | No | Most seeds in one crawl request. Code default `20` applies when unset. |
| CRAWL_MAX_PATTERNS | No | Most include patterns and most exclude patterns in one crawl request. Code default `50` applies when unset. |
| CRAWL_MAX_DEPTH | No | Largest `max_depth` a crawl request may ask for. Code default `5` applies when unset. |
| CRAWL_DEFAULT_DEPTH | No | `max_depth` when the request has none. Code default `2` applies when unset. |
| CRAWL_MAX_PAGES | No | Largest `page_budget` a crawl request may ask for. Code default `10000` applies when unset. |
| CRAWL_DEFAULT_PAGE_BUDGET | No | `page_budget` when the request has none. Code default `100` applies when unset. |
| CRAWL_RESULT_S3_BUCKET | No | Bucket of the crawl results. Code default `web-hunter-crawls` applies when unset. |
| CRAWL_RESULT_S3_PREFIX | No | Key prefix of the crawl results after the tenant prefix. Code default `crawl-results/` applies when unset. |
| CRAWL_JOB_RETENTION_SECONDS | No | Lifetime of job records, frontier keys and recrawl state, which expire in Redis at this time. Result objects expire through a bucket lifecycle rule set to this value rounded up to whole days, so within one day after it, and the store deletes them asynchronously. The rule needs a store that supports lifecycle rules and the `s3:GetLifecycleConfiguration` and `s3:PutLifecycleConfiguration` permissions on the bucket. Without them results do not expire, and a WARNING, the startup banner and the `crawl_result_expiry_rule_applied` gauge say so. Code default `604800` applies when unset. |
| CRAWL_DOMAIN_CONCURRENCY | No | Pages of one domain read at once, all instances together. Code default `2` applies when unset. |
| CRAWL_DEFAULT_DELAY_SECONDS | No | Least time between two fetches of one domain. Code default `1` applies when unset. |
| CRAWL_PROXY_URL | No | Customer proxy for crawl fetches only, in the same form as PROXY_URL. Empty turns it off. It may hold a user name and password, so compose hands it to the container as a secret file, never as a variable, and mounts the empty `secret-defaults/empty` while it is empty. |
| PROXY_URL | No | Optional outbound proxy for the fetch tiers, the browser tiers, routed documents and file downloads. It must be an `http://` or `https://` URL in lowercase with a host and a port and nothing after it, for example `http://user:pass@host:3128`, with every reserved character of the user name and password percent-encoded, `/` as `%2F`. Any other value, a socks proxy included, is refused when the settings load, with a message that names the setting and never the value. Empty turns it off. Compose hands it to the container as a secret file, never as a variable, and mounts the empty `secret-defaults/empty` while it is empty. A log line or an error names the proxy host only. |
| CRAWL_CLAIM_LEASE_SECONDS | No | Lifetime of a page claim, renewed while its worker reads the page. Code default `120` applies when unset. |
| CRAWL_CLAIM_MAX_EXPIRIES | No | Claim expiries after which a URL counts as failed. Code default `2` applies when unset. |
| CRAWL_WORKER_CONCURRENCY | No | Crawl worker tasks each instance starts. Code default `4` applies when unset. |
| CRAWL_WORKER_IDLE_SECONDS | No | Wait of a worker that found nothing to claim. Code default `1` applies when unset. |
| CRAWL_POLL_AFTER_SECONDS | No | The `poll_after_seconds` hint of a crawl submission. Code default `5` applies when unset. |
| CRAWL_SITEMAP_MAX_DOCUMENTS | No | Most sitemap files one instance fetches per job, over all its origins, sitemap indexes included. Code default `50` applies when unset. |
| CRAWL_SITEMAP_MAX_BYTES | No | Most bytes read from one sitemap file, before and after gzip inflation, a larger file is skipped. Code default `52428800` applies when unset. |
| CRAWL_ROBOTS_MAX_BYTES | No | Most bytes read from one robots.txt, at least the 500 KiB RFC 9309 requires, the rest of a larger file is ignored. Code default `512000` applies when unset. |
| CRAWL_ROBOTS_MAX_RULES | No | Most rule objects one robots.txt may expand to, counted as the rule sets of its user-agent lines times the rules of its other lines. A file above it disallows every page of its origin. Code default `1000000` applies when unset. |
| CRAWL_ROBOTS_CACHE_MAX_ORIGINS | No | Most parsed robots.txt files one instance keeps. The least recently used is evicted and fetched again when needed. Code default `256` applies when unset. |
| CRAWL_ROBOTS_CACHE_MAX_RULES | No | Most rule objects the parsed robots.txt files of one instance may hold together. The least recently used files are evicted until the total is back under it. A value below `CRAWL_ROBOTS_MAX_RULES` is refused at startup. Code default `2000000` applies when unset. |
| CRAWL_ROBOTS_SKIP_FACTOR | No | A job ends once its pages skipped for robots.txt reach `page_budget` times this number. Code default `10` applies when unset. |
| CRAWL_ROBOTS_TIMEOUT_SECONDS | No | Longest wait for one robots.txt. A file that takes longer counts as unreachable. Code default `30` applies when unset. |
| CRAWL_SITEMAP_TIMEOUT_SECONDS | No | Longest sitemap work of one page. Over it the work is logged and dropped and the page is still read. Refused at startup at or above `CRAWL_CLAIM_LEASE_SECONDS`. Code default `60` applies when unset. |
| CRAWL_MAX_DELAY_SECONDS | No | Largest `Crawl-delay` a robots.txt can ask for. A larger value is cut to this. Code default `60` applies when unset. |
| ASCEND_MODULES | No | Switched on modules. `web-download` turns the download and kept file tools and routes on, an empty value turns them off. Default `web-download` applies when unset. |
| DOWNLOAD_MAX_BYTES | No | Largest downloaded file in bytes, on the direct fetch and on the browser route. Code default `104857600` applies when unset. |
| DOWNLOAD_TIMEOUT_SECONDS | No | Wall clock of one download, all automated steps together. Code default `300` applies when unset. |
| DOWNLOAD_MAX_CONCURRENT | No | Downloads running at once. One more answers 503 `too_many_downloads`. Code default `2` applies when unset. |
| DOWNLOAD_BUSY_RETRY_AFTER_SECONDS | No | The `Retry-After` of a `too_many_downloads` refusal. Code default `10` applies when unset. |
| RATE_LIMIT_DOWNLOAD | No | Rate limit of `web_download_file` and `POST /api/v2/web/downloads`, one budget for both. Code default `60/minute` applies when unset. |
| DOWNLOAD_LIST_DEFAULT_LIMIT | No | Page size of the download and kept file lists when the call names no limit. Code default `20` applies when unset. |
| DOWNLOAD_LIST_MAX_LIMIT | No | Largest limit of the download and kept file lists. Code default `100` applies when unset. |
| DOWNLOAD_FILE_NAME_MAX_LENGTH | No | Longest file name in characters. A longer caller name is refused, a server name is cut. Code default `200` applies when unset. |
| DOWNLOAD_ZIP_MAX_ENTRIES | No | Most entries a downloaded zip may hold. A zip with more is refused unread. Code default `10000` applies when unset. |
| DOWNLOAD_ZIP_MAX_ENTRY_BYTES | No | Largest unpacked size in bytes one entry of a downloaded zip may declare. A zip with a larger entry is refused with `file_type_not_allowed`. While the scan is on, an entry that really unpacks to more, or to another size than it declares, is refused too. Code default `419430400` (400 MiB) applies when unset. |
| DOWNLOAD_ZIP_MAX_DIRECTORY_BYTES | No | Largest central directory of a downloaded zip in bytes. A zip with a larger one is refused unread. Code default `8388608` (8 MiB) applies when unset. |
| DOWNLOAD_WATCHDOG_INTERVAL_SECONDS | No | How often the size watchdog of the browser download step reads the partial file. Code default `0.5` applies when unset. |
| DOWNLOAD_BUDGET_COUNTER_EXPIRY_DAYS | No | Days after the start of its month that a monthly budget counter expires, at least 31. Code default `40` applies when unset. |
| DOWNLOAD_LINK_TTL_SECONDS | No | Lifetime of a signed download link in seconds, at most 86400. Code default `86400` applies when unset. |
| DOWNLOAD_TEMP_DIR | No | Folder under which the download streams land. The service works only in its own subfolder `ascend-web-hunter-downloads` of it and never writes or deletes anything else there. Empty means the system temp path. |
| DOWNLOAD_ALLOWED_FAMILIES | No | File families a download may store. Code default `pdf,image,archive,text,office` applies when unset. |
| DOWNLOAD_S3_BUCKET | No | Bucket of the temporary downloads and nothing else. Code default `web-hunter-downloads` applies when unset. |
| DOWNLOAD_KEPT_S3_BUCKET | No | Bucket of the kept files and nothing else, never the same as `DOWNLOAD_S3_BUCKET`. Code default `web-hunter-files` applies when unset. |
| DOWNLOAD_SCAN_MODE | No | Malware scan of new downloads: `off`, or `clamav` with a clamd you run elsewhere, set up as [Using an external clamd](#using-an-external-clamd) says. Set to `off` in `.env.example`, because this bundle runs no clamav service. |
| CLAMAV_HOST | No | Host of clamd, read only while `DOWNLOAD_SCAN_MODE` is `clamav`. Code default `clamav` applies when unset. |
| CLAMAV_PORT | No | Port of clamd, read only while `DOWNLOAD_SCAN_MODE` is `clamav`. Code default `3310` applies when unset. |
| CLAMAV_TIMEOUT_SECONDS | No | Longest time one clamd scan may take. Code default `60` applies when unset. |
| DOWNLOAD_MONTHLY_BUDGET_BYTES | No | Bytes one tenant may store through downloads in one calendar month. Code default `10000000000` applies when unset. |
| DOWNLOAD_MONTHLY_TOTAL_BUDGET_BYTES | No | Bytes all tenants together may store through downloads in one calendar month. Code default `50000000000` applies when unset. |
| DOWNLOAD_KEPT_MAX_BYTES | No | Most bytes one tenant may keep as kept files. A keep above it is refused with `download_budget_exceeded` until kept files are deleted. Code default `10000000000` applies when unset. |
| DOWNLOAD_BUDGET_TIME_ZONE | No | Time zone of the month boundary of the download budget. Code default `Europe/Warsaw` applies when unset. |
| DOWNLOAD_RETENTION_SECONDS | No | How long after its last download a downloaded file is deleted, at most 86400. Code default `86400` applies when unset. |
| DOWNLOAD_RETENTION_SWEEP_SECONDS | No | Interval of the download retention sweep. Code default `900` applies when unset. |
| DOWNLOAD_EXPIRY_RULE_DAYS | No | Days after its last write that the bucket lifecycle rule deletes an object of `DOWNLOAD_S3_BUCKET`, at least 2. Code default `2` applies when unset. |
| DOWNLOAD_STORE_LOCK_SECONDS | No | Lease in seconds of the lock that lets one download at a time find and store one new file, and the longest wait for it, above `CLAMAV_TIMEOUT_SECONDS` while scanning is on. Code default `300` applies when unset. |

The full list of tunable settings, timeouts, extraction thresholds, circuit-breaker values and so on, lives in [../docs/configuration.md](../docs/configuration.md). Every one of them can be added to the `environment:` block of the ascend-web-hunter service.

---

### NoVNC and CAPTCHA solving

When the extraction chain hits a CAPTCHA it cannot clear on its own, it escalates to a real browser running inside the container on a virtual X server, and returns HTTP 428 to the caller. You then open that browser in your own browser, through the ngrok tunnel, solve the CAPTCHA by hand, and the cookies are captured and reused.

The desktop you open shows only these intervention windows. The automatic browsers of the extraction chain draw on a second virtual screen inside the container, which no viewer shows and no port reaches, so they cannot cover your window or take the keys you type.

The window's browser opens no address of the container itself: the image's Chromium policy blocks `file://`, `chrome://`, `view-source:` and `devtools://` addresses, DevTools, printing and the file dialog, and every browser starts without the service's secrets in its environment. A new tab shows the blocked page, so type the site address in it. The desktop has no menu and no key that starts a program: a click on the empty desktop does nothing, and a window moves by its title bar or with Alt and a drag.

The ngrok tunnel points at the NoVNC listener of the edge proxy `ascend-web-hunter-edge`, port 7900 inside the stack, which carries only NoVNC and never the API. Port 7021 of the host serves the same NoVNC routes under `/novnc/<host name>/`, behind the same VNC password. Each copy has its own desktop, and the 428 answer names the address of the copy that holds the window:

- One copy and `NOVNC_PUBLIC_URL` empty: the answer carries the tunnel address, and the tunnel reaches the one copy.
- Several copies: set `NOVNC_PUBLIC_URL`. With `http://<this host>:7021` the address works from the trusted network. With `NGROK_DOMAIN` set to a domain your ngrok account holds and `NOVNC_PUBLIC_URL=https://<that domain>`, the tunnel keeps that fixed address across restarts and every copy is reachable from the internet. Without `NOVNC_PUBLIC_URL` the tunnel's root address reaches a copy chosen at random, often not the one that holds the window.

Find the current tunnel address. While `NGROK_DOMAIN` is empty, ngrok generates a new one every time the container restarts. The ngrok agent API on port 4040 answers only on the network `web-hunter-edge`, so ask it from inside an ascend-web-hunter copy, which reads the same address itself:

```bash
docker compose exec ascend-web-hunter curl -s http://ngrok-ascend-web-hunter:4040/api/tunnels
```

Opening that address prompts for the VNC password from `.env` when VNC_PASSWORD is set. When it is empty, the desktop opens with no password and the container logs a warning at boot.

Two things to understand about this. The tunnel is a public internet address for as long as the container runs, and port 7021 of the host serves the same desktops. Without a password, anyone who reaches that address can control the browser, including any login a human is part way through, so a deployment reachable beyond a trusted network should set one. With a password, the VNC protocol truncates it at 8 characters, so anything longer is silently cut and the extra characters do nothing. If you do not need interactive CAPTCHA solving, the safest configuration is to not run the tunnel at all.

```bash
docker compose up -d --scale ngrok-ascend-web-hunter=0
```

---

### What does not work here, and why

Telemetry. In the full platform this service exports traces over OTLP to an OpenTelemetry collector, which feeds Tempo for traces and Grafana for viewing. None of that is in this stack, so the three `OTEL_` variables are not set here.

This is not a degraded mode. The service reads `OTEL_EXPORTER_OTLP_ENDPOINT` once at startup and, finding it unset, never initialises OpenTelemetry at all. Nothing retries, nothing logs errors, nothing waits. The application is fully functional without it.

To get traces back you would need a collector accepting OTLP over gRPC on port 4317, plus somewhere to store and view what it collects. The working configuration for all of that is in the repository root: the `otel-collector`, `tempo` and `grafana` services in `compose.yaml`, with their config files under `infra/observability/`. Add them here, then set `OTEL_EXPORTER_OTLP_ENDPOINT` and `OTEL_SERVICE_NAME` on the ascend-web-hunter service. The service version on every span comes from the installed package, so no `OTEL_RESOURCE_ATTRIBUTES` is needed for it.

Metrics are a separate matter. The service exposes Prometheus metrics on its own HTTP port regardless of whether OpenTelemetry is configured. Port 7021 of the host goes through the edge proxy, so a Prometheus outside the stack reads one copy per scrape. With several copies, scrape each copy on its own from inside the stack network, with DNS service discovery on the name `ascend-web-hunter` and port 7021, as the development stack does.

---

### Resource footprint

Every container has a hard memory and CPU ceiling. Without one, a single hostile page can drive Chromium's memory up until the kernel starts killing processes, and the kernel does not necessarily kill the container that caused it. It might kill Redis, or the SSH daemon. With a ceiling the damage is confined to the offending container, which then restarts on its own.

The shipped numbers are sized for an 8 GiB host that is already running other things, which is the case this bundle was written for.

| Container | CPU limit | Memory limit | CPU reserved | Memory reserved |
|---|---|---|---|---|
| ascend-web-hunter (each copy) | 1.5 | 2560M | 0.25 | 512M |
| ascend-web-hunter-edge | 0.25 | 160M | 0.05 | 32M |
| searxng | 0.5 | 384M | 0.1 | 128M |
| ngrok-ascend-web-hunter | 0.25 | 96M | 0.05 | 32M |
| redis | 0.25 | 256M | 0.05 | 64M |
| floci | 1.0 | 512M | 0.25 | 256M |

The floci ceiling comes from a measurement of 2026-11-16 on Floci 2.4.0 with this file's hardening. The idle container used 35 MB. Two parallel uploads of 100 MiB, the `DOWNLOAD_MAX_BYTES` default, peaked at 482 MiB (cgroup `memory.peak`). A 256M limit was killed for out of memory twice, and the 512M limit with 1 CPU survived six parallel uploads of 100 MiB. Parallel uploads are the number of copies times `DOWNLOAD_MAX_CONCURRENT` (default 2), so more than 3 copies at the default exceed what was measured.

The edge proxy ceiling comes from a measurement of 2026-11-21 in the development stack: after the one copy and two copy checks its cgroup `memory.peak` read 77.0 MiB against the 128M it then had, and the ceiling is 160M.

Memory ceilings total 3968M, 3.9 GiB, with one copy, with the bundled Redis running as it does by default. Scale Redis to zero to use an external instance instead and the ceiling drops to 3712M, 3.6 GiB. Reservations, which is what the stack actually holds at rest, total 1024M, 1.0 GiB, and 0.75 CPU with the bundled Redis running, or 960M, 0.9 GiB, and 0.7 CPU with it scaled to zero.

Each extra copy of `WEB_HUNTER_REPLICAS` adds the ascend-web-hunter ceiling again, 2560M and 1.5 CPU, and 512M and 0.25 CPU of reservations. Two copies bring the memory ceilings to 6528M, 6.4 GiB (3968M plus 2560M), and the reservations to 1536M, 1.5 GiB, and 1.0 CPU, which no longer fits the 8 GiB example host below. Run several copies only on a host with that much memory free, or lower the ceiling of each copy together with its `shm_size`. Redis's own 256M ceiling is sized against its measured 46 MiB peak elsewhere on the platform (`docs/architecture/memory-budget.md`), with headroom for session growth.

Do the arithmetic before deploying. Take the host's total RAM, subtract what it already uses, and the remainder must exceed 3.9 GiB, the stack's default footprint with one copy, with something left over for page cache. Scaling the bundled Redis to zero to use an external instance instead brings that down to 3.6 GiB. On an 8 GiB host already using 2.3 GiB, that leaves 5.7 GiB free, the stack can claim at most 3.9 GiB of it, and about 1.8 GiB stays spare. On a 4 GiB host these numbers do not fit and the stack will start killing containers under load.

Two things interact and are easy to miss.

Shared memory counts against the limit. The ascend-web-hunter container gets a 1 GB `/dev/shm` because Chromium crashes on Docker's 64 MB default. Those pages are charged to the container's memory cgroup, so of its 2560M ceiling, up to 1 GB can be shared memory. Raise `shm_size` and you must raise the memory limit with it, or you have quietly halved the working set.

CPU limits above the core count are meaningless. On a 2-core host a container cannot exceed 2.0 no matter what the file says. The numbers above assume 2 cores. On a larger machine you can raise them, but CPU is the benign constraint: contention makes scraping slower, it does not kill anything.

To scale up on a bigger host, raise ascend-web-hunter first, since that is where Chromium runs, and raise `shm_size` alongside it.

---

### Logs

Container logs are capped at 10 MB per file with 3 files kept, so 30 MB per container and 180 MB for the six containers that run by default, permanently. Each extra ascend-web-hunter copy of `WEB_HUNTER_REPLICAS` adds 30 MB, so two copies take 210 MB. Docker rotates at the size limit and deletes the oldest file, with no maintenance needed.

Read them the usual way. The service name covers every copy, and each line starts with the container name of its copy.

```bash
docker compose logs -f ascend-web-hunter
```

The edge proxy writes its own start and error lines, and one access line per request on its NoVNC listener, the ngrok target, with the address ngrok saw in `X-Forwarded-For`. Requests on port 7021 get no access line.

```bash
docker compose logs -f ascend-web-hunter-edge
```

There is no log aggregation in this stack. The Loki and Grafana setup used in development is part of the platform's observability stack, covered under [What does not work here, and why](#what-does-not-work-here-and-why).

---

### Upgrading

Images are pinned to exact versions rather than `latest`, so a restart never silently changes what is running and you can always roll back to a version you know worked.

This bundle pins `lukk17/ascend-ai-ascend-web-hunter:v0.0.16`. Until that tag is published, `docker compose pull` and `docker compose up` stop with an image not found error. That is on purpose: the older `v0.0.15` image ignores `VNC_PASSWORD_FILE`, so with this compose file it would run the NoVNC desktop with no password even with VNC_PASSWORD set. Do not move the tag below `v0.0.16`.

To move to a newer ascend-web-hunter build, change the `image:` tag on the ascend-web-hunter service, then pull and recreate.

```bash
docker compose pull ascend-web-hunter
```

```bash
docker compose up -d ascend-web-hunter
```

Published tags are listed at [hub.docker.com/r/lukk17/ascend-ai-ascend-web-hunter/tags](https://hub.docker.com/r/lukk17/ascend-ai-ascend-web-hunter/tags). The same images are published to `ghcr.io/lukk17/ascend-ai-ascend-web-hunter` if you prefer GitHub's registry. Both are public and neither needs a login to pull.

Upstream images, SearXNG, the bundled Redis and the bundled Floci, are pinned too. SearXNG ships a new build most days and its search engines break as the sites they scrape change, so it is worth bumping every few months even when nothing appears wrong.

The stored objects live in the named volume `flocidata`. `docker compose down` keeps it, so crawl results, downloads and kept files survive. `docker compose down -v` deletes it and with it every stored object.

---

### Using an external S3 store

The bundled Floci is the default store. To use another S3-compatible store instead, set `OBJECT_STORE_S3_ENDPOINT` to its address as the container reaches it, `OBJECT_STORE_S3_PUBLIC_ENDPOINT` to its address as the owner's browser reaches it, and `OBJECT_STORE_S3_ACCESS_KEY` and `OBJECT_STORE_S3_SECRET_KEY` to its keys in `.env`. Then start the stack with the bundled store scaled to zero.

```bash
docker compose up -d --scale floci=0
```

---

### Using an external clamd

This bundle runs no clamav service. To scan new downloads with a clamd you run elsewhere, set `DOWNLOAD_SCAN_MODE=clamav`, `CLAMAV_HOST` and `CLAMAV_PORT` in `.env`, and add these three lines to the `clamd.conf` of that clamd.

```text
AlertExceedsMax yes
AlertEncrypted yes
AlertEncryptedArchive yes
```

Without them clamd answers that a file is clean when it stopped scanning at one of its size limits, or could not open the file because it is encrypted. With them clamd reports such a file, and the service refuses it with `malware_detected` and stores nothing. The development stack's `clamav` service sets the same three lines in the `clamd.conf` it mounts from the config `clamd-conf` of `compose.ascend-web-hunter.yaml`. Keep `StreamMaxLength` of that clamd at least `DOWNLOAD_MAX_BYTES` and `MaxFileSize` at least `DOWNLOAD_ZIP_MAX_ENTRY_BYTES`, and leave `MaxScanSize` at its default of 400M.

The three alert lines do not cover one case: clamd does not alert when it cuts an archive member at `MaxFileSize`. It scans only the first `MaxFileSize` bytes of that member, ignores the rest and answers `OK`. This was measured on `clamav/clamav:1.5.4` with a 150 MiB member and `MaxFileSize` at 100 MiB. The service covers zips itself: it refuses a zip with an entry that declares more than `DOWNLOAD_ZIP_MAX_ENTRY_BYTES` before the scan, and with the scan on it unpacks every zip entry to check its real size. It does not unpack other archive formats, such as tar, gzip or 7z. A member of those above `MaxFileSize` is scanned only in part, and only the `MaxScanSize` alert can still report it: with the defaults `MaxFileSize` equals `MaxScanSize` (400 MiB), so such a member also passes `MaxScanSize`, and clamd answers `Heuristics.Limits.Exceeded.MaxScanSize FOUND`, which the service refuses with `malware_detected` (measured on 2026-11-17 with a tar of 449 MiB inside a zip). Keep `MaxFileSize` at least `DOWNLOAD_ZIP_MAX_ENTRY_BYTES` and do not raise `MaxScanSize` above `MaxFileSize`.

---

### Security notes

The service has no authentication. Anything that can reach port 7021 can make it fetch arbitrary URLs, and port 7021 also serves the NoVNC desktop of every copy under `/novnc/<host name>/`, behind the VNC password when one is set. That is fine on a trusted network and not fine on an untrusted one. If the host is exposed beyond your own network, put it behind a reverse proxy with authentication rather than publishing the port directly.

SearXNG publishes no ports at all here. It is reachable only from inside the stack.

Floci 2.4.0 checks no credential and no signature. Whoever reaches `FLOCI_HOST_PORT` reads, writes and deletes every stored object without a link. Keep that port reachable only from trusted devices, like port 7021.

The floci container drops every Linux capability except the four its entrypoint needs to hand the volume to its own user and switch to it (`CHOWN`, `SETGID`, `SETUID`, `SYS_CHROOT`), and runs with `no-new-privileges`. Floci itself then runs as the unprivileged user with UID 1001.

The ascend-web-hunter-edge container drops every Linux capability except `NET_BIND_SERVICE`, which the official Caddy binary carries as a file capability and needs to start at all, runs with `no-new-privileges`, a read-only root file system and at most 64 processes, and writes only to two in-memory folders. It reads request headers for at most `WEB_HUNTER_EDGE_READ_HEADER_TIMEOUT_SECONDS` (default 10) and takes at most 16 KiB of them, Caddy's own limit, and it closes a NoVNC WebSocket after `WEB_HUNTER_EDGE_STREAM_TIMEOUT_SECONDS`. Its NoVNC listener, the ngrok target, carries no route to the API or the metrics and logs every request. It sits on its own network, `web-hunter-edge`, which only the ascend-web-hunter copies (beside their other network) and ngrok join, so its `/novnc/<host name>/` route reaches port 7900 of a copy and nothing else. Its name lookups never leave Docker: a name that is no container on that network gets no answer and the route answers 502, so a name the host's DNS or the local network knows cannot be reached through it. A request that already passed the edge proxy once answers 404, so the route cannot loop through the proxy itself.

The ngrok container is on the network `web-hunter-edge` only. Its agent API on port 4040 can open a public tunnel to any address, so only the copies, which read the tunnel address from it, and the edge proxy reach it. Redis, SearXNG and Floci do not. ngrok still reaches the internet through that network.

The NoVNC desktop has no password unless VNC_PASSWORD is set, and the ngrok tunnel puts it on the internet. See [NoVNC and CAPTCHA solving](#novnc-and-captcha-solving).

REDIS_URL, OBJECT_STORE_S3_ACCESS_KEY, OBJECT_STORE_S3_SECRET_KEY, EXTRACTION_LLM_API_KEY, PROXY_URL, CRAWL_PROXY_URL and VNC_PASSWORD reach the container as compose secret files under `/run/secrets/`, which needs Docker Compose 2.6.0 or newer. The container sees only `REDIS_URL_FILE`, `OBJECT_STORE_S3_ACCESS_KEY_FILE`, `OBJECT_STORE_S3_SECRET_KEY_FILE`, `EXTRACTION_LLM_API_KEY_FILE`, `PROXY_URL_FILE`, `CRAWL_PROXY_URL_FILE` and `VNC_PASSWORD_FILE`, so neither `docker inspect` nor the service, its browser drivers and its browsers hold a secret in their environment. A secret file must be a regular file of at most 65536 bytes. The browser of a NoVNC window installs no extension: its managed policy sets `ExtensionInstallBlocklist` to `*`, blocks `chrome-untrusted://` pages and turns the guest profile and a new person off. x11vnc runs with `-safer -nocmds`, so no program on the NoVNC screen can steer it. Every NoVNC window of a container shares that one screen, so a person helping in one window sees the others.

The ascend-web-hunter container runs as the unprivileged user `webhunter` (UID 10001) and adds no Linux capability. Every Chromium runs with its own sandbox, so a process that runs a web page cannot open the secret files under `/run/secrets/`. The sandbox creates user namespaces, which Docker's default seccomp profile refuses, so the container runs with `seccomp/chromium-sandbox.json`, Docker's default profile plus the calls `clone` and `unshare`. The main process of each browser runs outside the sandbox as the same user `webhunter`, so a page that also breaks out of the sandbox can still read the secret files. An Ubuntu host needs no change: its AppArmor restriction of user namespaces (`kernel.apparmor_restrict_unprivileged_userns`) does not reach a container under Docker's default AppArmor profile, measured on Ubuntu 24.04 and 26.04. It does reach a container started with `apparmor=unconfined`, so do not add that option. If the host does not let unprivileged users create user namespaces, the service refuses to start with a message that names BROWSER_SANDBOX_ENABLED. Allow them on the host, or set BROWSER_SANDBOX_ENABLED to `false`, which leaves the container boundary as the only isolation around the web content.

---

### Differences from the development stack

The equivalent file in the repository root is `compose.ascend-web-hunter.yaml`. Everything below is a deliberate difference, not drift. Anything not on this list should be identical in both files.

| Topic | Development stack | This file |
|---|---|---|
| ascend-web-hunter image | Built from source with `build:` | Pulled, pinned to a published version tag |
| Published address of port 7021 | `127.0.0.1` only, on the edge proxy `ascend-web-hunter-edge` | Every interface, on the edge proxy `ascend-web-hunter-edge` |
| Caddyfile of the edge proxy | Mounted from `./infra/web-hunter-edge/Caddyfile` | Mounted from `./edge/Caddyfile`, a byte-identical copy |
| Seccomp profile of ascend-web-hunter | `./infra/web-hunter-seccomp/chromium-sandbox.json` | `./seccomp/chromium-sandbox.json`, a byte-identical copy |
| Empty password file of the `vnc_password` secret | `./infra/web-hunter-vnc/no-password` | `./vnc/no-password`, a byte-identical copy |
| Empty default file of the key secrets | `./infra/web-hunter-secret-defaults/empty`, for EXTRACTION_LLM_API_KEY, PROXY_URL and CRAWL_PROXY_URL | `./secret-defaults/empty`, a byte-identical copy, for EXTRACTION_LLM_API_KEY, PROXY_URL, CRAWL_PROXY_URL and both object store keys |
| Default file of the `redis_url` secret | `./infra/web-hunter-secret-defaults/redis-url`, holding `redis://host.docker.internal:6379/0` | `./secret-defaults/redis-url`, holding `redis://redis:6379/0` |
| Secret sources of EXTRACTION_LLM_API_KEY | Eight secrets, so the file holds EXTRACTION_LLM_API_KEY, else MINIMAX_API_KEY while EXTRACTION_LLM_BASE_URL is unset, else nothing | Two secrets, EXTRACTION_LLM_API_KEY or nothing |
| Default files of the object store key secrets | `./infra/web-hunter-secret-defaults/floci-access-key` and `floci-secret-key`, the local Floci keys `admin` and `password` | The empty `./secret-defaults/empty` |
| SearXNG port 9020 | Published on 127.0.0.1 through `SEARXNG_HOST_PORT` so the service can run natively against it | Not published |
| OTEL variables | Service name and version set. The endpoint is empty by default, so the file alone exports nothing, and the main stack sets it to the platform collector through `compose.ascend-web-hunter.platform.yaml` | Absent |
| NGROK_AUTHTOKEN | Optional | Required |
| host.docker.internal | Declared, though Docker Desktop would provide it anyway | Declared, and required, because Docker Engine on Linux does not provide it |
| Resource limits | Sized for a development workstation: ascend-web-hunter 4G, searxng 512M, ngrok-ascend-web-hunter 128M limit and 64M reserved | Sized for an 8 GiB host with other workloads on it: ascend-web-hunter 2560M, searxng 384M, ngrok-ascend-web-hunter 96M limit and 32M reserved |
| shm_size | 2gb | 1gb, to fit inside the smaller memory ceiling |
| REDIS_URL default | `redis://host.docker.internal:6379/0`, the development machine's own external-prerequisite Redis | `redis://redis:6379/0`, the bundled Redis below, since this bundle is meant to be self-contained |
| redis service activation | Gated behind the `redis` Compose profile: off by default, since this host already runs its own Redis as an external prerequisite and a second instance would split session data | Runs unconditionally: this bundle has no external Redis to fall back to, so it must always be present for the bundle to stay self-contained |
| ascend-web-hunter `depends_on` redis | Absent. Compose refuses to resolve a `depends_on` that crosses a profile boundary, so a profiled `redis` cannot be a dependency here | Present, `condition: service_healthy`, now that the profile boundary is gone. Costs no measurable startup time, since Redis's health arrives well before searxng's |
| redis service `container_name` | `ascend-scrapper-redis`, to avoid colliding with the development machine's own pre-existing `redis` container | `redis`, matching the other services that have a fixed name; no such collision exists on this bundle's target host |
| redis service volume | None. The profile is meant for occasional local testing of this bundle, and the development machine's own Redis already persists its own data | `redisdata`, since a lost session here means a human re-solving every Cloudflare challenge by hand |
| EXTRACTION_LLM_BASE_URL, EXTRACTION_LLM_MODEL, EXTRACTION_LLM_API_KEY | Schema extraction on by default: `https://api.minimax.io/v1` and `MiniMax-M2.7` apply when unset, and `EXTRACTION_LLM_API_KEY` falls back to `MINIMAX_API_KEY` when it is unset or empty, only while `EXTRACTION_LLM_BASE_URL` is unset, so a custom endpoint never gets the MiniMax key | Schema extraction off by default: all three are empty until the operator sets them in `.env`, with no fallback to `MINIMAX_API_KEY` |
| DOCLING_SERVE_URL, ASCEND_OCR_URL, AUDIO_SCRIBE_URL | `http://docling-serve:5001`, `http://ascend-ocr:7022` and `http://ascend-audio-scribe:7017` apply when unset, the containers of the main stack | Empty by default, which turns the PDF, image and audio routes off, because this stack runs none of those services. Set them in `.env` to reach those services on another machine |
| OBJECT_STORE_S3_PUBLIC_ENDPOINT | `http://localhost:4566` applies when unset, the address ascend-ocr signs with and download links are signed for in the development stack | Required while downloads are on. Empty when unset, and the service refuses to start with it empty while downloads are on |
| OBJECT_STORE_S3_ACCESS_KEY, OBJECT_STORE_S3_SECRET_KEY | The local Floci keys `admin` and `password` apply when unset | Required. No default applies. The bundled Floci checks neither, an external store needs its own keys |
| Object store | The local-dev Floci on the host, outside this repository | The bundled `floci` service with the volume `flocidata` |
| OBJECT_STORE_S3_ENDPOINT default | The local-dev Floci on the host, reached through the name `host.docker.internal` on port 4566 | `http://floci:4566`, the bundled Floci |
| ASCEND_MODULES | Filled from `COMPOSE_PROFILES`, so downloads run when it holds `web-download` | `web-download` by default, because this bundle has no profiles. An empty value turns downloads off |
| clamav service | Present under the `clamav` profile, for `DOWNLOAD_SCAN_MODE=clamav` | Absent, because the bundle is sized for a small host. `DOWNLOAD_SCAN_MODE` is `off`, and `CLAMAV_HOST` and `CLAMAV_PORT` can point at a clamd elsewhere |
| ALLOWED_PRIVATE_HOSTS | Passed from `WEB_HUNTER_ALLOWED_PRIVATE_HOSTS`, empty by default and set only by the start command of an end-to-end sweep | Absent. The bundle passes no allow list to the service |
| MCP_ALLOWED_HOST_HEADERS | Passed from `WEB_HUNTER_MCP_ALLOWED_HOST_HEADERS`, `ascend-web-hunter,localhost,127.0.0.1` by default, which fills `MCP_ALLOWED_HOST_HEADERS` of the container. Set it when callers reach the service under another host name | Same. Override it in the bundle `.env` when the machine's own host name must reach `/mcp` |

---

### Keeping this directory in sync

`searxng/settings.yml` here is a copy of `infra/searxng/settings.yml` in the repository root, kept byte-identical on purpose so that a diff is the whole check.

```bash
diff searxng/settings.yml ../../../infra/searxng/settings.yml
```

`edge/Caddyfile` here is a copy of `infra/web-hunter-edge/Caddyfile` in the repository root, kept byte-identical the same way.

```bash
diff edge/Caddyfile ../../../infra/web-hunter-edge/Caddyfile
```

`vnc/no-password` here is a copy of `infra/web-hunter-vnc/no-password` in the repository root, an empty file kept byte-identical the same way.

```bash
diff vnc/no-password ../../../infra/web-hunter-vnc/no-password
```

`secret-defaults/empty` here is a copy of `infra/web-hunter-secret-defaults/empty` in the repository root, an empty file kept byte-identical the same way. `secret-defaults/redis-url` differs from its root counterpart on purpose, see [Differences from the development stack](#differences-from-the-development-stack).

```bash
diff secret-defaults/empty ../../../infra/web-hunter-secret-defaults/empty
```

`seccomp/chromium-sandbox.json` here is a copy of `infra/web-hunter-seccomp/chromium-sandbox.json` in the repository root, kept byte-identical the same way.

```bash
diff seccomp/chromium-sandbox.json ../../../infra/web-hunter-seccomp/chromium-sandbox.json
```

Each command printing nothing means that pair matches. When you change one file of a pair, change the other in the same commit.

The same applies to environment variables. Adding one to the scrapper stack means adding it to `.env.example` here as well as the one in the repository root, and to the table under [Configuration](#configuration).

---

### Related documentation

- [ascend-web-hunter README](../README.md), what the service does and how it is built
- [Configuration reference](../docs/configuration.md), every setting the service accepts
- [Running locally](../docs/running.md), development without containers
- [Platform deployment guide](../../../docs/DEPLOYMENT.md), the full AscendAI stack
