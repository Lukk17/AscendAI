# 5. Building Block View

---

### Level 1: module map

```mermaid
graph TB
    subgraph "ascend-web-hunter service"
        main["src/main.py<br/>App factory, lifespan, health probe"]

        subgraph "api"
            rest["api/rest/rest_endpoints.py<br/>GET /api/v1/web/search<br/>POST /api/v2/web/read"]
            blocklistapi["api/rest/blocklist_endpoints.py<br/>GET /api/v1/blocklist/status<br/>POST /api/v1/blocklist/refresh"]
            mcp["api/mcp/mcp_server.py<br/>web_search, web_read tools"]
            exc["api/exception_handlers.py<br/>428, 503, 502, 429, 500 handlers"]
            exceptions["api/exceptions.py<br/>HumanInterventionRequiredException<br/>ChallengeDetectedException"]
        end

        subgraph "reader"
            webreader["reader/web_reader.py<br/>WebReader - strategy orchestrator"]
            subgraph "strategies"
                bs["strategies/beautifulsoup_strategy.py"]
                traf["strategies/trafilatura_strategy.py"]
                pw["strategies/playwright_strategy.py"]
                crawlee["strategies/crawlee_strategy.py"]
                novnc["strategies/novnc_strategy.py"]
            end
            subgraph "cloudflare"
                detector["cloudflare/challenge_detector.py"]
                cookies["cloudflare/cookie_manager.py"]
            end
            annotator["reader/link_annotator.py"]
        end

        subgraph "search"
            searxng["search/search_client.py<br/>SearxngClient"]
        end

        subgraph "validator"
            content["validator/content_validator.py"]
            url["validator/url_validator.py"]
        end

        subgraph "config"
            cfg["config/config.py<br/>Settings singleton"]
            blocklist["config/blocklist_loader.py"]
            banner["config/startup_banner.py"]
        end
    end

    main --> rest
    main --> blocklistapi
    main --> mcp
    main --> exc
    main --> blocklist
    rest --> webreader
    rest --> searxng
    rest --> url
    blocklistapi --> blocklist
    blocklistapi --> url
    url --> blocklist
    mcp --> webreader
    mcp --> searxng
    mcp --> url
    webreader --> bs
    webreader --> traf
    webreader --> pw
    webreader --> crawlee
    webreader --> novnc
    webreader --> content
    webreader --> detector
    bs --> cookies
    traf --> cookies
    novnc --> cookies
    pw --> url
    crawlee --> url
```

---

### Component responsibilities

| Component | File | Responsibility |
| :--- | :--- | :--- |
| App factory | `src/main.py` | Creates FastAPI app, confirms the blocklist singleton loaded before yielding, mounts MCP sub-app, registers `/health`. |
| `rest_endpoints.py` | `src/api/rest/rest_endpoints.py` | Two routers (`/api/v1`, `/api/v2`). Validates URL safety, delegates to `WebReader` or `SearxngClient`. |
| `blocklist_endpoints.py` | `src/api/rest/blocklist_endpoints.py` | `/api/v1/blocklist` router. `GET /status` reports rule count and age; `POST /refresh` downloads, validates, and atomically swaps the blocklist. REST-only, not on the MCP surface. |
| `mcp_server.py` | `src/api/mcp/mcp_server.py` | FastMCP instance. `web_search` and `web_read` tools. Same SSRF guard as REST. |
| `exception_handlers.py` | `src/api/exception_handlers.py` | 428 for `HumanInterventionRequiredException`, 503 for `httpx.HTTPError`, 502 for `BlocklistValidationError`, 429 for `BlocklistRefreshThrottledError`, 500 fallback. |
| `WebReader` | `src/reader/web_reader.py` | Ordered dict of six strategies. Iterates until `ContentValidator` passes or all strategies exhausted. |
| `BeautifulSoupStrategy` | `src/reader/strategies/beautifulsoup_strategy.py` | `curl_cffi` Chrome120 impersonation + BeautifulSoup parse. Reads cached session from `CookieManager`. |
| `TrafilaturaStrategy` | `src/reader/strategies/trafilatura_strategy.py` | Same `curl_cffi` transport; Trafilatura extraction pipeline instead of BeautifulSoup. |
| `PlaywrightStrategy` | `src/reader/strategies/playwright_strategy.py` | Headless=False Chromium with `playwright-stealth`. Polls for network idle; runs adblock route filter. |
| `CrawleeStrategy` | `src/reader/strategies/crawlee_strategy.py` | Crawlee `AdaptivePlaywrightCrawler`; geolocation context; adblock route filter. |
| `NoVNCStrategy` | `src/reader/strategies/novnc_strategy.py` | Spawns background cookie monitor; raises `HumanInterventionRequiredException` with resolved VNC URL. |
| `ChallengeDetector` | `src/reader/cloudflare/challenge_detector.py` | Inspects response status, HTML snippets, and URL patterns to detect WAF blocks and login walls. |
| `CookieManager` | `src/reader/cloudflare/cookie_manager.py` | Singleton. Redis-backed session store with in-process fallback. Apex domain normalisation. |
| `SearxngClient` | `src/search/search_client.py` | Async `httpx` client for SearXNG HTML search. BeautifulSoup `article.result` parser. |
| `ContentValidator` | `src/validator/content_validator.py` | Word count, error-keyword check, Flesch reading ease, type-token ratio. |
| `URLValidator` | `src/validator/url_validator.py` | Wraps adblock `AdblockRules` for route filtering. The module-level `url_validator` singleton is shared by every `WebReader`; a refresh reassigns its `.rules` in place. |
| `BlocklistLoader` | `src/config/blocklist_loader.py` | Loads the vendored blocklist from `BLOCKLIST_PATH`; `refresh()` downloads, validates, and atomically swaps the on-disk file and in-memory rules. |
| `Settings` | `src/config/config.py` | Pydantic-settings class. Single `settings` singleton. Reads `.env` file or environment. |

---

### Level 2: the download block

The `src/download/` block exists only while `ASCEND_MODULES` holds `web-download` (ADR-020). It reuses the extended
`src/fetch/` and `src/storage/` blocks and the browser tiers of `src/reader/`.

```mermaid
graph TB
    restdl["api/rest/download_endpoints.py<br/>/api/v2/web/downloads routes"]
    mcpdl["api/mcp/mcp_server.py<br/>web_download_* tools"]
    service["download/service.py<br/>DownloadService"]
    downloader["download/downloader.py<br/>Downloader, steps 1 to 6"]
    browserdl["download/browser_download.py<br/>step 5 browser download"]
    sniff["download/sniffing.py and families.py<br/>family from the first bytes"]
    scanner["download/scanner.py<br/>clamd INSTREAM"]
    budget["download/budget.py<br/>monthly budget in Redis"]
    store["download/download_store.py<br/>records, indexes, links"]
    retention["download/retention.py<br/>retention sweep"]
    startup["download/startup.py<br/>buckets, expiry rule, sweep start"]
    fetch["fetch/byte_fetch.py<br/>stream_to_file, hash, first bytes check, deadline"]
    objects["storage/object_store.py<br/>ObjectStore, signing client, copies, expiry rule id"]
    reader["reader/web_reader.py<br/>session gate, browser tiers"]
    tunnel["reader/pinned_tunnel.py<br/>download listener capped at DOWNLOAD_MAX_BYTES"]

    restdl --> service
    mcpdl --> service
    service --> downloader
    service --> store
    downloader --> fetch
    downloader --> reader
    downloader --> browserdl
    downloader --> sniff
    downloader --> scanner
    downloader --> budget
    downloader --> store
    browserdl --> tunnel
    store --> objects
    retention --> store
    startup --> objects
    startup --> retention
```

| Component | File | Responsibility |
| :--- | :--- | :--- |
| Download routes | `src/api/rest/download_endpoints.py` | The eight `/api/v2/web/downloads` routes, mounted only with the module on. `POST` takes the shared limit `RATE_LIMIT_DOWNLOAD`. |
| Download tools | `src/api/mcp/mcp_server.py` | The eight `web_download_*` tools, registered only with the module on. The tenant comes from `_meta`. |
| `DownloadService` | `src/download/service.py` | The operations both surfaces call. Every answer carries a freshly signed link. |
| `Downloader` | `src/download/downloader.py` | The six steps of ADR-020 D6, the concurrency limit, the deadline, the store step and the final log line. |
| Browser download | `src/download/browser_download.py` | Step 5: its own context with `accept_downloads=True`, the browser guard, the capped tunnel listener and the size watchdog. One at a time per process. |
| Sniffing | `src/download/sniffing.py`, `src/download/families.py` | The family of a file from its first 64 KiB and from its zip directory, and the refused types. The file name rules live in `src/download/models.py`. |
| Scanner | `src/download/scanner.py` | `off` or clamd `INSTREAM` over TCP, fail closed. |
| Budget | `src/download/budget.py` | The monthly bytes of a tenant in Redis, rebuilt from the records when the counter is missing. |
| `DownloadStore` | `src/download/download_store.py` | Records, contents, Redis indexes, deduplication, keep and delete in `DOWNLOAD_S3_BUCKET` and `DOWNLOAD_KEPT_S3_BUCKET`. |
| Retention | `src/download/retention.py` | The sweep that deletes a download `DOWNLOAD_RETENTION_SECONDS` after its last download, under a Redis lock. |
| Download startup | `src/download/startup.py`, `src/download/temp_files.py` | Temporary folder cleanup, both buckets, the expiry rule and the sweep task. |
| Byte fetch | `src/fetch/byte_fetch.py` | `stream_to_file`, shared with the document routes: pinned redirect loop, SHA-256 while streaming, first bytes check, folder and total deadline, refusal results. |
| Object store | `src/storage/object_store.py` | The one network S3 client, plus a signing-only client on `OBJECT_STORE_S3_PUBLIC_ENDPOINT`, server side copies inside and between buckets, and an expiry rule with a rule id argument. |
