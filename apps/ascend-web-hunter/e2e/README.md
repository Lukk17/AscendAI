# ascend-web-hunter: end-to-end capability tests

Manual / AI-runnable e2e suite for the ascend-web-hunter module. Each test exercises **one capability** end-to-end
against a live ascend-web-hunter stack through its edge proxy `ascend-web-hunter-edge` on port 7021. Assertions are observable behaviour only - HTTP status
codes, JSON response body shape and content, the MCP `tools/list` enumeration, and the MCP `tools/call` payload.
ascend-web-hunter keeps no per-user state beyond a Redis-backed session cache keyed by URL / extraction context;
the search path itself is stateless. Where a test needs reproducible upstream conditions, the reset step calls
the appropriate Redis key wipe.

Before running this suite, or any other e2e suite, pick a run scenario or a service suite from [docs/E2E_RUN_SCENARIOS.md](../../../docs/E2E_RUN_SCENARIOS.md). To run only this suite, use its entry under [Service suites](../../../docs/E2E_RUN_SCENARIOS.md#ascend-web-hunter-service-suite).

## What's here

```text
apps/ascend-web-hunter/e2e/
├── README.md                            # this file
├── fixtures/                            # canary inputs and seed data
│   ├── README.md
│   ├── session-clear-seed.json          # synthetic session record seeded by test 8
│   ├── session-import-mixed.json        # synthetic storage_state seeded by test 17
│   └── session-status-expired-seed.json # synthetic session record seeded by test 9
├── fake-site/                           # deterministic fake site on port 7031 (see fixtures/README.md)
│   ├── app.py
│   ├── Dockerfile
│   ├── fixtures/                        # login.json (test values) and novnc-layout.json (marker layout)
│   ├── pages/                           # challenge pages served unchanged
│   ├── files/                           # canary files served under /files/
│   └── tests/                           # pytest suite of the fake site and of the NoVNC driver
├── harness/                             # scripted helpers
│   ├── seed_authenticated_session.py    # scripted-login helper for test 7
│   └── novnc_driver.py                  # clicks and types inside a NoVNC window, or saves it as a PNG
└── testing/                             # numbered specs + templates/ + runs/
    ├── README.md
    ├── 1-invalid-input-test.md          # immutable spec (lowest cost - no SearXNG, no internet egress)
    ├── 2-search-happy-path-test.md
    ├── 3-read-example-com-test.md
    ├── 4-mcp-tools-list-test.md
    ├── 5-mcp-search-test.md
    ├── 6-tiered-scraping-test.md
    ├── 7-authenticated-realworld-scraping-test.md
    ├── 8-session-clear-test.md
    ├── 9-session-status-test.md
    ├── 10-session-establish-test.md
    ├── 11-captcha-solve-and-capture-test.md
    ├── 12-clearance-reuse-test.md
    ├── 13-structured-extraction-test.md
    ├── 14-document-routing-test.md
    ├── 15-schema-extraction-ai-test.md
    ├── 16-crawl-jobs-test.md
    ├── 17-session-import-test.md
    ├── 18-tier-ladder-and-guard-test.md
    ├── 19-challenge-verdicts-test.md
    ├── 20-concurrent-interventions-test.md
    ├── 21-platform-contract-test.md
    ├── 22-human-login-reuse-test.md
    ├── 23-downloads-test.md
    ├── 24-fake-login-capture-test.md
    ├── templates/                       # run-record templates (immutable), one per spec
    │   ├── README.md
    │   ├── 1-invalid-input-tasks.template.md
    │   ├── 2-search-happy-path-tasks.template.md
    │   ├── 3-read-example-com-tasks.template.md
    │   ├── 4-mcp-tools-list-tasks.template.md
    │   ├── 5-mcp-search-tasks.template.md
    │   ├── 6-tiered-scraping-tasks.template.md
    │   ├── 7-authenticated-realworld-scraping-tasks.template.md
    │   ├── 8-session-clear-tasks.template.md
    │   ├── 9-session-status-tasks.template.md
    │   ├── 10-session-establish-tasks.template.md
    │   ├── 11-captcha-solve-and-capture-tasks.template.md
    │   ├── 12-clearance-reuse-tasks.template.md
    │   ├── 13-structured-extraction-tasks.template.md
    │   ├── 14-document-routing-tasks.template.md
    │   ├── 15-schema-extraction-ai-tasks.template.md
    │   ├── 16-crawl-jobs-tasks.template.md
    │   ├── 17-session-import-tasks.template.md
    │   ├── 18-tier-ladder-and-guard-tasks.template.md
    │   ├── 19-challenge-verdicts-tasks.template.md
    │   ├── 20-concurrent-interventions-tasks.template.md
    │   ├── 21-platform-contract-tasks.template.md
    │   ├── 22-human-login-reuse-tasks.template.md
    │   ├── 23-downloads-tasks.template.md
    │   └── 24-fake-login-capture-tasks.template.md
    └── runs/
        ├── README.md
        └── <UTC-timestamp>_<N>-<capability>-tasks.md   # one per executed test (gitignored)
```

Tests are number-prefixed by setup cost. `1` runs offline (REST validator short-circuit, no SearXNG hit); `2` needs
SearXNG reachable; `3` needs outbound HTTPS to `example.com` via the tiered extraction stack (curl_cffi tier is
sufficient); `4` only needs the ascend-web-hunter process itself; `5` needs SearXNG again via the MCP path; `6` needs
a browser tier plus outbound HTTPS to real sites for a per-tier regression sweep (curl_cffi, Playwright, patched
browser); `7` needs browser tiers, a real-world URL matrix and the saucedemo login-seed harness under
[harness/](harness/seed_authenticated_session.py), with no human step; `8` and
`9` only need the ascend-web-hunter process and Redis reachable via `docker exec` - no outbound egress at all; `10`
reads only `example.net` but launches two real headful Patchright browsers, one it closes with
`DELETE /api/v2/session/interventions/{flow_id}` and one that ends on its own - see its own spec for why that keeps
it out of the cheap tier despite not touching SearXNG or a browser tier for extraction. Spec `11` needs a browser tier, NoVNC, the shared fake site, outbound HTTPS to the three captcha vendors and the
NoVNC click driver, which solves each fake site wall in its window, so it runs alone. Spec `12`
needs a browser tier and outbound HTTPS to one Cloudflare-protected site, and proves the stored clearance is reused on
a second read of that site with no human, so it runs after spec `6`, which reads the same site. Spec `13` needs the
shared fake site and a real browser for the screenshot step, spec `14` needs the full stack (docling-serve,
ascend-ocr, ascend-audio-scribe) and runs alone in the quarantine lane, and spec `15` needs the hosted model from
the scenario preconditions. Spec `17` stores an out-of-band session over HTTP with no egress, running after
spec `8` and before spec `10`. Spec `22` needs a human to log in to their own LinkedIn account in a NoVNC window,
then reads the LinkedIn feed with the saved login before and after a restart of the ascend-web-hunter container, so
it runs alone on the main session and only on a human's go. Spec `23` needs the shared fake site, the object store
and `web-download` in `ASCEND_MODULES`, and opens one NoVNC window in step 6. Spec `24` needs the shared fake site,
NoVNC and the click driver, which signs in on the fake login pages, and waits about five minutes for the read cache to
expire, so it runs alone. Twenty four specs in all, twenty three of them automated.

The Bruno collection isn't here. It lives at the **repo root** under
`docs/api/request/AscendAI/web-hunter/testing/` so it stays a portable API client artifact. Each spec references
the matching Bruno request file under that path. (The pre-existing ad-hoc requests directly under
`docs/api/request/AscendAI/web-hunter/` are kept untouched as dev-time fixtures; e2e specs only point at the
`testing/` subfolder.)

## Flow

```mermaid
flowchart LR
    Runner[AI runner or human] -->|copy template| Record[(runs/&lt;ts&gt;_N-&lt;feature&gt;-tasks.md)]
    Runner -->|bru run| Req[(Bruno request<br/>docs/api/request/AscendAI/web-hunter/testing/...)]
    Req -->|HTTP REST or MCP POST /mcp| Edge[ascend-web-hunter-edge :7021]
    Edge -->|spread over the copies| Wsx[ascend-web-hunter copies :7021]
    Wsx -->|SearXNG / curl_cffi / Playwright| Up[(SearXNG :9020<br/>Public HTTPS)]
    Wsx -->|JSON response| Verify{Behaviour assertions}
    Verify -->|HTTP status<br/>JSON body shape<br/>title/url/content fields<br/>MCP tool names| Result[✅ / ❌]
    Result --> Record
```

Every spec follows the same template:

1. **What this verifies.** Bullet list of behaviours.
2. **Prerequisites.** Concrete check commands the runner executes before starting. Each command is its own code
   block; the prose around it states what success looks like.
3. **Reset state.** One command per code block, executed in order, to wipe state so the test is reproducible. Most
   ascend-web-hunter tests do not need reset; the v2 read tests can optionally flush the Redis session cache.
4. **Run.** One or more numbered steps. Each step is a single Bruno CLI invocation (or, for MCP tests, a `curl`
   handshake followed by Bruno). Steps wait for HTTP 200 before continuing.
5. **Expected.** Observable behaviour only: HTTP status, JSON body shape, list-element keys (`title`, `url`,
   `content`), MCP tool registry contents. No log substrings.
6. **Fixtures.** Paths to local files the test reads (none for the current suite).

The paired `templates/<N>-<feature>-tasks.template.md` is the runner's checklist for one execution: prerequisites,
reset state, run steps, expected, verdict, plus **Result summary** (with **Input tokens**, **Output tokens**,
**Start (UTC)**, **End (UTC)**, **Duration** fields) and **Additional tasks I did** (anything done outside the
spec). The runner copies the template from [testing/templates/](testing/templates/) into [testing/runs/](testing/runs/)
as `<UTC-timestamp>_<N>-<feature>-tasks.md` and fills it in. ascend-web-hunter specs make no paid call (SearXNG,
curl_cffi, and Playwright only), so [docs/E2E_COST.md](../../../docs/E2E_COST.md) records this module as a
zero-cost row rather than tracking tokens here.

Deterministic first: a behaviour checkable by HTTP status, response body, or persisted state (Redis, the object store,
Postgres, Qdrant, the fake site request log) is checked by a Bruno request with its assertions inside the request file,
and no AI model decides the verdict. An AI-run spec is added only where the result needs a real model (schema extraction,
a chat that must call a tool, a retrieval answer). A new spec takes the next free number at implementation time. When a
feature changes, its existing spec and template are updated in place under the same number, and a new spec is written only
when no existing spec can be updated to cover the change (owner answer 67.2 of 2026-10-04).

## Parallelism and execution order

ascend-web-hunter holds no per-user state in Postgres or Qdrant - only a Redis session cache for the extraction
pipeline plus an in-process blocklist. The execution constraints:

| Constraint | Tests | Why |
| :--- | :--- | :--- |
| Domain-scoped read cache and tier memory | 3 | The v2 read of `example.com` fills the service's in-process read cache for `example.com` and may write `tier_memory:example.com`. Its optional reset empties that cache with `session/clear`, which also deletes `session:example.com:default` if one exists, and deletes `tier_memory:example.com`. Two concurrent reads of the same URL are still safe, because the response shape is the same for a cached and a fresh read. Test 7's row a reads the same URL, and its reset deletes `session:example.com:default` and `tier_memory:example.com`, so not beside test 7. Tests 8 and 17 count test 3 among the specs that write or delete a `session:*` key during their before and after scans, so not beside them either. |
| No cross-test interference | 1, 2, 4, 5 | Search calls write only to ephemeral SearXNG cache (out of process) and the caller's rate limit window in Redis, which tests 2 and 5 delete in their reset and no spec asserts on. MCP-list and invalid-input tests touch no upstream service. |
| Domain-scoped Redis session/cookie cache | 6 | Writes `tier_memory:wikipedia.org` and `tier_memory:scrapingcourse.com` (row 3 reads with `heavy_mode` true, which writes no tier memory) and, when row 2 answers 428, window keys, and its reset deletes every key, `session:*` included, named by the registrable domain of its targets (`wikipedia.org`, `scrapingcourse.com`, `toscrape.com`). No overlap with test 3's `example.com` key. Test 7's matrix reads `wikipedia.org` and `toscrape.com`, and test 12 reads `scrapingcourse.com` under the same session key, so not beside 7 or 12. Its reset's `session:*` deletes would appear in the `session:*` scans tests 8 and 17 compare, so not beside them. A 428 on row 2 holds one NoVNC window slot, so not beside spec 20, which fills every slot on purpose. Safe in parallel with 1, 2, 4, 5. |
| Domain-scoped Redis keys, fully automated | 7 | Part 1 (matrix) and Part 2 (automated saucedemo login) may fan out across parallel runners, with Part 2's three steps kept in order on one runner. No human step since the hCaptcha solve moved to test 11. Mutates `session:<domain>:default`, `tier_memory:<domain>` and `novnc_window_result:<domain>:default` for the matrix domains, plus `session:saucedemo.com:e2e` and `novnc_window_result:saucedemo.com:e2e` for Part 2. Its reset and cleanup delete exactly these named keys, never every `session:*` key. The matrix shares `example.com` with test 3 and `wikipedia.org` and `toscrape.com` with test 6, so not beside 3 or 6, and its session writes would appear in the `session:*` scans tests 8 and 17 compare. Rows s, t, u and aa to ae can answer 428, and each 428 holds one NoVNC window slot until the spec closes it, so the matrix must not run beside spec 20, which fills every window slot on purpose, or beside the windows of tests 10, 11 and 19. Its window closes and its `tier_memory:linkedin.com` delete cover `linkedin.com`, so never beside spec 22. Row al stores one download of the tenant `e2e-dl-realworld` (needs `web-download` in `ASCEND_MODULES`), which its reset and cleanup delete through the REST delete. |
| Domain-scoped Redis session keys, no egress | 8 | Mutates only `session:example.net:default`, seeded and removed by the test itself, and clears `session:example.edu:default` and the read cache of `example.edu`, a domain no other spec of this suite reads, so no other spec fills that cache. Conflicts with test 10, whose regression would write `session:example.net:e2e-establish` as a side effect of `session/establish` (see test 10's own spec): a different key, but one that would appear in the `session:*` scan this test compares before and after. Its final "no collateral damage" check compares the whole `session:*` key set against a pre-test baseline. That comparison is meaningful only when test 8 runs in isolation, since any test that writes or deletes a session key while it is running makes it fail: tests 3, 6, 7, 9, 10, 12, 17 and 22. Safe in parallel with 1, 2, 4, 5, 15. |
| Domain-scoped Redis session key, no egress | 9 | Mutates only `session:example.org:default`, seeded twice and removed by the test itself. No overlap with the `example.net` keys of tests 8, 10 and 17 or any other test's domains. Its key would appear in the `session:*` scans tests 8 and 17 compare before and after their run, so not beside them. Safe in parallel with 1, 2, 4, 5, 10, 19. |
| `session:example.net:e2e-establish` (asserted absent) and `session:example.net:e2e-establish-auth` (imported, then cleared), plus two short-lived browsers | 10 | `session/establish` opens a login flow, and a login flow saves the session only after a real login: a login page was seen, the page stopped being one, and an auth cookie appeared or changed. `example.net` never shows a login, so a passing run writes no `session:example.net:e2e-establish` record, and the test removes one only if a regression wrote it. See the spec's "Two behaviours this spec depends on" section. The spec closes that window with `DELETE /api/v2/session/interventions/{flow_id}` and checks `last_window` reads `cancelled`. Its second part imports a login for `example.net` under `e2e-establish-auth`, opens a second window, and checks it ends on its own with `already_authenticated`, then clears the import. Test 8 and test 17 compare a scan of `session:*` before and after their run, so not beside 8 or 17. Each window holds one NoVNC window slot until it ends, so not beside spec 20, which fills every slot on purpose, test 11's human window, spec 22's human window, the wall rows of spec 19, or test 7, whose 428 rows can hold every slot. |
| NoVNC windows solved by the click driver, runs alone | 11 | Each read of a fake site captcha wall opens a NoVNC window that the click driver solves, and the capture check then proves the solve left `e2e_captcha_<kind>` in `session:e2e-fake-site:<profile>`. Mutates `session:e2e-fake-site:default`, `session:e2e-fake-site:e2e-h1` and `session:e2e-fake-site:e2e-h2`, the fake site's tier memory and window result keys, and holds up to two NoVNC window slots, so it conflicts with any spec that opens a NoVNC flow (test 7's 428 rows, test 10, spec 19's wall rows, spec 20, step 6 of spec 23, spec 24), because another window can hide the one the driver searches. The driver reads the fake site request log, so not beside specs 13, 14, 15, 16, 18 or 23, which empty it. Part 3 downloads the fake site's `/gate/canary.pdf` for the tenant `default`. No human, so an `e2e-runner` subagent may run it. |
| Domain-scoped Redis session key, shared with test 6, fully automated | 12 | Mutates `session:scrapingcourse.com:default`, the tier memory key `tier_memory:scrapingcourse.com` and the reader's in-process read cache for that domain, the same site and key test 6's Cloudflare row writes, so it must not run alongside test 6 and runs after it. Its key would appear in the `session:*` scans tests 8 and 17 compare, and test 10 extends that scan, so it must not run alongside them either. On the F54 failure path its Call 2 holds one NoVNC window slot, and spec 20 fills every window slot on purpose, so never beside it. Safe in parallel with 1, 2, 3, 4, 5, 9. No human, except in the human branch. |
| Fake site request log and tier memory | 13 | Fetches three fake-site pages through the tier chain with a real browser for the screenshot step. Opens no NoVNC flow. Steps 1 and 2 name no tier and send `heavy_mode` false, so each of them that the read cache does not answer writes `tier_memory:e2e-fake-site` with a TTL of `TIER_MEMORY_TTL_SECONDS`. Step 3 names a tier and writes nothing. Its reset empties the fake site request log and restores the product page to layout 1, and its Expected counts the `/article` requests in that log, so not beside 14, 15, 16 or 18, which empty the same log, and not beside 15, which switches the product page to layout 2. Not beside 18, which asserts on that key, or 19, whose reads a remembered tier would start partway up the ladder. Its Expected does not depend on the key, and the specs that do (14, 18 and 19) delete it in their own reset, so this spec leaves it. |
| Quarantine lane, full stack | 14 | Docling-bound (step 1) and OCR engine-bound (step 2), so the whole spec runs alone in the quarantine lane with the other exclusive specs. Writes no `session:*` key (no login), but its OCR jobs live in the shared ascend-ocr queue, so no other OCR or docling work may run beside it. Its reset empties the fake site request log, which its Expected reads, and checks that the ascend-ocr queue lists `0` waiting or running jobs. It cannot delete finished jobs of an earlier run, which no check counts and ascend-ocr removes after `OCR_JOB_RETENTION_SECONDS`. Safe beside nothing while it runs. |
| Redis recipe keys, fake site log and layout, AI-run | 15 | Writes `recipe:e2e-fake-site:*`, seeded and removed by the test itself except for the TTL the scenario preconditions grant, plus the product page layout and the fake site request log (its reset empties the log and restores layout 1), and empties the service's read cache for `e2e-fake-site`. No overlap with any session key. Not beside a spec that asserts on the fake site request log (13, 14, 16, 18) or that reads `/product` (13), and not beside a spec whose fake site reads would lose their cached answer mid-run. The runner records token use in its run file, and the person or main session running the sweep copies it into the spec's row in `docs/E2E_COST.md`. |
| Crawl jobs with tenant isolation, recrawl and cancel | 16 | Mutates only the two tenants' crawl data (`tenant/e2e-crawl-a/`, `tenant/e2e-crawl-b/`, `crawl_*:e2e-crawl-a:*`, `crawl_*:e2e-crawl-b:*`) and the fake site request log, which its reset empties. Runs beside every spec that does not reset that log, so not beside 13, 14, 15 or 18. Its Expected also asserts that the log holds no request with path `/article`, so not beside a spec that reads that page (13, and spec 20's Step 5). |
| Domain-scoped Redis session key, no egress | 17 | Writes only `session:example.net:e2e-import`, seeded and removed by the test itself. Conflicts with tests 8 and 10 (both scan or write `example.net` session keys). Its own "No collateral damage" check compares a scan of `session:*` before and after the run, so it is meaningful only while no other spec writes or deletes a session key: not beside tests 3, 6, 7, 9, 12 or 22. Safe in parallel with everything else in the suite. |
| Fake site tier memory and request log, no NoVNC flow | 18 | Writes `tier_memory:e2e-fake-site` and the fake site request log (its reset and every step 2 read empty the log with `POST /__reset`), and empties the service's read cache for `e2e-fake-site`. Its reset deletes `tier_memory:e2e-fake-site`, and its `session/clear` call also deletes `session:e2e-fake-site:default` if one exists. Opens no NoVNC flow. Not beside a spec that asserts on the fake site request log (13, 14, 15, 16) or reads the fake site's JavaScript-only page, not beside a spec whose fake site reads would lose their cached answer mid-run, and not beside spec 13 or 19, whose reads write the same `tier_memory:e2e-fake-site` key. |
| NoVNC wall flows on the fake site | 19 | Each of its five wall rows answers 428 and opens a NoVNC flow under `e2e-fake-site:default`, drained before the next wall row. Its reset empties the service's read cache for `e2e-fake-site` with `session/clear`, which also deletes `session:e2e-fake-site:default` if one exists, and deletes `tier_memory:e2e-fake-site` and `novnc_window_result:e2e-fake-site:default`. Its reads write both keys again. Not beside spec 20 or any other spec that can answer a 428 (6, 7, 10, 11, 12, 22), not beside spec 18, which asserts on the same tier memory key, not beside spec 13, whose reads write that key, and not beside a spec whose fake site reads would lose their cached answer mid-run. Its metrics files go into a private `mktemp -d` directory, so two runs never share a file. |
| Fills every NoVNC window slot, runs alone | 20 | Opens four windows on the fake site's `/turnstile-wall` under profiles `e2e-w1` to `e2e-w4`, sends a fifth read under `e2e-w5` that answers 409, and closes windows over REST and MCP. Its reset and cleanup delete `novnc_window_result:e2e-fake-site:e2e-w1` to `e2e-w4`, and its cleanup closes the windows step 7 left open. It fills every window slot, so it runs alone, with no other spec that can answer a 428 or open a window (6, 7, 10, 11, 12, 19, 22). Its metrics files go into a private `mktemp -d` directory, so two runs never share a file. Part B, "Two copies", runs after Part A: it recreates `ascend-web-hunter` and `ascend-web-hunter-edge` with two copies, opens one window under `e2e-x1`, empties the fake site request log, deletes the listing route rate limit windows of every caller, writes and deletes the crawl state of `e2e-crawl-a` and the downloads of `e2e-dl-a`, and recreates back to one copy in its cleanup, so no spec of any suite that calls ascend-web-hunter runs beside it. |
| Reads only, no shared state | 21 | The platform contract reads `/health`, `/ready` and `/metrics` and answers problem bodies and refusals only. It writes no `session:*` key and no crawl, recipe or tier-memory key. Its errors-counter assertion depends on no other spec answering an unknown path, which none of the others do. Its `session_interventions` calls expect `active_flows` `0`, so not beside a spec that holds a NoVNC window open (6, 7, 10, 11, 12, 19, 20, 22). |
| Human-in-the-loop, must run on the main session, restarts the service | 22 | A human logs in to their own LinkedIn account in the window the establish call opens, and the spec checks `last_window` reads `resolved`, the saved record holds `li_at` by name, the feed reads logged in before and after a restart of the ascend-web-hunter container, and a second login window ends with `already_authenticated`. It cannot be delegated to a fanned-out subagent whose output is never shown to the user. Mutates `session:linkedin.com:e2e-linkedin`, `novnc_window_result:linkedin.com:e2e-linkedin` and `tier_memory:linkedin.com`, and holds one NoVNC window slot while a window is open. Never beside spec 20, which fills every slot, never beside test 7, whose window closes cover `linkedin.com` and whose reset deletes `tier_memory:linkedin.com`, never beside tests 8, 10 or 17, whose `session:*` scans would see its key, and never beside any other spec, because its restart ends every open window and every read in flight. Runs alone, on a human's go. |
| Downloads with tenant isolation, one NoVNC window | 23 | Mutates the downloads, kept files and `download_budget:*` keys of the tenants `e2e-dl-a` and `e2e-dl-b`, the session, tier memory and window result keys of `e2e-fake-site` with the profile `default`, and the fake site request log. Step 6 opens one NoVNC window and its cleanup waits for `active_flows` 0. Not beside 20 or 21 (windows), 13, 14, 15, 16 or 18 (request log), or 11, 13, 18 or 19 (the fake site keys). |
| NoVNC login window signed in by the click driver, runs alone | 24 | A feed read on the fake site opens a login window the click driver signs in, the record then holds `e2e_session` by name, and after the fake site's `/__revoke` and the read cache lifetime the feed meets the login wall again. Mutates `session:e2e-fake-site:default`, the fake site's tier memory and window result keys, one NoVNC window slot, the fake site's login sessions and its request log. Conflicts with every spec that opens a NoVNC window or empties the fake site request log, with 11, 13, 18, 19 and 23 (the fake site keys), and with 8 and 17 (the `session:*` scans). No human, so an `e2e-runner` subagent may run it. |

Recommended layout: run test 1 first (offline, fail-fast on validator bugs without burning egress), then test
16 (its reset empties the fake site request log, so tests 13, 14 and 15, which assert on that log, never
overlap it), then test 18 (its reset also empties that log and it asserts on it, so it runs before tests 13, 14
and 15), then test 23 alone (its reset also empties that log and deletes the fake site's tier memory and session,
and its step 6 opens a NoVNC window), then tests 2, 4, 5, 9 and 21 in parallel or sequential, then tests 13 and 15 one after the other
(neither needs a browser tier for extraction, only 13's screenshot step needs the image's Playwright, and 15
switches the product page layout and empties the request log 13 reads), then test 6 (highest egress cost,
needs browser tiers and Playwright), then test 12 (after test 6 because both write `session:scrapingcourse.com:default`),
then test 14 alone in the quarantine lane, then test 7 (also browser tiers and Playwright, fully automated now,
after test 6 because both read `wikipedia.org` and `toscrape.com`), then tests 3, 8, 17 and 10 one at a time (never
together: a regression in test 10 would write `session:example.net:e2e-establish`, which would appear in the
`session:*` scan test 8 compares before and after), with test 10 last of them, since its imported `example.net` login would appear in the `session:*` scans of tests 8
and 17, and a repeat of itself must wait until its windows are closed. Then spec 20 alone, Part A and then Part B,
and spec 19 alone, because each wall row of either spec opens a NoVNC flow, so neither runs beside any spec that can
answer a 428, and Part B recreates the service twice.
Then test 11 alone and test 24 alone, because the click driver needs the only window on the NoVNC display and reads
the fake site request log. Spec 22 runs last of all, alone, on the main session and only on a human's go.
A read that answers 428 leaves a NoVNC flow open for up to 660 seconds, and its window can still save a session after
a spec's cleanup, so the Reset state and the cleanup of tests 6 and 12 first list `GET /api/v2/session/interventions`,
close each flow for their sites with `DELETE /api/v2/session/interventions/{flow_id}` (HTTP 204), and only then
delete their keys.

## Prerequisites before any test

1. Docker compose stack up: the `ascend-scrapper` project group needs to be running - `searxng`, the edge proxy
   `ascend-web-hunter-edge` and every `ascend-web-hunter` copy healthy. `ascend-web-hunter` has no fixed container
   name, so every command inside it names the compose service (`docker compose exec ascend-web-hunter ...`,
   `docker compose cp`, `docker compose logs`), with `--index <n>` for one copy. Run against the main stack, such a
   command needs no `-f` flag. On the scraping file alone (project `ascend-scrapper`) every one of them takes the path of
   `compose.ascend-web-hunter.yaml` with `-f` right after `docker compose`, as its `up` does:
   `-f compose.ascend-web-hunter.yaml` from the repository root, `-f ../../../../compose.ascend-web-hunter.yaml` from
   `docs/api/request/AscendAI`.
2. `curl -fsS http://127.0.0.1:7021/health` returns HTTP 200 with `status` `ok`, `service` `ascend-web-hunter` and a non-empty `version`.
3. `curl -fsS "http://localhost:9020/search?q=test&format=html"` returns HTTP 200 with HTML content (proves SearXNG
   is reachable from the host).
4. Bruno CLI installed: `bru --version` returns a version string. Install once with `npm install -g @usebruno/cli`.
5. Deterministic fake site running as one container on the default network of the compose project that runs `ascend-web-hunter`, with the four network names `e2e-fake-site`, `e2e-fake-site-blocked`, `auth.e2e-fake-site.home.arpa` and `www.e2e-fake-site.home.arpa` (design D12 of `add-web-search-scraping-e2e`). The two names under `e2e-fake-site.home.arpa` serve the sub domain login of spec 24. `home.arpa` is a public suffix (RFC 8375), so a browser keeps a cookie set for the whole site `e2e-fake-site.home.arpa` and the service keys both host names by that one site. A one-label name such as `e2e-fake-site` cannot share a cookie between two host names. The network is `ascend-ai_default` on the main stack (project `ascend-ai`) and `ascend-scrapper_default` on the scraping file alone (project `ascend-scrapper`). Image `e2e-fake-site:latest` serves on `127.0.0.1:7031`. Build the image once from the repository root, from [fake-site/Dockerfile](fake-site/Dockerfile). The command is the same in bash and PowerShell:

```powershell
docker build -t e2e-fake-site:latest apps/ascend-web-hunter/e2e/fake-site
```

Start it before the first spec, on the main stack:

```powershell
docker run -d --name e2e-fake-site --network ascend-ai_default --network-alias e2e-fake-site --network-alias e2e-fake-site-blocked --network-alias auth.e2e-fake-site.home.arpa --network-alias www.e2e-fake-site.home.arpa -p 127.0.0.1:7031:7031 e2e-fake-site:latest
```

On the scraping file alone:

```powershell
docker run -d --name e2e-fake-site --network ascend-scrapper_default --network-alias e2e-fake-site --network-alias e2e-fake-site-blocked --network-alias auth.e2e-fake-site.home.arpa --network-alias www.e2e-fake-site.home.arpa -p 127.0.0.1:7031:7031 e2e-fake-site:latest
```

```powershell
curl -fsS http://127.0.0.1:7031/__requests
```

The second command returns the request log (`{"requests":[]}` on a fresh start) and proves the runner reaches the fake site from the host. From inside `ascend-web-hunter` all four names resolve to the same private address:

```powershell
docker compose exec ascend-web-hunter getent hosts e2e-fake-site
```

```powershell
docker compose exec ascend-web-hunter getent hosts e2e-fake-site-blocked
```

```powershell
docker compose exec ascend-web-hunter getent hosts auth.e2e-fake-site.home.arpa
```

```powershell
docker compose exec ascend-web-hunter getent hosts www.e2e-fake-site.home.arpa
```

6. Before the first spec that reads the fake site, recreate `ascend-web-hunter` once with the allow list value set in the
   shell of that one command, a state change the runner asks the owner for in one line. The value is not a secret, so it
   may sit in the shell of one command. Then assert the value reached the container, and stop the sweep as an
   environment failure otherwise. Bash, on the main stack:

```bash
WEB_HUNTER_ALLOWED_PRIVATE_HOSTS=e2e-fake-site,auth.e2e-fake-site.home.arpa,www.e2e-fake-site.home.arpa docker compose up -d ascend-web-hunter
```

Bash, on the scraping file alone:

```bash
WEB_HUNTER_ALLOWED_PRIVATE_HOSTS=e2e-fake-site,auth.e2e-fake-site.home.arpa,www.e2e-fake-site.home.arpa docker compose -f compose.ascend-web-hunter.yaml up -d ascend-web-hunter
```

PowerShell, three blocks, with the middle block on the main stack:

```powershell
$env:WEB_HUNTER_ALLOWED_PRIVATE_HOSTS = "e2e-fake-site,auth.e2e-fake-site.home.arpa,www.e2e-fake-site.home.arpa"
```

```powershell
docker compose up -d ascend-web-hunter
```

```powershell
Remove-Item Env:WEB_HUNTER_ALLOWED_PRIVATE_HOSTS
```

On the scraping file alone the middle block is:

```powershell
docker compose -f compose.ascend-web-hunter.yaml up -d ascend-web-hunter
```

Then assert, on the main stack, identical in bash and PowerShell:

```bash
docker compose exec ascend-web-hunter printenv ALLOWED_PRIVATE_HOSTS
```

On the scraping file alone:

```bash
docker compose -f compose.ascend-web-hunter.yaml exec ascend-web-hunter printenv ALLOWED_PRIVATE_HOSTS
```

Expect exactly `e2e-fake-site,auth.e2e-fake-site.home.arpa,www.e2e-fake-site.home.arpa`. Anything else stops the sweep as an environment failure, never a product failure. The fetch guard compares each host name with the list as a whole name, ignoring case, and never matches a sub domain, so every fake site name a spec reads is listed on its own. `e2e-fake-site-blocked` stays off the list on purpose.

7. After the last spec of the sweep, always, also when a spec failed or the sweep was stopped, recreate
   `ascend-web-hunter` once with the variable unset and check the container holds no allowed host, then remove the fake
   site. On the main stack:

```bash
docker compose up -d ascend-web-hunter
```

On the scraping file alone:

```bash
docker compose -f compose.ascend-web-hunter.yaml up -d ascend-web-hunter
```

Then, on the main stack:

```bash
docker compose exec ascend-web-hunter printenv ALLOWED_PRIVATE_HOSTS
```

On the scraping file alone:

```bash
docker compose -f compose.ascend-web-hunter.yaml exec ascend-web-hunter printenv ALLOWED_PRIVATE_HOSTS
```

The `printenv` prints nothing. Then remove the fake site:

```powershell
docker rm -f e2e-fake-site
```

When the scraping file runs alone with `COMPOSE_PROFILES=redis` and `REDIS_URL=redis://redis:6379/0` in `.env`, the
session store is the container `ascend-scrapper-redis`, so every `docker exec redis` command in these specs targets
that container instead.

Spec 23, row al of spec 7 and Part 3 of spec 11 call the download routes, which exist only while `ASCEND_MODULES`
holds `web-download`. The development compose file passes `COMPOSE_PROFILES` as `ASCEND_MODULES`, so set
`COMPOSE_PROFILES=web-download` in `.env` (`COMPOSE_PROFILES=redis,web-download` next to the bundled Redis) and keep
`DOWNLOAD_SCAN_MODE=off`.

If the ascend-web-hunter startup readiness banner shows any `[FAILED]` rows for upstream services, fix the
connectivity before running the suite.

## Running tests

Install Bruno CLI once.

```powershell
npm install -g @usebruno/cli
```

Run one capability.

```powershell
cd docs/api/request/AscendAI
```

```powershell
bru run "web-hunter/testing/search-stable-query.yml" --env ascend-local
```

Run the whole `testing/` suite (Bruno's directory mode).

```powershell
cd docs/api/request/AscendAI
```

```powershell
bru run "web-hunter/testing" --env ascend-local
```

### Solving a fake site wall with no human

The fake site serves its own captcha walls under `/captcha/<kind>/`, a fake login site under `/app/`, five more login areas and two pass walls, listed in [fixtures/README.md](fixtures/README.md#fake-site-fake-site). When a read of one of them answers HTTP 428, [harness/novnc_driver.py](harness/novnc_driver.py) opens the `vnc_url` of that answer in its own headless Chromium, finds the colour markers the wall page draws by reading the pixels of the noVNC screen, and clicks, drags or types at fixed offsets from them. The offsets live in one file, [fake-site/fixtures/novnc-layout.json](fake-site/fixtures/novnc-layout.json), which the fake site and the driver both read. The driver opens the address with `autoconnect=true`, `resize=off` and `quality=9`, then sets its viewport to the size of the noVNC screen it receives, so it follows `NOVNC_DISPLAY_SIZE`. Without `--window` it searches the whole NoVNC display, so it expects one open intervention window there. With `--window x,y,width,height`, the `window` rectangle of the 428 answer in display pixels, it searches only that rectangle, which is the right one when several windows are open and the newest one, the window on top, is solved first. A marker of the older window that shows 48 pixels away once the newer window closes does not count as the wall still shown. When `VNC_PASSWORD` is set in the shell, the driver types it into the password dialog of noVNC. It never puts a password in the address, because the edge proxy access log and the Ngrok inspector record addresses. It runs through the web-hunter virtual environment, which already holds Playwright, from `apps/ascend-web-hunter`.

Click a vendor widget (`hcaptcha`, `turnstile` or `recaptcha`) and press Continue. The driver clicks the widget only once the vendor has drawn it in the noVNC screen, skips the click when the widget already shows its green check mark, and presses Continue only once the mark shows, as [fixtures/README.md](fixtures/README.md#fake-site-fake-site) describes. Linux or macOS:

```bash
.venv/bin/python e2e/harness/novnc_driver.py "http://127.0.0.1:7021/novnc/<host>/vnc.html" --timeout 120 click-captcha --kind hcaptcha
```

Windows PowerShell:

```powershell
.venv/Scripts/python.exe e2e/harness/novnc_driver.py "http://127.0.0.1:7021/novnc/<host>/vnc.html" --timeout 120 click-captcha --kind hcaptcha
```

Solve the window of one 428 answer while another window is open, with the rectangle of that answer. Linux or macOS:

```bash
.venv/bin/python e2e/harness/novnc_driver.py "http://127.0.0.1:7021/novnc/<host>/vnc.html?path=novnc/<host>/websockify" --window 48,48,1280,800 click-captcha --kind recaptcha
```

Windows PowerShell:

```powershell
.venv/Scripts/python.exe e2e/harness/novnc_driver.py "http://127.0.0.1:7021/novnc/<host>/vnc.html?path=novnc/<host>/websockify" --window 48,48,1280,800 click-captcha --kind recaptcha
```

`<host>` is the host name of the ascend-web-hunter copy, `docker compose exec -T ascend-web-hunter hostname` from the repository root. On the scraping project alone it is `docker compose -f compose.ascend-web-hunter.yaml exec -T ascend-web-hunter hostname`. Specs 11 and 24 read the rectangle out of the Bruno answer file with `--reporter-json`.

Drag the slider piece into its gap. The driver finds the gap on the track by its colour, `gap_color` in the layout file. Linux or macOS:

```bash
.venv/bin/python e2e/harness/novnc_driver.py "http://127.0.0.1:7021/novnc/<host>/vnc.html" click-captcha --kind slider
```

Windows PowerShell:

```powershell
.venv/Scripts/python.exe e2e/harness/novnc_driver.py "http://127.0.0.1:7021/novnc/<host>/vnc.html" click-captcha --kind slider
```

Press the button of the `/gate/canary.pdf` wall, Linux or macOS:

```bash
.venv/bin/python e2e/harness/novnc_driver.py "http://127.0.0.1:7021/novnc/<host>/vnc.html" click-gate
```

Windows PowerShell:

```powershell
.venv/Scripts/python.exe e2e/harness/novnc_driver.py "http://127.0.0.1:7021/novnc/<host>/vnc.html" click-gate
```

Sign in on the fake login site with the test values of `fake-site/fixtures/login.json`, Linux or macOS:

```bash
.venv/bin/python e2e/harness/novnc_driver.py "http://127.0.0.1:7021/novnc/<host>/vnc.html" login --fixture e2e/fake-site/fixtures/login.json
```

Windows PowerShell:

```powershell
.venv/Scripts/python.exe e2e/harness/novnc_driver.py "http://127.0.0.1:7021/novnc/<host>/vnc.html" login --fixture e2e/fake-site/fixtures/login.json
```

`login --area` picks the login area: `cookie` (the default, `/app/`), `js-cookie`, `local-storage`, `indexeddb`, `sub-domain` or `short-login`. `click-gate --area` picks the button wall: `gate` (the default, `/gate/canary.pdf`), `ua-pass` or `short-pass`. The area only changes which requests the driver needs in the fake site log afterwards, listed below. Sign in on the `localStorage` login area, Linux or macOS:

```bash
.venv/bin/python e2e/harness/novnc_driver.py "http://127.0.0.1:7021/novnc/<host>/vnc.html" login --fixture e2e/fake-site/fixtures/login.json --area local-storage
```

Windows PowerShell:

```powershell
.venv/Scripts/python.exe e2e/harness/novnc_driver.py "http://127.0.0.1:7021/novnc/<host>/vnc.html" login --fixture e2e/fake-site/fixtures/login.json --area local-storage
```

`screenshot` saves the whole noVNC screen as a PNG and clicks nothing: it opens the address with `view_only=true` as well, waits `--settle` seconds (default 4) after noVNC connected, reads the screen pixels and writes `--out`. It reads no request log. With `--compare-to` it also compares the screen with that PNG and exits 1 when a pixel outside every `--ignore x,y,width,height` box (repeatable, for parts that change on their own, such as the toolbar clock) differs by more than `--threshold` levels (default 24, from 0 to 255) in a colour channel. The line it prints names the number of such pixels and the box around them. It writes and reads 8-bit RGB or RGBA PNG files that are not interlaced with the standard library only, so it needs no image library. Linux or macOS:

```bash
.venv/bin/python e2e/harness/novnc_driver.py "http://127.0.0.1:7021/novnc/<host>/vnc.html" screenshot --out before.png
```

```bash
.venv/bin/python e2e/harness/novnc_driver.py "http://127.0.0.1:7021/novnc/<host>/vnc.html" screenshot --out after.png --compare-to before.png --ignore 1800,0,120,40
```

Windows PowerShell:

```powershell
.venv/Scripts/python.exe e2e/harness/novnc_driver.py "http://127.0.0.1:7021/novnc/<host>/vnc.html" screenshot --out before.png
```

```powershell
.venv/Scripts/python.exe e2e/harness/novnc_driver.py "http://127.0.0.1:7021/novnc/<host>/vnc.html" screenshot --out after.png --compare-to before.png --ignore 1800,0,120,40
```

After its last action the driver waits until no marker shows in the window for four polls in a row, which is the content page or the closed window, or until `--timeout` seconds (default 120, more than 0) have passed for the whole run. A screen with no marker is not enough on its own: the driver then reads the fake site's `GET /__requests` at `--fake-site-url` (`http://127.0.0.1:7031` by default, an option written before the action) and needs, among the requests logged after it connected, the submit POST of its action followed by the GET of the content page: `POST /captcha/<kind>/verify` then `GET /captcha/<kind>/`, `POST /gate/open` then `GET /gate/canary.pdf`, or `POST /app/login` then `GET /app/feed`. The other areas need `POST /app-js/api/login` then `GET /app-js/feed`, `POST /app-ls/api/login` then `GET /app-ls/api/feed`, `POST /app-idb/api/login` then `GET /app-idb/api/feed`, `POST /sso/login` then `GET /sso/feed`, `POST /short/login` then `GET /short/feed`, `POST /ua-pass/verify` then `GET /ua-pass/`, and `POST /short-pass/verify` then `GET /short-pass/`. It exits 0 when both hold, 1 with a one-line reason when a step failed, the log lacks those requests, Chromium did not start or the time ran out, and 2 on bad arguments. It never prints the password.

The fake site and the driver have their own pytest suite. It runs the service's own scorer over every served wall, login and content page, and needs no container and no network. `fake-site/tests/test_login_areas_browser.py` starts the fake site on a free loopback port and drives the script, storage and sub domain logins in the Playwright Chromium of the virtual environment, with `--host-resolver-rules` pointing the fake site names at loopback, so it checks that a real browser keeps each proof where the area puts it. From `apps/ascend-web-hunter`, Linux or macOS:

```bash
.venv/bin/python -m pytest e2e/fake-site/tests -q --no-cov
```

Windows PowerShell:

```powershell
.venv/Scripts/python.exe -m pytest e2e/fake-site/tests -q --no-cov
```

## Capability tests

Numbered by setup cost. Easiest first.

| #  | Spec | What it proves |
| :- | :--- | :--- |
| 1  | [testing/1-invalid-input-test.md](testing/1-invalid-input-test.md) | `GET /api/v1/web/search` with a blank `query` returns HTTP 400; with an over-length `query` returns HTTP 400. No SearXNG egress required. |
| 2  | [testing/2-search-happy-path-test.md](testing/2-search-happy-path-test.md) | `GET /api/v1/web/search?query=OpenStreetMap&limit=3` returns HTTP 200 with a JSON array of ≥ 1 result; each entry has `title`, `url`, `content`. |
| 3  | [testing/3-read-example-com-test.md](testing/3-read-example-com-test.md) | `POST /api/v2/web/read` with `https://www.example.com/` returns HTTP 200, `status="success"`, and the extracted content contains `"this domain is for use in documentation examples"`. |
| 4  | [testing/4-mcp-tools-list-test.md](testing/4-mcp-tools-list-test.md) | MCP `tools/list` returns an entry with `name="web_search"` and one with `name="web_read"`, each carrying a `query` (or `url`) parameter in its input schema. |
| 5  | [testing/5-mcp-search-test.md](testing/5-mcp-search-test.md) | MCP `tools/call` for `web_search` with a stable query returns a structured result containing ≥ 1 entry with `title`, `url`, `content`. |
| 6  | [testing/6-tiered-scraping-test.md](testing/6-tiered-scraping-test.md) | `POST /api/v2/web/read` against a tier-mapped list (Wikipedia static, `scrapingcourse.com` Cloudflare, `quotes.toscrape.com/js/` JS-rendered) returns HTTP 200 `status="success"` with the per-tier canary content. Highest egress cost - needs browser tiers, runs last. |
| 7  | [testing/7-authenticated-realworld-scraping-test.md](testing/7-authenticated-realworld-scraping-test.md) | Two automated parts, no human step. Part 1: a difficulty-graded real-world URL matrix (easy/medium/hard/very-hard static+JS+WAF → `success`, dead domain → `hard-fail` HTTP 400, LinkedIn/indeed-auth login walls → `intervention` HTTP 428) where gated canaries hard-assert and live sites assert a valid terminal verdict (success or intervention). Five retail anti-bot rows (Allegro plus Amazon PL/US/UK/SE product pages) are best-effort on which branch fires and content-gated on the success branch: a `200`/`success` must carry the requested product page's identity canary (ISBN-13 / ASIN / model code) and none of the measured interstitial or block-page markers, so an anti-bot interstitial can never be recorded as a successful scrape. Five gated challenge-wall rows in other languages (Amazon DE/FR/IT/ES/JP validateCaptcha pages → `intervention`) and three gated widget-not-wall rows (FriendlyCaptcha / MTCaptcha / hCaptcha homepages → `success` with their word-count canary). A row answering HTTP 409 with `code="novnc_busy"` is not a verdict: the runner records the 409 body's `holder_url`, closes this spec's earlier windows with `DELETE /api/v2/session/interventions/{flow_id}`, and re-runs the row, up to 3 attempts in total, recording each attempt in the run record, and fails the row only on the third 409. Part 2: a 2-call login-reuse behaviour, where a scripted login on a stable SPA (`saucedemo.com`, public demo creds hardcoded, no secrets) seeds `storage_state` over HTTP (`POST /api/v2/web/session/import`, profile `e2e`) and proves browser-tier authenticated capture and replay. The human-solved hCaptcha that used to be Part 3 is test 11. Row al downloads a public datasheet PDF and expects HTTP 201 with `family` `pdf`. |
| 8  | [testing/8-session-clear-test.md](testing/8-session-clear-test.md) | `POST /api/v2/web/session/clear`, the operator-recovery path for a poisoned session. A session seeded directly in Redis for `example.net` is removed (`existed=true`, key gone from Redis afterward). A call against `example.edu`, which never carried one, is a documented no-op (HTTP 200, `existed=false`, not a 404 or 500). No browser tier or human needed, so it is the cheapest test in the suite alongside 1 and 4. Do not run in parallel with test 10: a regression there would write `session:example.net:e2e-establish`, which would appear in the `session:*` scan this test compares before and after. |
| 9  | [testing/9-session-status-test.md](testing/9-session-status-test.md) | `POST /api/v2/web/session/status` across all three states its own type declares: `none` for a URL that never carried a session, `expired` for one seeded with a `saved_at` outside the 14-day auth TTL, and `active` for the same key re-seeded with a fresh `saved_at`. Redis-only, no egress - same cost tier as 1, 4, and 8. |
| 10 | [testing/10-session-establish-test.md](testing/10-session-establish-test.md) | `POST /api/v2/web/session/establish`, the proactive counterpart to passive NoVNC capture. Asserts the immediate response (`status="login_required"`, `intervention_type="login"`, echoed `target`, non-empty `vnc_url` and `flow_id`, `joined=false`, a `window` object), and that no session record is written for a page that never showed a login: about 15 seconds in, `session:example.net:e2e-establish` does not exist, because a login flow saves only after a real login. Then `DELETE /api/v2/session/interventions/{flow_id}` closes that window with HTTP 204, and the session status shows `last_window` with `outcome="cancelled"`. A second window, opened after an import of a login for `example.net` under `e2e-establish-auth`, ends on its own with `outcome="already_authenticated"` and keeps the imported login. The outcome `resolved` needs a human and is checked in spec 22. Makes no priced call and needs no human, but launches two real headful Patchright browsers. Do not run in parallel with tests 7, 8 or 17 (their `session:*` scans or flush would meet this spec's keys) or with itself. See the spec's own cost note. |
| 11 | [testing/11-captcha-solve-and-capture-test.md](testing/11-captcha-solve-and-capture-test.md) | The four fake site captcha walls (`hcaptcha`, `turnstile`, `recaptcha` and `slider` under `/captcha/<kind>/`), each solved in its NoVNC window by the click driver `harness/novnc_driver.py`. Call 1 with no session answers HTTP 428 with `intervention_type` `"captcha"` and a `window` rectangle, the driver solves the wall, the window ends `resolved`, `session:e2e-fake-site:default` holds `e2e_captcha_<kind>` by name with provenance `6-novnc`, and a second read answers HTTP 200 with the kind's canary word. Part 2 opens two windows at once (profiles `e2e-h1` with `turnstile`, then `e2e-h2` with `recaptcha`) and the driver solves them out of order (`e2e-h2` first) with `--window`: after each solve the listing frees exactly that flow, and the other profile's record is unchanged. Part 3 downloads the fake site's `/gate/canary.pdf`, answers HTTP 428, the driver presses the gate's button, and the same download then answers HTTP 201 with `fetch_path` `direct`. Part 4 solves the two pass walls with `click-gate --area`: `ua-pass` (profile `e2e-ua`) then reads HTTP 200 with `GUILLEMOT-RUDDER` only when the stored User-Agent is replayed, and `short-pass` (profile `e2e-short-pass`) reads HTTP 200 with `FULMAR-TILLER`, then after `E2E_SHORT_LIFETIME_SECONDS` plus 10 seconds HTTP 200 with `status` `"session_expired"`. No human, runs alone. |
| 12 | [testing/12-clearance-reuse-test.md](testing/12-clearance-reuse-test.md) | Stored Cloudflare clearance reused on a second read of the same site, fully automated. Call 1 reads `https://www.scrapingcourse.com/cloudflare-challenge` with no stored session and must answer HTTP 200, `status="success"` and at least 50 characters of content (served by a browser tier), leaving `session:scrapingcourse.com:default` behind with a `cf_clearance` cookie in its `waf` entry. Call 2 reads the same page as `?reuse=1`, a different address so the reader's five-minute in-memory read cache cannot answer it, and must answer HTTP 200, `status="success"`, at least 50 characters of content, no `vnc_url`, never a 428, and faster than Call 1. Both calls' `mode` and duration go into the run record. A 428 on Call 2 is a FAIL and is register defect F54 until its fix lands. Runs after test 6, which reads the same site, and not alongside tests 6, 8, 10, 17 or 20. No human, except in the human branch. |
| 13 | [testing/13-structured-extraction-test.md](testing/13-structured-extraction-test.md) | Deterministic formats on the shared fake site, no model. The JSON-LD product page read as `structured` answers HTTP 200 with the article fields and a `metadata` object holding the canary name and price. The table page read as `tables` answers HTTP 200 with the fixture's rows, cell for cell. The article read twice as `screenshot` on tier `4-playwright_stealth` answers HTTP 200 both times with a base64 PNG, and the request log shows two requests to the article, proving no read-cache hit. Reads only, safe beside every spec. |
| 14 | [testing/14-document-routing-test.md](testing/14-document-routing-test.md) | Non-HTML routing against the full stack, no model. Direct reads of the canary PDF, PNG and MP3 answer HTTP 200 with Markdown holding each canary; the OCR job list holds the image job in a terminal state; the oversized PDF and the blocked-link page answer HTTP 200 with a `routing_error` and no body bytes to the private path. OCR engine-bound and docling-bound, so the whole spec runs alone in the quarantine lane. |
| 15 | [testing/15-schema-extraction-ai-test.md](testing/15-schema-extraction-ai-test.md) | Schema extraction with the real hosted model (provider `minimax`, model `MiniMax-M2.7`, never LM Studio). The product page with a name and price schema answers HTTP 200 with validated JSON. Redis holds the `recipe:e2e-fake-site:*` key with a TTL. Replay, drift rebuild, second-schema separation, prompt-injection resistance and the unsatisfiable-schema 502 are each asserted. The runner records token use in its run file, and the person or main session running the sweep copies it into the spec's row in `docs/E2E_COST.md`. |
| 16 | [testing/16-crawl-jobs-test.md](testing/16-crawl-jobs-test.md) | Crawl jobs on the shared fake site's crawl tree, no model. A submission for `e2e-crawl-a` answers HTTP 202 `waiting` and reaches `succeeded` with the `poll_after_seconds` hint. Its `pages.ndjson` in the crawl bucket holds at most the 5 pages of the budget, none deeper than `max_depth` 2, none outside the include pattern and not the disallowed path, the request log holds no request to the disallowed path and none to the blocked name, and the job counts hold at least one `skipped_unsafe`. An identical recrawl marks the unchanged pages `unchanged` under their own key and the request log shows `If-None-Match` or `If-Modified-Since`. The `e2e-crawl-b` jobs never appear in the `e2e-crawl-a` listing. A `running` job cancelled with `DELETE /api/v1/crawl/jobs/{job_id}` reads `cancelled`. Its reset empties the fake site request log, so it runs after test 1 and before tests 13, 14 and 15. |
| 17 | [testing/17-session-import-test.md](testing/17-session-import-test.md) | `POST /api/v2/web/session/import` stores an out-of-band Playwright `storage_state` under profile `e2e-import`, keeping only the URL domain cookies and dropping the rest. The import reads back `active` via `session/status` and clears via `session/clear`. A state holding only localStorage entries of the site's own origin is accepted too, and a state with neither site cookies nor site localStorage is refused with HTTP 400 `no_cookies_for_domain`. Redis-only, no egress. Runs after spec 8 and before spec 10. |
| 18 | [testing/18-tier-ladder-and-guard-test.md](testing/18-tier-ladder-and-guard-test.md) | Tier ladder guard and tier memory on the shared fake site, no model. Reads under the blocked name answer HTTP 400 `unsafe_uri` on every read tier before any fetch (REST and the MCP `web_read` refusal). A redirect, a subresource and a script navigation toward the blocked name are contained. The patched tiers serve under their own names. The JavaScript-only page warms `tier_memory` and the second read reuses the tier. Writes only `tier_memory:e2e-fake-site`, safe beside every spec that does not read the fake site's JavaScript-only page. |
| 19 | [testing/19-challenge-verdicts-test.md](testing/19-challenge-verdicts-test.md) | Challenge verdicts on the shared fake site, no model. Five wall pages (own-captcha, login, vendor script, definitive header, oversized) answer HTTP 428 with the gated intervention type and a non-empty `vnc_url`. Five content pages answer HTTP 200 `success` with their canaries. `/metrics` grows the wall verdict and the content verdict. Each wall row opens a NoVNC flow, so it runs alone after the concurrent-intervention spec of `open-several-novnc-windows-at-once`, beside no spec that can answer a 428. |
| 20 | [testing/20-concurrent-interventions-test.md](testing/20-concurrent-interventions-test.md) | Concurrent NoVNC windows on the shared fake site's thin turnstile wall page, no model. Reads under profiles `e2e-w1` to `e2e-w4` answer HTTP 428 with four distinct `flow_id` values and four distinct `window.slot` values inside the `NOVNC_DISPLAY_SIZE` display. The REST listing and the MCP `session_interventions` tool report the same four flows. A fifth read under `e2e-w5` answers HTTP 409 `novnc_busy` with `holder_url`. A rejoin under `e2e-w2` answers HTTP 428 `joined` with the same `flow_id`. `/metrics` grows `novnc_active_flows`, `human_intervention_total{joined="true"}` and `novnc_flow_busy_total`. Then `DELETE /api/v2/session/interventions/{flow_id}` frees one slot with HTTP 204, a second DELETE of the same flow answers HTTP 404 `flow_not_found`, the MCP `session_cancel_intervention` tool does the same, and the session status of a closed window reads `last_window.outcome="cancelled"`. The cleanup closes the last two flows, leaving `active_flows` 0 and no session key behind. Part B, "Two copies", then recreates the service with two copies behind the edge proxy and proves stateless MCP spread over both copies, one shared rate limit window in Redis, one NoVNC flow joined from the other copy with the proxy serving each copy's desktop by its host name and refusing any other name with 404, a read cache purge that reaches the other copy, a crawl whose pages each copy fetches once, one retention lock between the copies (only while downloads are on), a forged `X-Forwarded-For` header the proxy replaces, and no API on the proxy's tunnel listener, and recreates back to one copy. Fills every window slot and recreates the service, so it runs alone after spec 10, beside no spec that can answer a 428. |
| 21 | [testing/21-platform-contract-test.md](testing/21-platform-contract-test.md) | The shared platform contract holds end to end: health and readiness bodies, the 404, 405 and 400 problem bodies, the `traceparent` and `x-request-id` echo, the security headers, the errors counter that grows by one, and the MCP runtime checks: a stateless `initialize` for 2025-06-18 and 2025-11-25 with no `mcp-session-id`, a `session_interventions` tool call in the session and sessionless forms, the foreign `Host` and `Origin` refusals, the 5 MiB body 413, one refused tool call, and the REST `unsafe_uri` refusals (the metadata address, a URL with user info and the blocked name). Every request is refused or reads only, so no `session:*` key is written. |
| 22 | [testing/22-human-login-reuse-test.md](testing/22-human-login-reuse-test.md) | Human login with save and reuse on LinkedIn. The establish call for `https://www.linkedin.com/feed/` and profile `e2e-linkedin` opens a window, a human logs in to their own account in it, including any security check, and the session status then reads `last_window.outcome="resolved"`. The saved record holds the `li_at` cookie, checked by name only. The feed read with `include_links` answers HTTP 200 `success` with member profile links (`linkedin.com/in/`) and no sign-in, sign-up wall or security check link, before and after a restart of the ascend-web-hunter container, with no 428 and no window. A second login window ends at once with `already_authenticated`. The runner never sees the password and never prints a cookie value. LinkedIn's User Agreement forbids automated access, so the spec reads only the feed twice and a second account is safer. Runs alone, main session only, on a human's go. |
| 23 | [testing/23-downloads-test.md](testing/23-downloads-test.md) | File downloads on the shared fake site for the tenants `e2e-dl-a` and `e2e-dl-b`: the canary PDF stored with HTTP 201, `fetch_path` `direct` and the budget counted, the signed link answering the same bytes, deduplication by content for the same tenant only, the tenant isolation 404, a redirect to the blocked name refused with `unsafe_uri`, a walled file answering HTTP 428 with a `vnc_url`, and keep, kept list, kept link and kept delete. |
| 24 | [testing/24-fake-login-capture-test.md](testing/24-fake-login-capture-test.md) | Fake login with save, reuse and revoke. A read of the fake site's `/app/feed` with no login answers HTTP 428 with `intervention_type` `"login"`, the click driver signs in with `fake-site/fixtures/login.json`, the window ends `resolved`, `session:e2e-fake-site:default` holds `e2e_session` by name with provenance `6-novnc`, and the feed then reads HTTP 200 with `WREN-HARBOUR`. After the fake site's `POST /__revoke` and a wait of `READ_CACHE_TTL_SECONDS` plus 10 seconds, the feed answers HTTP 428 `"login"` again, and closing that window with `DELETE /api/v2/session/interventions/<flow_id>` answers 204 and ends it `cancelled`. Part 2 runs the blocked read, the window and the reuse read on five more login areas, each with its own profile: a script set cookie (`js-cookie`, `CORMORANT-LEDGE`), a `localStorage` token sent as a bearer header (`local-storage`, `PUFFIN-CAPSTAN`), a cookie for the whole site set from `auth.e2e-fake-site.home.arpa` and read on `www.e2e-fake-site.home.arpa` (`sub-domain`, `SANDPIPER-WINCH`), a short lived cookie that answers `status` `"session_expired"` after `E2E_SHORT_LIFETIME_SECONDS` plus 10 seconds (`short-login`, `DUNLIN-HAWSER`), and a Firebase style IndexedDB token (`indexeddb`, `SKUA-BEACON`), which passes only after the rebuild with the IndexedDB change. No human, runs alone. |

## What is not tested end to end

The platform contract is tested end to end by spec 21. A few library behaviours stay in the unit and integration
tests on purpose, because they are not observable from outside the service, or the e2e contract never passes or fails
on a log line. Each is covered by the test task named.

- The log level, the log format, the refusal log lines, the MCP session digest in log lines, the empty
  `mcp_session_id` of a sessionless call and the startup banner. Each is a log line, and the e2e contract never passes
  or fails on a log line. The library and service tests of tasks 1.4, 1.5 and 1.12, the library tests of tasks 6.2 and
  6.4 of `add-python-runtime-upgrades`, and the service banner tests cover them.
- One HTTP server span per request and no second exporter, no span sent anywhere with `OTEL_EXPORTER_OTLP_ENDPOINT`
  unset or `OTEL_SDK_DISABLED=true`, no OpenTelemetry log record carrying the exception text, and no MCP session id on
  any span. The trace export to Tempo is tested end to end by the trace specs of `add-observability`, and one HTTP
  server span per request and no second exporter are covered by the library test of task 6.3 of
  `add-python-runtime-upgrades`. The tracing tests of tasks 1.6 and 1.16 cover the rest, which is not observable from
  outside the service.
- The rate limit refusal and the one budget shared by REST, MCP and several containers of one service. The library
  tests of tasks 1.7 and 1.18 and the service tests of tasks 4.5 and 4.15 cover them, so the end-to-end rate limit
  specs were dropped by owner decision 91.3 of 2026-10-08.
- The invalid settings that stop start-up, and the allow list the standalone deployment is configured with. The
  settings tests of task 1.3 cover the first. `deploy-standalone/` pulls published images and is not part of the
  development stack, so the standalone `ascend-web-hunter` `Host` allow list is never exercised by this suite's specs,
  and the library test of task 6.12 of `add-python-runtime-upgrades` covers it.
- The second lookup pinning. It needs a resolver that answers differently on each lookup, which the live stack does
  not have. The guard tests of task 1.13 cover it.
- The 401 `unauthorized` body. Raised only once `add-keycloak-login` adds the token check, whose service token specs of
  tasks 10.9 to 10.13 then test it end to end in all four suites.
- The trace export to Tempo. Tested end to end by `add-observability`.

## Adding a new test

1. Add the Bruno request(s) under `docs/api/request/AscendAI/web-hunter/testing/<request>.yml`.
2. Pick the next number prefix that matches the test's setup cost.
3. Write `testing/<N>-<capability>-test.md` using the template structure (**What this verifies / Prerequisites /
   Reset state / Run / Expected / Fixtures**). Assert behaviour, not logs.
4. Write `testing/templates/<N>-<capability>-tasks.template.md` mirroring the spec's checkboxes, with
   `## Result summary` containing the **Input tokens / Output tokens / Start (UTC) / End (UTC) / Duration** fields
   at the bottom.
5. Add a row to the capability table above.
