# 6. Runtime View

---

### Cold start sequence

```mermaid
sequenceDiagram
    participant Docker as Docker / orchestrator
    participant Python as Python import machinery
    participant Uvicorn as Uvicorn process
    participant Lifespan as FastAPI lifespan
    participant MCP as MCP lifespan

    Docker->>Uvicorn: container start
    Python->>Python: import src.main → ... → src.validator.url_validator
    Python->>Python: blocklist_loader.load_rules() - read src/assets/fanboy-annoyance.txt from disk
    Note over Python: eager, at import time - before create_app() runs, no network involved
    Uvicorn->>Lifespan: startup
    Lifespan->>Lifespan: assert blocklist_loader.state is not None
    Lifespan->>MCP: enter mcp_asgi_app lifespan
    Lifespan->>Lifespan: log_startup_banner()
    Lifespan-->>Uvicorn: yield (service ready)
    Docker->>Uvicorn: GET /health
    Uvicorn-->>Docker: 200 {"status":"ok","service":"ascend-web-hunter","version":"..."}
```

The blocklist load is a hard failure only in the packaging-defect sense: if the vendored file is missing or fails
to parse, `blocklist_loader.load_rules()` raises during module import and the process never reaches
`create_app()`. In normal operation this cannot depend on any external host - the file ships in the image, and
nothing downloads at startup. `/health` is liveness and touches no dependency. `/ready` aggregates the `redis`,
`searxng` and `searxng_breaker` probes. While `ASCEND_MODULES` holds `web-download` it also shows the advisory
probes `object_store` and, in `clamav` scan mode, `download_scanner` under `advisory`, and they never change the
verdict, because reads and searches do not need them. Each advisory result is reused for 5 seconds
(`ADVISORY_PROBE_CACHE_SECONDS` in `src/api/readiness.py`), so frequent `/ready` calls do not hit the store or clamd each time. The startup banner also probes the `/health` of docling-serve, ascend-ocr
and ascend-audio-scribe, as a warning only. Those three stay out of `/ready`, because each document route is
optional and must not make the service not ready.

---

### Search happy path

```mermaid
sequenceDiagram
    participant Agent as ascend-ai-agent :9917
    participant MCP as web_search tool
    participant Searxng as SearXNG :9020

    Agent->>MCP: tools/call web_search(query="Python async patterns", limit=5)
    MCP->>MCP: validate query length (≤ 500 chars)
    MCP->>Searxng: GET /search?q=Python+async+patterns&format=html
    Searxng-->>MCP: 200 HTML (article.result elements)
    MCP->>MCP: _parse_html_results(html, limit=5)
    MCP-->>Agent: JSON-RPC result [{title, url, content}, ...]
```

---

### Extraction escalation - BeautifulSoup hit

```mermaid
sequenceDiagram
    participant Agent as ascend-ai-agent :9917
    participant MCP as web_read tool
    participant Guard as check_fetch_uri
    participant WR as WebReader
    participant BS as BeautifulSoupStrategy
    participant CV as ContentValidator
    participant Redis as Redis :6379

    Agent->>MCP: tools/call web_read(url="https://example.com/article")
    MCP->>Guard: check_fetch_uri("https://example.com/article")
    Guard-->>MCP: FetchTarget
    MCP->>WR: read(url)
    WR->>BS: extract(url)
    BS->>Redis: get_replay("https://example.com/article", family=chromium) → no session
    BS->>BS: curl_cffi GET, impersonate=chrome120
    BS-->>WR: plain text
    WR->>CV: validate(text)
    CV-->>WR: True
    WR-->>MCP: {content, status="success", mode="1-beautifulsoup"}
    MCP-->>Agent: JSON-RPC result
```

---

### Extraction escalation - Cloudflare block falls through to the browser tiers

```mermaid
sequenceDiagram
    participant WR as WebReader
    participant BS as BeautifulSoupStrategy
    participant TR as TrafilaturaStrategy
    participant PW as PlaywrightStrategy
    participant Redis as Redis :6379
    participant CV as ContentValidator

    WR->>BS: extract(url)
    BS->>BS: ChallengeDetector.is_blocked → raises ChallengeDetectedException
    BS-->>WR: ChallengeDetectedException falls through
    WR->>TR: extract(url)
    TR-->>WR: "" (empty - blocked but no exception)
    WR->>PW: extract(url)
    PW->>Redis: save_storage_state(url, {cf_clearance:...}, user_agent)
    PW-->>WR: extracted text
    WR->>CV: validate(text) → True
    WR-->>caller: {content, status="success", mode="4-playwright_stealth"}
```

---

### NoVNC trigger

```mermaid
sequenceDiagram
    participant WR as WebReader
    participant NoVNC as NoVNCStrategy
    participant Ngrok as Ngrok API
    participant Handler as 428 exception handler
    participant Agent as ascend-ai-agent

    WR->>NoVNC: extract(url)
    NoVNC->>Ngrok: GET PUBLIC_VNC_URL/api/tunnels
    Ngrok-->>NoVNC: {tunnels:[{public_url:"https://abc.ngrok.io"}]}
    NoVNC->>NoVNC: spawn _monitor_for_cookies task (background)
    NoVNC-->>WR: raises HumanInterventionRequiredException(vnc_url)
    WR-->>Handler: exception propagates
    Handler-->>Agent: 428 problem body {code:"human_intervention_required", intervention_type:..., vnc_url:"https://abc.ngrok.io/vnc.html?autoconnect=true&v=0.0.17"}
```

---

### File download - six steps, cheapest first

A download (ADR-020) runs the steps in this order and stops at the first one that yields a file. Step 4 runs only when
the direct answer is blocked, step 5 only when the retry after step 4 is still blocked or a navigation started a
download, and step 6 only when a browser tier met a captcha or a login.

```mermaid
sequenceDiagram
    participant Caller as REST or MCP caller
    participant DL as Downloader
    participant Guard as check_fetch_uri
    participant Gate as WebReader session gate
    participant Fetch as stream_to_file (pinned)
    participant Tiers as browser tiers 4 to 5
    participant BD as browser download context
    participant Human as 6-novnc
    participant Store as DownloadStore and Floci

    Caller->>DL: download(url, expected_type)
    DL->>Guard: 1 validate address, file name, budget
    DL->>Gate: 2 session gate
    Gate-->>DL: session_expired, or go on
    DL->>Fetch: 3 direct, stored cookies and user agent
    Fetch-->>DL: file, or refusal (401, 403, 429, 503, wall)
    DL->>Fetch: once more on a Cloudflare challenge with no stored or replayed session, no impersonation, own user agent
    DL->>Tiers: 4 browser_session, ladder order, no read cache
    Tiers-->>DL: session stored
    DL->>Fetch: retry the direct fetch with that session
    DL->>BD: 5 browser_download, capped tunnel listener, size watchdog
    BD-->>DL: file, a 2xx file answer the browser would show rewritten into a download first
    DL->>Human: 6 human help when a tier met a captcha or login
    Human-->>Caller: 428 human_intervention_required or 409 novnc_busy
    DL->>DL: sniff the family, check expected_type
    DL->>Store: find by content hash, else scan, store, count the budget
    DL->>DL: remember the tier that passed, once the file is stored
    Store-->>Caller: record with a presigned download_url
```

---

### Blocklist refresh - operator-triggered, never automatic

```mermaid
sequenceDiagram
    participant Op as Operator
    participant Endpoint as POST /api/v1/blocklist/refresh
    participant Loader as BlocklistLoader
    participant Fanboy as BLOCKLIST_URL
    participant Disk as src/assets/fanboy-annoyance.txt
    participant Validator as url_validator (shared singleton)

    Op->>Endpoint: POST /api/v1/blocklist/refresh
    Endpoint->>Loader: refresh()
    Loader->>Loader: too soon since last attempt? → BlocklistRefreshThrottledError (429)
    Loader->>Fanboy: GET BLOCKLIST_URL
    alt download or parse fails
        Fanboy-->>Loader: error / empty ruleset
        Loader-->>Endpoint: httpx.HTTPError (503) or BlocklistValidationError (502)
        Note over Disk,Validator: neither the file nor the running rules are touched
    else download and parse succeed
        Fanboy-->>Loader: 200 blocklist content
        Loader->>Disk: os.replace() atomic swap
        Loader-->>Endpoint: (new AdblockRules, BlocklistState)
        Endpoint->>Validator: url_validator.rules = new rules
        Endpoint-->>Op: 200 {status:"refreshed", rule_count, loaded_at}
    end
```

`GET /api/v1/blocklist/status` reads `blocklist_loader.state` directly and never touches the network or the
lock; it reports `rule_count` and `age_seconds` for whatever is currently active. Neither endpoint is on the MCP
surface.

---

### Error catalog

| Condition | HTTP status | Response |
| :--- | :--- | :--- |
| `HumanInterventionRequiredException` | 428 | `{status, intervention_type, vnc_url, message}` |
| Stored session for the target no longer validates | 200 | `{url, content: "", status: "session_expired", profile, message}` |
| `output_format=structured` asked for with `include_links` | 400 | `{detail: "output_format=structured is not available with include_links ..."}` |
| `httpx.HTTPError` (external service) | 503 | `{detail, error}` |
| `BlocklistValidationError` (empty refresh result) | 502 | RFC 7807 problem+json |
| `BlocklistRefreshThrottledError` (refresh cooldown) | 429 | RFC 7807 problem+json, `Retry-After` header |
| All other unhandled exceptions | 500 | `{detail: "Internal Server Error"}` |
| SSRF guard rejects URL | 400 | `{detail: "URL resolves to a private ... address"}` |
| Empty or short query | 400 | `{detail: "query must not be empty"}` |
