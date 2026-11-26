# ascend-web-hunter Documentation

*Architecture index for the ascend-web-hunter service. Operational docs and dev commands live in the top-level
[README.md](../README.md).*

---

### Layout

```text
docs/
  README.md                        this index
  architecture/
    decisions/                     ADRs in lightweight Markdown
    arc42/                         twelve-chapter arc42 walkthrough
    diagrams/                      Mermaid diagrams referenced from arc42
```

---

### Architecture Decision Records

| ID | Decision |
| :--- | :--- |
| [ADR-001](architecture/decisions/ADR-001-multi-tier-extraction-strategy.md) | Multi-tier extraction: six strategies in fixed escalation order, `BeautifulSoup` first, `NoVNC` last. |
| [ADR-002](architecture/decisions/ADR-002-cloudflare-cookie-persistence-redis.md) | Cloudflare cookie persistence in Redis with 2-hour TTL and in-process fallback. |
| [ADR-003](architecture/decisions/ADR-003-novnc-ngrok-captcha-intervention.md) | NoVNC + Ngrok for human CAPTCHA and login-wall intervention. Dynamic URL extraction from Ngrok API. Amended 2026-11-18: the VNC password reaches the container as a compose secret and x11vnc through a file on a memory-only file system, never a command line or another process. |
| [ADR-004](architecture/decisions/ADR-004-searxng-meta-search-backend.md) | SearXNG as the sole meta-search backend. Privacy-first, self-hosted, no per-query API key. |
| [ADR-005](architecture/decisions/ADR-005-strategy-budget-and-singleton-chromium.md) | READ_TOTAL_BUDGET=90s strategy chain deadline, singleton Chromium in lifespan, escalation recursion guard. |
| [ADR-006](architecture/decisions/ADR-006-proxy-seam-and-fingerprint.md) | Outbound proxy seam and browser fingerprint rotation. |
| [ADR-007](architecture/decisions/ADR-007-structured-output-and-readability-fallback.md) | Structured article output (`output_format=structured`) and readability-lxml fallback for thin extractions. |
| [ADR-008](architecture/decisions/ADR-008-blocklist-vendored-not-fetched.md) | Blocklist vendored into the image, loaded from disk only, refreshed solely via `POST /api/v1/blocklist/refresh`. |
| [ADR-009](architecture/decisions/ADR-009-recall-pass-for-thin-precision-extractions.md) | Superseded by ADR-016. Was: a trafilatura recall pass when the precision pass is shorter than `CONTENT_RECALL_FALLBACK_RATIO` (0.75) of the page's plain text, longer result wins. |
| [ADR-010](architecture/decisions/ADR-010-producer-aware-session-replay.md) | Every session record names the tier that produced it; a stored session starts the read at the browser tiers. |
| [ADR-011](architecture/decisions/ADR-011-caller-selectable-starting-tier.md) | A caller may name the tier the escalation chain starts at, and escalation continues from there. |
| [ADR-012](architecture/decisions/ADR-012-connect-time-address-pinning.md) | Every fetch connects to the address its own SSRF lookup validated; the browser tiers too, since 2026-11-09 through a local pinned tunnel. |
| [ADR-013](architecture/decisions/ADR-013-concurrent-human-intervention-windows.md) | Concurrent human-intervention windows on one shared display: per-container slots, Redis flow records, joins, ephemeral CDP ports, cascade layout, owner-named VNC URLs. Amended 2026-11-18: automatic browsers draw on a second screen that no viewer shows. |
| [ADR-014](architecture/decisions/ADR-014-scored-challenge-detection.md) | Scored challenge verdict over five signal families, catalogue with provenance, fixture corpus as the admission rule. |
| [ADR-015](architecture/decisions/ADR-015-patched-browser-tiers-and-tier-memory.md) | Patched browser tiers (`4a-patchright`, `4b-camoufox`), FlareSolverr off by default (removed by ADR-018), the guarded browser route handler and per-domain tier memory. Amended 2026-11-06 for the tier memory write rule. |
| [ADR-016](architecture/decisions/ADR-016-scored-ensemble-replaces-recall-pass.md) | Scored ensemble of trafilatura and readability-lxml replacing the recall pass; higher score wins, ties to trafilatura. |
| [ADR-017](architecture/decisions/ADR-017-schema-extraction-recipes-and-safety.md) | Schema-guided extraction through a configurable model endpoint with self-healing per-domain selector recipes and model-input safety. |
| [ADR-018](architecture/decisions/ADR-018-flaresolverr-tier-removed.md) | The FlareSolverr tier, its settings, its container and its references are removed; the value `3-flaresolverr` is refused and never reused. |
| [ADR-019](architecture/decisions/ADR-019-crawl-jobs.md) | Polling crawl jobs over a shared Redis frontier: Lua-claimed URLs, per-domain politeness, Floci results with incremental recrawl, several instances sharing one crawl. |
| [ADR-020](architecture/decisions/ADR-020-file-downloads.md) | File downloads through the read path's pinned fetch, browser tiers and human help, stored per tenant by content hash with presigned links, a 24 hour retention with a lifecycle safety rule, kept files in their own bucket, and a malware scan that stays off. |
| [ADR-021](architecture/decisions/ADR-021-several-containers-behind-an-edge-proxy.md) | Several copies of the service from `WEB_HUNTER_REPLICAS` behind one Caddy edge proxy that spreads requests, keeps the caller address and routes `/novnc/<host name>/` to the desktop of that copy, with the Ngrok tunnel on its NoVNC listener only. |
| [ADR-022](architecture/decisions/ADR-022-save-indexeddb-login-state.md) | A saved login keeps the IndexedDB of the site: NoVNC windows and imports save it, every browser tier restores it, a NoVNC login window reads it on every poll, a record the site stored on its own origin counts as login state except in the Firebase databases that hold no login, and every tier that replays a session but `4b-camoufox` sends the stored user agent of its own browser family. |

The [architecture/decisions/README.md](architecture/decisions/README.md) lists the same set with status flags.

---

### Arc42 walkthrough

Each chapter is short and self-contained. Read them in order on first contact with the service.

| Chapter | Topic |
| :--- | :--- |
| [01](architecture/arc42/01-introduction-and-goals.md) | Introduction and goals |
| [02](architecture/arc42/02-constraints.md) | Constraints |
| [03](architecture/arc42/03-context-and-scope.md) | System context |
| [04](architecture/arc42/04-solution-strategy.md) | Solution strategy |
| [05](architecture/arc42/05-building-block-view.md) | Building-block view |
| [06](architecture/arc42/06-runtime-view.md) | Runtime view |
| [07](architecture/arc42/07-deployment-view.md) | Deployment view |
| [08](architecture/arc42/08-crosscutting-concepts.md) | Crosscutting concepts |
| [09](architecture/arc42/09-architecture-decisions.md) | Decisions index |
| [10](architecture/arc42/10-quality-requirements.md) | Quality requirements |
| [11](architecture/arc42/11-risks-and-technical-debt.md) | Risks and technical debt |
| [12](architecture/arc42/12-glossary.md) | Glossary |

---

### Diagrams

The [architecture/diagrams/container-diagram.md](architecture/diagrams/container-diagram.md) page carries the C4
container diagram and the extraction-strategy escalation sequence. Both are Mermaid; GitHub renders them inline.

---

### Where else to look

- [challenge-detection.md](challenge-detection.md) for the scored challenge verdict: families, weights, threshold, catalogue provenance and capture rules
- [../README.md](../README.md) for commands and quick start
- [../AGENTS.md](../AGENTS.md) for the AI-agent contract
