# ascend-web-hunter

*SearXNG meta-search and multi-tier content extraction for the AscendAI platform.*

[![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.136-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Playwright](https://img.shields.io/badge/Playwright-1.60-2EAD33?logo=playwright&logoColor=white)](https://playwright.dev/)
[![Coverage](https://img.shields.io/badge/coverage-100%25-4c1)](#)
[![License](https://img.shields.io/badge/license-MIT-blue)](../../LICENSE)

---

### What it is

ascend-web-hunter is a Python microservice (port 7021) that exposes two surfaces over one process: a REST API for
direct callers and an MCP server for AI agents. It runs SearXNG queries and reads pages through a seven-tier
escalation chain that walks from cheap HTTP fetches to a remote browser session humans can drive over VNC.

Pages get extracted by whichever tier wins first. WAFs (Cloudflare, Turnstile), login walls, and JavaScript
gating each trigger the next tier rather than a generic failure. Clearance cookies and authenticated sessions
land in Redis so the next request to the same domain reuses them.

---

### Quick start

The scrapper compose file is `include:`-d by the main `compose.yaml` at the repo root, so every command runs
against the main file (no `-f` flag).

Set `SEARXNG_SECRET` in the repo-root `.env` first. Compose refuses to start without it, and SearXNG refuses to boot
without it. It must be at least 32 characters, unique to this deployment, and not the literal `ultrasecretkey`.

Bring up the full stack from the repo root:

```bash
docker compose up -d --build
```

Rebuild and recreate only this service after a code change (everything else stays running):

```bash
docker compose up -d --build --force-recreate ascend-web-hunter
```

Tail the logs:

```bash
docker compose logs --tail 80 -f ascend-web-hunter
```

Hit the health endpoint to verify:

```bash
curl http://localhost:7021/health
```

Local development without Docker is in [docs/running.md](docs/running.md).

#### Several copies

The service runs as `WEB_HUNTER_REPLICAS` copies (default 1) behind the edge proxy `ascend-web-hunter-edge`, the one
published port 7021. The proxy spreads requests over the copies and routes `/novnc/<host name>/` to the desktop of the
copy that opened a window. The agent reaches every copy by the service name. To run two copies, set these two lines in
the root `.env`, because several copies need the NoVNC address of the proxy:

```text
WEB_HUNTER_REPLICAS=2
NOVNC_PUBLIC_URL=http://127.0.0.1:7021
```

Then recreate the service and the proxy, the same command in PowerShell and Unix shells:

```bash
docker compose up -d ascend-web-hunter ascend-web-hunter-edge
```

Check that every copy is healthy:

```bash
docker compose ps ascend-web-hunter
```

Each copy adds its own memory limit. A copy that stops does not drain: calls already running on it fail, and new calls go
to the other copies. Why and how is in
[ADR-021](docs/architecture/decisions/ADR-021-several-containers-behind-an-edge-proxy.md).

Copies and the edge proxy run in the development stack and in Kubernetes only. The standalone bundle in
[deploy-standalone/](deploy-standalone/README.md) runs the service as one container named `ascend-web-hunter` that
publishes port 7021 itself, with no edge proxy.

---

### Architecture

The strategy chain escalates one tier at a time, bounded by `READ_TOTAL_BUDGET=90s`. NoVNC is the terminal
strategy and exits the loop with a 428 response that asks the human to solve the challenge out-of-band.

```mermaid
graph TB
    Client[Client / Agent]
    REST[REST API<br/>/api/v1/web/search<br/>/api/v2/web/read]
    MCP[MCP Server<br/>web_search, web_read]
    Reader[WebReader<br/>strategy chain]
    BS[1: BeautifulSoup<br/>curl_cffi + Chrome120]
    TR[2: Trafilatura<br/>curl_cffi + Chrome120]
    PW[4: Playwright Stealth<br/>singleton Chromium]
    PR[4a: Patchright<br/>patched Chromium]
    CF[4b: Camoufox<br/>Firefox fingerprint]
    CR[5: Crawlee Adaptive]
    NV[6: NoVNC<br/>human intervention]
    Redis[(Redis<br/>session cookies<br/>tier memory)]
    SX[SearXNG]

    Client --> REST
    Client -.MCP transport.-> MCP
    REST --> Reader
    MCP --> Reader
    Reader --> BS
    BS -.miss.-> TR
    TR -.miss.-> PW
    PW -.miss.-> PR
    PR -.miss.-> CF
    CF -.miss.-> CR
    CR -.miss.-> NV
    BS & TR -.cf_clearance.-> Redis
    NV -.session.-> Redis
    REST -.search.-> SX
    MCP -.search.-> SX
```

Full architecture in [docs/architecture/](docs/architecture/), strategy chain rationale in
[ADR-001](docs/architecture/decisions/ADR-001-multi-tier-extraction-strategy.md), budget and singleton
browser rationale in
[ADR-005](docs/architecture/decisions/ADR-005-strategy-budget-and-singleton-chromium.md).

---

### Features

- **Two surfaces, one process.** REST under `/api/v1`, `/api/v2` and MCP at `/mcp`. Same orchestrator behind
  both. See [docs/api-examples.md](docs/api-examples.md).
- **Seven-tier escalation chain.** Cheap tiers handle the easy 80%, patched browser tiers (`4a-patchright`,
  `4b-camoufox`) cover the sites that fingerprint stock Playwright, the rest escalates to Crawlee and NoVNC for
  the irreducible human-needed cases.
- **PSL-aware cookie persistence.** Clearance cookies keyed by registrable domain via `tldextract`, the private
  suffixes included. Sites under shared ccTLDs (`*.co.uk`, `*.com.au`) and owners of shared hosts (`*.github.io`)
  stay isolated, and each stored cookie goes only to the hosts, paths and schemes it matches. See
  [ADR-002](docs/architecture/decisions/ADR-002-cloudflare-cookie-persistence-redis.md) and
  [ADR-012](docs/architecture/decisions/ADR-012-connect-time-address-pinning.md).
- **Pinned browser requests.** Every browser tier reaches the network only through a local tunnel of the
  service. The tunnel resolves each host once, refuses any address the SSRF guard refuses, connects only to the
  checked address and copies bytes, so the browser keeps its own TLS and a name rebound to a private address
  after the check is never connected to. WebSockets are closed. See the 2026-11-09 amendment of
  [ADR-012](docs/architecture/decisions/ADR-012-connect-time-address-pinning.md).
- **Singleton Chromium.** One browser process across requests, per-request context. Saves ~1 second per
  Playwright invocation versus the per-request launch pattern.
- **Budget-bounded reads.** `READ_TOTAL_BUDGET=90s` caps wall-clock across tiers 1-5. NoVNC exempt.
- **Structured extraction.** `output_format` `structured` adds embedded JSON-LD, OpenGraph and microdata
  in `metadata`; `schema` extracts caller-defined JSON through a configurable model endpoint with
  self-healing per-domain selector recipes; `tables` returns HTML tables as rows; `screenshot` returns
  a base64 PNG from the serving browser tier.
- **Observability ready.** `/health` (liveness), `/ready` (dependency probes), `/metrics` (Prometheus
  counters), `X-Request-ID` middleware on every response.
- **Remote CAPTCHA solving via Ngrok.** Solve from a phone, no SSH required. Several viewers can open the
  same window at once, and they share one mouse and one keyboard. See
  [ADR-003](docs/architecture/decisions/ADR-003-novnc-ngrok-captcha-intervention.md).
- **Saved logins and windows you can close.** A saved login counts while it holds a cookie, a localStorage
  entry or an IndexedDB record the site set on its own origin, and the browser tiers restore all three. The
  Firebase databases that hold no login, its heartbeat database for example, do not count.
  `GET /api/v2/session/interventions`
  lists the open NoVNC windows, `DELETE /api/v2/session/interventions/{flow_id}` (MCP
  `session_cancel_intervention`) closes one and frees its slot, and the session status names how the last window
  ended in `last_window`. See [docs/api-examples.md](docs/api-examples.md).
- **Polling crawl jobs.** `POST /api/v1/crawl/jobs` (answer 202), status, list and cancel, plus the
  `crawl_submit`, `crawl_job_status`, `crawl_list_jobs` and `crawl_cancel_job` MCP tools. Several
  instances share one crawl through Lua-claimed URLs in Redis with per-domain politeness; results land
  in Floci under `tenant/<tenantId>/`; recrawls copy unchanged pages forward server-side. Every seed,
  discovered link, redirect hop, robots.txt and sitemap fetch passes the same SSRF guard and
  connect-time pinning as a single read. A crawl job ignores the rules and `Crawl-delay` of robots.txt
  unless the caller sends `respect_robots` true. The sitemaps robots.txt names and the
  `CRAWL_DEFAULT_DELAY_SECONDS` delay per domain apply either way.
  Honest ceiling: the hundreds-of-thousands-of-pages class per
  job across several workers. See
  [ADR-019](docs/architecture/decisions/ADR-019-crawl-jobs.md).
- File downloads, on while `ASCEND_MODULES` holds `web-download`. `POST /api/v2/web/downloads` (MCP
  `web_download_file`) fetches one file through the same guard and pinning as a read, checks its type from its
  first bytes, optionally scans it with clamd, and stores it per tenant in its own bucket. Every answer carries a
  presigned link valid for up to 24 hours, and a file is deleted 24 hours after its last download unless it is
  kept with `POST /api/v2/web/downloads/{download_id}/keep`. A site behind a wall goes through the browser tiers
  and, when they fail, the same NoVNC help as a read. See
  [ADR-020](docs/architecture/decisions/ADR-020-file-downloads.md) and [docs/api-examples.md](docs/api-examples.md).

---

### Configuration

Settings live in [src/config/config.py](src/config/config.py), bound through pydantic-settings against env vars
and `.env`. The most-used variables:

| Variable             | Default                            | Purpose                                              |
| :------------------- | :--------------------------------- | :--------------------------------------------------- |
| `API_PORT`           | `7021`                             | Service port                                         |
| `SEARXNG_BASE_URL`   | `http://localhost:9020`            | SearXNG meta-search instance                         |
| `BROWSER_SANDBOX_ENABLED` | `true`                        | Run every Chromium with its sandbox                    |
| `CAMOUFOX_ENABLED` | `true`                               | Route reads through the 4b-camoufox tier               |
| `TIER_MEMORY_TTL_SECONDS` | `86400`                       | TTL in seconds for the per-domain tier memory          |
| `NETWORKIDLE_POLL_MS` | `1000`                          | Page-quiet poll interval in milliseconds for browser tiers |
| `SCROLL_PAUSE_MS` | `200`                                | Pause in milliseconds between two scroll steps         |
| `REDIS_URL`          | `redis://127.0.0.1:6379/0`         | Redis for cookie persistence                         |
| `READ_TOTAL_BUDGET`  | `90.0`                             | Wall-clock cap across the strategy chain (seconds)   |
| `PLAYWRIGHT_HEADLESS`| `false`                            | Headless Chromium; flip to `true` in CI / no X       |
| `PUBLIC_VNC_URL`     | `http://localhost:7900`            | NoVNC URL (or `http://ngrok-ascend-web-hunter:4040/api/tunnels`) |
| `NOVNC_TIMEOUT_SECONDS` | `600`                           | NoVNC monitor task lifetime                          |
| `NOVNC_MAX_CONCURRENT_FLOWS` | `4`                      | Maximum concurrent intervention windows per container |
| `NOVNC_DISPLAY_SIZE` | `1920x1080`                      | Size of the screen the human sees, read by Xvfb and the service |
| `NOVNC_DISPLAY` | empty, `:99` in the image             | X screen of the NoVNC windows, the only screen the viewer shows |
| `AUTOMATIC_BROWSER_DISPLAY` | empty, `:98` in the image | X screen of the automatic browser tiers, which no viewer shows |
| `AUTOMATIC_BROWSER_DISPLAY_SIZE` | `1920x1080`          | Size of the automatic browser screen                  |
| `NOVNC_WINDOW_WIDTH_PX` | `1280`                      | Width in pixels of each intervention window          |
| `NOVNC_WINDOW_HEIGHT_PX` | `800`                      | Height in pixels of each intervention window         |
| `NOVNC_WINDOW_CASCADE_OFFSET_PX` | `48`                | Cascade step in pixels between intervention windows  |
| `NOVNC_FLOW_LEASE_GRACE_SECONDS` | `30.0`              | Teardown grace before a held flow is reclaimed       |
| `NOVNC_FLOW_SWEEP_INTERVAL_SECONDS` | `30.0`           | Interval in seconds between lease-sweeper runs       |
| `NOVNC_FLOW_CANCEL_GRACE_SECONDS` | `10.0`             | Bounds reclamation, shutdown and a window close      |
| `NOVNC_BUSY_RETRY_AFTER_SECONDS` | `30`                | Short poll interval in the 409 Retry-After header    |
| `NOVNC_PUBLIC_URL` | unset                            | One base address shared by every container; unset keeps `PUBLIC_VNC_URL` |
| `RATE_LIMIT_DEFAULT` | `1200/minute`                    | Flood-protection rate limit for REST routes and MCP tools |
| `ALLOWED_PRIVATE_HOSTS` | empty                         | Hosts the URI fetch guard may reach even at a private address; leave empty, only an e2e sweep sets it |
| `CHALLENGE_DETECTION_MAX_BYTES` | `50000`                  | Prefix length scanned by the vendor, structure and phrase families |
| `CHALLENGE_WALL_MAX_BYTES` | `50000`                      | Page size under which a 403, 429 or 503 body counts as small, and under which the word floor is computed |
| `CHALLENGE_SCORE_THRESHOLD` | `100`                      | Score at or above which a page is a wall |
| `CHALLENGE_RICH_CONTENT_WORDS` | `150`                  | Extracted words at or above which the rich-content guard fires |
| `CHALLENGE_FORM_DOMINANCE_RATIO` | `0.6`               | Share of visible text inside forms at or above which form dominance fires |
| `CHALLENGE_MIN_WORDS_PER_KB` | `2.0`                     | Extracted words per kilobyte of HTML under which thin text fires |
| `CHALLENGE_THIN_LINK_COUNT` | `5`                        | Fewer anchors with href than this fires few links |
| `CHALLENGE_RICH_LINK_COUNT` | `20`                       | At least this many anchors with href fires the many-links guard |
| `CHALLENGE_SHAPE_MAX_BYTES` | `500000`                   | Bounds the extraction the shape family uses |
| `CHALLENGE_WEIGHT_DEFINITIVE_HEADER` | `200`            | Weight of the definitive_header signal |
| `CHALLENGE_WEIGHT_INTERSTITIAL_STRUCTURE` | `80`       | Weight of the interstitial_structure signal |
| `CHALLENGE_WEIGHT_VENDOR_SCRIPT` | `60`                   | Weight of the vendor_script signal |
| `CHALLENGE_WEIGHT_VENDOR_PRESENCE` | `30`               | Weight of the vendor_presence signal |
| `CHALLENGE_WEIGHT_STATUS_EMPTY_BODY` | `200`             | Weight of the status_empty_body signal |
| `CHALLENGE_WEIGHT_STATUS_SMALL_BODY` | `50`              | Weight of the status_small_body signal |
| `CHALLENGE_WEIGHT_STATUS_LARGE_BODY` | `20`              | Weight of the status_large_body signal |
| `CHALLENGE_WEIGHT_CAPTCHA_INPUT` | `50`                   | Weight of the captcha_input signal |
| `CHALLENGE_WEIGHT_CAPTCHA_ELEMENT` | `40`                 | Weight of the captcha_element signal |
| `CHALLENGE_WEIGHT_FORM_DOMINANCE` | `40`                | Weight of the form_dominance signal |
| `CHALLENGE_WEIGHT_SCRIPT_ONLY_BODY` | `40`              | Weight of the script_only_body signal |
| `CHALLENGE_WEIGHT_THIN_TEXT` | `20`                       | Weight of the thin_text signal |
| `CHALLENGE_WEIGHT_FEW_LINKS` | `20`                       | Weight of the few_links signal |
| `CHALLENGE_WEIGHT_NO_ARTICLE` | `20`                      | Weight of the no_article signal |
| `CHALLENGE_WEIGHT_RICH_CONTENT` | `-70`                  | Weight of the rich_content guard signal |
| `CHALLENGE_WEIGHT_MANY_LINKS` | `-20`                    | Weight of the many_links guard signal |
| `CHALLENGE_WEIGHT_PHRASE_TITLE` | `60`                   | Weight of the phrase_title signal |
| `CHALLENGE_WEIGHT_PHRASE_BODY` | `30`                    | Weight of the phrase_body signal |
| `EXTRACTION_SCHEMA_MAX_BYTES` | `16384`                    | Maximum size in bytes of the caller-supplied extraction schema |
| `EXTRACTION_LLM_BASE_URL` | empty                          | Base URL of the OpenAI-compatible extraction endpoint; empty turns the schema format off |
| `EXTRACTION_LLM_MODEL` | empty                           | Model name sent to the extraction endpoint |
| `EXTRACTION_LLM_API_KEY` | empty                          | API key for the extraction endpoint, read from the repository `.env` file only |
| `EXTRACTION_LLM_MAX_INPUT_CHARS` | `60000`                 | Characters of the cleaned page markup sent to the extraction endpoint before the cap cuts them |
| `EXTRACTION_LLM_TIMEOUT_SECONDS` | `60`                   | Timeout in seconds for one extraction model call |
| `RECIPE_TTL_SECONDS` | `604800`                          | TTL in seconds for a stored extraction recipe |
| `RECIPE_SELECTOR_MAX_CHARS` | `512`                      | Maximum characters of one stored CSS selector |
| `DOCUMENT_MAX_BYTES` | `52428800`                        | Maximum bytes fetched for one routed PDF, image or audio file |
| `BROWSER_RESPONSE_MAX_BYTES` | `52428800`                | Maximum bytes the browser tunnel carries from a site on one connection |
| `BROWSER_TUNNEL_CONNECT_TIMEOUT_SECONDS` | `10.0`    | Longest wait for a browser request head and for one connection of the browser tunnel. |
| `BROWSER_TUNNEL_IDLE_TIMEOUT_SECONDS` | `60.0`       | Longest time a browser tunnel connection may carry no bytes in either direction. |
| `BROWSER_TUNNEL_MAX_CONNECTIONS` | `256`             | Most connections the browser tunnel carries at once. A connection above it answers 503. |
| `DOCLING_SERVE_URL` | `http://docling-serve:5001`          | Base URL of the docling-serve conversion service; empty turns the PDF route off |
| `ASCEND_OCR_URL` | `http://ascend-ocr:7022`                | Base URL of the ascend-ocr service; empty turns the image route off |
| `OCR_ROUTE_TIMEOUT_SECONDS` | `300`                       | Timeout in seconds polling one ascend-ocr job |
| `OCR_DELETE_DRAIN_SECONDS` | `5`                          | Seconds shutdown waits for the background ascend-ocr job deletes before it cancels them |
| `AUDIO_SCRIBE_URL` | `http://ascend-audio-scribe:7017`   | Base URL of the ascend-audio-scribe service; empty turns the audio route off |
| `READ_CACHE_PURGE_RECONNECT_SECONDS` | `5`                | Wait in seconds between two connection attempts of the read cache purge subscriber |
| `CRAWL_MAX_SEEDS` | `20`                                     | Most seeds in one crawl request |
| `CRAWL_MAX_PATTERNS` | `50`                                  | Most include patterns and most exclude patterns in one crawl request |
| `CRAWL_MAX_DEPTH` | `5`                                        | Largest `max_depth` a crawl request may ask for |
| `CRAWL_DEFAULT_DEPTH` | `2`                                  | `max_depth` when the request has none |
| `CRAWL_MAX_PAGES` | `10000`                                   | Largest `page_budget` a crawl request may ask for |
| `CRAWL_DEFAULT_PAGE_BUDGET` | `100`                          | `page_budget` when the request has none |
| `CRAWL_RESULT_S3_BUCKET` | `web-hunter-crawls`                 | Bucket of the crawl results |
| `CRAWL_RESULT_S3_PREFIX` | `crawl-results/`                   | Key prefix of the crawl results after the tenant prefix |
| `CRAWL_JOB_RETENTION_SECONDS` | `604800`                     | Lifetime of job records, frontier keys and recrawl state in Redis. Result objects expire within one day after it through a bucket lifecycle rule in whole days, which needs `s3:GetLifecycleConfiguration` and `s3:PutLifecycleConfiguration` |
| `CRAWL_DOMAIN_CONCURRENCY` | `2`                            | Pages of one domain read at once, all instances together |
| `CRAWL_DEFAULT_DELAY_SECONDS` | `1`                         | Least time between two fetches of one domain |
| `CRAWL_PROXY_URL` | empty                                    | Customer proxy for crawl fetches only |
| `CRAWL_CLAIM_LEASE_SECONDS` | `120`                         | Lifetime of a page claim, renewed while its worker reads the page |
| `CRAWL_CLAIM_MAX_EXPIRIES` | `2`                           | Claim expiries after which a URL counts as failed |
| `CRAWL_WORKER_CONCURRENCY` | `4`                           | Crawl worker tasks each instance starts |
| `CRAWL_WORKER_IDLE_SECONDS` | `1`                           | Wait of a worker that found nothing to claim |
| `CRAWL_POLL_AFTER_SECONDS` | `5`                            | The `poll_after_seconds` hint of a crawl submission |
| `CRAWL_ROBOTS_MAX_BYTES` | `512000`                         | Most bytes read from one robots.txt, the rest of a larger file is ignored |
| `OBJECT_STORE_S3_ENDPOINT` | `http://localhost:4566`           | Address of the S3-compatible store |
| `OBJECT_STORE_S3_PUBLIC_ENDPOINT` | `http://localhost:4566`    | The address ascend-ocr signs its result addresses with and download links are signed for. An OCR result on any other address is the routing error `result_failed`. The OCR download itself goes to the same path and query on `OBJECT_STORE_S3_ENDPOINT`, with the signed host and port in the `Host` header. Required while downloads are on |
| `OBJECT_STORE_S3_ACCESS_KEY` | empty                        | Access key of the store. The development compose file sets the local Floci key `admin` when unset |
| `OBJECT_STORE_S3_SECRET_KEY` | empty                        | Secret key of the store. The development compose file sets the local Floci key `password` when unset |
| `ASCEND_MODULES` | empty                                      | Switched-on modules. `web-download` turns file downloads on |
| `DOWNLOAD_MAX_BYTES` | `104857600`                            | Largest downloaded file in bytes |
| `RATE_LIMIT_DOWNLOAD` | `60/minute`                           | Rate limit of `web_download_file` and `POST /api/v2/web/downloads`, one budget for both |
| `DOWNLOAD_SCAN_MODE` | `off`                                  | Malware scan of new downloads, `off` or `clamav` |

Full settings reference in [docs/configuration.md](docs/configuration.md).

---

### Agent skill

A drop-in skill ships at [../../.agents/skills/ascend-web-hunter/SKILL.md](../../.agents/skills/ascend-web-hunter/SKILL.md),
imported from [agent-standards](https://github.com/Lukk17/agent-standards). Copy
[../../.agents/skills/ascend-web-hunter/](../../.agents/skills/ascend-web-hunter/) into your agent's skills folder
(`.claude/skills/`, `.agents/skills/`, `.opencode/skills/`) and the agent picks it up automatically. The
skill covers search, read, the session establish/status/clear endpoints, closing a NoVNC window by its `flow_id`,
the `human_intervention_required` and `novnc_busy` problem bodies, the captcha-solve-then-resume flow, and downloading and keeping a file.

---

### Docs map

| File | What's in it |
| :--- | :--- |
| [docs/running.md](docs/running.md) | Local Python and Docker run instructions, MCP client setup |
| [deploy-standalone/README.md](deploy-standalone/README.md) | Copy-and-run bundle for deploying this stack to a host of its own |
| [docs/api-examples.md](docs/api-examples.md) | REST and MCP request examples (curl + PowerShell) |
| [docs/configuration.md](docs/configuration.md) | Every settings field with defaults and effect |
| [docs/troubleshooting.md](docs/troubleshooting.md) | Reinstalling deps, common failure modes |
| [docs/architecture/README.md](docs/architecture/README.md) | Architecture index: arc42 chapters, ADRs, diagrams |
| [docs/architecture/decisions/](docs/architecture/decisions/) | ADRs (strategy chain, cookie persistence, NoVNC, SearXNG, budget) |
| [AGENTS.md](AGENTS.md) | Module-level instructions for AI coding agents |
| [CHANGELOG.md](CHANGELOG.md) | Structural changes per release |
| [../../README.md](../../README.md) | Monorepo overview |

---

### License

MIT. See the top-level [LICENSE](../../LICENSE) at the monorepo root.
