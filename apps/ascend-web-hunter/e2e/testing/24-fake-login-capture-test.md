# Fake login with save, reuse and revoke: e2e test

## What this verifies

A login window on the fake site's own login pages, signed in by the NoVNC click driver
[../harness/novnc_driver.py](../harness/novnc_driver.py) with the test values of
`../fake-site/fixtures/login.json`, so no human and no real account is needed. Every check is on an HTTP answer or
on the Redis record, never on a log line.

1. Login wall. A read of `http://e2e-fake-site:7031/app/feed` with no stored login lands on `/app/login`, so it
   answers HTTP 428 with `code="human_intervention_required"`, `intervention_type` `"login"`, a non-empty `vnc_url`
   and a `flow_id`.
2. Save. After the driver signs in, the window clears: the listing no longer holds the flow, and the session status
   names it with `intervention_type` `"login"` and `outcome` `"resolved"`. The record `session:e2e-fake-site:default`
   holds a cookie named `e2e_session` with provenance `6-novnc`.
3. Reuse. A second read of the feed answers HTTP 200 with the canary `WREN-HARBOUR`.
4. Revoke. After the fake site's `POST /__revoke` ends every login on the site side, the next read of the feed meets
   the login wall again and answers HTTP 428 `"login"` with a new `flow_id`.
5. Close. `DELETE /api/v2/session/interventions/<flow_id>` of that second window answers 204, the listing no longer
   holds it, and the session status names it with `outcome` `"cancelled"`.

Spec 22 ([22-human-login-reuse-test.md](22-human-login-reuse-test.md)) checks the same save on a real LinkedIn
account with a human at the keyboard. This spec checks it with no human, on every run.

### Why step 9 waits five minutes

The 200 read of step 7 stays in the service's in-process read cache for `READ_CACHE_TTL_SECONDS` (300 by default).
A read does not ask the site whether a stored login still works: it checks only the login's own lifetime, then the
cache. The read request has no field that skips the cache, and the only calls that empty it,
`POST /api/v2/web/session/clear` and `POST /api/v2/web/session/import`, also clear or replace the stored login, which
would no longer prove a revoke on the site side. So step 9 waits `READ_CACHE_TTL_SECONDS` plus 10 seconds after step 7
before step 10 reads again. Measured on 2026-11-23: a read right after `/__revoke` answered the old feed from the
cache.

### Contract (how the service signals each verdict)

- success: HTTP `200`, body `status="success"`, non-empty content.
- intervention: HTTP `428 Precondition Required`, body `code="human_intervention_required"`, a non-empty `vnc_url`,
  a `flow_id` and a `window` object with `slot`, `x`, `y`, `width` and `height` in NoVNC display pixels.
- busy, not a verdict: HTTP `409`, body `code="novnc_busy"` with a `holder_url` and a `Retry-After` header, meaning
  every window slot is held. This spec runs alone, so a 409 means a window of an earlier run is still open. Run the
  Reset state again, then repeat the call, up to 3 attempts in total, recording each attempt and the `holder_url`.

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

Check Redis is reachable from the host's Docker context.

```bash
docker exec redis redis-cli PING
```

Expect `PONG`.

Check exactly one ascend-web-hunter copy runs, from the repository root. Use the main stack form when the project `ascend-ai` runs and the scraping file form when only the project `ascend-scrapper` runs. Both forms are identical in both shells.

When the main stack runs (project `ascend-ai`):

```bash
docker compose ps -q ascend-web-hunter
```

When the scraping file runs alone (project `ascend-scrapper`), use this one instead:

```bash
docker compose -f compose.ascend-web-hunter.yaml ps -q ascend-web-hunter
```

Expect one line.

Read the copy's host name, from the repository root.

When the main stack runs (project `ascend-ai`):

```bash
docker compose exec -T ascend-web-hunter hostname
```

When the scraping file runs alone (project `ascend-scrapper`), use this one instead:

```bash
docker compose -f compose.ascend-web-hunter.yaml exec -T ascend-web-hunter hostname
```

Expect 12 lower case hex characters. Record it as `<host>`. The driver opens the noVNC page of that copy on the edge
proxy at loopback, `http://127.0.0.1:7021/novnc/<host>/vnc.html?path=novnc/<host>/websockify`, because the `vnc_url`
of a 428 answer may be the Ngrok address.

Check the read cache lifetime the service runs with. The command prints the value, or nothing when the default 300
applies.

When the main stack runs (project `ascend-ai`):

```bash
docker compose exec -T ascend-web-hunter printenv READ_CACHE_TTL_SECONDS
```

When the scraping file runs alone (project `ascend-scrapper`), use this one instead:

```bash
docker compose -f compose.ascend-web-hunter.yaml exec -T ascend-web-hunter printenv READ_CACHE_TTL_SECONDS
```

Record the value as `<ttl>`, 300 when nothing was printed. Step 9 waits `<ttl>` plus 10 seconds.

Check whether the NoVNC desktop has a password. The command prints `set` or `unset`, never the value.

When the main stack runs (project `ascend-ai`):

```bash
docker compose exec ascend-web-hunter sh -c 'test -s /run/vnc/passwd && echo set || echo unset'
```

When the scraping file runs alone (project `ascend-scrapper`), use this one instead:

```bash
docker compose -f compose.ascend-web-hunter.yaml exec ascend-web-hunter sh -c 'test -s /run/vnc/passwd && echo set || echo unset'
```

On `set`, give the driver the password from the root `.env` without printing it, in the shell that runs the driver,
from the repository root. This assumes the value is written without quotes.

PowerShell:

```powershell
$env:VNC_PASSWORD = ((Get-Content .env | Where-Object { $_ -match '^VNC_PASSWORD=' }) -replace '^VNC_PASSWORD=', '')
```

Unix:

```bash
export VNC_PASSWORD="$(grep -E '^VNC_PASSWORD=' .env | cut -d= -f2-)"
```

On `unset`, skip that step.

Record the repository root, from the repository root.

PowerShell:

```powershell
$E2E_REPO = (Get-Location).Path
```

Unix:

```bash
E2E_REPO="$(pwd)"
```

Check the driver starts in the web-hunter virtual environment, which holds Playwright and its Chromium build.

PowerShell:

```powershell
& "$E2E_REPO\apps\ascend-web-hunter\.venv\Scripts\python.exe" "$E2E_REPO\apps\ascend-web-hunter\e2e\harness\novnc_driver.py" --help
```

Unix:

```bash
"$E2E_REPO/apps/ascend-web-hunter/.venv/bin/python" "$E2E_REPO/apps/ascend-web-hunter/e2e/harness/novnc_driver.py" --help
```

Expect the usage text.

Check the fake site is reachable from the host. The driver reads this log after the sign in.

```bash
curl -fsS http://127.0.0.1:7031/__requests
```

Expect a request list.

Create a new private directory for the Bruno answer files, once, in the same shell the rest of this spec runs in, up
to the Post-run cleanup. A runner whose shell does not keep variables between commands uses the literal path printed
here in place of `$E2E_OUT` and `$E2E_REPO` in every later command.

PowerShell:

```powershell
$E2E_OUT = (New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ([IO.Path]::GetRandomFileName()))).FullName
```

Unix:

```bash
E2E_OUT="$(mktemp -d)"
```

## Reset state

Close any fake site window an earlier run left open for the profile `default`.

PowerShell:

```powershell
(Invoke-RestMethod http://127.0.0.1:7021/api/v2/session/interventions).flows | Where-Object { $_.domain -eq 'e2e-fake-site' -and $_.profile -eq 'default' } | ForEach-Object { "$((Invoke-WebRequest -Method Delete -SkipHttpErrorCheck -Uri "http://127.0.0.1:7021/api/v2/session/interventions/$($_.flow_id)").StatusCode) $($_.flow_id)" }
```

Unix:

```bash
curl -fsS http://127.0.0.1:7021/api/v2/session/interventions | python3 -c 'import json,sys; [print(f["flow_id"]) for f in json.load(sys.stdin)["flows"] if f["domain"] == "e2e-fake-site" and f["profile"] == "default"]' | while read id; do curl -sS -o /dev/null -w "%{http_code} $id\n" -X DELETE "http://127.0.0.1:7021/api/v2/session/interventions/$id"; done
```

Expect one line `204 <flow_id>` for each window closed, and no line when none was open.

Clear the stored fake site session of `default`. The clear also empties the in-process read cache of the fake site,
so step 7 cannot answer from an old result.

PowerShell:

```powershell
curl.exe -fsS -X POST http://127.0.0.1:7021/api/v2/web/session/clear -H "Content-Type: application/json" -d '{"url":"http://e2e-fake-site:7031/","profile":"default"}'
```

Unix:

```bash
curl -fsS -X POST http://127.0.0.1:7021/api/v2/web/session/clear -H "Content-Type: application/json" -d '{"url":"http://e2e-fake-site:7031/","profile":"default"}'
```

Expect HTTP 200 with `status` `"cleared"`. Then delete the remembered tier and the window result of an earlier run.
The command is identical in both shells.

```bash
docker exec redis redis-cli DEL "tier_memory:e2e-fake-site" "novnc_window_result:e2e-fake-site:default"
```

Expect `0`, `1` or `2`. Then end every login the fake site still holds, so the feed answers its login wall.

```bash
curl -fsS -X POST http://127.0.0.1:7031/__revoke
```

Expect `{"revoked": true}`. Never call the fake site's `POST /__reset`: it empties the request log other specs and the
driver read.

## Run

Every step runs on the runner's own shell, so an `e2e-runner` subagent may run this spec. Move into the Bruno
collection root first, from the repository root.

```bash
cd docs/api/request/AscendAI
```

1. Call 1, blocked. Read the feed with no stored login.

PowerShell:

```powershell
bru run "web-hunter/testing/fake-walls/login-feed-blocked.yml" --env ascend-local --reporter-json "$E2E_OUT\login-blocked.json"
```

Unix:

```bash
bru run "web-hunter/testing/fake-walls/login-feed-blocked.yml" --env ascend-local --reporter-json "$E2E_OUT/login-blocked.json"
```

2. Print the status, the window type, the `flow_id` and the window rectangle of the answer.

PowerShell:

```powershell
$r = (Get-Content "$E2E_OUT\login-blocked.json" -Raw | ConvertFrom-Json)[0].results[0].response; $b = $r.data; $w = $b.window; "$($r.status) $($b.intervention_type) $($b.flow_id) $($w.x),$($w.y),$($w.width),$($w.height)"
```

Unix:

```bash
python3 -c 'import json,sys; r=json.load(open(sys.argv[1]))[0]["results"][0]["response"]; b=r["data"]; w=b["window"]; print(r["status"], b["intervention_type"], b["flow_id"], "{x},{y},{width},{height}".format(**w))' "$E2E_OUT/login-blocked.json"
```

Record the third word as `<first-flow-id>` and the fourth as `<window>`.

3. Driver sign in. The driver types the user name and password of the fixture into the login page in the window and
   presses the button. It never prints the password.

PowerShell:

```powershell
& "$E2E_REPO\apps\ascend-web-hunter\.venv\Scripts\python.exe" "$E2E_REPO\apps\ascend-web-hunter\e2e\harness\novnc_driver.py" "http://127.0.0.1:7021/novnc/<host>/vnc.html?path=novnc/<host>/websockify" --window <window> login --fixture "$E2E_REPO\apps\ascend-web-hunter\e2e\fake-site\fixtures\login.json"
```

Unix:

```bash
"$E2E_REPO/apps/ascend-web-hunter/.venv/bin/python" "$E2E_REPO/apps/ascend-web-hunter/e2e/harness/novnc_driver.py" "http://127.0.0.1:7021/novnc/<host>/vnc.html?path=novnc/<host>/websockify" --window <window> login --fixture "$E2E_REPO/apps/ascend-web-hunter/e2e/fake-site/fixtures/login.json"
```

4. Window result. Poll the session status every 5 seconds, at most 24 times, until its `last_window` carries
   `<flow-id>`, here `<first-flow-id>`.

PowerShell:

```powershell
for ($i = 0; $i -lt 24; $i++) { $b = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:7021/api/v2/web/session/status -ContentType "application/json" -Body '{"url":"http://e2e-fake-site:7031/app/feed","profile":"default"}'; if ($b.last_window -and $b.last_window.flow_id -eq '<flow-id>') { break }; Start-Sleep 5 }; $b | ConvertTo-Json -Depth 5
```

Unix:

```bash
for i in $(seq 1 24); do body=$(curl -fsS -X POST http://127.0.0.1:7021/api/v2/web/session/status -H "Content-Type: application/json" -d '{"url":"http://e2e-fake-site:7031/app/feed","profile":"default"}'); if echo "$body" | python3 -c 'import json,sys; w=json.load(sys.stdin)["last_window"]; sys.exit(0 if w and w["flow_id"] == "<flow-id>" else 1)'; then break; fi; sleep 5; done; echo "$body"
```

5. Listing check. Print every open fake site window.

PowerShell:

```powershell
(Invoke-RestMethod http://127.0.0.1:7021/api/v2/session/interventions).flows | Where-Object { $_.domain -eq 'e2e-fake-site' } | ForEach-Object { "$($_.flow_id) $($_.profile) $($_.window.slot)" }
```

Unix:

```bash
curl -fsS http://127.0.0.1:7021/api/v2/session/interventions | python3 -c 'import json,sys; [print(f["flow_id"], f["profile"], f["window"]["slot"]) for f in json.load(sys.stdin)["flows"] if f["domain"] == "e2e-fake-site"]'
```

6. Capture check. Print the saved cookie names, never their values.

PowerShell:

```powershell
$a = (docker exec redis redis-cli GET "session:e2e-fake-site:default" | ConvertFrom-Json).auth; $n = @($a.storage_state.cookies.name | Sort-Object -Unique); "$($n -contains 'e2e_session') $($a.produced_by) $($n.Count) $($n -join ',')"
```

Unix:

```bash
docker exec redis redis-cli GET "session:e2e-fake-site:default" | python3 -c "import json,sys; a=json.load(sys.stdin)['auth']; n=sorted({c['name'] for c in a['storage_state']['cookies']}); print('e2e_session' in n, a['produced_by'], len(n), ','.join(n))"
```

7. Call 2, reuse. Read the feed with the saved login. Record the time it answered.

```bash
bru run "web-hunter/testing/fake-walls/login-feed-solved.yml" --env ascend-local
```

8. Revoke. End every login on the fake site side. The saved record in Redis stays as it is.

```bash
curl -fsS -X POST http://127.0.0.1:7031/__revoke
```

9. Wait until the cached step 7 answer has expired, `<ttl>` plus 10 seconds after step 7, 310 seconds at the default.

PowerShell:

```powershell
Start-Sleep -Seconds 310
```

Unix:

```bash
sleep 310
```

10. Call 3, revoked. Read the feed again with the record whose login the site no longer accepts.

PowerShell:

```powershell
bru run "web-hunter/testing/fake-walls/login-feed-blocked.yml" --env ascend-local --reporter-json "$E2E_OUT\login-revoked.json"
```

Unix:

```bash
bru run "web-hunter/testing/fake-walls/login-feed-blocked.yml" --env ascend-local --reporter-json "$E2E_OUT/login-revoked.json"
```

Print its answer with the step 2 print command and the file `login-revoked.json`. Record the `flow_id` as
`<second-flow-id>`.

11. Close the second window.

PowerShell:

```powershell
(Invoke-WebRequest -Method Delete -SkipHttpErrorCheck -Uri "http://127.0.0.1:7021/api/v2/session/interventions/<second-flow-id>").StatusCode
```

Unix:

```bash
curl -sS -o /dev/null -w "%{http_code}\n" -X DELETE "http://127.0.0.1:7021/api/v2/session/interventions/<second-flow-id>"
```

12. Poll the session status with the step 4 command and `<second-flow-id>` in place of `<flow-id>`. Then print the
    listing with the step 5 command.

## Expected

- Step 1: Bruno reports every test passed.
- Step 2: prints `428 login <first-flow-id> <x>,<y>,<width>,<height>` with a non-empty `flow_id` and four whole
  numbers. A `captcha` type is a FAIL: the read did not land on the login page.
- Step 3: the driver prints `novnc_driver: the wall is gone` and exits 0. An exit of 1 is a FAIL, and its one-line
  reason goes in the run record.
- Step 4: the last body printed has `status` `"active"`, `profile` `"default"`, and `last_window` with `flow_id`
  equal to `<first-flow-id>`, `intervention_type` `"login"`, `outcome` `"resolved"` and a numeric `finished_at`. Any
  other `outcome`, or no `<first-flow-id>` after the last poll, is a FAIL.
- Step 5: no line carries `<first-flow-id>`.
- Step 6: prints `True 6-novnc <count> <names>`, where the names hold `e2e_session`. A `False` is a FAIL.
- Step 7: HTTP `200`, `status` `"success"`, and the content holds `WREN-HARBOUR`. Bruno reports every test passed.
- Step 8: `{"revoked": true}`.
- Step 10: Bruno reports every test passed, and the print shows `428 login <second-flow-id>` with a `flow_id`
  different from `<first-flow-id>`. A `200` is a FAIL: either the read answered from the cache because the wait was
  too short, or the revoke of step 8 did not end the login.
- Step 11: `204`.
- Step 12: the last window carries `<second-flow-id>` with `intervention_type` `"login"` and `outcome`
  `"cancelled"`. The listing holds no line with `<second-flow-id>`.

## Post-run cleanup

Close any fake site window of the profile `default` with the first Reset state command. Expect no line when step 11
passed.

Clear the saved login and the read cache of the fake site, and delete the tier memory and the window result, with
the same commands as the Reset state. Then end the login on the site side with the same `/__revoke` call. Confirm
the session key is gone. The command is identical in both shells.

```bash
docker exec redis redis-cli EXISTS "session:e2e-fake-site:default"
```

Expect `0`. Remove the answer directory and the password variable.

PowerShell:

```powershell
Remove-Item -Recurse -Force $E2E_OUT
```

```powershell
Remove-Item Env:VNC_PASSWORD -ErrorAction SilentlyContinue
```

Unix:

```bash
rm -rf "$E2E_OUT"
```

```bash
unset VNC_PASSWORD
```

## Fixtures

`../fake-site/fixtures/login.json` holds the test user name and password of the fake login site (user `e2e-user`,
not a real account). The feed canary `The WREN-HARBOUR journal records 23 lantern repairs on the north quay in May.`
and the login pages are described in [../fixtures/README.md](../fixtures/README.md#fake-site-fake-site), and the
marker layout the driver reads is `../fake-site/fixtures/novnc-layout.json`.

## Concurrency

- Mutates: Redis keys `session:e2e-fake-site:default`, `tier_memory:e2e-fake-site` and
  `novnc_window_result:e2e-fake-site:default`. One NoVNC window slot while a window is open. The in-process read cache
  of the fake site. The fake site's login sessions, which `/__revoke` ends for every caller, and its request log, which
  gains entries.
- Conflicts with: any spec that opens a NoVNC window (test 7's 428 rows, test 10, the wall rows of spec 19
  ([19-challenge-verdicts-test.md](19-challenge-verdicts-test.md)), spec 20
  ([20-concurrent-interventions-test.md](20-concurrent-interventions-test.md)), step 6 of spec 23
  ([23-downloads-test.md](23-downloads-test.md)), spec 11
  ([11-captcha-solve-and-capture-test.md](11-captcha-solve-and-capture-test.md)) and any read that escalates to
  NoVNC), because another window on the display can hide the window the driver searches. Specs 11, 13, 18, 19 and
  23, which write or delete the same fake site keys. Specs 13, 14, 15, 16, 18 and 23, which empty the fake site
  request log the driver reads. Any spec that reads `/app/feed` or signs in on the fake site, because `/__revoke`
  ends its login. Tests 8 and 17, which compare a scan of `session:*` before and after their run.
- Serial: true. Runs alone. It needs no human, so an `e2e-runner` subagent may run it. Step 9 makes it last about
  six minutes.
