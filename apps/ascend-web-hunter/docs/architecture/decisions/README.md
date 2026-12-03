# ascend-web-hunter - Architecture Decision Records

| ID | Decision | Status |
| :--- | :--- | :--- |
| [ADR-001](ADR-001-multi-tier-extraction-strategy.md) | Multi-tier extraction strategy: six strategies in fixed escalation order. | Accepted |
| [ADR-002](ADR-002-cloudflare-cookie-persistence-redis.md) | Cloudflare cookie persistence in Redis with 2-hour TTL and in-process fallback. | Accepted |
| [ADR-003](ADR-003-novnc-ngrok-captcha-intervention.md) | NoVNC + Ngrok for human CAPTCHA and login-wall intervention; dynamic URL from Ngrok API. Amended 2026-11-18: the VNC password reaches the container as a compose secret and x11vnc through a file on a memory-only file system, never a command line or another process. | Accepted |
| [ADR-004](ADR-004-searxng-meta-search-backend.md) | SearXNG as the sole meta-search backend; HTML scraping over JSON API. | Accepted |
| [ADR-005](ADR-005-strategy-budget-and-singleton-chromium.md) | READ_TOTAL_BUDGET=90s strategy chain deadline, singleton Chromium in lifespan, escalation recursion guard. | Accepted |
| [ADR-006](ADR-006-proxy-seam-and-fingerprint.md) | Outbound proxy seam and browser fingerprint rotation. | Accepted |
| [ADR-007](ADR-007-structured-output-and-readability-fallback.md) | Structured article output (`output_format=structured`) and readability-lxml fallback for thin extractions. | Accepted |
| [ADR-008](ADR-008-blocklist-vendored-not-fetched.md) | Blocklist vendored into the image, loaded from disk only, refreshed solely via `POST /api/v1/blocklist/refresh`. | Accepted |
| [ADR-009](ADR-009-recall-pass-for-thin-precision-extractions.md) | A trafilatura recall pass when the precision pass is shorter than `CONTENT_RECALL_FALLBACK_RATIO` (0.75) of the page's plain text, longer result wins. | Superseded by ADR-016 |
| [ADR-010](ADR-010-producer-aware-session-replay.md) | Every session record names the tier that produced it; a stored session starts the read at the browser tiers. Amended by ADR-018. | Accepted |
| [ADR-011](ADR-011-caller-selectable-starting-tier.md) | A caller may name the tier the escalation chain starts at; escalation continues from there, and a login-redirect URL still outranks it. | Accepted |
| [ADR-012](ADR-012-connect-time-address-pinning.md) | Every fetch connects to the address its own SSRF lookup validated, via CURLOPT_RESOLVE; the browser tiers too, since 2026-11-09 through a local pinned tunnel. | Accepted |
| [ADR-013](ADR-013-concurrent-human-intervention-windows.md) | Concurrent human-intervention windows on one shared display: per-container slots, Redis flow records, joins, ephemeral CDP ports, cascade layout, owner-named VNC URLs. Amended 2026-11-18: automatic browsers draw on a second screen that no viewer shows. Amended 2026-12-03: every browser starts with a short list of environment variables. | Accepted |
| [ADR-014](ADR-014-scored-challenge-detection.md) | Scored challenge verdict over five signal families, catalogue with provenance, fixture corpus as the admission rule. | Accepted |
| [ADR-015](ADR-015-patched-browser-tiers-and-tier-memory.md) | Patched browser tiers (`4a-patchright`, `4b-camoufox`), FlareSolverr off by default (removed by ADR-018), the guarded browser route handler and per-domain tier memory. Amended 2026-11-06 for the tier memory write rule. | Accepted |
| [ADR-016](ADR-016-scored-ensemble-replaces-recall-pass.md) | Scored ensemble of trafilatura and readability-lxml replacing the recall pass; higher score wins, ties to trafilatura. | Accepted |
| [ADR-017](ADR-017-schema-extraction-recipes-and-safety.md) | Schema-guided extraction through a configurable model endpoint with self-healing per-domain selector recipes and model-input safety. | Accepted |
| [ADR-018](ADR-018-flaresolverr-tier-removed.md) | The FlareSolverr tier, its settings, its container and its references are removed; the value `3-flaresolverr` is refused and never reused. | Accepted |
| [ADR-019](ADR-019-crawl-jobs.md) | Polling crawl jobs over a shared Redis frontier: Lua-claimed URLs, per-domain politeness, Floci results with incremental recrawl, several instances sharing one crawl. | Accepted |
| [ADR-020](ADR-020-file-downloads.md) | File downloads through the read path's pinned fetch, browser tiers and human help, stored per tenant by content hash with presigned links, a 24 hour retention with a lifecycle safety rule, kept files in their own bucket, and a malware scan that stays off. | Accepted |
| [ADR-021](ADR-021-several-containers-behind-an-edge-proxy.md) | Several copies of the service from `WEB_HUNTER_REPLICAS` behind one Caddy edge proxy that spreads requests, keeps the caller address and routes `/novnc/<host name>/` to the desktop of that copy, with the Ngrok tunnel on its NoVNC listener only. | Accepted |
| [ADR-022](ADR-022-save-indexeddb-login-state.md) | A saved login keeps the IndexedDB of the site: NoVNC windows and imports save it, every browser tier restores it, a NoVNC login window reads it on every poll, a record the site stored on its own origin counts as login state except in the Firebase databases that hold no login, and every tier that replays a session but `4b-camoufox` sends the stored user agent of its own browser family. | Accepted |

For monorepo-level decisions see [`../../../../../docs/architecture/decisions/`](../../../../../docs/architecture/decisions/).
