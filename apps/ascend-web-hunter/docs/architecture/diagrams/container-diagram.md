# ascend-web-hunter - Diagrams

---

### C4 Container diagram

```mermaid
graph TB
    accTitle: ascend-web-hunter C4 Container Diagram
    accDescr: Shows ascend-web-hunter's position in the AscendAI platform, its callers, and its downstream service dependencies.

    Agent["ascend-agent<br/>(Spring Boot, Java 21)<br/>:9917"]
    Human["Human operator<br/>(browser / VNC client)"]

    subgraph "ascend-web-hunter service, WEB_HUNTER_REPLICAS copies - :7021"
        REST["REST surface<br/>GET /api/v1/web/search<br/>POST /api/v2/web/read"]
        MCP["MCP surface<br/>POST /mcp<br/>(web_search, web_read tools)"]
        WR["WebReader<br/>(strategy orchestrator)"]
        Guard["SSRF guard<br/>(check_fetch_uri, shared library)"]
        Validator["ContentValidator"]
        subgraph "Strategy chain"
            S1["1-beautifulsoup<br/>(curl_cffi + BS4)"]
            S2["2-trafilatura<br/>(curl_cffi + trafilatura)"]
            S4["4-playwright_stealth<br/>(Chromium + stealth)"]
            S5["5-crawlee_adaptive<br/>(AdaptivePlaywrightCrawler)"]
            S6["6-novnc<br/>(human intervention)"]
        end
        CookieMgr["CookieManager<br/>(domain session store)"]
        SearxClient["SearxngClient"]
    end

    subgraph "External services (ascend-scrapper default network)"
        SearXNG["SearXNG<br/>(:9020)"]
    end

    subgraph "Network web-hunter-edge (the copies join it too)"
        Edge["ascend-web-hunter-edge<br/>(Caddy edge proxy)<br/>:7021 published, :7900 for Ngrok"]
        Ngrok["Ngrok tunnel<br/>(agent API :4040)"]
    end

    Redis["Redis<br/>(:6379)"]
    TargetSite["Target websites<br/>(public internet)"]

    Agent -->|"MCP tools/call"| MCP
    Agent -->|"GET/POST REST"| REST
    REST --> Guard
    MCP --> Guard
    Guard --> WR
    WR --> S1
    WR --> S2
    WR --> S4
    WR --> S5
    WR --> S6
    WR --> Validator
    REST --> SearxClient
    MCP --> SearxClient
    SearxClient -->|"GET /search?format=html"| SearXNG
    S1 -->|"HTTP GET"| TargetSite
    S2 -->|"HTTP GET"| TargetSite
    S4 -->|"Chromium navigate"| TargetSite
    S5 -->|"Chromium navigate"| TargetSite
    S1 --> CookieMgr
    S2 --> CookieMgr
    S6 --> CookieMgr
    CookieMgr -->|"SETEX / GET"| Redis
    S6 -->|"428 + VNC URL"| Human
    S6 -->|"tunnel address, :4040"| Ngrok
    Ngrok -->|"tunnel"| Human
    Ngrok -->|"to :7900"| Edge
    Human -->|"/novnc/host name/"| Edge
    Edge -->|"REST and MCP, round robin"| REST
    Edge -->|"REST and MCP, round robin"| MCP
```

Host callers reach every copy through the edge proxy, and the agent reaches them directly by the compose service name
(see [ADR-021](../decisions/ADR-021-several-containers-behind-an-edge-proxy.md)). The edge proxy and Ngrok are on the
network `web-hunter-edge` only, which the copies join beside the default network, so only the copies and the edge proxy
reach the Ngrok agent API on port 4040 (ADR-021 D9).

ascend-web-hunter has no database. The only persistent state is session cookies in Redis, which expire after
2 hours. See [ADR-002](../decisions/ADR-002-cloudflare-cookie-persistence-redis.md).

---

### Extraction strategy escalation

This sequence shows the happy path where strategy 1 succeeds, and a comparison path where strategy 1 detects a
Cloudflare block and the chain escalates all the way to NoVNC.

```mermaid
sequenceDiagram
    accTitle: ascend-web-hunter extraction strategy escalation
    accDescr: Shows strategy escalation from the fast BeautifulSoup path through to the human NoVNC intervention.

    participant Agent as ascend-agent :9917
    participant MCP as web_read (mcp_server.py)
    participant Guard as check_fetch_uri
    participant WR as WebReader
    participant S1 as 1-beautifulsoup
    participant S2 as 2-trafilatura
    participant S4 as 4-playwright_stealth
    participant S5 as 5-crawlee_adaptive
    participant S6 as 6-novnc
    participant CV as ContentValidator
    participant Redis as Redis :6379
    participant Ngrok as Ngrok API

    Agent->>MCP: tools/call web_read(url="https://target.com/article")
    MCP->>Guard: check_fetch_uri("https://target.com/article")
    Guard-->>MCP: FetchTarget (public addresses)
    MCP->>WR: read(url)

    note over WR,CV: Happy path - strategy 1 succeeds

    WR->>S1: extract(url)
    S1->>Redis: get_replay("https://target.com/...", family=chromium) → no session
    S1->>S1: curl_cffi GET, impersonate=chrome120
    S1-->>WR: plain text (no challenge detected)
    WR->>CV: validate(text) → True
    WR-->>MCP: {content, status="success", mode="1-beautifulsoup"}
    MCP-->>Agent: JSON-RPC result

    note over WR,CV: Escalation path - Cloudflare block detected at strategy 1

    WR->>S1: extract(url) - second request to a CF-protected page
    S1->>S1: ChallengeDetector.is_blocked(200, html) → True
    S1-->>WR: raises ChallengeDetectedException
    WR->>S6: short-circuit to NoVNC (ChallengeDetectedException)
    S6->>Ngrok: GET PUBLIC_VNC_URL/api/tunnels
    Ngrok-->>S6: {tunnels:[{public_url:"https://abc.ngrok.io"}]}
    S6->>S6: spawn _monitor_for_cookies task (background)
    S6-->>WR: raises HumanInterventionRequiredException(vnc_url)
    WR-->>Agent: 428 problem body {code:"human_intervention_required", intervention_type:..., vnc_url:"https://abc.ngrok.io/vnc.html?autoconnect=true&v=0.0.16"}
```

When strategy 1 or 2 return empty string without raising (not a detected block, just no content), the chain
continues to strategy 4 (Playwright) and then strategies 5, 6. `ChallengeDetectedException` falls through to the
next tier; ordinary strategy failures (empty string returned) proceed
sequentially. See [ADR-001](../decisions/ADR-001-multi-tier-extraction-strategy.md).
