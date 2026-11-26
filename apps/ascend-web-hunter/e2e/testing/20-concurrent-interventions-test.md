# Concurrent interventions: e2e test

## What this verifies

That the service holds several NoVNC intervention windows at once, one flow per profile, against one wall page.

`POST /api/v2/web/read` of the synthetic captcha wall page `/turnstile-wall` of task 11.9 on the shared fake
site under its allowed name `e2e-fake-site` (design D12 of `add-web-search-scraping-e2e`, owner answer 67.3 of
2026-10-04), read under the profiles `e2e-w1` to `e2e-w5`: the first four profiles open four distinct flows and
the fifth profile is refused. The page is a
thin page holding only a title, one short line asking the visitor to confirm they are human, and a
`<div class="cf-turnstile">` element, with no script. `ChallengeDetector.is_blocked` treats it as a wall because
the page's score reaches the threshold `CHALLENGE_SCORE_THRESHOLD` (`cf-turnstile` is only the marker of the
`captcha_element` signal), and the read escalates to NoVNC.

The spec has two parts. Part A, the steps 1 to 8 below, runs against one copy of ascend-web-hunter. Part B, "Two
copies", runs after Part A against two copies behind the edge proxy `ascend-web-hunter-edge` and is described in
its own section, [Part B: Two copies](#part-b-two-copies).

Prerequisite: `GET /api/v2/session/interventions` reports `active_flows` 0 and `max_concurrent_flows` 4
(the listing fields of design Decision 9), the shipped default of `NOVNC_MAX_CONCURRENT_FLOWS`.

Part A, Run and Expected, each step checked before the next:

1. Reads under `e2e-w1` to `e2e-w4` each answer HTTP 428 with the problem body check of design D13 of
   `add-web-search-scraping-e2e` (`code` `human_intervention_required`, `type`, `status`, `instance`, `traceId`,
   non-empty `vnc_url`), `joined` false, four distinct `flow_id` values, four distinct `window.slot` values, and a
   `window` position and size inside the display size `NOVNC_DISPLAY_SIZE` the startup banner prints.
2. The REST listing reports `active_flows` 4, `max_concurrent_flows` 4 and each `flow_id` once with its target,
   profile, `window.slot`, window and a positive remaining lease, and its body holds no cookie name, cookie value or
   storage state. The MCP `session_interventions` tool returns the same four `flow_id` values.
3. A read under `e2e-w5` answers HTTP 409 with the problem body check (`code` `novnc_busy`), a `Retry-After`
   header, `active_flows` 4, `max_concurrent_flows` 4, `flows` with four entries, `holder_profile` `e2e-w1` (the
   profile of the oldest flow) and `holder_url` the wall page address. All four flows read the same page, so only
   `holder_profile` tells which flow is the oldest.
4. A second read under `e2e-w2` answers HTTP 428 with `joined` true and the `flow_id` of step 1 for `e2e-w2`, and
   the listing still reports `active_flows` 4.
5. `/ready` answers the same status it answered before step 1, and a read of the fake site's plain article page
   answers HTTP 200 with `status` `success`.
6. `/metrics` shows `novnc_active_flows` 4, `human_intervention_total{joined="true"}` one higher and
   `novnc_flow_busy_total` one higher than before step 1. A line missing from the baseline counts as 0, because
   the service writes a labelled counter line only after its first count.
7. Closing one window frees its slot at once. `DELETE /api/v2/session/interventions/{flow_id}` of the `e2e-w1`
   flow answers HTTP 204 with no body, and the listing right after reports `active_flows` 3 with no entry for that
   `flow_id`. A second `DELETE` of the same flow answers HTTP 404 with the problem body check and `code`
   `flow_not_found`. The MCP tool `session_cancel_intervention` closes the `e2e-w2` flow the same way: it answers
   `{"status":"cancelled","flow_id":"<the e2e-w2 flow_id>"}`, the listing then reports `active_flows` 2, and a
   second call with the same `flow_id` answers a tool error whose text starts with `flow_not_found: `.
   `POST /api/v2/web/session/status` for `e2e-w1` and for `e2e-w2` answers `status` `none`, because nothing in a
   closed window is saved, and a `last_window` object with that profile's `flow_id`, `intervention_type`
   `captcha` and `outcome` `cancelled`.
8. Post-run cleanup closes the two windows still open (`e2e-w3` and `e2e-w4`) the same way, so the listing reports
   `active_flows` 0 at once with no wait for the flow lease, then asserts no `session:<fake site domain>:e2e-w*` key
   and no `novnc_flow:<fake site domain>:e2e-w*` key exists in Redis, because nobody solved a wall, and deletes the
   `novnc_window_result:<fake site domain>:e2e-w*` keys the closes wrote. The window close replaces the earlier
   wait for every lease to expire, which review item C13 of the overengineering review wanted to replace with a
   restart of ascend-web-hunter.

## Prerequisites

Check Bruno CLI is installed.

```bash
bru --version
```

Expect a version string.

Check the ascend-web-hunter server is reachable.

```bash
curl -fsS http://127.0.0.1:7021/health
```

Expect HTTP 200 with `status` `ok`, `service` `ascend-web-hunter` and a non-empty `version`.

Check the fake site is reachable from the host.

```bash
curl -fsS http://127.0.0.1:7031/__requests
```

Expect a request list.

Check Redis is reachable from the host's Docker context (the cleanup step asserts the flow keys are gone).

```bash
docker exec redis redis-cli PING
```

Expect `PONG`.

Check no intervention flow is left over from an earlier run and the cap is 4.

```bash
curl -fsS http://127.0.0.1:7021/api/v2/session/interventions
```

Expect a body with `active_flows` `0` and `max_concurrent_flows` `4`. If `active_flows` is not `0`, wait for the
flows to drain and retry; do not start the rows while a flow is still open.

## Reset state

Nobody solves a wall, so no session record is written, and the Prerequisites check already gates on a drained flow
registry. An earlier run can leave the window results of the four profiles behind, because a closed window writes
`novnc_window_result:<domain>:<profile>` and the cleanup of an interrupted run may not have deleted it. Delete the
four keys in one command, which is identical in PowerShell and Unix shells.

```bash
docker exec redis redis-cli DEL "novnc_window_result:e2e-fake-site:e2e-w1" "novnc_window_result:e2e-fake-site:e2e-w2" "novnc_window_result:e2e-fake-site:e2e-w3" "novnc_window_result:e2e-fake-site:e2e-w4"
```

Expect a number from `0` to `4`, the count of keys that existed.

## Run

Timing limit. Steps 1 to 7a must finish within the flow lease of the `e2e-w1` window, counted from its step 1
read. The lease is `NOVNC_TIMEOUT_SECONDS` plus `NOVNC_FLOW_LEASE_GRACE_SECONDS`, 600 + 30 = 630 s at the
defaults. Each wall read takes about 43 s (run of 2026-11-07, where the four flows' `expires_in_seconds` in the
step 2 listing were about 45 s apart), so steps 1 to 4 take about 4.5 minutes and leave the `e2e-w1` flow about
430 s at step 3. Run the steps back to back. If the `e2e-w1` flow expires first, the sweeper closes it, and steps
3, 6 and 7 fail for a reason that is not a defect: record the run as BLOCKED with the step 2 `expires_in_seconds`
values as evidence.

From the repository root, move into the Bruno collection root first.

```bash
cd docs/api/request/AscendAI
```

The Bruno requests below live in `web-hunter/testing/interventions/` (added by task 11.4).

Step 0 - capture the baselines before any row runs, so steps 5 and 6 can measure against them. Record the
`/ready` status and the `NOVNC_DISPLAY_SIZE` value the startup banner prints on its `NoVNC display` line, for the
window bounds check of step 1.

```bash
curl -fsS http://127.0.0.1:7021/ready
```

PowerShell:

```powershell
docker compose logs --no-log-prefix ascend-web-hunter 2>&1 | Select-String -Pattern "NoVNC display: *\d+x\d+" | ForEach-Object { $_.Matches.Value } | Select-Object -Last 1
```

Unix:

```bash
docker compose logs --no-log-prefix ascend-web-hunter 2>&1 | grep -o "NoVNC display: *[0-9]*x[0-9]*" | tail -1
```

Expect one line such as `NoVNC display:        1920x1080`.

Write both metrics files into a new private directory, never a fixed path under `/tmp`, so two runs never share a
file and the Expected section never compares against an old baseline. Create it once, in the same shell the rest of
this spec runs in, up to the Post-run cleanup. A runner whose shell does not keep variables between commands uses
the literal path `mktemp` printed in place of `$E2E_OUT` in every later command, and removes that same path in the
Post-run cleanup.

**PowerShell:**

```powershell
$E2E_OUT = (New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ([IO.Path]::GetRandomFileName()))).FullName
```

**Unix:**

```bash
E2E_OUT="$(mktemp -d)"
```

**PowerShell:**

```powershell
curl.exe -fsS http://127.0.0.1:7021/metrics -o "$E2E_OUT\concurrent-interventions-before.txt"
```

**Unix:**

```bash
curl -fsS http://127.0.0.1:7021/metrics -o "$E2E_OUT/concurrent-interventions-before.txt"
```

Step 1 - open four windows, one request per profile. The open request takes the profile from the `profile`
variable (named and defined by task 11.4), passed with `--env-var`. Run it once for each of `e2e-w1`, `e2e-w2`,
`e2e-w3` and `e2e-w4` in that order, and wait for HTTP 428 before continuing.

```bash
bru run "web-hunter/testing/interventions/intervention-window-open.yml" --env ascend-local --env-var profile=e2e-w1
```

```bash
bru run "web-hunter/testing/interventions/intervention-window-open.yml" --env ascend-local --env-var profile=e2e-w2
```

```bash
bru run "web-hunter/testing/interventions/intervention-window-open.yml" --env ascend-local --env-var profile=e2e-w3
```

```bash
bru run "web-hunter/testing/interventions/intervention-window-open.yml" --env ascend-local --env-var profile=e2e-w4
```

The four runs above use the profiles `e2e-w1`, `e2e-w2`, `e2e-w3` and `e2e-w4` in that order, one window per
profile. Record each response's `flow_id` and `window.slot` in the run record.

Step 2 - list the flows from both surfaces.

```bash
bru run "web-hunter/testing/interventions/interventions-list.yml" --env ascend-local
```

```bash
bru run "web-hunter/testing/interventions/mcp-session-interventions.yml" --env ascend-local
```

Step 3 - the fifth window does not fit. Send one read under `e2e-w5` and wait for HTTP 409.

```bash
bru run "web-hunter/testing/interventions/intervention-window-5th-busy.yml" --env ascend-local
```

Step 4 - rejoining an open flow answers the same flow. Send a second read under `e2e-w2` and wait for
HTTP 428.

```bash
bru run "web-hunter/testing/interventions/intervention-window-duplicate-join.yml" --env ascend-local
```

Then confirm the listing still reports `active_flows` `4`.

```bash
curl -fsS http://127.0.0.1:7021/api/v2/session/interventions
```

Step 5 - the stack still serves beside four open windows.

```bash
curl -fsS http://127.0.0.1:7021/ready
```

```bash
curl -fsS -X POST http://127.0.0.1:7021/api/v2/web/read -H "Content-Type: application/json" -d '{"url":"http://e2e-fake-site:7031/article"}'
```

The article request reads the fake site's plain article page under its allowed name `e2e-fake-site`. It needs
no Bruno file: the page carries no challenge, so one anonymous `POST /api/v2/web/read` answers HTTP 200 with
`status` `success`.

Step 6 - capture the metrics output after the run for the growth comparison.

**PowerShell:**

```powershell
curl.exe -fsS http://127.0.0.1:7021/metrics -o "$E2E_OUT\concurrent-interventions-after.txt"
```

**Unix:**

```bash
curl -fsS http://127.0.0.1:7021/metrics -o "$E2E_OUT/concurrent-interventions-after.txt"
```

Step 7 - close windows one at a time, from both surfaces. Replace `<w1-flow-id>` and `<w2-flow-id>` below with the
`flow_id` values step 1 recorded for `e2e-w1` and `e2e-w2`.

Step 7a - close the `e2e-w1` window over REST.

PowerShell:

```powershell
curl.exe -sS -i -X DELETE http://127.0.0.1:7021/api/v2/session/interventions/<w1-flow-id>
```

Unix:

```bash
curl -sS -i -X DELETE http://127.0.0.1:7021/api/v2/session/interventions/<w1-flow-id>
```

Step 7b - the slot is free at once.

PowerShell:

```powershell
Invoke-RestMethod http://127.0.0.1:7021/api/v2/session/interventions
```

Unix:

```bash
curl -fsS http://127.0.0.1:7021/api/v2/session/interventions
```

Step 7c - a second close of the same window is refused.

PowerShell:

```powershell
curl.exe -sS -i -X DELETE http://127.0.0.1:7021/api/v2/session/interventions/<w1-flow-id>
```

Unix:

```bash
curl -sS -i -X DELETE http://127.0.0.1:7021/api/v2/session/interventions/<w1-flow-id>
```

Step 7d - close the `e2e-w2` window over MCP. Send the MCP `initialize` handshake first and expect HTTP 200 with no
`Mcp-Session-Id` response header (the service is stateless), as in spec 18.

PowerShell:

```powershell
curl.exe -fsS -i -X POST http://127.0.0.1:7021/mcp -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"e2e","version":"0.1.0"}}}'
```

Unix:

```bash
curl -fsS -i -X POST http://127.0.0.1:7021/mcp -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"e2e","version":"0.1.0"}}}'
```

Then call the tool, with the same dummy session id spec 18 sends.

PowerShell:

```powershell
curl.exe -fsS -X POST http://127.0.0.1:7021/mcp -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -H "Mcp-Session-Id: 00000000000000000000000000000000" -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"session_cancel_intervention","arguments":{"flow_id":"<w2-flow-id>"}}}'
```

Unix:

```bash
curl -fsS -X POST http://127.0.0.1:7021/mcp -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -H "Mcp-Session-Id: 00000000000000000000000000000000" -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"session_cancel_intervention","arguments":{"flow_id":"<w2-flow-id>"}}}'
```

Step 7e - the listing shows one flow fewer again.

PowerShell:

```powershell
Invoke-RestMethod http://127.0.0.1:7021/api/v2/session/interventions
```

Unix:

```bash
curl -fsS http://127.0.0.1:7021/api/v2/session/interventions
```

Step 7f - a second MCP close of the same window is refused.

PowerShell:

```powershell
curl.exe -fsS -X POST http://127.0.0.1:7021/mcp -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -H "Mcp-Session-Id: 00000000000000000000000000000000" -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"session_cancel_intervention","arguments":{"flow_id":"<w2-flow-id>"}}}'
```

Unix:

```bash
curl -fsS -X POST http://127.0.0.1:7021/mcp -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -H "Mcp-Session-Id: 00000000000000000000000000000000" -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"session_cancel_intervention","arguments":{"flow_id":"<w2-flow-id>"}}}'
```

Step 7g - nothing was saved, and the session status names how each closed window ended. One call per profile.

PowerShell:

```powershell
curl.exe -fsS -X POST http://127.0.0.1:7021/api/v2/web/session/status -H "Content-Type: application/json" -d '{"url":"http://e2e-fake-site:7031/turnstile-wall","profile":"e2e-w1"}'
```

Unix:

```bash
curl -fsS -X POST http://127.0.0.1:7021/api/v2/web/session/status -H "Content-Type: application/json" -d '{"url":"http://e2e-fake-site:7031/turnstile-wall","profile":"e2e-w1"}'
```

PowerShell:

```powershell
curl.exe -fsS -X POST http://127.0.0.1:7021/api/v2/web/session/status -H "Content-Type: application/json" -d '{"url":"http://e2e-fake-site:7031/turnstile-wall","profile":"e2e-w2"}'
```

Unix:

```bash
curl -fsS -X POST http://127.0.0.1:7021/api/v2/web/session/status -H "Content-Type: application/json" -d '{"url":"http://e2e-fake-site:7031/turnstile-wall","profile":"e2e-w2"}'
```

## Expected

- **Step 1:** four HTTP 428 answers, one per profile `e2e-w1` to `e2e-w4`. Each problem body holds `code`
  `human_intervention_required`, `type`, `status`, `instance`, `traceId`, a non-empty `vnc_url` and `joined`
  `false`. The four `flow_id` values are distinct, the four `window.slot` values are distinct, and each
  `window` position (`x`, `y`) plus size (`width`, `height`) sits inside the `NOVNC_DISPLAY_SIZE` display from
  Step 0.
- **Step 2:** the REST listing body reports `active_flows` `4` and `max_concurrent_flows` `4`, and its `flows`
  array holds each step-1 `flow_id` exactly once, each with its target URL, profile, `window.slot`, window and a
  positive `expires_in_seconds`. The body carries no `cookies`, no `storage_state` and no page content. The
  MCP `session_interventions` result holds the same four `flow_id` values.
- **Step 3:** the `e2e-w5` read answers HTTP `409`. Its problem body holds `code` `novnc_busy`,
  `active_flows` `4`, `max_concurrent_flows` `4`, `flows` with four entries, `holder_profile` `e2e-w1` (the
  profile of the oldest flow of step 1) and `holder_url` `http://e2e-fake-site:7031/turnstile-wall`. The response
  carries a `Retry-After` header.
- **Step 4:** HTTP `428` with `joined` `true` and the step-1 `flow_id` of `e2e-w2`. The listing still reports
  `active_flows` `4`, so the rejoin opened no fifth flow.
- **Step 5:** `/ready` answers the same status it answered in Step 0, and the article read answers HTTP 200
  with `status` `success`.
- **Step 6:** `novnc_active_flows` is `4` in the after-output:

  **PowerShell:**

  ```powershell
  Select-String -Path "$E2E_OUT\concurrent-interventions-after.txt" -Pattern '^novnc_active_flows'
  ```

  **Unix:**

  ```bash
  grep '^novnc_active_flows' "$E2E_OUT/concurrent-interventions-after.txt"
  ```

  `human_intervention_total` with `intervention_type="captcha"` and `joined="true"` is exactly one higher in the
  after-output than in the baseline, and `novnc_flow_busy_total` is exactly one higher. A line missing from the
  baseline counts as 0: the service writes the `human_intervention_total` line for a label pair only after its
  first count, so a freshly started service has no `joined="true"` line before step 4.

  **PowerShell:**

  ```powershell
  Select-String -Path "$E2E_OUT\concurrent-interventions-before.txt", "$E2E_OUT\concurrent-interventions-after.txt" -Pattern 'human_intervention_total\{[^}]*joined="true"'
  ```

  ```powershell
  Select-String -Path "$E2E_OUT\concurrent-interventions-before.txt", "$E2E_OUT\concurrent-interventions-after.txt" -Pattern 'novnc_flow_busy_total'
  ```

  **Unix:**

  ```bash
  grep 'human_intervention_total{[^}]*joined="true"' "$E2E_OUT/concurrent-interventions-before.txt" "$E2E_OUT/concurrent-interventions-after.txt"
  ```

  ```bash
  grep 'novnc_flow_busy_total' "$E2E_OUT/concurrent-interventions-before.txt" "$E2E_OUT/concurrent-interventions-after.txt"
  ```

- Step 7a: HTTP `204` with an empty body.
- Step 7b: the listing reports `active_flows` `3`, and its `flows` array holds no entry with the `e2e-w1`
  `flow_id`. The slot is free at once, with no wait for the lease.
- Step 7c: HTTP `404`. The problem body check holds: `Content-Type` starts with `application/problem+json`,
  `code` `flow_not_found`, `type` `https://ascend.ai/errors/flow-not-found`, `status` `404`, `instance` present
  and `traceId` 32 lower case hex characters.
- Step 7d: HTTP 200. The `data:` line of the answer holds a result that is not an error, whose payload (the
  structured content, or the JSON in the text entry) is `{"status":"cancelled","flow_id":"<w2-flow-id>"}`.
- Step 7e: the listing reports `active_flows` `2`, and holds no entry with the `e2e-w2` `flow_id`.
- Step 7f: HTTP 200. The `data:` line holds a result with `isError` `true` whose text entry starts with
  `flow_not_found: `.
- Step 7g: both answers are HTTP 200 with `status` `none`. The `e2e-w1` answer has a `last_window` object with
  `flow_id` equal to the `e2e-w1` `flow_id`, `intervention_type` `captcha`, `outcome` `cancelled` and a numeric
  `finished_at`. The `e2e-w2` answer has the same with the `e2e-w2` `flow_id`.

Every assertion above is an HTTP status, a response body, `/metrics`, or a Redis key.

## Post-run cleanup

Close the two windows step 7 left open, `e2e-w3` and `e2e-w4`, the same way. Nobody solved a wall, so closing
saves nothing, and the slots are free at once instead of after the flow lease. List the open flows and close each
one on the fake site under an `e2e-w` profile, in one command.

PowerShell:

```powershell
(Invoke-RestMethod http://127.0.0.1:7021/api/v2/session/interventions).flows | Where-Object { $_.domain -eq 'e2e-fake-site' -and $_.profile -like 'e2e-w*' } | ForEach-Object { "$((Invoke-WebRequest -Method Delete -SkipHttpErrorCheck -Uri "http://127.0.0.1:7021/api/v2/session/interventions/$($_.flow_id)").StatusCode) $($_.flow_id)" }
```

Unix:

```bash
curl -fsS http://127.0.0.1:7021/api/v2/session/interventions | python3 -c 'import json,sys; [print(f["flow_id"]) for f in json.load(sys.stdin)["flows"] if f["domain"] == "e2e-fake-site" and f["profile"].startswith("e2e-w")]' | while read id; do curl -sS -o /dev/null -w "%{http_code} $id\n" -X DELETE "http://127.0.0.1:7021/api/v2/session/interventions/$id"; done
```

Expect two lines, `204 <flow_id>` for the `e2e-w3` flow and for the `e2e-w4` flow. Then list the flows again.

PowerShell:

```powershell
Invoke-RestMethod http://127.0.0.1:7021/api/v2/session/interventions
```

Unix:

```bash
curl -fsS http://127.0.0.1:7021/api/v2/session/interventions
```

Expect the body to report `active_flows` `0`. Then assert no session key and no flow key survived in Redis. The
commands are identical in PowerShell and Unix shells.

```bash
docker exec redis redis-cli --scan --pattern "session:e2e-fake-site:e2e-w*"
```

```bash
docker exec redis redis-cli --scan --pattern "novnc_flow:e2e-fake-site:e2e-w*"
```

Expect no output from either scan. Then delete the window result keys the four closes wrote, which hold only how
each window ended and live for the session lifetime otherwise. The command is identical in PowerShell and Unix
shells.

```bash
docker exec redis redis-cli DEL "novnc_window_result:e2e-fake-site:e2e-w1" "novnc_window_result:e2e-fake-site:e2e-w2" "novnc_window_result:e2e-fake-site:e2e-w3" "novnc_window_result:e2e-fake-site:e2e-w4"
```

Expect `4`. Last, remove the report directory and the two metrics files in it.

**PowerShell:**

```powershell
Remove-Item -Recurse -Force $E2E_OUT
```

**Unix:**

```bash
rm -rf "$E2E_OUT"
```

Expect no output.

## Part B: Two copies

Part B runs after Part A, in the same sweep, against two copies of ascend-web-hunter behind the edge proxy
`ascend-web-hunter-edge` (design D10 of `scale-web-hunter-across-containers`). It proves that the copies share
one rate limit budget, one NoVNC flow registry, one read cache purge, one crawl frontier and one retention lock
through Redis, that MCP needs no sticky routing, that the proxy reaches each copy's NoVNC desktop by its host
name, that the proxy replaces a forged `X-Forwarded-For` header, and that its tunnel listener carries no API.

Part B is written for the main stack. On the scraping file alone, every `docker compose` command takes the scraping
file with `-f`: `-f compose.ascend-web-hunter.yaml` at the repository root, `-f ../../../../compose.ascend-web-hunter.yaml`
inside the Bruno collection root.

A request through the proxy goes to `http://127.0.0.1:7021`. A request aimed at one copy runs inside it, as
`docker compose exec -T --index <n> ascend-web-hunter curl ... http://localhost:7021/...`, where `--index 1` is the
copy `<a>` and `--index 2` the copy `<b>`. Every `docker compose exec`, `docker exec` and `docker inspect` command
below is identical in PowerShell 7 and Unix shells.

The two counters Part B reads come from the code. `http_requests_total` is the request counter of
prometheus-fastapi-instrumentator, which `create_service_app` in `libs/ascend-python-common` wires with
`excluded_handlers` `/metrics`, `/health` and `/ready`, so those three paths are never counted. Its `handler` label
is the route template, and `/mcp` for the MCP endpoint, which has no template. `ascendwebhunter_download_retention_sweeps_total`
(`src/observability/metrics.py`) counts retention rounds by `outcome`, one of `swept`, `skipped_locked` and `failed`
(`src/download/retention.py`). A counter line missing before a step counts as 0.

### Precondition

One recreate with two copies, approved by the owner in one line. From the repository root, bash:

```bash
WEB_HUNTER_REPLICAS=2 NOVNC_PUBLIC_URL=http://127.0.0.1:7021 WEB_HUNTER_ALLOWED_PRIVATE_HOSTS=e2e-fake-site,auth.e2e-fake-site.home.arpa,www.e2e-fake-site.home.arpa DOWNLOAD_RETENTION_SWEEP_SECONDS=10 docker compose up -d ascend-web-hunter ascend-web-hunter-edge
```

PowerShell, one command per block, the variables removed afterwards:

```powershell
$env:WEB_HUNTER_REPLICAS = "2"
```

```powershell
$env:NOVNC_PUBLIC_URL = "http://127.0.0.1:7021"
```

```powershell
$env:WEB_HUNTER_ALLOWED_PRIVATE_HOSTS = "e2e-fake-site,auth.e2e-fake-site.home.arpa,www.e2e-fake-site.home.arpa"
```

```powershell
$env:DOWNLOAD_RETENTION_SWEEP_SECONDS = "10"
```

```powershell
docker compose up -d ascend-web-hunter ascend-web-hunter-edge
```

```powershell
Remove-Item Env:WEB_HUNTER_REPLICAS, Env:NOVNC_PUBLIC_URL, Env:WEB_HUNTER_ALLOWED_PRIVATE_HOSTS, Env:DOWNLOAD_RETENTION_SWEEP_SECONDS
```

Then check the copies.

```bash
docker compose ps ascend-web-hunter
```

Expect two rows, each `Up` and `(healthy)`. Retry for up to two minutes while a row still reads `(health: starting)`.

```bash
docker compose exec -T --index 1 ascend-web-hunter hostname
```

```bash
docker compose exec -T --index 2 ascend-web-hunter hostname
```

Expect two different names of 12 lower case hex characters. Record the first as `<a>` and the second as `<b>`.

### Prerequisites

Part A's prerequisites hold. No other MCP client calls ascend-web-hunter while Part B runs, because step B1 counts
every `/mcp` request both copies receive: the agent receives no chat request for the whole of Part B, or the
scraping file runs alone. Move into the Bruno collection root, from the repository root.

```bash
cd docs/api/request/AscendAI
```

The proxy answers `/ready` from a ready copy.

```bash
bru run "web-hunter/testing/interventions/edge-ready.yml" --env ascend-local
```

Expect every test to pass. Check no window is open.

```bash
curl -fsS http://127.0.0.1:7021/api/v2/session/interventions
```

Expect `active_flows` `0`. Check whether downloads are on, for step 6.

```bash
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:7021/api/v2/web/downloads -H "X-Ascend-Tenant: e2e-dl-a"
```

`200` means downloads are on and step 6 runs. `404` means `COMPOSE_PROFILES` does not hold `web-download`, and step
6 is reported as not run, never as passed.

### Reset state

Empty the fake site request log.

```bash
curl -fsS -X POST http://127.0.0.1:7031/__reset
```

Expect `{"reset":true}`. Delete every rate limit window of the interventions listing route, of every caller,
because step 2 counts the calls in that window. The key is
`LIMITS:LIMITER/ascend-web-hunter/<caller address>//api/v2/session/interventions/<limit>/1/minute`: `build_limiter`
in `libs/ascend-python-common` sets the key prefix `ascend-web-hunter`, slowapi adds the caller address and the
request path, and the limits library adds the window. Bash:

```bash
docker exec redis redis-cli --scan --pattern "LIMITS:LIMITER/ascend-web-hunter/*//api/v2/session/interventions/*" | xargs -r docker exec -i redis redis-cli DEL
```

PowerShell:

```powershell
docker exec redis redis-cli --scan --pattern "LIMITS:LIMITER/ascend-web-hunter/*//api/v2/session/interventions/*" | ForEach-Object { docker exec redis redis-cli DEL $_ }
```

Expect the count of keys removed, or nothing when no key matched. Check no flow and no session of the Part B
profile exists, and delete the window result an earlier run can leave behind.

```bash
docker exec redis redis-cli --scan --pattern "novnc_flow:e2e-fake-site:e2e-x*"
```

```bash
docker exec redis redis-cli --scan --pattern "session:e2e-fake-site:e2e-x*"
```

```bash
docker exec redis redis-cli DEL "novnc_window_result:e2e-fake-site:e2e-x1"
```

Expect no output from both scans, and `0` or `1` from the `DEL`. Delete the crawl objects and keys of the tenant
`e2e-crawl-a` as the Reset of [16-crawl-jobs-test.md](16-crawl-jobs-test.md) does. Bash:

```bash
curl -fsS "${OBJECT_STORE_S3_PUBLIC_ENDPOINT:-http://localhost:4566}/web-hunter-crawls?list-type=2&prefix=tenant/e2e-crawl-a/" | grep -o "<Key>[^<]*" | cut -d'>' -f2 | while read -r key; do curl -fsS -X DELETE "${OBJECT_STORE_S3_PUBLIC_ENDPOINT:-http://localhost:4566}/web-hunter-crawls/${key}"; done
```

PowerShell 7:

```powershell
$s3 = $env:OBJECT_STORE_S3_PUBLIC_ENDPOINT ?? "http://localhost:4566"; [regex]::Matches((curl -fsS "$s3/web-hunter-crawls?list-type=2&prefix=tenant/e2e-crawl-a/" | Out-String), "<Key>([^<]*)</Key>") | ForEach-Object { curl -fsS -X DELETE "$s3/web-hunter-crawls/$($_.Groups[1].Value)" }
```

Bash:

```bash
docker exec redis redis-cli --scan --pattern "crawl_*:e2e-crawl-a:*" | xargs -r docker exec -i redis redis-cli DEL
```

PowerShell:

```powershell
docker exec redis redis-cli --scan --pattern "crawl_*:e2e-crawl-a:*" | ForEach-Object { docker exec redis redis-cli DEL $_ }
```

Expect no output from the object deletes and the count of keys removed, or nothing, from the Redis delete. When
downloads are on, delete every download of the tenant `e2e-dl-a` and its budget key as the Reset of
[23-downloads-test.md](23-downloads-test.md) does. Bash:

```bash
curl -fsS "http://127.0.0.1:7021/api/v2/web/downloads?limit=100" -H "X-Ascend-Tenant: e2e-dl-a" | python3 -c "import json,sys; [print(i['download_id']) for i in json.load(sys.stdin)['items']]" | while read -r id; do curl -fsS -X DELETE "http://127.0.0.1:7021/api/v2/web/downloads/${id}" -H "X-Ascend-Tenant: e2e-dl-a"; done
```

PowerShell:

```powershell
(Invoke-RestMethod "http://127.0.0.1:7021/api/v2/web/downloads?limit=100" -Headers @{"X-Ascend-Tenant"="e2e-dl-a"}).items | ForEach-Object { Invoke-WebRequest -Method Delete "http://127.0.0.1:7021/api/v2/web/downloads/$($_.download_id)" -Headers @{"X-Ascend-Tenant"="e2e-dl-a"} | Out-Null }
```

Bash:

```bash
docker exec redis redis-cli --scan --pattern "download_budget:e2e-dl-a:*" | xargs -r docker exec -i redis redis-cli DEL
```

PowerShell:

```powershell
docker exec redis redis-cli --scan --pattern "download_budget:e2e-dl-a:*" | ForEach-Object { docker exec redis redis-cli DEL $_ }
```

Expect no output from the download deletes and the count of keys removed, or nothing, from the budget delete. When
downloads are on, also delete the retention lock. A copy that ran before the recreate took `download_retention_lock`
for its own `DOWNLOAD_RETENTION_SWEEP_SECONDS`, 900 by default (`src/download/retention.py`), and without this delete
neither new copy can sweep during step B6.

```bash
docker exec redis redis-cli DEL download_retention_lock
```

Expect `0` or `1`.

### Run

Every step below runs from the Bruno collection root and is checked before the next.

Step B1 - stateless MCP and spread. Read the `/mcp` request counter inside each copy.

```bash
docker compose exec -T --index 1 ascend-web-hunter curl -fsS http://localhost:7021/metrics | grep '^http_requests_total{' | grep 'handler="/mcp"'
```

```bash
docker compose exec -T --index 2 ascend-web-hunter curl -fsS http://localhost:7021/metrics | grep '^http_requests_total{' | grep 'handler="/mcp"'
```

PowerShell:

```powershell
docker compose exec -T --index 1 ascend-web-hunter curl -fsS http://localhost:7021/metrics | Select-String '^http_requests_total\{[^}]*handler="/mcp"'
```

```powershell
docker compose exec -T --index 2 ascend-web-hunter curl -fsS http://localhost:7021/metrics | Select-String '^http_requests_total\{[^}]*handler="/mcp"'
```

Record the sum of the printed values of each copy, 0 when nothing printed. Read the two counters right before the
five calls below, with no other command in between. Then send the handshake through the proxy, once.

```bash
bru run "web-hunter/testing/interventions/edge-mcp-initialize-stateless.yml" --env ascend-local
```

Then call `session_interventions` through the proxy with no session id. Run this command four times.

```bash
bru run "web-hunter/testing/interventions/edge-mcp-session-interventions.yml" --env ascend-local
```

Read both counters again with the same four commands.

Step B2 - one rate limit budget. Print the edge proxy's own address. The first command prints the container id,
the second takes it in place of `<edge id>`.

```bash
docker compose ps -q ascend-web-hunter-edge
```

```bash
docker inspect -f "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}" <edge id>
```

Record the address as `<edge address>`. Then list the open flows through the proxy. Run this command four times.

```bash
bru run "web-hunter/testing/interventions/interventions-list.yml" --env ascend-local
```

Right after the fourth run, send a fifth listing call through the proxy with a forged `X-Forwarded-For` header.
The proxy does not trust the caller, so it replaces that header with the caller's real address, and the copy counts
the call under the same key as the four calls before.

```bash
curl -sS -o /dev/null -w "%{http_code}\n" -H "X-Forwarded-For: 203.0.113.7" http://127.0.0.1:7021/api/v2/session/interventions
```

PowerShell:

```powershell
curl.exe -sS -o NUL -w "%{http_code}\n" -H "X-Forwarded-For: 203.0.113.7" http://127.0.0.1:7021/api/v2/session/interventions
```

Then read the window keys of that route.

```bash
docker exec redis redis-cli --scan --pattern "LIMITS:LIMITER/ascend-web-hunter/*//api/v2/session/interventions/*"
```

Then read the one key the scan printed, replacing `<key the scan printed>` with the whole line, unchanged.

```bash
docker exec redis redis-cli GET "<key the scan printed>"
```

Then look for a window key of the forged address, on any route or MCP tool.

```bash
docker exec redis redis-cli --scan --pattern "LIMITS:LIMITER/ascend-web-hunter/203.0.113.7/*"
```

Step B3 - one NoVNC flow across copies. Read the wall page inside copy `<a>` under the profile `e2e-x1` and wait
for the answer (about 43 s).

```bash
docker compose exec -T --index 1 ascend-web-hunter curl -sS -i -X POST http://localhost:7021/api/v2/web/read -H "Content-Type: application/json" -d '{"url":"http://e2e-fake-site:7031/turnstile-wall","include_links":false,"heavy_mode":false,"profile":"e2e-x1"}'
```

Record its `flow_id` and `vnc_url`. Send the same read inside copy `<b>`.

```bash
docker compose exec -T --index 2 ascend-web-hunter curl -sS -i -X POST http://localhost:7021/api/v2/web/read -H "Content-Type: application/json" -d '{"url":"http://e2e-fake-site:7031/turnstile-wall","include_links":false,"heavy_mode":false,"profile":"e2e-x1"}'
```

Read the listing inside each copy.

```bash
docker compose exec -T --index 1 ascend-web-hunter curl -fsS http://localhost:7021/api/v2/session/interventions
```

```bash
docker compose exec -T --index 2 ascend-web-hunter curl -fsS http://localhost:7021/api/v2/session/interventions
```

Open each copy's NoVNC page through the proxy, replacing `<a>` and `<b>` with the recorded host names.

```bash
bru run "web-hunter/testing/interventions/edge-novnc-page.yml" --env ascend-local --env-var novncHost=<a>
```

```bash
bru run "web-hunter/testing/interventions/edge-novnc-page.yml" --env ascend-local --env-var novncHost=<b>
```

Open the desktop's WebSocket of copy `<a>` through the proxy. Bruno sends no WebSocket upgrade, so this is a `curl`
line. After the `101` answer the connection stays open, so `curl` ends on its 3 s limit with exit code 28, which is
expected.

```bash
curl -sS -i --http1.1 --max-time 3 -H "Connection: Upgrade" -H "Upgrade: websocket" -H "Sec-WebSocket-Version: 13" -H "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==" -H "Sec-WebSocket-Protocol: binary" http://127.0.0.1:7021/novnc/<a>/websockify
```

PowerShell:

```powershell
curl.exe -sS -i --http1.1 --max-time 3 -H "Connection: Upgrade" -H "Upgrade: websocket" -H "Sec-WebSocket-Version: 13" -H "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==" -H "Sec-WebSocket-Protocol: binary" http://127.0.0.1:7021/novnc/<a>/websockify
```

A name that is not a copy's host name is refused by the proxy itself.

```bash
bru run "web-hunter/testing/interventions/edge-novnc-unknown-name.yml" --env ascend-local
```

Step B4 - read cache purge. Empty the request log.

```bash
curl -fsS -X POST http://127.0.0.1:7031/__reset
```

Read the article page inside copy `<a>`, then twice inside copy `<b>`, and count the article requests the fake site
received after each read. The read inside copy `<a>`:

```bash
docker compose exec -T --index 1 ascend-web-hunter curl -fsS -X POST http://localhost:7021/api/v2/web/read -H "Content-Type: application/json" -d '{"url":"http://e2e-fake-site:7031/article"}'
```

The read inside copy `<b>`, sent twice:

```bash
docker compose exec -T --index 2 ascend-web-hunter curl -fsS -X POST http://localhost:7021/api/v2/web/read -H "Content-Type: application/json" -d '{"url":"http://e2e-fake-site:7031/article"}'
```

The count, bash:

```bash
curl -fsS http://127.0.0.1:7031/__requests | python3 -c 'import json,sys; print(sum(1 for r in json.load(sys.stdin)["requests"] if r["path"] == "/article"))'
```

PowerShell:

```powershell
@((Invoke-RestMethod http://127.0.0.1:7031/__requests).requests | Where-Object { $_.path -eq '/article' }).Count
```

Then clear the fake site's session inside copy `<a>`, which purges the read cache of its domain in every copy.

```bash
docker compose exec -T --index 1 ascend-web-hunter curl -fsS -X POST http://localhost:7021/api/v2/web/session/clear -H "Content-Type: application/json" -d '{"url":"http://e2e-fake-site:7031/article","profile":"default"}'
```

Wait two seconds for the purge message to reach copy `<b>` (bash `sleep 2`, PowerShell `Start-Sleep -Seconds 2`),
send the read inside copy `<b>` once more, and count again.

Step B5 - one crawl frontier. Empty the request log again.

```bash
curl -fsS -X POST http://127.0.0.1:7031/__reset
```

Submit a crawl of the fake site's crawl pages through the proxy, with a page budget above the number of its pages.

```bash
curl -fsS -X POST http://127.0.0.1:7021/api/v1/crawl/jobs -H "Content-Type: application/json" -H "X-Ascend-Tenant: e2e-crawl-a" -d '{"seeds":["http://e2e-fake-site:7031/crawl/"],"include_patterns":["/crawl/[ab]*"],"max_depth":2,"page_budget":50,"respect_robots":true}'
```

PowerShell:

```powershell
curl.exe -fsS -X POST http://127.0.0.1:7021/api/v1/crawl/jobs -H "Content-Type: application/json" -H "X-Ascend-Tenant: e2e-crawl-a" -d '{"seeds":["http://e2e-fake-site:7031/crawl/"],"include_patterns":["/crawl/[ab]*"],"max_depth":2,"page_budget":50,"respect_robots":true}'
```

Record the `job_id`. Poll it through the proxy until it ends, bash:

```bash
job_id="<job_id>"; while true; do state=$(curl -fsS "http://127.0.0.1:7021/api/v1/crawl/jobs/${job_id}" -H "X-Ascend-Tenant: e2e-crawl-a" | python3 -c "import json,sys; print(json.load(sys.stdin)['state'])"); echo "state: ${state}"; case "${state}" in succeeded|failed|cancelled) break;; esac; sleep 5; done
```

PowerShell:

```powershell
$job_id = "<job_id>"; do { $state = (Invoke-RestMethod "http://127.0.0.1:7021/api/v1/crawl/jobs/$job_id" -Headers @{"X-Ascend-Tenant"="e2e-crawl-a"}).state; "state: $state"; if ($state -notin "succeeded","failed","cancelled") { Start-Sleep -Seconds 5 } } until ($state -in "succeeded","failed","cancelled")
```

Count each crawl page path in the request log, bash:

```bash
curl -fsS http://127.0.0.1:7031/__requests | python3 -c 'import collections,json,sys; c=collections.Counter(r["path"] for r in json.load(sys.stdin)["requests"] if r["path"].startswith("/crawl/")); print(len(c), sorted(p for p, n in c.items() if n != 1))'
```

PowerShell:

```powershell
$g = (Invoke-RestMethod http://127.0.0.1:7031/__requests).requests | Where-Object { $_.path -like '/crawl/*' } | Group-Object path; "$($g.Count) [$(($g | Where-Object { $_.Count -ne 1 } | ForEach-Object { $_.Name }) -join ', ')]"
```

Count each URL in the job's `pages.ndjson`, bash:

```bash
curl -fsS "${OBJECT_STORE_S3_PUBLIC_ENDPOINT:-http://localhost:4566}/web-hunter-crawls/tenant/e2e-crawl-a/crawl-results/${job_id}/pages.ndjson" | python3 -c 'import collections,json,sys; c=collections.Counter(json.loads(l)["url"] for l in sys.stdin if l.strip()); print(len(c), sorted(u for u, n in c.items() if n != 1))'
```

PowerShell 7:

```powershell
$u = curl -fsS "$($env:OBJECT_STORE_S3_PUBLIC_ENDPOINT ?? 'http://localhost:4566')/web-hunter-crawls/tenant/e2e-crawl-a/crawl-results/$job_id/pages.ndjson" | Where-Object { $_.Trim() } | ForEach-Object { ($_ | ConvertFrom-Json).url } | Group-Object; "$($u.Count) [$(($u | Where-Object { $_.Count -ne 1 } | ForEach-Object { $_.Name }) -join ', ')]"
```

Step B6 - one retention lock. Only when the Prerequisites found downloads on. Otherwise record the step as not run,
with the reason "downloads are off", and go to step B7. Delete the remembered tier of the fake site, so the download
takes the direct step as in spec 23.

```bash
docker exec redis redis-cli DEL "tier_memory:e2e-fake-site"
```

Store the canary PDF through the proxy for the tenant `e2e-dl-a`.

```bash
bru run "web-hunter/testing/downloads/1-store-canary-pdf.yml" --env ascend-local --env-var dlDownloadId=2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241
```

Read the retention counters inside each copy.

```bash
docker compose exec -T --index 1 ascend-web-hunter curl -fsS http://localhost:7021/metrics | grep '^ascendwebhunter_download_retention_sweeps_total'
```

```bash
docker compose exec -T --index 2 ascend-web-hunter curl -fsS http://localhost:7021/metrics | grep '^ascendwebhunter_download_retention_sweeps_total'
```

PowerShell:

```powershell
docker compose exec -T --index 1 ascend-web-hunter curl -fsS http://localhost:7021/metrics | Select-String '^ascendwebhunter_download_retention_sweeps_total'
```

```powershell
docker compose exec -T --index 2 ascend-web-hunter curl -fsS http://localhost:7021/metrics | Select-String '^ascendwebhunter_download_retention_sweeps_total'
```

Record the `swept`, `skipped_locked` and `failed` values of each copy. Then age the download: its score in the
tenant's download index (`download_index_key` in `src/download/download_store.py`) is the time of its last download
in seconds, and the score `1` lies far beyond `DOWNLOAD_RETENTION_SECONDS`.

```bash
docker exec redis redis-cli ZADD "download_index:e2e-dl-a" XX CH 1 2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241
```

Wait three sweep intervals, 30 seconds at `DOWNLOAD_RETENTION_SWEEP_SECONDS` 10 (bash `sleep 30`, PowerShell
`Start-Sleep -Seconds 30`). Then read the download inside each copy.

```bash
docker compose exec -T --index 1 ascend-web-hunter curl -s -o /dev/null -w "%{http_code}\n" -H "X-Ascend-Tenant: e2e-dl-a" http://localhost:7021/api/v2/web/downloads/2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241
```

```bash
docker compose exec -T --index 2 ascend-web-hunter curl -s -o /dev/null -w "%{http_code}\n" -H "X-Ascend-Tenant: e2e-dl-a" http://localhost:7021/api/v2/web/downloads/2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241
```

List the tenant's download objects in the bucket, bash:

```bash
curl -fsS "${OBJECT_STORE_S3_PUBLIC_ENDPOINT:-http://localhost:4566}/web-hunter-downloads?list-type=2&prefix=tenant/e2e-dl-a/downloads/"
```

PowerShell 7:

```powershell
curl.exe -fsS "$($env:OBJECT_STORE_S3_PUBLIC_ENDPOINT ?? 'http://localhost:4566')/web-hunter-downloads?list-type=2&prefix=tenant/e2e-dl-a/downloads/"
```

Read the retention counters of both copies again with the same commands as before.

Step B7 - spread of plain requests. Read the request counter of the interventions listing route inside each copy.

```bash
docker compose exec -T --index 1 ascend-web-hunter curl -fsS http://localhost:7021/metrics | grep '^http_requests_total{' | grep 'handler="/api/v2/session/interventions"'
```

```bash
docker compose exec -T --index 2 ascend-web-hunter curl -fsS http://localhost:7021/metrics | grep '^http_requests_total{' | grep 'handler="/api/v2/session/interventions"'
```

PowerShell:

```powershell
docker compose exec -T --index 1 ascend-web-hunter curl -fsS http://localhost:7021/metrics | Select-String '^http_requests_total\{[^}]*handler="/api/v2/session/interventions"'
```

```powershell
docker compose exec -T --index 2 ascend-web-hunter curl -fsS http://localhost:7021/metrics | Select-String '^http_requests_total\{[^}]*handler="/api/v2/session/interventions"'
```

Record the sum of the printed values of each copy. Send ten listing requests through the proxy, bash:

```bash
for i in 1 2 3 4 5 6 7 8 9 10; do curl -sS -o /dev/null -w "%{http_code}\n" http://127.0.0.1:7021/api/v2/session/interventions; done
```

PowerShell:

```powershell
1..10 | ForEach-Object { curl.exe -sS -o NUL -w "%{http_code}\n" http://127.0.0.1:7021/api/v2/session/interventions }
```

Read both counters again with the same commands.

Step B8 - no API on the tunnel listener. The Ngrok tunnel reaches the proxy's port 7900, which carries NoVNC only.
Send a search to that listener from inside copy `<a>`, the way the tunnel reaches it.

```bash
docker compose exec -T --index 1 ascend-web-hunter curl -s -o /dev/null -w "%{http_code}\n" "http://ascend-web-hunter-edge:7900/api/v1/web/search?query=x"
```

### Expected

- Precondition: two rows `Up` and `(healthy)`, and two different 12 character lower case hex host names `<a>` and `<b>`.
- Step B1: the handshake answers HTTP 200 with no `mcp-session-id` header, and each of the four
  `session_interventions` calls answers HTTP 200 with a result that is not an error. The `/mcp` request counter is
  higher than before on both copies, and the two growths add up to 5.
- Step B2: the forged call answers `200`. The scan prints exactly one key. Its caller address, the part between
  `ascend-web-hunter/` and the next `//`, is neither `127.0.0.1`, `<edge address>` nor `203.0.113.7`. `GET` of that
  key answers `5`, so the five listing calls of both copies were counted in one window, the forged header included,
  and no key exists for the proxy's own address. The scan for `203.0.113.7` prints nothing.
- Step B3: the read inside copy `<a>` answers HTTP 428 with the problem body check of Part A step 1 (`code`
  `human_intervention_required`, `type`, `status`, `instance`, `traceId`), `joined` `false`, and a `vnc_url` that
  starts with `http://127.0.0.1:7021/novnc/<a>/vnc.html` and holds `path=novnc/<a>/websockify`. The read inside
  copy `<b>` answers HTTP 428 with `joined` `true`, the same `flow_id` and the same `vnc_url`. Both listings report
  `active_flows` `1` with that `flow_id` under the profile `e2e-x1`. Both `edge-novnc-page.yml` runs pass (HTTP 200,
  the noVNC page), the WebSocket answer starts with `HTTP/1.1 101`, and `edge-novnc-unknown-name.yml` passes (HTTP
  404).
- Step B4: every read answers HTTP 200 with `status` `success`. The counts after the three reads are `1`, `2` and
  `2`: the second read inside copy `<b>` came from that copy's cache. The session clear answers HTTP 200 with
  `status` `cleared`. The count after the last read is `3`: the purge sent by copy `<a>` emptied the cache of copy
  `<b>`, so exactly one request reached the fake site.
- Step B5: the submission answers HTTP 202 and the job ends `succeeded`. The request log count prints a number of at
  least 1 followed by `[]`: every crawl page path was fetched exactly once although both copies claimed pages. The
  `pages.ndjson` count prints a number of at least 1 followed by `[]`: each URL appears once.
- Step B6, or not run with the reason: `1-store-canary-pdf.yml` passes (HTTP 201). The `ZADD` answers `1`. Both
  reads answer `404`, and the bucket listing holds no `<Key>` element. Over the 30 seconds the sum of the `swept` and
  `skipped_locked` growths of both copies is at least 1, `skipped_locked` grew on at least one copy, and `failed` did
  not grow on either copy.
- Step B7: each of the ten requests answers `200`. The listing counter grew on both copies, and the two growths add
  up to 10.
- Step B8: the code printed is anything but `200`. The search route `GET /api/v1/web/search` is not reachable on
  the tunnel listener.

Every assertion of Part B is an HTTP status, a body, a header, a per copy `/metrics` value or a Redis key.

### Post-run cleanup

Always, also after a failed step. Close the window of step B3 through the proxy. A close answered by the copy that
does not own the window is carried out by its owner within `NOVNC_COOKIE_SYNC_POLL_SECONDS` (5 s by default).
Bash:

```bash
curl -fsS http://127.0.0.1:7021/api/v2/session/interventions | python3 -c 'import json,sys; [print(f["flow_id"]) for f in json.load(sys.stdin)["flows"] if f["domain"] == "e2e-fake-site" and f["profile"].startswith("e2e-x")]' | while read id; do curl -sS -o /dev/null -w "%{http_code} $id\n" -X DELETE "http://127.0.0.1:7021/api/v2/session/interventions/$id"; done
```

PowerShell:

```powershell
(Invoke-RestMethod http://127.0.0.1:7021/api/v2/session/interventions).flows | Where-Object { $_.domain -eq 'e2e-fake-site' -and $_.profile -like 'e2e-x*' } | ForEach-Object { "$((Invoke-WebRequest -Method Delete -SkipHttpErrorCheck -Uri "http://127.0.0.1:7021/api/v2/session/interventions/$($_.flow_id)").StatusCode) $($_.flow_id)" }
```

Expect one line `204 <flow_id>`, or none when step B3 opened no window. Wait five seconds, then list the flows.

```bash
curl -fsS http://127.0.0.1:7021/api/v2/session/interventions
```

Expect `active_flows` `0`. Then check no flow and no session key survived, and delete the window result the close
wrote.

```bash
docker exec redis redis-cli --scan --pattern "novnc_flow:e2e-fake-site:e2e-x*"
```

```bash
docker exec redis redis-cli --scan --pattern "session:e2e-fake-site:e2e-x*"
```

```bash
docker exec redis redis-cli DEL "novnc_window_result:e2e-fake-site:e2e-x1"
```

Expect no output from both scans and `1` from the `DEL` (`0` when step B3 opened no window). Delete the crawl and
download state of the tenants `e2e-crawl-a` and `e2e-dl-a` with the commands of the Reset state above. Then go back
to one copy with one approved recreate, the other three variables unset. From the repository root, bash:

```bash
WEB_HUNTER_ALLOWED_PRIVATE_HOSTS=e2e-fake-site,auth.e2e-fake-site.home.arpa,www.e2e-fake-site.home.arpa docker compose up -d ascend-web-hunter ascend-web-hunter-edge
```

PowerShell, one command per block:

```powershell
$env:WEB_HUNTER_ALLOWED_PRIVATE_HOSTS = "e2e-fake-site,auth.e2e-fake-site.home.arpa,www.e2e-fake-site.home.arpa"
```

```powershell
docker compose up -d ascend-web-hunter ascend-web-hunter-edge
```

```powershell
Remove-Item Env:WEB_HUNTER_ALLOWED_PRIVATE_HOSTS
```

```bash
docker compose ps ascend-web-hunter
```

Expect one row, `Up` and `(healthy)`.

## Fixtures

None checked in. The `/turnstile-wall` page carries the canary
`Please confirm you are human to continue.`, indexed in [fixtures/README.md](../fixtures/README.md). The five
profiles `e2e-w1` to `e2e-w5` exist only as profile names on the read requests; no session is ever stored under
them.

## Concurrency

It fills every window slot, so it runs alone, with no other spec that can answer a 428 or open a window (6, 7, 10, 11,
12, 22 and the wall spec of `detect-challenge-walls-in-any-language`). Part B also recreates ascend-web-hunter twice
and reads shared Redis keys, the request log, the crawl tenant `e2e-crawl-a` and the download tenant `e2e-dl-a`, so
no spec of any suite that calls ascend-web-hunter runs while it runs.

- Serial: true. It fills every window slot and Part B recreates the service, so it runs alone.
