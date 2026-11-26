# Concurrent interventions: run tasks template

Spec: [../20-concurrent-interventions-test.md](../20-concurrent-interventions-test.md)

Copy this file to `../runs/<UTC-timestamp>_20-concurrent-interventions-tasks.md` before starting a run. For a repeated run of the same spec in the same sweep, which shares the sweep's timestamp, add `-rerun<N>` before `.md` (`-rerun2` for the second run, `-rerun3` for the third). Tick boxes as you go. Add anything you did beyond the spec under **Additional tasks I did**.

## Tasks

### Prerequisites

- [ ] Bruno CLI present (`bru --version` returns a version)
- [ ] ascend-web-hunter `/health` returns HTTP 200 with `status` `ok`, `service` `ascend-web-hunter` and a non-empty `version`
- [ ] Fake site reachable: `curl -fsS http://127.0.0.1:7031/__requests` returns a request list
- [ ] Redis reachable: `docker exec redis redis-cli PING` returns `PONG`
- [ ] `GET /api/v2/session/interventions` reports `active_flows` `0` and `max_concurrent_flows` `4` before starting

### Reset state

- [ ] One `DEL` named `novnc_window_result:e2e-fake-site:e2e-w1` to `e2e-w4`, answered a number from `0` to `4`

### Run

- [ ] Steps 1 to 7a ran back to back, inside the 630 s lease of the `e2e-w1` flow (BLOCKED if it expired first).
- [ ] From the repository root, `cd docs/api/request/AscendAI`.
- [ ] Step 0 - created the private report directory `E2E_OUT` (`mktemp -d`, or a random folder under the temp path in PowerShell), no fixed `/tmp` path.
- [ ] Step 0 - recorded the `/ready` status, the `NoVNC display` banner value, and the metrics baseline to `concurrent-interventions-before.txt` in `E2E_OUT`.
- [ ] Step 1 - sent `interventions/intervention-window-open.yml` with the profile variable set to `e2e-w1`, got HTTP 428; recorded `flow_id` and `window.slot`.
- [ ] Step 1 - sent `interventions/intervention-window-open.yml` with the profile variable set to `e2e-w2`, got HTTP 428; recorded `flow_id` and `window.slot`.
- [ ] Step 1 - sent `interventions/intervention-window-open.yml` with the profile variable set to `e2e-w3`, got HTTP 428; recorded `flow_id` and `window.slot`.
- [ ] Step 1 - sent `interventions/intervention-window-open.yml` with the profile variable set to `e2e-w4`, got HTTP 428; recorded `flow_id` and `window.slot`.
- [ ] Step 2 - sent `interventions/interventions-list.yml`, got the four flows.
- [ ] Step 2 - sent `interventions/mcp-session-interventions.yml`, got the same four `flow_id` values.
- [ ] Step 3 - sent `interventions/intervention-window-5th-busy.yml` (profile `e2e-w5`), got HTTP 409.
- [ ] Step 4 - sent `interventions/intervention-window-duplicate-join.yml`, got HTTP 428; listing still reports `active_flows` `4`.
- [ ] Step 5 - `/ready` answers the same status as Step 0; the article `POST /api/v2/web/read` answers HTTP 200.
- [ ] Step 6 - captured the after-run metrics to `concurrent-interventions-after.txt` in `E2E_OUT`.
- [ ] Step 7a - `DELETE /api/v2/session/interventions/<w1-flow-id>` sent.
- [ ] Step 7b - listing read right after the close.
- [ ] Step 7c - the same `DELETE` sent a second time.
- [ ] Step 7d - MCP `initialize` answered HTTP 200 with no `Mcp-Session-Id` header, then `session_cancel_intervention` called with `<w2-flow-id>`.
- [ ] Step 7e - listing read right after the MCP close.
- [ ] Step 7f - `session_cancel_intervention` called a second time with `<w2-flow-id>`.
- [ ] Step 7g - `POST /api/v2/web/session/status` sent for `e2e-w1` and for `e2e-w2`.

### Expected

- [ ] Step 1 bodies: `code` `human_intervention_required`, `type`, `status`, `instance`, `traceId`, non-empty `vnc_url`, `joined` `false`.
- [ ] Step 1: four distinct `flow_id` values and four distinct `window.slot` values, each window inside the Step 0 display size.
- [ ] Step 2 listing: `active_flows` `4`, `max_concurrent_flows` `4`, each step-1 `flow_id` once with its target URL, profile, `window.slot`, window and a positive `expires_in_seconds`; no `cookies`, no `storage_state`, no page content.
- [ ] Step 2 MCP: same four `flow_id` values.
- [ ] Step 3 `e2e-w5` body: `code` `novnc_busy`, `active_flows` `4`, `max_concurrent_flows` `4`, `flows` with four entries, `holder_profile` `e2e-w1` (the oldest flow), `holder_url` `http://e2e-fake-site:7031/turnstile-wall`. The response carries a `Retry-After` header.
- [ ] Step 4 body: `joined` `true` with the step-1 `flow_id` of `e2e-w2`; `active_flows` still `4`.
- [ ] Step 5: `/ready` status matches Step 0; article body `status` `success`.
- [ ] Step 6: `novnc_active_flows` is `4`. `human_intervention_total{intervention_type="captcha",joined="true"}` grew by exactly one. `novnc_flow_busy_total` grew by exactly one. A line missing from the baseline counted as 0.
- [ ] Step 7a: HTTP `204` with an empty body.
- [ ] Step 7b: `active_flows` `3`, no entry with the `e2e-w1` `flow_id` (the slot was free at once).
- [ ] Step 7c: HTTP `404` problem body with `code` `flow_not_found`, `type` `https://ascend.ai/errors/flow-not-found`, `status` `404`, `instance`, and a 32 character lower case hex `traceId`.
- [ ] Step 7d: a result that is not an error with payload `{"status":"cancelled","flow_id":"<w2-flow-id>"}`.
- [ ] Step 7e: `active_flows` `2`, no entry with the `e2e-w2` `flow_id`.
- [ ] Step 7f: a result with `isError` `true` whose text starts with `flow_not_found: `.
- [ ] Step 7g: both answers `status` `none` (nothing saved), each with a `last_window` holding its own `flow_id`, `intervention_type` `captcha`, `outcome` `cancelled` and a numeric `finished_at`.
- [ ] Every assertion checked was an HTTP status, a response body, `/metrics`, or a Redis key.

### Post-run cleanup

- [ ] Closed the `e2e-w3` and `e2e-w4` flows with `DELETE /api/v2/session/interventions/{flow_id}`, two lines `204 <flow_id>`.
- [ ] The listing after it reports `active_flows` `0`.
- [ ] Both Redis scans (`session:e2e-fake-site:e2e-w*`, `novnc_flow:e2e-fake-site:e2e-w*`) print nothing.
- [ ] One `DEL` named `novnc_window_result:e2e-fake-site:e2e-w1` to `e2e-w4`, answered `4`.
- [ ] Removed the `E2E_OUT` report directory with both metrics files.

### Part B: Two copies, precondition

- [ ] One owner-approved recreate with `WEB_HUNTER_REPLICAS=2`, `NOVNC_PUBLIC_URL=http://127.0.0.1:7021`, `WEB_HUNTER_ALLOWED_PRIVATE_HOSTS=e2e-fake-site,auth.e2e-fake-site.home.arpa,www.e2e-fake-site.home.arpa` and `DOWNLOAD_RETENTION_SWEEP_SECONDS=10` of `ascend-web-hunter` and `ascend-web-hunter-edge` (in PowerShell the four variables removed afterwards)
- [ ] `docker compose ps ascend-web-hunter` shows two rows `Up` and `(healthy)`
- [ ] Host names of `--index 1` and `--index 2` recorded as `<a>` and `<b>`, two different 12 character lower case hex names

### Part B: prerequisites

- [ ] From the repository root, `cd docs/api/request/AscendAI`
- [ ] `interventions/edge-ready.yml` passes
- [ ] The interventions listing through the proxy reports `active_flows` `0`
- [ ] The downloads list for `e2e-dl-a` answered `200` (step B6 runs) or `404` (step B6 not run), recorded
- [ ] No other MCP client calls ascend-web-hunter during Part B: the agent receives no chat request, or the scraping file runs alone

### Part B: reset state

- [ ] Fake site request log reset, `{"reset":true}`
- [ ] Every `LIMITS:LIMITER/ascend-web-hunter/*//api/v2/session/interventions/*` key deleted
- [ ] Scans of `novnc_flow:e2e-fake-site:e2e-x*` and `session:e2e-fake-site:e2e-x*` print nothing, and the `DEL` of `novnc_window_result:e2e-fake-site:e2e-x1` answered `0` or `1`
- [ ] Crawl objects and `crawl_*:e2e-crawl-a:*` keys of the tenant `e2e-crawl-a` deleted
- [ ] When downloads are on, every download of `e2e-dl-a` and its `download_budget:e2e-dl-a:*` keys deleted
- [ ] When downloads are on, the `DEL` of `download_retention_lock` answered `0` or `1`

### Part B: run

- [ ] Step B1 - recorded the `/mcp` request counter of both copies right before the five calls, sent `interventions/edge-mcp-initialize-stateless.yml` once and `interventions/edge-mcp-session-interventions.yml` four times, read both counters again
- [ ] Step B2 - recorded `<edge address>` with `docker compose ps -q ascend-web-hunter-edge` and `docker inspect`, sent `interventions/interventions-list.yml` four times and one listing call with `X-Forwarded-For: 203.0.113.7`, scanned and read the listing route window key, scanned for `LIMITS:LIMITER/ascend-web-hunter/203.0.113.7/*`
- [ ] Step B3 - read `/turnstile-wall` under `e2e-x1` inside copy `<a>`, then inside copy `<b>`, recorded `flow_id` and `vnc_url`
- [ ] Step B3 - read the listing inside each copy
- [ ] Step B3 - sent `interventions/edge-novnc-page.yml` with `novncHost=<a>` and with `novncHost=<b>`, the WebSocket upgrade `curl` to `/novnc/<a>/websockify`, and `interventions/edge-novnc-unknown-name.yml`
- [ ] Step B4 - reset the request log, read `/article` inside copy `<a>` once and inside copy `<b>` twice, counted the `/article` requests after each read
- [ ] Step B4 - session clear of `http://e2e-fake-site:7031/article` inside copy `<a>`, waited two seconds, read `/article` inside copy `<b>`, counted again
- [ ] Step B5 - reset the request log, submitted the crawl for `e2e-crawl-a` with `page_budget` 50 through the proxy, polled it through the proxy until it ended, counted the crawl paths in the request log and the URLs in `pages.ndjson`
- [ ] Step B6 - run, or recorded as not run because downloads are off: deleted `tier_memory:e2e-fake-site`, sent `downloads/1-store-canary-pdf.yml`, recorded the retention counters of both copies, set the score of the download to `1` with `ZADD`, waited 30 seconds, read the download inside each copy, listed the bucket prefix, read both retention counters again
- [ ] Step B7 - recorded the listing route request counter of both copies, sent ten listing requests through the proxy, read both counters again
- [ ] Step B8 - sent `GET http://ascend-web-hunter-edge:7900/api/v1/web/search?query=x` from inside copy `<a>`, recorded the code

### Part B: expected

- [ ] Step B1: handshake HTTP 200 with no `mcp-session-id` header, four tool calls HTTP 200 with results that are not errors, the `/mcp` counter grew on both copies and the growths add up to 5
- [ ] Step B2: the forged call `200`, exactly one key, its caller address neither `127.0.0.1`, `<edge address>` nor `203.0.113.7`, its value `5`, and the scan for `203.0.113.7` printed nothing
- [ ] Step B3: copy `<a>` HTTP 428 with the problem body check, `joined` `false`, `vnc_url` starting `http://127.0.0.1:7021/novnc/<a>/vnc.html` and holding `path=novnc/<a>/websockify`. Copy `<b>` HTTP 428 with `joined` `true`, the same `flow_id` and `vnc_url`
- [ ] Step B3: both listings report `active_flows` `1` with that `flow_id` under `e2e-x1`, both NoVNC pages HTTP 200, the WebSocket answer `HTTP/1.1 101`, the unknown name HTTP 404
- [ ] Step B4: reads HTTP 200 with `status` `success`, counts `1`, `2`, `2`, the clear `status` `cleared`, last count `3`
- [ ] Step B5: HTTP 202, job `succeeded`, both counts a number of at least 1 followed by `[]`
- [ ] Step B6, or not run with the reason: HTTP 201 store, `ZADD` `1`, both reads `404`, no `<Key>` in the listing, `swept` plus `skipped_locked` grew by at least 1 over both copies, `skipped_locked` grew on at least one copy, `failed` did not grow
- [ ] Step B7: ten answers `200`, the listing counter grew on both copies and the growths add up to 10
- [ ] Step B8: the code is anything but `200`
- [ ] Every Part B assertion checked was an HTTP status, a body, a header, a per copy `/metrics` value or a Redis key

### Part B: post-run cleanup

- [ ] Closed the `e2e-x1` flow through the proxy, one line `204 <flow_id>` (none when step B3 opened no window), and after five seconds the listing reports `active_flows` `0`
- [ ] Scans of `novnc_flow:e2e-fake-site:e2e-x*` and `session:e2e-fake-site:e2e-x*` print nothing, the `DEL` of `novnc_window_result:e2e-fake-site:e2e-x1` answered `1` (or `0` with no window)
- [ ] Crawl state of `e2e-crawl-a` and download state of `e2e-dl-a` deleted with the Reset commands
- [ ] One owner-approved recreate with only `WEB_HUNTER_ALLOWED_PRIVATE_HOSTS=e2e-fake-site,auth.e2e-fake-site.home.arpa,www.e2e-fake-site.home.arpa` of `ascend-web-hunter` and `ascend-web-hunter-edge`, and `docker compose ps ascend-web-hunter` shows one row `Up` and `(healthy)`

### Verdict

- [ ] Verdict: PASS / FAIL (delete the wrong one)

## Result summary

Input tokens:

Output tokens:

Start (UTC):

End (UTC):

Duration:

---

## Additional tasks I did

<!-- Optional. List anything outside the spec, e.g. diagnostic curls, manual log inspection, retries with different inputs. Leave empty if nothing extra. -->
