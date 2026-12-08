# Configuration

Every settings field is bound through [pydantic-settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/)
against environment variables and `.env`. The source of truth is
[src/config/config.py](../src/config/config.py); this table is for quick lookup.

---

### API and server

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `API_PORT` | `7021` | Service port. Compose passes `WEB_HUNTER_API_PORT`, which in the development stack also sets the API listener of the edge proxy `ascend-web-hunter-edge` |
| `WEB_HUNTER_HOST_PORT` | `7021` | Host port of the service: of the edge proxy `ascend-web-hunter-edge` in the development stack, and of the one service container in the standalone bundle, which runs no edge proxy. Added by `add-ascend-python-common`. |
| `WEB_HUNTER_REPLICAS` | `1` | Number of ascend-web-hunter copies behind the edge proxy, read by the development compose file as `deploy.replicas`. Each copy adds its own memory limit, and several copies need `NOVNC_PUBLIC_URL`. The standalone bundle runs one container and has no such setting (owner order of 2026-12-07). Added by `scale-web-hunter-across-containers`. |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1,::1` | Addresses whose `X-Forwarded-For` header uvicorn trusts, so the rate limit keys on the caller in front of the edge proxy. A native run keeps uvicorn's own default, and so does the standalone bundle, which publishes the service directly. The development compose file sets `*` behind the edge proxy, where a caller that reaches a copy directly can still choose the address its rate limit counts under, an accepted risk (ADR-021 D3). Added by `scale-web-hunter-across-containers`. |
| `API_HOST` | `0.0.0.0` | Bind address (deliberately broad for the container case) |
| `LOG_LEVEL` | `INFO` | `DEBUG | INFO | WARNING | ERROR | CRITICAL` |
| `LOG_FORMAT` | `json` | `json` for log sinks, `color` for a local terminal |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | unset | OTLP trace export endpoint, export whenever it is set. Added by `add-observability`. |
| `OTEL_SDK_DISABLED` | `false` | OpenTelemetry's standard switch, `true` turns the SDK off. Added by `add-ascend-python-common`. |
| `RATE_LIMIT_DEFAULT` | `1200/minute` | Flood-protection rate limit for REST routes and MCP tools; `/health`, `/ready`, `/metrics` and `tools/list` are never limited. Compose passes `WEB_HUNTER_RATE_LIMIT_DEFAULT` |
| `ALLOWED_PRIVATE_HOSTS` | empty | Hosts the URI fetch guard may reach even at a private address. Leave empty, only an e2e sweep sets it. The development compose file fills it from `WEB_HUNTER_ALLOWED_PRIVATE_HOSTS`. |
| `MCP_ALLOWED_HOST_HEADERS` | `ascend-web-hunter,localhost,127.0.0.1` | Host names the `/mcp` endpoint accepts in the `Host` header (inbound). Compose passes `WEB_HUNTER_MCP_ALLOWED_HOST_HEADERS`. `ALLOWED_PRIVATE_HOSTS` above is outbound. Added by `add-python-runtime-upgrades`. |
| `READINESS_PROBE_TIMEOUT_SECONDS` | `3` | Seconds each readiness probe may take. It is also the connect and read timeout of the `object_store` probe, which makes one attempt per call, and the longest wait of the `download_scanner` `PING`. Added by `add-ascend-python-common`. |
| `STARTUP_PROBE_TIMEOUT_SECONDS` | `2` | Seconds each startup banner check may take. Added by `add-ascend-python-common`. |
| `SECURITY_HSTS_MAX_AGE_SECONDS` | `63072000` | Max age of the strict-transport-security header. Added by `add-ascend-python-common`. |
| `FETCH_MAX_REDIRECT_HOPS` | `10` | Redirect hops the URI fetch guard follows. It limits the fetches of the service, not a browser tier: a browser follows redirects itself, up to its own limit, and the tunnel checks each hop. Compose passes `WEB_HUNTER_FETCH_MAX_REDIRECT_HOPS`. Added by `add-ascend-python-common`. |
| `OTEL_SERVICE_NAME` | `ascend-web-hunter` | Service name carried on every exported span. Fixed in `compose.ascend-web-hunter.yaml`. |
| `OTEL_RESOURCE_ATTRIBUTES` | unset | Not set in compose. The library puts the installed package version on every exported span as `service.version`, and a `service.version` given here is ignored. |

---

### SearXNG (meta-search)

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `SEARXNG_BASE_URL` | `http://localhost:9020` | SearXNG host; Docker network sees `http://searxng:8080` |
| `SEARXNG_USER_AGENT` | `ascend-web-hunter/1.0` | Forwarded to SearXNG |
| `SEARXNG_X_REAL_IP` | `127.0.0.1` | `X-Real-IP` sent upstream |
| `SEARXNG_X_FORWARDED_FOR` | `127.0.0.1` | `X-Forwarded-For` sent upstream |

---

### Blocklist and content validation

The blocklist is loaded from disk at startup and never downloaded automatically. `BLOCKLIST_PATH` points at the
file vendored into the repository and the container image (`src/assets/fanboy-annoyance.txt`); a missing or
corrupt file there is a packaging defect and the service refuses to start. `BLOCKLIST_URL` is only reached by
`POST /api/v1/blocklist/refresh`, an explicit operator action - see
[the architecture decision record](architecture/decisions/ADR-008-blocklist-vendored-not-fetched.md).

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `BLOCKLIST_URL` | `https://secure.fanboy.co.nz/fanboy-annoyance.txt` | Source `POST /api/v1/blocklist/refresh` downloads from |
| `BLOCKLIST_PATH` | `src/assets/fanboy-annoyance.txt` | Path to the vendored blocklist file; also where a refresh writes |
| `BLOCKLIST_REFRESH_MIN_INTERVAL_SECONDS` | `60.0` | Minimum seconds between accepted refresh attempts; a call inside the window gets 429 |
| `VALIDATION_MIN_WORDS` | `10` | Minimum word count for a tier's output to count as success |
| `MIN_FLESCH_SCORE` | `20.0` | Combined-with-lexicon-count quality threshold |
| `MIN_TTR` | `0.1` | Repetitive-text guard (Type-Token Ratio) |
| `ERROR_KEYWORDS` | `["Access Denied","403 Forbidden",...]` | Phrases that mark extraction as failed |

---

### Strategy chain

The read ladder climbs `1-beautifulsoup`, `2-trafilatura`, `4-playwright_stealth`, `4a-patchright`,
`4b-camoufox` (only while `CAMOUFOX_ENABLED` is true), `5-crawlee_adaptive` and `6-novnc`, in that order. A caller may start the
chain at any tier with the `tier` field. A domain that succeeded at a tier before restarts at the
remembered tier for `TIER_MEMORY_TTL_SECONDS`.

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `READ_TOTAL_BUDGET` | `90.0` | Wall-clock cap (seconds) across tiers 1-5. NoVNC exempt. |
| `EXTRACT_TIMEOUT` | `30.0` | Per-tier extraction timeout |
| `SEARCH_TIMEOUT` | `10.0` | SearXNG request timeout |
| `DEFAULT_TIMEOUT` | `30.0` | Generic HTTP timeout |
| `DYNAMIC_CONTENT_WAIT` | `2000` | Playwright post-load settle (milliseconds) |
| `SCROLL_ITERATIONS` | `5` | Scroll steps for infinite-scroll pages |
| `SCROLL_STEP_PX` | `1500` | Pixels per scroll step |
| `NETWORKIDLE_POLL_MS` | `1000` | Page-quiet poll interval in milliseconds for browser tiers. Added by `enhance-web-search-tier-ladder`. |
| `SCROLL_PAUSE_MS` | `200` | Pause in milliseconds between two scroll steps. Added by `enhance-web-search-tier-ladder`. |
| `MAX_REQUESTS_PER_CRAWL` | `5` | Crawlee request cap |
| `BREAKER_FAILURE_THRESHOLD` | `3` | Consecutive failures before a circuit breaker opens |
| `BREAKER_RECOVERY_TIMEOUT_SECONDS` | `60.0` | Seconds after which an open breaker moves to half-open and allows one probe |
| `DOMAIN_METRIC_CARDINALITY_CAP` | `50` | Maximum distinct registrable-domain label values tracked in `STRATEGY_ATTEMPTS_TOTAL`; further domains bucket under `other` |
| `CRAWLEE_STORAGE_DIR` | `.crawlee_storage` | Out-of-tree directory for Crawlee key-value stores and crawler state; each read keeps its request queue in memory |
| `CRAWLEE_MEMORY_MBYTES` | unset | Explicit memory budget in MB for Crawlee's autoscaler; when unset Crawlee infers a budget from total system memory |
| `PROXY_URL` | empty | Optional outbound proxy URL for all fetch tiers, the fetch of a routed PDF, image or audio file and the direct fetch of a download, a pydantic `SecretStr` because it may hold a user name and password. It is unwrapped only where the proxy of a tier and the chained listener of the browser tunnel are built, and a log line or error names the proxy host only. It must be an `http://` or `https://` URL in lowercase with a host and a port and nothing after it, for example `http://user:pass@host:3128`, with every reserved character of the user name and password percent-encoded, `/` as `%2F`. Any other value, a socks proxy included, is refused when the settings load, with a message that names the setting and never the value. Both compose files hand it over as a compose secret file under `/run/secrets/` and never as a variable, an empty file while it is unset. |
| `PROXY_URL_FILE` | unset | Path of a file holding `PROXY_URL`, read once when the settings load. One final line feed, which editors add, is dropped. Setting both this and the variable is refused at startup, so is a file the service cannot read, that is no regular file once its symbolic links are followed (a FIFO, a device or a folder, none of which is opened), that holds more than 65536 bytes, or that holds no UTF-8 text, with a message that names the setting and never the value or the path. The symbolic links Kubernetes mounts a secret through keep working. Unset or empty keeps the variable. Both compose files set it to `/run/secrets/proxy_url`. |
| `READ_CACHE_TTL_SECONDS` | `300` | TTL in seconds for the read-result cache-aside entries |

---

### Extraction

Extraction has no settings. Trafilatura and readability-lxml both run on every page and the higher
scoring ensemble result wins, with ties going to trafilatura. Changed by
`enhance-web-search-extraction-and-tiers`.

---

### Browser and CAPTCHA infrastructure

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `PLAYWRIGHT_HEADLESS` | `false` | `false` runs the automatic browser tiers headed, which is the stealth posture. In the container they draw on the screen `AUTOMATIC_BROWSER_DISPLAY`, which no viewer shows. Set `true` only on a host with no display server, such as CI. The NoVNC windows are headed whatever its value |
| `BROWSER_SANDBOX_ENABLED` | `true` | Run every Chromium with its sandbox, which keeps a page process away from the files of the container, `/run/secrets/` among them. A container needs the seccomp profile `infra/web-hunter-seccomp/chromium-sandbox.json`, which both compose files set with `security_opt`. While the setting is `true` and Chromium cannot start its sandbox, the service refuses to start with a message that names it. `false` turns the sandbox off and logs one warning at startup. Camoufox uses the sandbox of Firefox whatever the value. See [troubleshooting.md](troubleshooting.md#the-service-stops-at-start-because-of-the-browser-sandbox) |
| `CAMOUFOX_ENABLED` | `true` | Route reads through the 4b-camoufox tier. Added by `enhance-web-search-tier-ladder`. |
| `SELENIUM_BROWSER_CDP_URL` | `ws://localhost:4444/playwright` | CDP URL for remote browser (legacy naming) |
| `SELENIUM_BROWSER_VNC_URL` | `http://localhost:7900` | Local NoVNC fallback |
| `PUBLIC_VNC_URL` | `http://localhost:7900` | Public NoVNC URL, or `http://ngrok-ascend-web-hunter:4040/api/tunnels` for dynamic Ngrok, which both compose files set and which answers only on the network `web-hunter-edge` in development and `web-hunter-ngrok` in the standalone bundle |
| `NOVNC_TIMEOUT_SECONDS` | `600` | NoVNC monitor task lifetime (cookie capture window) |
| `CHALLENGE_CLEAR_WAIT_SECONDS` | `12.0` | How long the headful Playwright tier waits for a Cloudflare challenge to auto-clear before escalating to NoVNC |
| `CHALLENGE_DETECTION_MAX_BYTES` | `50000` | Prefix length scanned by the vendor, structure and phrase families. Only the first bytes of a page are read for those signals |
| `CHALLENGE_WALL_MAX_BYTES` | `50000` | Page size under which a 403, 429 or 503 body counts as small, and under which the word floor is computed. Larger pages pass the word floor automatically. Must not exceed `CHALLENGE_SHAPE_MAX_BYTES` |
| `CHALLENGE_SCORE_THRESHOLD` | `100` | Score at or above which a page is a wall. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_RICH_CONTENT_WORDS` | `150` | Extracted words at or above which the rich-content guard fires. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_FORM_DOMINANCE_RATIO` | `0.6` | Share of visible text inside forms at or above which form dominance fires. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_MIN_WORDS_PER_KB` | `2.0` | Extracted words per kilobyte of HTML under which thin text fires. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_THIN_LINK_COUNT` | `5` | Fewer anchors with href than this fires few links. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_RICH_LINK_COUNT` | `20` | At least this many anchors with href fires the many-links guard. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_SHAPE_MAX_BYTES` | `500000` | Bounds the extraction the shape family uses. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_WEIGHT_DEFINITIVE_HEADER` | `200` | Weight of the definitive_header signal. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_WEIGHT_INTERSTITIAL_STRUCTURE` | `80` | Weight of the interstitial_structure signal. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_WEIGHT_VENDOR_SCRIPT` | `60` | Weight of the vendor_script signal. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_WEIGHT_VENDOR_PRESENCE` | `30` | Weight of the vendor_presence signal. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_WEIGHT_STATUS_EMPTY_BODY` | `200` | Weight of the status_empty_body signal. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_WEIGHT_STATUS_SMALL_BODY` | `50` | Weight of the status_small_body signal. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_WEIGHT_STATUS_LARGE_BODY` | `20` | Weight of the status_large_body signal. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_WEIGHT_CAPTCHA_INPUT` | `50` | Weight of the captcha_input signal. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_WEIGHT_CAPTCHA_ELEMENT` | `40` | Weight of the captcha_element signal. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_WEIGHT_FORM_DOMINANCE` | `40` | Weight of the form_dominance signal. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_WEIGHT_SCRIPT_ONLY_BODY` | `40` | Weight of the script_only_body signal. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_WEIGHT_THIN_TEXT` | `20` | Weight of the thin_text signal. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_WEIGHT_FEW_LINKS` | `20` | Weight of the few_links signal. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_WEIGHT_NO_ARTICLE` | `20` | Weight of the no_article signal. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_WEIGHT_RICH_CONTENT` | `-70` | Weight of the rich_content guard signal. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_WEIGHT_MANY_LINKS` | `-20` | Weight of the many_links guard signal. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_WEIGHT_SERVED_PAGE` | `-30` | Weight of the served_page guard signal. It fires on a page answered 200 whose only challenge evidence is a vendor's script or presence. |
| `CHALLENGE_WEIGHT_PHRASE_TITLE` | `60` | Weight of the phrase_title signal. Added by `detect-challenge-walls-in-any-language`. |
| `CHALLENGE_WEIGHT_PHRASE_BODY` | `30` | Weight of the phrase_body signal. Added by `detect-challenge-walls-in-any-language`. |
| `NOVNC_COOKIE_SYNC_POLL_SECONDS` | `5.0` | Poll interval in seconds for the NoVNC cookie-sync background monitor. Each poll also checks whether another container asked to close the window, so such a close lands within one interval |
| `NOVNC_MAX_CONCURRENT_FLOWS` | `4` | Maximum concurrent intervention windows per container: a per container memory constraint as much as a display one. Added by `open-several-novnc-windows-at-once`. |
| `NOVNC_DISPLAY_SIZE` | `1920x1080` | Size of the screen the human sees in NoVNC as `<width>x<height>`, read by Xvfb and the service from the same variable. The Dockerfile also sets it for a container started without compose. It does not change the size of the automatic browser screen. Added by `open-several-novnc-windows-at-once`. |
| `NOVNC_DISPLAY` | empty (`:99` in the image and both compose files) | X screen the NoVNC windows draw on and the remote viewer shows, a colon and a number. supervisord starts Xvfb, x11vnc and fluxbox on it, each with an empty environment but `HOME` for fluxbox, and fluxbox reads the read-only `/etc/ascend-web-hunter/fluxbox/init`, which binds no key, click or menu entry that starts a program. Only the NoVNC launch names it. Empty keeps the display of the service process, for a run outside the container. The service refuses to start when it is malformed, equal to `AUTOMATIC_BROWSER_DISPLAY`, or set without it, and the container start (`docker-entrypoint.sh`) also refuses both names empty. Added by `separate-automatic-browsers-from-novnc-display`. |
| `AUTOMATIC_BROWSER_DISPLAY` | empty (`:98` in the image and both compose files) | X screen every automatic browser tier draws on, a colon and a number. supervisord starts a second Xvfb and fluxbox on it, with the same empty environment and fluxbox configuration, and makes it the `DISPLAY` of the service process, so every browser launch that names no screen draws there. No viewer shows it and no port reaches it. Empty keeps the display of the service process. The service refuses to start when it is malformed, equal to `NOVNC_DISPLAY`, or set without it, and the container start (`docker-entrypoint.sh`) also refuses both names empty. Added by `separate-automatic-browsers-from-novnc-display`. |
| `AUTOMATIC_BROWSER_DISPLAY_SIZE` | `1920x1080` | Size of the automatic browser screen as `<width>x<height>`, read by Xvfb and the startup banner from the same variable. The Dockerfile also sets it for a container started without compose. `4b-camoufox` bounds its screen fingerprint by it. An operator who changed `NOVNC_DISPLAY_SIZE` sets this too to keep automatic browsers at that size. Added by `separate-automatic-browsers-from-novnc-display`. |
| `NOVNC_WINDOW_WIDTH_PX` | `1280` | Width in pixels of each intervention window, wide enough for a reCAPTCHA image grid. Added by `open-several-novnc-windows-at-once`. |
| `NOVNC_WINDOW_HEIGHT_PX` | `800` | Height in pixels of each intervention window; leaves 280 px of the 1080 display for the cascade and browser chrome. Added by `open-several-novnc-windows-at-once`. |
| `NOVNC_WINDOW_CASCADE_OFFSET_PX` | `48` | Cascade step in pixels between intervention windows, wider than a fluxbox title bar. Added by `open-several-novnc-windows-at-once`. |
| `NOVNC_FLOW_LEASE_GRACE_SECONDS` | `30.0` | Teardown grace added on top of `NOVNC_TIMEOUT_SECONDS` before a held flow is reclaimed. Added by `open-several-novnc-windows-at-once`. |
| `NOVNC_FLOW_SWEEP_INTERVAL_SECONDS` | `30.0` | Interval in seconds between lease-sweeper runs, one lease grace period. Added by `open-several-novnc-windows-at-once`. |
| `NOVNC_FLOW_CANCEL_GRACE_SECONDS` | `10.0` | Bounds reclamation, shutdown and a window close by `DELETE /api/v2/session/interventions/{flow_id}`, after which the slot is freed even if the window has not finished closing. Added by `open-several-novnc-windows-at-once`. |
| `NOVNC_BUSY_RETRY_AFTER_SECONDS` | `30` | Short actionable poll interval answered in the 409 `Retry-After` header, not the flow timeout. Added by `open-several-novnc-windows-at-once`. |
| `NOVNC_PUBLIC_URL` | unset | One base address shared by every ascend-web-hunter copy, with no user part, path, query or fragment: the edge proxy `ascend-web-hunter-edge` (`http://127.0.0.1:7021` in development), or a fixed ngrok tunnel address, or a gateway that forwards `/novnc/` to the edge proxy, from which each container builds `<NOVNC_PUBLIC_URL>/novnc/<hostname>/vnc.html` for its own flows, with `v=<service version>` in the query so a browser never opens a saved copy after an update. No NoVNC port is published by any copy. Several copies need it. Unset keeps `PUBLIC_VNC_URL` and the one Ngrok tunnel, which works with one copy only. The standalone bundle runs no edge proxy and never sets it. Added by `open-several-novnc-windows-at-once`. |

---

### Container-only variables

These are read by the image itself, not by `config.py`, so they have no entry in
[src/config/config.py](../src/config/config.py) and only apply when the service runs in a container.

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `VNC_PASSWORD` | unset | Password for the NoVNC desktop, set in `.env`. Both compose files hand it to the container as the compose secret `vnc_password_from_env` with the source `environment: VNC_PASSWORD` (Docker Compose 2.6.0 or newer), mounted at `/run/secrets/vnc_password`, so it is not in the configured environment of the container and neither `docker inspect` nor a `docker compose exec` session shows it. Unset or empty, compose mounts the empty file `infra/web-hunter-vnc/no-password` (`deploy-standalone/vnc/no-password` in the bundle) there instead. `docker-entrypoint.sh` writes the password at boot to `/run/vnc/passwd`, on a memory-only file system (tmpfs) only the service user can open, hands x11vnc that file with `-passwdfile`, and removes the variable from the environment before supervisord starts, so the password is on no command line and in no other process. The container refuses to start, and shows no part of the value, when it holds more than 1000 bytes, is only spaces, starts or ends with a space or a tab, starts with `#`, or holds a line break, `__SKIP__`, `__COMM__`, `__EMPTY__` or `__BEGIN_VIEWONLY__`, which that file reads differently. Unset or empty means x11vnc runs with `-nopw` and the container logs a warning, in the development stack and in the standalone bundle alike. Without a password anyone who reaches the NoVNC address can control the browser, so set one when that address is reachable beyond a trusted network. The VNC protocol truncates the value to 8 characters. |
| `VNC_PASSWORD_FILE` | unset | Path of a file holding the NoVNC password, read by `docker-entrypoint.sh` with the same rules as `VNC_PASSWORD`. Both compose files set it to `/run/secrets/vnc_password`. One final line feed, which editors add, is dropped. Any other line break and a null byte are refused. An empty file, or one holding only a line feed, means no password. A missing file, or a file with content the service user cannot read, is refused. A plain `docker run` may set `VNC_PASSWORD` or `VNC_PASSWORD_FILE`, and setting both is refused. |

Two further variables belong to sibling containers in the scrapper compose stack rather than to this service, and both
are mandatory there. `SEARXNG_SECRET` is SearXNG's session-signing key, which is why the settings overlay carries no
`secret_key` entry, and `NGROK_AUTHTOKEN` authenticates the NoVNC tunnel.

These optional variables also belong to sibling containers of the scrapper stack. `NGROK_DOMAIN` is read in both compose files, the four `WEB_HUNTER_EDGE_` settings only in the development one, because the standalone bundle runs no edge proxy:

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `NGROK_DOMAIN` | unset | Fixed ngrok domain the ngrok account holds, host name only, no scheme. Set, the tunnel starts on `https://<NGROK_DOMAIN>` with the agent flag `--url` and keeps that address across restarts. Unset, the tunnel gets a random address that changes on every restart and serves one copy only. Read by the Ngrok container. Added by `scale-web-hunter-across-containers`. |
| `WEB_HUNTER_EDGE_DNS_REFRESH_SECONDS` | `5` | Seconds between two lookups of the ascend-web-hunter copies under the compose service name by the edge proxy, so a new copy gets requests within that time. Read by Caddy in `ascend-web-hunter-edge`. Added by `scale-web-hunter-across-containers`. |
| `WEB_HUNTER_EDGE_TRY_DURATION_SECONDS` | `5` | Seconds the edge proxy tries other copies for one request when a copy cannot be reached. Read by Caddy in `ascend-web-hunter-edge`. Added by `scale-web-hunter-across-containers`. |
| `WEB_HUNTER_EDGE_STREAM_TIMEOUT_SECONDS` | `900` | Seconds after which the edge proxy closes a NoVNC WebSocket, on its `/novnc/<host name>/` routes of both listeners and on the copies route of its NoVNC listener `:7900`. The time counts from when the WebSocket opened: one opened when a flow starts outlives the flow, and a noVNC tab opened earlier may be closed during a later flow and needs a reload. The copies route of the API listener has no limit, so MCP streams are never cut. It must stay above `NOVNC_TIMEOUT_SECONDS` (600) plus `NOVNC_FLOW_LEASE_GRACE_SECONDS` (30) whenever either of them changes. Read by Caddy in `ascend-web-hunter-edge`. Added by `scale-web-hunter-across-containers`. |
| `WEB_HUNTER_EDGE_READ_HEADER_TIMEOUT_SECONDS` | `10` | Seconds the edge proxy waits for the request headers of one request before it closes the connection, on both listeners. Read by Caddy in `ascend-web-hunter-edge`. Added by `scale-web-hunter-across-containers`. |

---

### Persistence

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `REDIS_URL` | `redis://127.0.0.1:6379/0` | Redis for clearance-cookie persistence. Shared storage for the rate limit windows, one budget per caller under the key prefix `ascend-web-hunter`. Required: crawl jobs, downloads, stored sessions and the rate limit all need Redis, and the service keeps no session in memory, so an empty value stops the service when the settings load with `REDIS_URL is required, ascend-web-hunter needs Redis`. It also stops when the settings load, with `REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`, on a value that does not start with the lowercase `redis://` or `rediss://`, a Unix socket (`unix://`) and an uppercase scheme included, a value that holds `redis+unix` anywhere, a URL with no host, such as `redis://` or `redis://:pw@/0`, port 0, a path other than empty, `/`, or `/` and 1 to 5 ASCII digits, such as `/0/extra` or `/abc`, a value redis-py cannot read or build its sync and asyncio connection pools and one unconnected connection from, an `@` after the host (a `%40` in the path or fragment included), a `%` in the host other than the zone of a bracketed IPv6 address such as `[fe80::1%25eth0]`, a user name, password, `client_name` or `ssl_password` that is no UTF-8, and a query key that is not on the written list below, that appears twice, or whose value its rule refuses. A `redis://` URL accepts only the query keys `socket_timeout`, `socket_connect_timeout`, `socket_keepalive`, `health_check_interval`, `max_connections`, `retry_on_timeout` and `client_name`. A `rediss://` URL accepts those and `ssl_cert_reqs`, `ssl_ca_certs`, `ssl_ca_path`, `ssl_certfile`, `ssl_keyfile`, `ssl_password` and `ssl_check_hostname`. Every other key is refused, among them `host`, `port`, `path`, `db`, `username`, `password`, `encoding`, `encoding_errors`, `protocol`, `timeout`, `retry_on_error` and `ssl_min_version`, and the TLS keys on a `redis://` URL. Put the database in the URL path. The value rules: `socket_timeout` and `socket_connect_timeout` take seconds written with ASCII digits, such as `5` or `2.5`, above 0 and at most `86400`. `health_check_interval` takes whole seconds from `0` to `86400`. `max_connections` takes a whole number of `1` or more. `socket_keepalive`, `retry_on_timeout` and `ssl_check_hostname` take `true`, `false`, `yes`, `no`, `1` or `0` in any letter case, because redis-py reads every other text, `off` included, as true. `client_name` takes printable ASCII from `!` to `~` with no space, as Redis checks it in `CLIENT SETNAME`. `ssl_cert_reqs` takes `none`, `optional` or `required` in lowercase. `ssl_ca_certs`, `ssl_ca_path`, `ssl_certfile` and `ssl_keyfile` take a path of printable characters that is not empty. `ssl_password` takes text that is not empty. `ssl_keyfile` and `ssl_password` need `ssl_certfile` in the same URL. A query value is read percent-decoded, so `?client_name=a%7Bb%7D` is the name `a{b}`. The refusal never shows the password or the user name, and carries neither a cause nor a context, so no traceback holds them either. A password with `/` or another reserved character must be percent-encoded, `/` as `%2F`. The service always encodes text sent to Redis as UTF-8 and refuses an error that does not encode. The service reads no certificate file when the settings load, so a missing or unreadable `ssl_ca_certs`, `ssl_certfile` or `ssl_keyfile`, a wrong key password and a certificate the server does not match fail at the first TLS connection to Redis, which then counts as a Redis failure. The service holds the value as a secret, so a dump of the settings shows `**********`. The startup banner shows only its scheme, host and port, and checks the host and port redis-py reads, a bracketed IPv6 host with a zone included. The read cache purge subscriber pings its own quiet Redis connection every 30 seconds unless the URL sets `health_check_interval` A pydantic `SecretStr`. Both compose files hand it over as a compose secret file under `/run/secrets/` and never as a variable, so neither uvicorn nor a driver or browser it starts holds it in its environment. The development file mounts `redis://host.docker.internal:6379/0` and the standalone file `redis://redis:6379/0` when it is unset. |
| `REDIS_URL_FILE` | unset | Path of a file holding `REDIS_URL`, with the same rules as the variable, read once when the settings load. One final line feed, which editors add, is dropped. Setting both this and the variable is refused at startup, and so is a file the service cannot read, that is no regular file once its symbolic links are followed (a FIFO, a device or a folder, none of which is opened), that holds more than 65536 bytes, or that holds no UTF-8 text, with a message that names the setting and never the value or the path. The symbolic links Kubernetes mounts a secret through keep working. Unset or empty keeps the variable. Both compose files set it to `/run/secrets/redis_url`. |
| `SESSION_AUTH_TTL_SECONDS` | `1209600` | Sliding TTL for a saved login (long-lived, 14 days), whether it holds cookies or only localStorage entries or IndexedDB records the site set on its own origin. Also the lifetime of the last window result the session status shows as `last_window` |
| `SESSION_WAF_TTL_SECONDS` | `1800` | TTL for WAF-clearance cookies (short-lived, 30 minutes) |
| `SESSION_DEFAULT_PROFILE` | `default` | Profile label used when no profile is specified per-request |
| `SESSION_REPLAY_MAX_ORIGINS_RESTORED_ALONE` | `8` | Most origins whose IndexedDB a Chromium replay restores one at a time after a restore fails on the stored data, to find and remove only the IndexedDB that fails. A stored session with more such origins replays without IndexedDB for that read and keeps it. Each copy then replays that stored state in that browser family at once, with the IndexedDB of the origins that restored or without IndexedDB, for an hour or until a new save changes it |
| `SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS` | `16` | Most origins of other sites, such as the frame of a login provider, whose localStorage and IndexedDB a replay restores, counting each origin that holds either, those that hold an IndexedDB database or a localStorage key of login state first, each group in the order the stored session lists them. Every origin of the session's own site is always restored. The replay leaves out the rest whole and logs one warning with the count. The save of a NoVNC window that does not replace the login, such as a solved CAPTCHA, keeps at most this many of the origins its replay left out, and none when the stored login changed while the window was open. A save of a new login keeps none of them. In Chromium each origin of another site a replay restores costs about 38 ms for every context made from the stored session, measured on 2026-12-01 |
| `TIER_MEMORY_TTL_SECONDS` | `86400` | TTL in seconds for the per-domain tier memory. Added by `enhance-web-search-tier-ladder`. |
| `USER_AGENTS_PATH` | `src/assets/user_agents.json` | Rotated UA pool for cheap tiers |
| `FILE_ENCODING` | `utf-8` | Default file encoding |

---

### Structured extraction, recipes and document routing

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `EXTRACTION_SCHEMA_MAX_BYTES` | `16384` | Maximum size in bytes of the caller-supplied extraction schema. Added by `enhance-web-search-extraction-and-tiers`. |
| `EXTRACTION_LLM_BASE_URL` | empty | Base URL of the OpenAI-compatible endpoint schema extraction calls. Empty turns the schema format off. With `compose.ascend-web-hunter.yaml` set it in `.env`: any value there, even the MiniMax address, turns off the `MINIMAX_API_KEY` fallback of `EXTRACTION_LLM_API_KEY`, while an override file or `docker compose run -e` that sets it on the service alone does not. Added by `enhance-web-search-extraction-and-tiers`. |
| `EXTRACTION_LLM_MODEL` | empty | Model name sent to the extraction endpoint. Added by `enhance-web-search-extraction-and-tiers`. |
| `EXTRACTION_LLM_API_KEY` | empty | API key for the extraction endpoint, a pydantic `SecretStr`. Both compose files hand it over as a compose secret file under `/run/secrets/` and never as a variable, so neither uvicorn nor a driver or browser it starts holds it in its environment. `compose.ascend-web-hunter.yaml` mounts `MINIMAX_API_KEY` when it is unset or empty and `EXTRACTION_LLM_BASE_URL` is unset, so only the MiniMax default endpoint ever gets the MiniMax key. With `EXTRACTION_LLM_BASE_URL` set, even to an empty value, it mounts an empty file instead. The standalone bundle has no fallback. Empty sends the request with no `Authorization` header. Added by `enhance-web-search-extraction-and-tiers`. |
| `EXTRACTION_LLM_API_KEY_FILE` | unset | Path of a file holding `EXTRACTION_LLM_API_KEY`, read once when the settings load. One final line feed, which editors add, is dropped. Setting both this and the variable is refused at startup, and so is a file the service cannot read, that is no regular file once its symbolic links are followed (a FIFO, a device or a folder, none of which is opened), that holds more than 65536 bytes, or that holds no UTF-8 text, with a message that names the setting and never the value or the path. The symbolic links Kubernetes mounts a secret through keep working. Unset or empty keeps the variable. Both compose files set it to `/run/secrets/extraction_llm_api_key`. |
| `EXTRACTION_LLM_MAX_INPUT_CHARS` | `60000` | Characters of the cleaned page markup (title and body, with scripts, styles, comments and unneeded attributes removed) sent to the extraction endpoint before the cap cuts them. Added by `enhance-web-search-extraction-and-tiers`, markup since 2026-11-07, see [ADR-017](architecture/decisions/ADR-017-schema-extraction-recipes-and-safety.md). |
| `EXTRACTION_LLM_TIMEOUT_SECONDS` | `60` | Timeout in seconds for one extraction model call. Added by `enhance-web-search-extraction-and-tiers`. |
| `RECIPE_TTL_SECONDS` | `604800` | TTL in seconds for a stored extraction recipe. A recipe is stored only when its selectors replay the model's values on the page they came from. Added by `enhance-web-search-extraction-and-tiers`. |
| `RECIPE_SELECTOR_MAX_CHARS` | `512` | Maximum characters of one stored CSS selector. Added by `enhance-web-search-extraction-and-tiers`. |
| `DOCUMENT_MAX_BYTES` | `52428800` | Maximum bytes fetched for one routed PDF, image or audio file. Added by `enhance-web-search-extraction-and-tiers`. |
| `DOCUMENT_FETCH_TIMEOUT_SECONDS` | `300` | Longest time one routed PDF, image or audio download may take, redirects included. A slower download is a failed download. |
| `BROWSER_RESPONSE_MAX_BYTES` | `52428800` | Maximum bytes the browser tunnel carries from a site on one connection. A connection above it is closed. The limit is per connection, on the bytes the site sends, so one connection can carry several answers and the browser inflates what it receives. A rendered page whose markup is longer than this many characters fails the read before it is copied out of the browser. See the 2026-11-09 amendment of [ADR-012](architecture/decisions/ADR-012-connect-time-address-pinning.md). |
| `BROWSER_TUNNEL_CONNECT_TIMEOUT_SECONDS` | `10.0` | Longest wait for a browser request head and for one connection of the browser tunnel. |
| `BROWSER_TUNNEL_IDLE_TIMEOUT_SECONDS` | `60.0` | Longest time a browser tunnel connection may carry no bytes in either direction. |
| `BROWSER_TUNNEL_MAX_CONNECTIONS` | `256` | Most connections the browser tunnel carries at once. A connection above it answers 503. |
| `READ_RESPONSE_MAX_BYTES` | `52428800` | Maximum bytes of one page answer the fast read tiers take, counted on the bytes on the wire and on the inflated bytes alike. A larger answer ends that tier as a failure with a warning, so the ladder escalates or the read reports a failure. A value below `1` is refused at startup. |
| `DOCLING_SERVE_URL` | `http://docling-serve:5001` | Base URL of the docling-serve document conversion service. Empty turns the PDF route off. The startup banner shows whether its `/health` answers, and it is never a `/ready` probe, see [running.md](running.md#startup-readiness-banner). Added by `enhance-web-search-extraction-and-tiers`. |
| `ASCEND_OCR_URL` | `http://ascend-ocr:7022` | Base URL of the ascend-ocr service. Empty turns the image route off. The startup banner shows whether its `/health` answers, and it is never a `/ready` probe, see [running.md](running.md#startup-readiness-banner). Added by `enhance-web-search-extraction-and-tiers`. |
| `OCR_ROUTE_TIMEOUT_SECONDS` | `300` | Timeout in seconds polling one ascend-ocr job. Added by `enhance-web-search-extraction-and-tiers`. |
| `OCR_DELETE_DRAIN_SECONDS` | `5` | Seconds shutdown waits for the background ascend-ocr job deletes before it cancels them. An image read answers as soon as the OCR text is in hand and deletes its ascend-ocr job in the background, on success, on failure and on cancel. Shutdown then closes the shared HTTP client of the document routes. Added 2026-11-08 by the background OCR job delete. |
| `AUDIO_SCRIBE_URL` | `http://ascend-audio-scribe:7017` | Base URL of the ascend-audio-scribe service. Empty turns the audio route off. The startup banner shows whether its `/health` answers, and it is never a `/ready` probe, see [running.md](running.md#startup-readiness-banner). Added by `enhance-web-search-extraction-and-tiers`. |
| `READ_CACHE_PURGE_RECONNECT_SECONDS` | `5` | Wait in seconds between two connection attempts of the read cache purge subscriber. Added by `enhance-web-search-extraction-and-tiers`. |

---

### Crawl jobs at scale

`POST /api/v1/crawl/jobs` answers HTTP 202 with a `job_id`, state `waiting` and a `poll_after_seconds`
hint; `GET /api/v1/crawl/jobs/{job_id}` and `GET /api/v1/crawl/jobs` read status and list,
`DELETE /api/v1/crawl/jobs/{job_id}` cancels. The MCP tools `crawl_submit`, `crawl_job_status`,
`crawl_list_jobs` and `crawl_cancel_job` carry the same fields. Every job belongs to one tenant from
REST `X-Ascend-Tenant` (or `default` with no header); a job of another tenant answers 404
`job_not_found`, and a tenant outside `[a-z0-9-]{1,64}` is refused with 400 `invalid_tenant`.

SSRF rules: every seed is checked at submission with the same guard single reads use, and a seed with
a scheme other than `http` or `https`, with userinfo, or resolving to a non-public address is refused
with HTTP 400 `unsafe_uri` and no job is created. Every discovered link, redirect hop, robots.txt
fetch and sitemap fetch goes through the same guard and connect-time pinning; a link that fails is
dropped and counted as `skipped_unsafe`.

robots.txt: a crawl job ignores the rules of robots.txt unless the request sends `respect_robots`
true. A job that ignores them skips no page for them and applies no `Crawl-delay`, and it still
fetches robots.txt once per origin to read its sitemap addresses, which seed the crawl. A robots.txt
or sitemap that cannot be loaded is logged and the job reads its pages as usual, with no sitemap
addresses. `CRAWL_DEFAULT_DELAY_SECONDS` and `CRAWL_DOMAIN_CONCURRENCY` apply to every job. A request
that sends `respect_robots` true also gets the robots.txt rules and its `Crawl-delay` above that delay,
cut to `CRAWL_MAX_DELAY_SECONDS`. The rules apply to queued addresses, and a redirect target is not
checked against them. The rules and the delay are read for the agent name
`ascend-web-hunter-crawl`, so a group naming it wins over the star group.

Every robots.txt is hostile input, also on a default crawl. A file that expands past
`CRAWL_ROBOTS_MAX_RULES` is not parsed and disallows every page of its origin, as does a host name
that does not resolve and a file slower than `CRAWL_ROBOTS_TIMEOUT_SECONDS`. A sitemap is parsed as a
stream and yields nothing when it declares a DOCTYPE or holds a start tag so long that one parse step
delivers no `<` while still inside it. An address longer than the longest allowed
URL is dropped, and sitemap work stops at `CRAWL_SITEMAP_TIMEOUT_SECONDS`. Sitemap files and the
addresses they queue are counted per job in each instance, so many subdomains do not multiply them.
With `same_domain_only` true a sitemap on another registrable domain is dropped, and a sitemap on
another registrable domain than the robots.txt that named it is fetched with no stored session.

The `counts` object of a job status answer holds `queued`, `fetched`, `unchanged`, `failed`,
`skipped_unsafe` and `robots_skipped`. A page skipped for robots.txt counts only in `robots_skipped`,
spends no page budget, and is listed in `pages.ndjson` with `status` `skipped`.

Honest scale: the ceiling is the hundreds-of-thousands-of-pages class per job across several
workers. Several ascend-web-hunter containers share one crawl through Redis Lua scripts, with a
per-domain concurrency cap and crawl delay that hold for all instances together. See
[ADR-019](architecture/decisions/ADR-019-crawl-jobs.md).

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `CRAWL_MAX_SEEDS` | `20` | Most seeds in one crawl request. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_MAX_PATTERNS` | `50` | Most include patterns and most exclude patterns in one crawl request. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_MAX_DEPTH` | `5` | Largest `max_depth` a crawl request may ask for. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_DEFAULT_DEPTH` | `2` | `max_depth` when the request has none, refused at startup above `CRAWL_MAX_DEPTH`. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_MAX_PAGES` | `10000` | Largest `page_budget` a crawl request may ask for. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_DEFAULT_PAGE_BUDGET` | `100` | `page_budget` when the request has none, refused at startup above `CRAWL_MAX_PAGES`. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_RESULT_S3_BUCKET` | `web-hunter-crawls` | Bucket of the crawl results. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_RESULT_S3_PREFIX` | `crawl-results/` | Key prefix of the crawl results after the tenant prefix. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_JOB_RETENTION_SECONDS` | `604800` | Lifetime of job records, frontier keys and recrawl state, which expire in Redis at this time. Result objects expire through a bucket lifecycle rule set to this value rounded up to whole days, so within one day after it, and the store deletes them asynchronously. The rule needs a store that supports lifecycle rules and the `s3:GetLifecycleConfiguration` and `s3:PutLifecycleConfiguration` permissions on the bucket. Without them results do not expire, and a WARNING, the startup banner and the `crawl_result_expiry_rule_applied` gauge say so. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_DOMAIN_CONCURRENCY` | `2` | Pages of one domain read at once, all instances together. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_DEFAULT_DELAY_SECONDS` | `1` | Least time between two fetches of one domain. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_PROXY_URL` | empty | Customer proxy for crawl fetches only, routed documents of a crawl included, a pydantic `SecretStr` with the rules and the form of `PROXY_URL`. Both compose files hand it over as a compose secret file under `/run/secrets/` and never as a variable, an empty file while it is unset. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_PROXY_URL_FILE` | unset | Path of a file holding `CRAWL_PROXY_URL`, read once when the settings load. One final line feed, which editors add, is dropped. Setting both this and the variable is refused at startup, so is a file the service cannot read, that is no regular file once its symbolic links are followed (a FIFO, a device or a folder, none of which is opened), that holds more than 65536 bytes, or that holds no UTF-8 text, with a message that names the setting and never the value or the path. The symbolic links Kubernetes mounts a secret through keep working. Unset or empty keeps the variable. Both compose files set it to `/run/secrets/crawl_proxy_url`. |
| `CRAWL_CLAIM_LEASE_SECONDS` | `120` | Lifetime of a page claim, renewed while its worker reads the page. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_CLAIM_MAX_EXPIRIES` | `2` | Claim expiries after which a URL counts as failed. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_WORKER_CONCURRENCY` | `4` | Crawl worker tasks each instance starts. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_WORKER_IDLE_SECONDS` | `1` | Wait of a worker that found nothing to claim. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_POLL_AFTER_SECONDS` | `5` | The `poll_after_seconds` hint of a crawl submission. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_SITEMAP_MAX_DOCUMENTS` | `50` | Most sitemap files one instance fetches per job, over all its origins, sitemap indexes and failed fetches included. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_SITEMAP_MAX_BYTES` | `52428800` | Most bytes read from one sitemap file, the sitemaps.org per-file limit. Reading stops at the limit and the file is skipped and logged. A gzip sitemap, any body that starts with the gzip signature bytes `1f 8b` whatever its address or Content-Type, is inflated in steps and its inflated size is held to the same limit, so a gzip bomb is skipped too. Added by `enhance-web-search-crawl-at-scale`. |
| `CRAWL_ROBOTS_MAX_BYTES` | `512000` | Most bytes read from one robots.txt, the 500 KiB RFC 9309 section 2.5 requires a crawler to parse. Reading stops at the limit without downloading the rest, the whole lines before it are parsed, and the rest of the file is ignored and logged. A value below `512000` is refused at startup. |
| `CRAWL_ROBOTS_MAX_RULES` | `1000000` | Most rule objects one robots.txt may expand to, counted as the rule sets of its user-agent lines times the rules of its other lines. A file above it disallows every page of its origin. |
| `CRAWL_ROBOTS_CACHE_MAX_ORIGINS` | `256` | Most parsed robots.txt files one instance keeps. The least recently used is evicted and fetched again when needed. |
| `CRAWL_ROBOTS_CACHE_MAX_RULES` | `2000000` | Most rule objects the parsed robots.txt files of one instance may hold together. The least recently used files are evicted until the total is back under it. A value below `CRAWL_ROBOTS_MAX_RULES` is refused at startup. |
| `CRAWL_ROBOTS_SKIP_FACTOR` | `10` | A job ends once its pages skipped for robots.txt reach `page_budget` times this number. |
| `CRAWL_ROBOTS_TIMEOUT_SECONDS` | `30` | Longest wait for one robots.txt. A file that takes longer counts as unreachable. |
| `CRAWL_SITEMAP_TIMEOUT_SECONDS` | `60` | Longest sitemap work of one page. Over it the work is logged and dropped and the page is still read. Refused at startup at or above `CRAWL_CLAIM_LEASE_SECONDS`. |
| `CRAWL_MAX_DELAY_SECONDS` | `60` | Largest `Crawl-delay` a robots.txt can ask for. A larger value is cut to this. |

---

### Object store (shared S3 client)

The object store rows live in a section of their own because the crawl results, the image route and the
downloads of the next section share them.

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `OBJECT_STORE_S3_ENDPOINT` | `http://localhost:4566` | Address of the S3-compatible store as this service reaches it. The image route also sends the GET of an OCR result to this address. Added by `enhance-web-search-crawl-at-scale`. |
| `OBJECT_STORE_S3_PUBLIC_ENDPOINT` | `http://localhost:4566` | The address ascend-ocr signs its result addresses with and download links are signed for, so it must be the address the owner's browser reaches. The image route fetches an OCR result only when its scheme, host and port equal those of this address. The GET itself goes to the same path and query on `OBJECT_STORE_S3_ENDPOINT`, with this address's host and port in the `Host` header because the signature covers that header, and it follows no redirect. A mismatch or an empty value is the routing error `result_failed`. While `ASCEND_MODULES` holds `web-download`, an empty value refuses startup with a message naming this setting. Changed by `add-file-download`. |
| `OBJECT_STORE_S3_ACCESS_KEY` | empty | Access key ID of the S3-compatible store, a pydantic `SecretStr` handed to boto3 as plain text, and empty leaves boto3 to its role-based credential chain (container credentials, instance metadata). Every presigned `download_url` names it in its `X-Amz-Credential` query parameter, because signature version 4 works that way. An access key ID is an identifier, not a secret, and `OBJECT_STORE_S3_SECRET_KEY` never leaves the service, see ADR-020 D10. Both compose files hand it over as a compose secret file under `/run/secrets/` and never as a variable, so neither uvicorn nor a driver or browser it starts holds it in its environment. `compose.ascend-web-hunter.yaml` mounts the local Floci key `admin` when unset, the standalone bundle mounts an empty file. Added by `enhance-web-search-crawl-at-scale`. |
| `OBJECT_STORE_S3_ACCESS_KEY_FILE` | unset | Path of a file holding `OBJECT_STORE_S3_ACCESS_KEY`, read once when the settings load. One final line feed, which editors add, is dropped. Setting both this and the variable is refused at startup, and so is a file the service cannot read, that is no regular file once its symbolic links are followed (a FIFO, a device or a folder, none of which is opened), that holds more than 65536 bytes, or that holds no UTF-8 text, with a message that names the setting and never the value or the path. The symbolic links Kubernetes mounts a secret through keep working. Unset or empty keeps the variable. Both compose files set it to `/run/secrets/object_store_s3_access_key`. |
| `OBJECT_STORE_S3_SECRET_KEY` | empty | Secret key of the S3-compatible store, a pydantic `SecretStr` handed to boto3 as plain text, and empty leaves boto3 to its role-based credential chain (container credentials, instance metadata). Both compose files hand it over as a compose secret file under `/run/secrets/` and never as a variable, so neither uvicorn nor a driver or browser it starts holds it in its environment. `compose.ascend-web-hunter.yaml` mounts the local Floci key `password` when unset, the standalone bundle mounts an empty file. Added by `enhance-web-search-crawl-at-scale`. |
| `OBJECT_STORE_S3_SECRET_KEY_FILE` | unset | Path of a file holding `OBJECT_STORE_S3_SECRET_KEY`, read once when the settings load. One final line feed, which editors add, is dropped. Setting both this and the variable is refused at startup, and so is a file the service cannot read, that is no regular file once its symbolic links are followed (a FIFO, a device or a folder, none of which is opened), that holds more than 65536 bytes, or that holds no UTF-8 text, with a message that names the setting and never the value or the path. The symbolic links Kubernetes mounts a secret through keep working. Unset or empty keeps the variable. Both compose files set it to `/run/secrets/object_store_s3_secret_key`. |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`, `AWS_SECURITY_TOKEN`, `AWS_CONTAINER_AUTHORIZATION_TOKEN` | must be unset | Never read by the service. boto3 would read them from the process environment when the two store keys are empty, and every process the service starts would inherit them, so the settings refuse to load while any of them is in the environment, an empty one too, with `<NAME> is set, remove it and give the store keys through OBJECT_STORE_S3_ACCESS_KEY_FILE and OBJECT_STORE_S3_SECRET_KEY_FILE`, which names the variable and never its value. The other variables of the role-based chain, such as `AWS_CONTAINER_CREDENTIALS_RELATIVE_URI` and `AWS_REGION`, are accepted. |

---

### Downloads

The settings of the file download module (`web-download`). Every one of them is read whatever `ASCEND_MODULES` holds, so a wrong value refuses startup even with the module off.

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `ASCEND_MODULES` | empty | Comma-separated list of switched on modules. The module `web-download` switches the download and kept file tools and routes on. Without it they are not registered at all and the service behaves as before. The development compose line is `ASCEND_MODULES=${COMPOSE_PROFILES:-}`, so the `web-download` compose profile switches it on. The standalone line is `ASCEND_MODULES=${ASCEND_MODULES:-web-download}`. Added by `add-file-download`. |
| `DOWNLOAD_MAX_BYTES` | `104857600` | Largest file in bytes (100 MiB), on every route: checked against `Content-Length` first and against the byte count always on the direct fetch, and the per-connection cap of the tunnel listener of the browser download context plus the size watchdog on the browser route, which also covers a file the browser would show instead of saving, because the step turns it into a download. The `clamav` service of `compose.ascend-web-hunter.yaml` writes the same value into the `clamd.conf` it mounts as `StreamMaxLength` (the top-level config `clamd-conf`), so a larger value raises that scanner limit too. clamd's `MaxFileSize` follows `DOWNLOAD_ZIP_MAX_ENTRY_BYTES` instead. `MaxScanSize`, the bytes clamd scans inside one file with unpacked archive members counted, keeps clamd's default of 400 MiB and does not follow this setting, so with the scan on a file whose scanned content passes 400 MiB is refused with `malware_detected`. Added by `add-file-download`. |
| `DOWNLOAD_TIMEOUT_SECONDS` | `300` | Wall clock in seconds for one download, all automated steps together. A slower download answers `download_timeout`. Added by `add-file-download`. |
| `DOWNLOAD_MAX_CONCURRENT` | `2` | Downloads running at once in one process. One more is refused with 503 `too_many_downloads`. Each instance counts its own, because the limit guards that instance's temporary disk and memory. Added by `add-file-download`. |
| `DOWNLOAD_BUSY_RETRY_AFTER_SECONDS` | `10` | The `Retry-After` of a `too_many_downloads` refusal. Refused at startup when zero or negative. Added by `add-file-download`. |
| `RATE_LIMIT_DOWNLOAD` | `60/minute` | Flood-protection limit that covers `web_download_file` and `POST /api/v2/web/downloads` with one budget per caller across both surfaces and every instance, stored in `REDIS_URL` under the key prefix `ascend-web-hunter`. Every other download and kept file operation keeps `RATE_LIMIT_DEFAULT`. Refused at startup when it is not a valid limit string. Added by `add-file-download`. |
| `DOWNLOAD_LIST_DEFAULT_LIMIT` | `20` | Page size of the download and kept file lists when the call names no `limit`. Refused at startup when below 1 or above `DOWNLOAD_LIST_MAX_LIMIT`. Added by `add-file-download`. |
| `DOWNLOAD_LIST_MAX_LIMIT` | `100` | Largest `limit` of the download and kept file lists. Refused at startup when below 1. Added by `add-file-download`. |
| `DOWNLOAD_FILE_NAME_MAX_LENGTH` | `200` | Longest file name in characters. A longer caller name is refused, a longer server name is cut to it with its extension kept. Refused at startup when below 1. Added by `add-file-download`. |
| `DOWNLOAD_ZIP_MAX_ENTRIES` | `10000` | Most entries a downloaded zip may hold. The count in the zip's end record is read first and the central directory is counted against it, so a zip with more entries, or with a count that understates them, is refused with `file_type_not_allowed` before its entry list is read. Refused at startup when below 1. Added by `add-file-download`. |
| `DOWNLOAD_ZIP_MAX_ENTRY_BYTES` | `419430400` | Largest unpacked size in bytes (400 MiB) one entry of a downloaded zip may declare. After the entry count check, the entry list is read and a zip with an entry that declares more is refused with `file_type_not_allowed` and a detail that names this setting, before the scan, whatever `DOWNLOAD_SCAN_MODE` is. The `clamav` service of `compose.ascend-web-hunter.yaml` writes the same value into its `clamd.conf` as `MaxFileSize`, because clamd cuts an archive member above `MaxFileSize` to that size and answers `OK` for the rest unread. The default equals clamd's default `MaxScanSize` of 400 MiB. While `DOWNLOAD_SCAN_MODE` is `clamav`, every entry is also unpacked in a stream, 1 MiB at a time and never whole into memory, before the scan, and the zip is refused with `file_type_not_allowed` when an entry really unpacks to more than this setting, when an entry unpacks to another size than it declares, or when all entries together unpack to more than 419430400 bytes. Encrypted entries are skipped, because clamd names them anyway. Refused at startup when below 1. Added by `add-file-download`, owner decisions 100 of 2026-11-16 and 104 of 2026-11-17. |
| `DOWNLOAD_ZIP_MAX_DIRECTORY_BYTES` | `8388608` | Largest central directory, the entry list at the end of a zip, in bytes (8 MiB). Its size is read from the end record of the zip, and a zip with a larger one is refused with `file_type_not_allowed` before the entry list is read, so a huge entry list never reaches memory. Refused at startup when below 1. Added by `add-file-download`, 2026-11-17. |
| `DOWNLOAD_WATCHDOG_INTERVAL_SECONDS` | `0.5` | How often the size watchdog of the browser download step reads the partial file. Refused at startup when zero or negative. Added by `add-file-download`. |
| `DOWNLOAD_BUDGET_COUNTER_EXPIRY_DAYS` | `40` | Days after the start of its month that the monthly budget counter in Redis expires. Refused at startup when below 31, the longest month. Added by `add-file-download`. |
| `DOWNLOAD_LINK_TTL_SECONDS` | `86400` | Lifetime in seconds of a presigned download link (24 hours). Refused at startup above `86400`. Added by `add-file-download`. |
| `DOWNLOAD_TEMP_DIR` | the system temp path | The folder under which download streams land. The service always works in its own subfolder `ascend-web-hunter-downloads` of it and never writes or deletes anything else there, so a shared folder such as `/tmp` is safe. Each download gets its own file in that subfolder, deleted whatever the outcome. Files of that subfolder older than `DOWNLOAD_TIMEOUT_SECONDS` are removed at startup. An empty value means the system temp path. Added by `add-file-download`. |
| `DOWNLOAD_ALLOWED_FAMILIES` | `pdf,image,archive,text,office` | File families that may be stored. An unknown name is refused at startup. Executables, HTML, SVG and script files are refused whatever this holds. Added by `add-file-download`. |
| `DOWNLOAD_S3_BUCKET` | `web-hunter-downloads` | The bucket of temporary downloads and nothing else, never `knowledge-base`. Its lifecycle rule `ascend-web-hunter-download-expiry` covers the whole bucket. Added by `add-file-download`. |
| `DOWNLOAD_KEPT_S3_BUCKET` | `web-hunter-files` | The bucket of kept files and nothing else, never `knowledge-base`. No lifecycle rule is set on it. Refused at startup when equal to `DOWNLOAD_S3_BUCKET`. Added by `add-file-download`. |
| `DOWNLOAD_SCAN_MODE` | `off` | `off` or `clamav`. With `clamav` every new file is scanned by clamd before it is stored, and a scanner that cannot be reached refuses the download with `scanner_unavailable`. Added by `add-file-download`. |
| `CLAMAV_HOST` | `clamav` | Host name of clamd, read only when `DOWNLOAD_SCAN_MODE` is `clamav`. Added by `add-file-download`. |
| `CLAMAV_PORT` | `3310` | Port of clamd, read only when `DOWNLOAD_SCAN_MODE` is `clamav`. Added by `add-file-download`. |
| `CLAMAV_TIMEOUT_SECONDS` | `60` | Longest time in seconds of one scan. Added by `add-file-download`. |
| `DOWNLOAD_MONTHLY_BUDGET_BYTES` | `10000000000` | Bytes one tenant may store through downloads in one calendar month (10 GB). A deduplicated download and a keep add nothing. A download past it answers `download_budget_exceeded`. Refused at startup when zero or negative. Added by `add-file-download`. |
| `DOWNLOAD_MONTHLY_TOTAL_BUDGET_BYTES` | `50000000000` | Bytes all tenants together may store through downloads in one calendar month (50 GB). It is counted, rebuilt and expired the same way as the budget of one tenant, in the Redis counter `download_budget_total:{yyyy-MM}`. A download past it answers `download_budget_exceeded` with a detail that names the budget of all tenants. Refused at startup when zero or negative. Added by `add-file-download`, owner decision 106 of 2026-11-17. |
| `DOWNLOAD_KEPT_MAX_BYTES` | `10000000000` | Most bytes one tenant may keep in `DOWNLOAD_KEPT_S3_BUCKET` (10 GB). A keep that would pass it is refused with `download_budget_exceeded`, a detail that names this setting and no `Retry-After`, because only deleting kept files makes room. Keeping a file that is already kept counts nothing. Refused at startup when zero or negative. Added by `add-file-download`, owner decision 106 of 2026-11-17. |
| `DOWNLOAD_BUDGET_TIME_ZONE` | `Europe/Warsaw` | Time zone of the month boundary of the budget. Refused at startup when it is not a known zone. Added by `add-file-download`. |
| `DOWNLOAD_RETENTION_SECONDS` | `86400` | How long after its last download a file is deleted (24 hours). Refused at startup when zero, negative or above `86400`. Added by `add-file-download`. |
| `DOWNLOAD_RETENTION_SWEEP_SECONDS` | `900` | Interval in seconds of the retention sweep (15 minutes). Refused at startup when zero or negative. Added by `add-file-download`. |
| `DOWNLOAD_STORE_LOCK_SECONDS` | `300` | Lease in seconds of the Redis lock `download_lock:{tenantId}:{sha256}` that lets one download at a time find and store one new file, and the longest wait of a second download for it before `storage_unavailable`. Refused at startup when zero or negative, and while `DOWNLOAD_SCAN_MODE` is `clamav` when not above `CLAMAV_TIMEOUT_SECONDS`. Added by `add-file-download`. |
| `DOWNLOAD_EXPIRY_RULE_DAYS` | `2` | Days after its last write that the bucket lifecycle rule deletes an object of `DOWNLOAD_S3_BUCKET`, the safety net beside the sweep. Refused at startup below 2, because a lifecycle rule counts whole days. Added by `add-file-download`. |


How the settings work together:

1. A download streams to one file under `DOWNLOAD_TEMP_DIR`, never into memory, and that file is deleted whatever the outcome. A file the browser would show instead of saving is no exception: the browser download step turns its answer into a download, so the browser writes it to disk too. The byte limit of one download is the smallest of `DOWNLOAD_MAX_BYTES`, what is left of the tenant's `DOWNLOAD_MONTHLY_BUDGET_BYTES` this month and what is left of `DOWNLOAD_MONTHLY_TOTAL_BUDGET_BYTES` for all tenants this month. When a budget is the limit that stops a file, the answer is `download_budget_exceeded` with a `Retry-After` until the next month starts in `DOWNLOAD_BUDGET_TIME_ZONE`.
2. Every answer carries a link presigned for `OBJECT_STORE_S3_PUBLIC_ENDPOINT` and valid for `DOWNLOAD_LINK_TTL_SECONDS`. With `web-download` in `ASCEND_MODULES` and that address empty, the service refuses to start.
3. A downloaded file is deleted `DOWNLOAD_RETENTION_SECONDS` after its last download by a sweep every `DOWNLOAD_RETENTION_SWEEP_SECONDS`. The lifecycle rule `ascend-web-hunter-download-expiry` on `DOWNLOAD_S3_BUCKET` deletes anything the sweep missed `DOWNLOAD_EXPIRY_RULE_DAYS` days after its last write. A kept file in `DOWNLOAD_KEPT_S3_BUCKET` has no expiry and stays until it is deleted.
4. With `DOWNLOAD_SCAN_MODE` set to `clamav`, every new file goes to clamd at `CLAMAV_HOST` and `CLAMAV_PORT` before it is stored. A file clamd names is refused with `malware_detected`. The development `clamav` service sets `AlertExceedsMax`, `AlertEncrypted` and `AlertEncryptedArchive` to `yes` in the `clamd.conf` it mounts, so a file clamd could not check whole, because it passes a scan limit or is encrypted, is named too (signatures starting with `Heuristics.Limits.Exceeded` or `Heuristics.Encrypted`) and refused with `malware_detected`. A clamd run elsewhere needs the same three lines in its `clamd.conf`, and also `StreamMaxLength` at least `DOWNLOAD_MAX_BYTES` and `MaxFileSize` at least `DOWNLOAD_ZIP_MAX_ENTRY_BYTES`. A clamd that cannot be reached or does not answer within `CLAMAV_TIMEOUT_SECONDS` refuses the download with `scanner_unavailable`. A deduplicated download of a file that was stored while the scan was off, so its scan reads `skipped`, is scanned now, and a file clamd names is then deleted and refused with `malware_detected`. A deduplicated download of a file that was already scanned keeps that scan result. In the development stack the `clamav` service runs only while `COMPOSE_PROFILES` holds `clamav` next to `web-download`. It runs with a read-only root file system, every Linux capability dropped except `CHOWN`, `DAC_OVERRIDE`, `SETGID` and `SETUID`, no new privileges, 1 CPU, 4 GiB of memory and 128 processes, on its own network `clamav-scan` that only `ascend-web-hunter` shares. The standalone bundle has no `clamav` service.
5. `DOWNLOAD_MAX_CONCURRENT` downloads run at once in one process, and one more is refused with `too_many_downloads` and a `Retry-After` of `DOWNLOAD_BUSY_RETRY_AFTER_SECONDS`. `RATE_LIMIT_DOWNLOAD` is a separate budget per caller that the REST route and the MCP tool share.
---

### Choosing values

- **Several copies**: the copy count, the trusted proxy list and the two edge proxy waits are in the tables above.
  Every copy shares its state through Redis, so a Redis outage makes each copy fall back to its own memory for rate
  limits and keep each NoVNC flow in the copy that opened it until Redis returns, and in that time no copy remembers a
  tier or reads or saves a stored session. Several
  copies need `NOVNC_PUBLIC_URL` set to the edge proxy,
  `http://127.0.0.1:7021` on the development host, or to the fixed ngrok domain with `https://`. Copies run only in
  the development stack and in Kubernetes, the standalone bundle runs one container without the edge proxy. See
  [ADR-021](architecture/decisions/ADR-021-several-containers-behind-an-edge-proxy.md).

- **`READ_TOTAL_BUDGET`**: 90 s is the default; tune up if your typical Playwright sites take more than 30 s
  per render, tune down if a chat assistant is the caller and 30 s already feels broken.
- **`PLAYWRIGHT_HEADLESS`**: `false` is the stealth-friendly posture and matches the Docker image, which runs
  two Xvfb screens: the automatic browser tiers draw headed on `AUTOMATIC_BROWSER_DISPLAY`, which nobody can view,
  and only the NoVNC windows draw on `NOVNC_DISPLAY`, the screen the human sees. Flip to `true` only when there is
  no display server (lightweight CI, bare-metal headless host).
- **`PUBLIC_VNC_URL` vs `SELENIUM_BROWSER_VNC_URL`**: the public URL is what gets returned in the 428 body
  for the human; the local URL is the in-cluster fallback when Ngrok cannot be reached. The dynamic Ngrok
  path uses `http://ngrok-ascend-web-hunter:4040/api/tunnels` to discover the active public URL at runtime. The
  Ngrok container is on the network `web-hunter-edge` only, which every copy joins, so only the copies and the edge
  proxy reach that agent API. In the standalone bundle it is on the network `web-hunter-ngrok` only, shared with the one
  service container.
- **`READ_TOTAL_BUDGET` and `STRATEGY_DURATION_SECONDS` histogram buckets**: the metrics histogram buckets at
  `[0.1, 0.5, 1, 2, 5, 10, 30, 60, 90, 120, 300, 600]` cover up to NoVNC's full timeout. If you raise the
  budget past 90 s, also widen the histogram buckets so the upper tail is observable.
