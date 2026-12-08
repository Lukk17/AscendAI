# 7. Deployment View

---

### docker-compose placement

ascend-web-hunter runs as the `ascend-web-hunter` service in `compose.ascend-web-hunter.yaml` (project
`ascend-scrapper`). This file is included by the top-level `compose.yaml` via `include:`, so
`docker compose up` from the monorepo root brings up the scraper stack alongside the main application stack.
The scrapper file is reached only through that `include:`. Every compose command runs against the main file with
no `-f` flag, and the merge puts both stacks in one Docker Desktop group.

The service runs as `WEB_HUNTER_REPLICAS` copies (default 1) with no fixed container name, no fixed host name and no
published port. Each copy's host name is its 12 character short container ID. The edge proxy `ascend-web-hunter-edge`
(Caddy) is the one published entry point: it spreads requests over the copies it finds under the service name, routes
`/novnc/<host name>/` to port 7900 of that copy, and its second listener on 7900, never published, is the Ngrok target.
The edge proxy is on its own network `web-hunter-edge` and on no other. The copies join that network beside their
other networks, and Ngrok joins it alone, so only the copies and the edge proxy reach the Ngrok agent API on port 4040.
The proxy's name lookups never leave Docker and a request that already passed it answers 404 on the NoVNC route, so the
route reaches port 7900 of a copy and nothing else. The agent and Prometheus reach the copies directly by the service
name on the default network. See [ADR-021](../decisions/ADR-021-several-containers-behind-an-edge-proxy.md), D2 and D9.

```mermaid
graph TB
    subgraph "ascend-scrapper default network"
        WebHunter["ascend-web-hunter copies<br/>:7021 API, :7900 NoVNC<br/>WEB_HUNTER_REPLICAS<br/>(also on web-hunter-edge)"]
        SearXNG["searxng<br/>:9020"]
    end

    subgraph "network web-hunter-edge"
        Edge["ascend-web-hunter-edge<br/>:7021 published, :7900"]
        Ngrok["ngrok-ascend-web-hunter<br/>(tunnel, agent API :4040)"]
    end

    subgraph "ascend-ai compose network"
        Agent["ascend-ai-agent<br/>:9917"]
        Redis["Redis<br/>:6379"]
    end

    Host["Host callers<br/>(Bruno, e2e, browser)"]

    Host -->|"127.0.0.1:7021"| Edge
    Edge -->|"round robin, /novnc/host name/"| WebHunter
    Agent -->|"MCP POST /mcp"| WebHunter
    Agent -->|"REST GET/POST"| WebHunter
    WebHunter -->|"search HTML"| SearXNG
    WebHunter -->|"sessions, flows, claims, locks"| Redis
    Ngrok -->|"public tunnel to :7900"| Edge
    WebHunter -->|"tunnel address, :4040"| Ngrok
```

Redis is an external prerequisite shared across both compose projects; the scraper stack reaches it via the
host bridge network or a shared Docker network depending on deployment configuration.

---

### Healthcheck wiring

The `GET /health` endpoint returns `{"status": "ok", "service": "ascend-web-hunter", "version": "..."}` as long as the
process is alive, and the compose healthcheck probes that path.
`GET /ready` is the separate readiness probe. It runs three checks through the shared library, Redis, SearXNG and the
SearXNG circuit breaker, and answers 200 with `status` `ready` only when every check reports `ok`,
otherwise 503 with `status` `not-ready` and the failing check named. While `ASCEND_MODULES` holds `web-download`
the body also has an `advisory` section: `object_store`, whether both download buckets answer `HeadBucket`, and in
`clamav` scan mode `download_scanner`, whether clamd answers `PING`. Both are information only and never change
`status` or the HTTP code, and each result is reused for 5 seconds. The blocklist is not one of those checks: it loads
from the vendored `src/assets/fanboy-annoyance.txt` eagerly at module import time, before the process can even reach
the point of serving either path, so a missing or corrupt vendored file is a packaging defect that prevents the
process from starting at all, not something a probe needs to model. See
[ADR-008](../decisions/ADR-008-blocklist-vendored-not-fetched.md).

---

### Environment variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `API_HOST` | `0.0.0.0` | Bind address for Uvicorn. |
| `API_PORT` | `7021` | Listen port. |
| `LOG_LEVEL` | `INFO` | Logging level. |
| `SEARXNG_BASE_URL` | `http://localhost:9020` | SearXNG endpoint. Docker Compose overrides to `http://searxng:8080`. |
| `SEARXNG_USER_AGENT` | `ascend-web-hunter/1.0` | User-Agent sent to SearXNG. |
| `REDIS_URL` | `redis://127.0.0.1:6379/0` | Redis connection for session cookie store. |
| `BLOCKLIST_URL` | `https://secure.fanboy.co.nz/fanboy-annoyance.txt` | Source `POST /api/v1/blocklist/refresh` downloads from. Never fetched automatically. |
| `BLOCKLIST_PATH` | `src/assets/fanboy-annoyance.txt` | Path to the vendored blocklist file; also where a refresh writes. |
| `BLOCKLIST_REFRESH_MIN_INTERVAL_SECONDS` | `60.0` | Minimum seconds between accepted refresh attempts. |
| `VALIDATION_MIN_WORDS` | `10` | Minimum word count for extracted content to pass validation. |
| `DEFAULT_TIMEOUT` | `30.0` | Default HTTP timeout in seconds. |
| `SEARCH_TIMEOUT` | `10.0` | Timeout for SearXNG search requests. |
| `EXTRACT_TIMEOUT` | `30.0` | Timeout per HTTP extraction strategy. |
| `NOVNC_TIMEOUT_SECONDS` | `600` | Background monitor runtime cap for NoVNC sessions (10 minutes). |
| `PUBLIC_VNC_URL` | `http://localhost:7900` | Public VNC URL returned in 428 responses. Set to Ngrok API URL to enable dynamic resolution. |
| `SELENIUM_BROWSER_VNC_URL` | `http://localhost:7900` | Fallback VNC URL when Ngrok API call fails. |
| `MIN_FLESCH_SCORE` | `20.0` | Minimum Flesch reading ease score for content validation. |
| `MIN_TTR` | `0.1` | Minimum type-token ratio for repetition check. |

---

### Docker image

The service uses `mcr.microsoft.com/playwright/python:v1.60.0-noble` as its base image. This provides Chromium,
Xvfb, and the full Playwright browser dependencies required by `PlaywrightStrategy`, `CrawleeStrategy`, and
`NoVNCStrategy`. The image is significantly larger than a minimal Python image; browser dependencies are the
dominant size contributor.

`src/assets/fanboy-annoyance.txt` ships inside the image via the same `COPY src/ src/` that already carries
`src/assets/user_agents.json`; no separate `COPY` step exists for it. A blocklist refreshed via
`POST /api/v1/blocklist/refresh` writes back to that same in-container path, so it only persists across a
container restart if that path is bind-mounted or volume-mounted to somewhere durable. This deployment does not
mount one, so a restart reverts to whatever was last baked into the image.

### Two virtual screens in each container

Each container runs two Xvfb screens under supervisord, each with its own fluxbox, both with the same depth, GLX and
render extension. The service process and every browser it starts without naming a screen draw on the second one.

| Screen | Setting (image default) | Size setting | Who draws on it | Who can see it |
| :--- | :--- | :--- | :--- | :--- |
| The screen the human sees | `NOVNC_DISPLAY` (`:99`) | `NOVNC_DISPLAY_SIZE` | Only the `6-novnc` windows, also opened by `POST /api/v2/web/session/establish` | x11vnc, websockify on port 7900, the edge proxy and the Ngrok tunnel |
| The automatic browser screen | `AUTOMATIC_BROWSER_DISPLAY` (`:98`) | `AUTOMATIC_BROWSER_DISPLAY_SIZE` | `4-playwright_stealth`, `4a-patchright`, `4b-camoufox`, `5-crawlee_adaptive`, and the screenshots, crawl jobs and browser download step that use them | Nobody: no viewer and no port, only processes inside the container |

x11vnc runs with `-shared` (`supervisord.conf`), so a second viewer joins the same screen instead of closing the first.
Every viewer then shares one mouse and one keyboard: what one person types or clicks, every other viewer sees and
cannot stop.

`docker-entrypoint.sh` checks the settings with `python -m src.config.startup_check` before supervisord starts, so a
pair that names one screen twice, or two empty names, never reaches Xvfb. While `BROWSER_SANDBOX_ENABLED` is `true` it
also starts one Chromium with its sandbox and stops the container when that fails. The fluxbox of the automatic screen keeps
its settings under `/home/webhunter/.automatic-screen`, apart from the other one. The memory cost of the second Xvfb and fluxbox is not measured
yet. See the 2026-11-18 amendment of
[ADR-013](../decisions/ADR-013-concurrent-human-intervention-windows.md).
