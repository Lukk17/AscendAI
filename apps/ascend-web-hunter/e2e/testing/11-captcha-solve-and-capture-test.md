# CAPTCHA solve and capture: e2e test

## What this verifies

Four things, all against the fake site walls, with the NoVNC click driver
[../harness/novnc_driver.py](../harness/novnc_driver.py) in place of a human. No step needs a person at the keyboard.

1. One window per wall kind (Part 1). For each of the four kinds `hcaptcha`, `turnstile`, `recaptcha` and `slider`
   in turn, with the profile `default`: a read of `http://e2e-fake-site:7031/captcha/<kind>/` with no stored session
   answers HTTP 428 with `code="human_intervention_required"`, `intervention_type` `"captcha"`, a non-empty `vnc_url`
   and a `flow_id`. The driver solves the wall in that window. The listing then no longer holds the flow, the session
   status names the window with `outcome` `"resolved"`, the record `session:e2e-fake-site:default` holds a cookie
   named `e2e_captcha_<kind>` with provenance `6-novnc`, and a second read of the same address answers HTTP 200 with
   the kind's canary word. The fake site sets `e2e_captcha_<kind>` only after the vendor's test siteverify or the
   slider check accepted the solve, so the cookie proves the wall was solved, not only clicked.
2. Two windows solved out of order (Part 2). The profile `e2e-h1` opens a `turnstile` window first and the profile
   `e2e-h2` opens a `recaptcha` window second, so the `e2e-h2` window is the newer one and sits on top. The driver
   solves `e2e-h2` first and `e2e-h1` second, each time searching only the window rectangle its 428 answer named
   (`--window`). After each solve the listing freed exactly that flow, the solved profile's record holds its kind's
   cookie, and the other profile's record is unchanged.
3. Download behind a gate (Part 3, ADR-020, design D6 step 6). A download of `/gate/canary.pdf` for the tenant
   `default`, the only tenant that gets human help and stored logins until `add-tenant-isolation` (owner decision 99
   of 2026-11-16), answers HTTP 428, because without the cookie `e2e_gate=open` the address answers a wall page with
   one button. The driver presses that button (`click-gate`), which sets the cookie and redirects back, and the same
   download then answers HTTP 201 with `fetch_path` `direct` and the canary's SHA-256, so the stored session is
   replayed on the cheapest step.
4. A captcha pass with more than a cookie in it (Part 4). Two walls of the fake site keep their pass the way some real
   walls do. `ua-pass` (`/ua-pass/`, profile `e2e-ua`) accepts its pass cookie `e2e_ua_pass` only from the
   User-Agent that pressed its button, so the 200 read after the window proves the service replays the stored
   User-Agent of the window together with the cookie. `short-pass` (`/short-pass/`, profile `e2e-short-pass`) lets
   its pass cookie `e2e_short_pass` run out after `E2E_SHORT_LIFETIME_SECONDS` (60 by default), and a read after
   that answers `status` `"session_expired"`, the service's ask for a new window, instead of reading the wall or
   the content with a dead pass.

Reuse of a captured clearance on a site whose wall disappears is proven by spec 12
([12-clearance-reuse-test.md](12-clearance-reuse-test.md)). A login window on the fake login site is spec 24
([24-fake-login-capture-test.md](24-fake-login-capture-test.md)).

History, 2026-11-23: this spec used to read the public democaptcha hCaptcha form and needed a human to solve it in
the NoVNC window. That form now fails with "Is not a valid sitekey", and the hCaptcha demo at
`https://accounts.hcaptcha.com/demo` keeps the hCaptcha script on its success page, so the window never clears (score
190 against the limit 100). Google's reCAPTCHA v2 demo had been dropped before for the same reason. The fake site
walls replace all of them.

### Contract (how the service signals each verdict)

- success: HTTP `200`, body `status="success"`, non-empty content.
- intervention: HTTP `428 Precondition Required`, body `code="human_intervention_required"`, a non-empty `vnc_url`,
  a `flow_id` and a `window` object with `slot`, `x`, `y`, `width` and `height` in NoVNC display pixels. This is the
  documented interactive-challenge contract (`api/exception_handlers.py`).
- busy, not a verdict: HTTP `409`, body `code="novnc_busy"` with a `holder_url`, and a `Retry-After` header,
  meaning every window slot is held. This spec runs alone, so a 409 means a window of an earlier run is still open.
  Run the Reset state again, then repeat the call, up to 3 attempts in total, recording each attempt and the
  `holder_url` in the run record.

### How the driver reaches the window

The driver opens the noVNC page of the one ascend-web-hunter copy on the edge proxy at loopback,
`http://127.0.0.1:7021/novnc/<host>/vnc.html?path=novnc/<host>/websockify`, where `<host>` is the copy's host name,
its short container ID. The `vnc_url` of a 428 answer may be the Ngrok address, which is meant for a person, so the
spec builds the loopback address instead. The driver takes the window rectangle of the 428 answer with
`--window x,y,width,height` and searches only that rectangle, which matters in Part 2, where two windows are open.
It exits 0 with the line `novnc_driver: the wall is gone` once the markers are gone from where they were and the fake
site request log shows the submit followed by the content page.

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

Check Redis is reachable from the host's Docker context (the capture checks read the key the window writes).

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

Expect one line. With several copies a window can open on a copy whose noVNC page the driver does not open.

Read the copy's host name, from the repository root.

When the main stack runs (project `ascend-ai`):

```bash
docker compose exec -T ascend-web-hunter hostname
```

When the scraping file runs alone (project `ascend-scrapper`), use this one instead:

```bash
docker compose -f compose.ascend-web-hunter.yaml exec -T ascend-web-hunter hostname
```

Expect 12 lower case hex characters. Record it as `<host>`.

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

Record the repository root, from the repository root, so the driver commands work from the Bruno collection.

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

Expect the usage text. An import error means the virtual environment lacks Playwright, see the install commands in
`apps/ascend-web-hunter/AGENTS.md`.

Check downloads are on for Part 3. The list answers 200 only while `ASCEND_MODULES` holds `web-download`, otherwise 404.

```bash
curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:7021/api/v2/web/downloads -H "X-Ascend-Tenant: default"
```

Expect `200`.

Check the fake site is reachable from the host. The driver reads this log after every solve.

```bash
curl -fsS http://127.0.0.1:7031/__requests
```

Expect a request list.

The three vendor walls load the vendor scripts in the ascend-web-hunter browser and the fake site checks each token
at the vendor's siteverify address, so both containers need outbound HTTPS to the vendor hosts listed in
[../fixtures/README.md](../fixtures/README.md#fake-site-fake-site). No credentials are needed: the vendor test keys
are public.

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

Close any fake site window an earlier run left open for this spec's three profiles.

PowerShell:

```powershell
(Invoke-RestMethod http://127.0.0.1:7021/api/v2/session/interventions).flows | Where-Object { $_.domain -eq 'e2e-fake-site' -and $_.profile -in @('default', 'e2e-h1', 'e2e-h2') } | ForEach-Object { "$((Invoke-WebRequest -Method Delete -SkipHttpErrorCheck -Uri "http://127.0.0.1:7021/api/v2/session/interventions/$($_.flow_id)").StatusCode) $($_.flow_id)" }
```

Unix:

```bash
curl -fsS http://127.0.0.1:7021/api/v2/session/interventions | python3 -c 'import json,sys; [print(f["flow_id"]) for f in json.load(sys.stdin)["flows"] if f["domain"] == "e2e-fake-site" and f["profile"] in ("default", "e2e-h1", "e2e-h2")]' | while read id; do curl -sS -o /dev/null -w "%{http_code} $id\n" -X DELETE "http://127.0.0.1:7021/api/v2/session/interventions/$id"; done
```

Expect one line `204 <flow_id>` for each window closed, and no line when none was open.

Clear the stored fake site session of each profile. The clear also empties the in-process read cache of the fake
site, so no read answers from an old result. Run it three times, with `<profile>` set to `default`, `e2e-h1` and
`e2e-h2`.

PowerShell:

```powershell
curl.exe -fsS -X POST http://127.0.0.1:7021/api/v2/web/session/clear -H "Content-Type: application/json" -d '{"url":"http://e2e-fake-site:7031/","profile":"<profile>"}'
```

Unix:

```bash
curl -fsS -X POST http://127.0.0.1:7021/api/v2/web/session/clear -H "Content-Type: application/json" -d '{"url":"http://e2e-fake-site:7031/","profile":"<profile>"}'
```

Expect HTTP 200 with `status` `"cleared"` each time. Then delete the remembered tier and the window results of an
earlier run. The command is identical in both shells.

```bash
docker exec redis redis-cli DEL "tier_memory:e2e-fake-site" "novnc_window_result:e2e-fake-site:default" "novnc_window_result:e2e-fake-site:e2e-h1" "novnc_window_result:e2e-fake-site:e2e-h2"
```

Expect a number from `0` to `4`, the number of keys removed. Then confirm the three session keys are gone.

```bash
docker exec redis redis-cli EXISTS "session:e2e-fake-site:default" "session:e2e-fake-site:e2e-h1" "session:e2e-fake-site:e2e-h2"
```

Expect `0`.

Part 3 starts with no download of the canary in the tenant `default`, so Call 4 meets the gate. The tenant
`default` also holds downloads of other specs, so never delete all of them and never touch its budget counter or
any other of its Redis keys. Delete only the downloads that are the canary: those whose `source_url` is
`http://e2e-fake-site:7031/gate/canary.pdf` or whose `sha256` is
`2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241` (the SHA-256 of `files/canary.pdf`). The second
test is needed because a download of the same content already held by the tenant would turn Call 5's `201` into
`200` with `deduplicated` true, whatever its address. The list returns `items` (each with `download_id`, `sha256`
and `source_url`) and `next_cursor`, which is `null` on the last page, so the commands walk every page with `limit`
100 and `cursor`. Bash, which works in bash and zsh alike:

```bash
ids=""; cursor=""; while :; do page=$(curl -fsS -G "http://127.0.0.1:7021/api/v2/web/downloads" --data-urlencode "limit=100" ${cursor:+--data-urlencode} ${cursor:+"cursor=$cursor"} -H "X-Ascend-Tenant: default"); ids="${ids}$(printf '%s' "$page" | python3 -c "import json,sys; [print(i['download_id']) for i in json.load(sys.stdin)['items'] if i['sha256']=='2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241' or i['source_url']=='http://e2e-fake-site:7031/gate/canary.pdf']")"$'\n'; cursor=$(printf '%s' "$page" | python3 -c "import json,sys; print(json.load(sys.stdin)['next_cursor'] or '')"); [ -z "$cursor" ] && break; done; printf '%s\n' "$ids" | while read -r id; do [ -z "$id" ] || curl -fsS -X DELETE "http://127.0.0.1:7021/api/v2/web/downloads/${id}" -H "X-Ascend-Tenant: default"; done
```

PowerShell:

```powershell
$ids = @(); $cursor = $null; do { $q = "limit=100"; if ($cursor) { $q += "&cursor=" + [uri]::EscapeDataString($cursor) }; $page = Invoke-RestMethod "http://127.0.0.1:7021/api/v2/web/downloads?$q" -Headers @{"X-Ascend-Tenant"="default"}; $ids += @($page.items | Where-Object { $_.sha256 -eq "2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241" -or $_.source_url -eq "http://e2e-fake-site:7031/gate/canary.pdf" } | ForEach-Object { $_.download_id }); $cursor = $page.next_cursor } while ($cursor); foreach ($id in $ids) { Invoke-WebRequest -Method Delete "http://127.0.0.1:7021/api/v2/web/downloads/$id" -Headers @{"X-Ascend-Tenant"="default"} | Out-Null }
```

Expect no output.

Part 4 starts with no pass of its two profiles. Close any window they hold, clear their sessions, delete their
window results and confirm their session keys are gone. The first command is PowerShell, the second Unix, and the
three Redis commands are identical in both shells.

```powershell
(Invoke-RestMethod http://127.0.0.1:7021/api/v2/session/interventions).flows | Where-Object { $_.domain -eq 'e2e-fake-site' -and $_.profile -in @('e2e-ua', 'e2e-short-pass') } | ForEach-Object { "$((Invoke-WebRequest -Method Delete -SkipHttpErrorCheck -Uri "http://127.0.0.1:7021/api/v2/session/interventions/$($_.flow_id)").StatusCode) $($_.flow_id)" }
```

```bash
curl -fsS http://127.0.0.1:7021/api/v2/session/interventions | python3 -c 'import json,sys; [print(f["flow_id"]) for f in json.load(sys.stdin)["flows"] if f["domain"] == "e2e-fake-site" and f["profile"] in ("e2e-ua", "e2e-short-pass")]' | while read id; do curl -sS -o /dev/null -w "%{http_code} $id\n" -X DELETE "http://127.0.0.1:7021/api/v2/session/interventions/$id"; done
```

Then run the session clear command above twice, with `<profile>` set to `e2e-ua` and `e2e-short-pass`, and expect
`status` `"cleared"` each time.

```bash
docker exec redis redis-cli DEL "novnc_window_result:e2e-fake-site:e2e-ua" "novnc_window_result:e2e-fake-site:e2e-short-pass"
```

Expect `0`, `1` or `2`.

```bash
docker exec redis redis-cli EXISTS "session:e2e-fake-site:e2e-ua" "session:e2e-fake-site:e2e-short-pass"
```

Expect `0`.

Never call the fake site's `POST /__reset`: it empties the request log other specs and the driver read.

## Run

Every step runs on the runner's own shell, so an `e2e-runner` subagent may run this spec. Move into the Bruno
collection root first, from the repository root.

```bash
cd docs/api/request/AscendAI
```

### Part 1 - One window per wall kind

Run steps 1 to 8 four times, with `<kind>` set to `hcaptcha`, then `turnstile`, then `recaptcha`, then `slider`.
Each kind has its canary word, which the second read must return:

- `hcaptcha`: `OSPREY-LANTERN`
- `turnstile`: `TERN-COMPASS`
- `recaptcha`: `GANNET-ANVIL`
- `slider`: `PETREL-SPINDLE`

1. Kind reset. Clear the `default` session of the fake site and delete the remembered tier and the window result, so
   this kind meets its wall with no cookie of the kind before it.

PowerShell:

```powershell
curl.exe -fsS -X POST http://127.0.0.1:7021/api/v2/web/session/clear -H "Content-Type: application/json" -d '{"url":"http://e2e-fake-site:7031/","profile":"default"}'
```

Unix:

```bash
curl -fsS -X POST http://127.0.0.1:7021/api/v2/web/session/clear -H "Content-Type: application/json" -d '{"url":"http://e2e-fake-site:7031/","profile":"default"}'
```

```bash
docker exec redis redis-cli DEL "tier_memory:e2e-fake-site" "novnc_window_result:e2e-fake-site:default"
```

2. Call 1, blocked. Read the wall with no session.

PowerShell:

```powershell
bru run "web-hunter/testing/fake-walls/captcha-wall-blocked.yml" --env ascend-local --env-var captcha_kind=<kind> --env-var profile=default --reporter-json "$E2E_OUT\<kind>-blocked.json"
```

Unix:

```bash
bru run "web-hunter/testing/fake-walls/captcha-wall-blocked.yml" --env ascend-local --env-var captcha_kind=<kind> --env-var profile=default --reporter-json "$E2E_OUT/<kind>-blocked.json"
```

Then print the status, the window type, the `flow_id` and the window rectangle of the answer.

PowerShell:

```powershell
$r = (Get-Content "$E2E_OUT\<kind>-blocked.json" -Raw | ConvertFrom-Json)[0].results[0].response; $b = $r.data; $w = $b.window; "$($r.status) $($b.intervention_type) $($b.flow_id) $($w.x),$($w.y),$($w.width),$($w.height)"
```

Unix:

```bash
python3 -c 'import json,sys; r=json.load(open(sys.argv[1]))[0]["results"][0]["response"]; b=r["data"]; w=b["window"]; print(r["status"], b["intervention_type"], b["flow_id"], "{x},{y},{width},{height}".format(**w))' "$E2E_OUT/<kind>-blocked.json"
```

Record the third word as `<flow_id>` and the fourth as `<window>`.

3. Driver solve. Run the driver on the window of Call 1.

PowerShell:

```powershell
& "$E2E_REPO\apps\ascend-web-hunter\.venv\Scripts\python.exe" "$E2E_REPO\apps\ascend-web-hunter\e2e\harness\novnc_driver.py" "http://127.0.0.1:7021/novnc/<host>/vnc.html?path=novnc/<host>/websockify" --window <window> click-captcha --kind <kind>
```

Unix:

```bash
"$E2E_REPO/apps/ascend-web-hunter/.venv/bin/python" "$E2E_REPO/apps/ascend-web-hunter/e2e/harness/novnc_driver.py" "http://127.0.0.1:7021/novnc/<host>/vnc.html?path=novnc/<host>/websockify" --window <window> click-captcha --kind <kind>
```

4. Window result. Poll the session status every 5 seconds, at most 24 times, until its `last_window` carries
   `<flow_id>`. In Part 1 `<address>` is `http://e2e-fake-site:7031/captcha/<kind>/` and `<profile>` is `default`.

PowerShell:

```powershell
for ($i = 0; $i -lt 24; $i++) { $b = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:7021/api/v2/web/session/status -ContentType "application/json" -Body '{"url":"<address>","profile":"<profile>"}'; if ($b.last_window -and $b.last_window.flow_id -eq '<flow_id>') { break }; Start-Sleep 5 }; $b.last_window | ConvertTo-Json
```

Unix:

```bash
for i in $(seq 1 24); do body=$(curl -fsS -X POST http://127.0.0.1:7021/api/v2/web/session/status -H "Content-Type: application/json" -d '{"url":"<address>","profile":"<profile>"}'); if echo "$body" | python3 -c 'import json,sys; w=json.load(sys.stdin)["last_window"]; sys.exit(0 if w and w["flow_id"] == "<flow_id>" else 1)'; then break; fi; sleep 5; done; echo "$body" | python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["last_window"]))'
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

6. Capture check. Print the saved cookie names, never their values. In Part 1 `<profile>` is `default` and `<cookie>`
   is `e2e_captcha_<kind>`.

PowerShell:

```powershell
$a = (docker exec redis redis-cli GET "session:e2e-fake-site:<profile>" | ConvertFrom-Json).auth; $n = @($a.storage_state.cookies.name | Sort-Object -Unique); "$($n -contains '<cookie>') $($a.produced_by) $($n.Count) $($n -join ',')"
```

Unix:

```bash
docker exec redis redis-cli GET "session:e2e-fake-site:<profile>" | python3 -c "import json,sys; a=json.load(sys.stdin)['auth']; n=sorted({c['name'] for c in a['storage_state']['cookies']}); print('<cookie>' in n, a['produced_by'], len(n), ','.join(n))"
```

7. Call 2, solved. Read the same address again with the stored session.

```bash
bru run "web-hunter/testing/fake-walls/captcha-wall-solved.yml" --env ascend-local --env-var captcha_kind=<kind> --env-var profile=default
```

8. Next kind. Go back to step 1 with the next kind until all four ran.

### Part 2 - Two windows solved out of order

9. Call 3, blocked under `e2e-h1`. Open the `turnstile` window first.

PowerShell:

```powershell
bru run "web-hunter/testing/fake-walls/captcha-wall-blocked.yml" --env ascend-local --env-var captcha_kind=turnstile --env-var profile=e2e-h1 --reporter-json "$E2E_OUT\h1-blocked.json"
```

Unix:

```bash
bru run "web-hunter/testing/fake-walls/captcha-wall-blocked.yml" --env ascend-local --env-var captcha_kind=turnstile --env-var profile=e2e-h1 --reporter-json "$E2E_OUT/h1-blocked.json"
```

Print its answer with the step 2 print command and the file `h1-blocked.json`. Record the `flow_id` as `<h1-flow>`
and the rectangle as `<h1-window>`.

10. Call 4, blocked under `e2e-h2`. Open the `recaptcha` window second.

PowerShell:

```powershell
bru run "web-hunter/testing/fake-walls/captcha-wall-blocked.yml" --env ascend-local --env-var captcha_kind=recaptcha --env-var profile=e2e-h2 --reporter-json "$E2E_OUT\h2-blocked.json"
```

Unix:

```bash
bru run "web-hunter/testing/fake-walls/captcha-wall-blocked.yml" --env ascend-local --env-var captcha_kind=recaptcha --env-var profile=e2e-h2 --reporter-json "$E2E_OUT/h2-blocked.json"
```

Print its answer with the step 2 print command and the file `h2-blocked.json`. Record the `flow_id` as `<h2-flow>`
and the rectangle as `<h2-window>`. Then print the listing with the step 5 command and record the slot of each flow.

11. Driver solves the newer `e2e-h2` window first.

PowerShell:

```powershell
& "$E2E_REPO\apps\ascend-web-hunter\.venv\Scripts\python.exe" "$E2E_REPO\apps\ascend-web-hunter\e2e\harness\novnc_driver.py" "http://127.0.0.1:7021/novnc/<host>/vnc.html?path=novnc/<host>/websockify" --window <h2-window> click-captcha --kind recaptcha
```

Unix:

```bash
"$E2E_REPO/apps/ascend-web-hunter/.venv/bin/python" "$E2E_REPO/apps/ascend-web-hunter/e2e/harness/novnc_driver.py" "http://127.0.0.1:7021/novnc/<host>/vnc.html?path=novnc/<host>/websockify" --window <h2-window> click-captcha --kind recaptcha
```

12. Poll the `e2e-h2` status with the step 4 command, the address `http://e2e-fake-site:7031/captcha/recaptcha/`, the
    profile `e2e-h2` and `<h2-flow>`. Then print the listing with the step 5 command.

13. Capture check for `e2e-h2` with the step 6 command, the profile `e2e-h2` and the cookie name
    `e2e_captcha_recaptcha`. Then confirm the `e2e-h1` key is still absent, because nobody solved that window yet.

```bash
docker exec redis redis-cli EXISTS "session:e2e-fake-site:e2e-h1"
```

Then print a SHA-256 digest of the `e2e-h2` record, never the record itself, and record it as `<h2-digest>`.

PowerShell:

```powershell
$v = (docker exec redis redis-cli GET "session:e2e-fake-site:e2e-h2") -join "`n"; [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($v)))
```

Unix:

```bash
docker exec redis redis-cli GET "session:e2e-fake-site:e2e-h2" | sha256sum
```

14. Driver solves the older `e2e-h1` window second.

PowerShell:

```powershell
& "$E2E_REPO\apps\ascend-web-hunter\.venv\Scripts\python.exe" "$E2E_REPO\apps\ascend-web-hunter\e2e\harness\novnc_driver.py" "http://127.0.0.1:7021/novnc/<host>/vnc.html?path=novnc/<host>/websockify" --window <h1-window> click-captcha --kind turnstile
```

Unix:

```bash
"$E2E_REPO/apps/ascend-web-hunter/.venv/bin/python" "$E2E_REPO/apps/ascend-web-hunter/e2e/harness/novnc_driver.py" "http://127.0.0.1:7021/novnc/<host>/vnc.html?path=novnc/<host>/websockify" --window <h1-window> click-captcha --kind turnstile
```

15. Poll the `e2e-h1` status with the step 4 command, the address `http://e2e-fake-site:7031/captcha/turnstile/`, the
    profile `e2e-h1` and `<h1-flow>`. Then print the listing with the step 5 command.

16. Capture check for `e2e-h1` with the step 6 command, the profile `e2e-h1` and the cookie name
    `e2e_captcha_turnstile`. Then print the digest of the `e2e-h2` record again with the step 13 digest command.

### Part 3 - A download behind a gate

17. Kind reset for the gate. Run the two step 1 commands, so the gate cookie of no earlier window is stored.

18. Call 5, blocked. Download the gated fake site file for the tenant `default`.

PowerShell:

```powershell
bru run "web-hunter/testing/download-gate-blocked.yml" --env ascend-local --reporter-json "$E2E_OUT\gate-blocked.json"
```

Unix:

```bash
bru run "web-hunter/testing/download-gate-blocked.yml" --env ascend-local --reporter-json "$E2E_OUT/gate-blocked.json"
```

Print its answer with the step 2 print command and the file `gate-blocked.json`. Record the `flow_id` as
`<gate-flow>` and the rectangle as `<gate-window>`.

19. Driver presses the gate button "I am human, open the file".

PowerShell:

```powershell
& "$E2E_REPO\apps\ascend-web-hunter\.venv\Scripts\python.exe" "$E2E_REPO\apps\ascend-web-hunter\e2e\harness\novnc_driver.py" "http://127.0.0.1:7021/novnc/<host>/vnc.html?path=novnc/<host>/websockify" --window <gate-window> click-gate
```

Unix:

```bash
"$E2E_REPO/apps/ascend-web-hunter/.venv/bin/python" "$E2E_REPO/apps/ascend-web-hunter/e2e/harness/novnc_driver.py" "http://127.0.0.1:7021/novnc/<host>/vnc.html?path=novnc/<host>/websockify" --window <gate-window> click-gate
```

Then poll the status with the step 4 command, the address `http://e2e-fake-site:7031/gate/canary.pdf`, the profile
`default` and `<gate-flow>`, and print the listing with the step 5 command.

20. Call 6, after the click. Send the same download again.

```bash
bru run "web-hunter/testing/download-gate-after-solve.yml" --env ascend-local
```

Record the `download_id` of the answer for the cleanup.

21. Request log check. The fake site wrote the button's `POST /gate/open` and the gated file requests.

```bash
curl -fsS http://127.0.0.1:7031/__requests
```

### Part 4 - A captcha pass with more than a cookie in it

Run steps 22 to 25 twice, first with `<area>` `ua-pass`, `<profile>` `e2e-ua`, `<address>`
`http://e2e-fake-site:7031/ua-pass/` and the canary `GUILLEMOT-RUDDER`, then with `<area>` `short-pass`, `<profile>`
`e2e-short-pass`, `<address>` `http://e2e-fake-site:7031/short-pass/` and the canary `FULMAR-TILLER`. Run step 26
after the `short-pass` run only.

22. Area reset. Clear the session of `<profile>` with the step 1 clear command and `<profile>` in place of `default`,
    then delete the remembered tier and the window result. The command is identical in both shells.

```bash
docker exec redis redis-cli DEL "tier_memory:e2e-fake-site" "novnc_window_result:e2e-fake-site:<profile>"
```

23. Call 7, blocked. Read the wall with no pass.

PowerShell:

```powershell
bru run "web-hunter/testing/fake-walls/fake-area-blocked.yml" --env ascend-local --env-var fake_area=<area> --env-var profile=<profile> --reporter-json "$E2E_OUT\<area>-blocked.json"
```

Unix:

```bash
bru run "web-hunter/testing/fake-walls/fake-area-blocked.yml" --env ascend-local --env-var fake_area=<area> --env-var profile=<profile> --reporter-json "$E2E_OUT/<area>-blocked.json"
```

Print its answer with the step 2 print command and the file `<area>-blocked.json`. Record the `flow_id` as
`<area-flow>` and the rectangle as `<area-window>`.

24. Driver presses the wall button "I am human, open the page". `--area` tells the driver which submit and which
    content request the fake site log must show afterwards.

PowerShell:

```powershell
& "$E2E_REPO\apps\ascend-web-hunter\.venv\Scripts\python.exe" "$E2E_REPO\apps\ascend-web-hunter\e2e\harness\novnc_driver.py" "http://127.0.0.1:7021/novnc/<host>/vnc.html?path=novnc/<host>/websockify" --window <area-window> click-gate --area <area>
```

Unix:

```bash
"$E2E_REPO/apps/ascend-web-hunter/.venv/bin/python" "$E2E_REPO/apps/ascend-web-hunter/e2e/harness/novnc_driver.py" "http://127.0.0.1:7021/novnc/<host>/vnc.html?path=novnc/<host>/websockify" --window <area-window> click-gate --area <area>
```

Then poll the status with the step 4 command, `<address>`, `<profile>` and `<area-flow>`, and print the listing with
the step 5 command.

25. Call 8, after the window. Read the same address again with the saved pass. For `short-pass`, record the time it
    answered.

```bash
bru run "web-hunter/testing/fake-walls/fake-area-solved.yml" --env ascend-local --env-var fake_area=<area> --env-var profile=<profile>
```

26. Call 9, expired, after the `short-pass` run only. Read the fake site's lifetime setting first. The command prints
    the value, or nothing when the default 60 applies. It is identical in both shells.

```bash
docker exec e2e-fake-site printenv E2E_SHORT_LIFETIME_SECONDS
```

Record the value as `<lifetime>`, 60 when nothing was printed. Wait `<lifetime>` plus 10 seconds after step 25, 70
seconds at the default.

PowerShell:

```powershell
Start-Sleep -Seconds 70
```

Unix:

```bash
sleep 70
```

Then read the address again with the pass that has run out.

```bash
bru run "web-hunter/testing/fake-walls/fake-area-expired.yml" --env ascend-local --env-var fake_area=short-pass --env-var profile=e2e-short-pass
```

## Expected

- Part 1, for each of the four kinds:
  - Step 2: Bruno reports every test passed, and the print shows `428 captcha <flow_id> <x>,<y>,<width>,<height>`
    with a non-empty `flow_id` and four whole numbers.
  - Step 3: the driver prints `novnc_driver: the wall is gone` and exits 0. An exit of 1 is a FAIL, and its one-line
    reason goes in the run record.
  - Step 4: the last window printed has `flow_id` equal to `<flow_id>`, `intervention_type` `"captcha"`, `outcome`
    `"resolved"` and a numeric `finished_at`. Any other `outcome`, or no `<flow_id>` after the last poll, is a FAIL.
  - Step 5: no line carries `<flow_id>`. With Part 1 alone no fake site line is printed at all.
  - Step 6: prints `True 6-novnc <count> <names>`, where the names hold `e2e_captcha_<kind>`. A `False` is a FAIL.
  - Step 7: HTTP `200`, `status` `"success"`, and the content holds the kind's canary word. Bruno reports every test
    passed.
- Part 2:
  - Steps 9 and 10: two HTTP `428` answers with `intervention_type` `"captcha"`, two different `flow_id` values, and
    in the listing two different slots. The `e2e-h2` window rectangle differs from the `e2e-h1` one.
  - Step 11: the driver prints `novnc_driver: the wall is gone` and exits 0.
  - Step 12: the `e2e-h2` last window carries `<h2-flow>` with `outcome` `"resolved"`. The listing holds `<h1-flow>`
    with its slot and no line with `<h2-flow>`, so exactly that flow's slot was freed.
  - Step 13: prints `True 6-novnc` and names holding `e2e_captcha_recaptcha`. `EXISTS` of the `e2e-h1` key returns
    `0`. The digest is a 64 character hex string.
  - Step 14: the driver prints `novnc_driver: the wall is gone` and exits 0.
  - Step 15: the `e2e-h1` last window carries `<h1-flow>` with `outcome` `"resolved"`. The listing holds neither
    `<h1-flow>` nor `<h2-flow>`.
  - Step 16: prints `True 6-novnc` and names holding `e2e_captcha_turnstile`. The `e2e-h2` digest equals
    `<h2-digest>`, so the second solve left the first record unchanged.
- Part 3:
  - Step 18: Bruno reports every test passed, and the print shows `428 captcha <gate-flow>` and a rectangle.
  - Step 19: the driver prints `novnc_driver: the wall is gone` and exits 0. The last window carries `<gate-flow>`,
    and the listing holds no line with `<gate-flow>`.
  - Step 20: HTTP `201` with a `Location` header, `family` `pdf`, `sha256`
    `2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241`, `fetch_path` `direct` and `deduplicated`
    false.
  - Step 21: the request log holds an entry with the path `/gate/open` and at least two entries with the path
    `/gate/canary.pdf`.
- Part 4, for `ua-pass` and for `short-pass`:
  - Step 23: Bruno reports every test passed, and the print shows `428 captcha <area-flow>` and a rectangle.
  - Step 24: the driver prints `novnc_driver: the wall is gone` and exits 0. The last window carries `<area-flow>`
    with `outcome` `"resolved"`, and the listing holds no line with `<area-flow>`.
  - Step 25: HTTP `200`, `status` `"success"`, and the content holds the canary word. Bruno reports every test
    passed. For `ua-pass` a `428` means the read sent the pass cookie with another User-Agent than the window
    browser's, and is a FAIL.
- Step 26: Bruno reports every test passed. The answer is HTTP `200` with `status` `"session_expired"`, `content`
  `""`, `profile` `"e2e-short-pass"` and the `message` `Stored session for e2e-fake-site (profile=e2e-short-pass) is
  no longer valid. Re-establish it with the session establish operation, then read again.` The canary
  `FULMAR-TILLER` is not in the answer.

## Post-run cleanup

Close any fake site window this spec's profiles still hold, with the first Reset state command. Expect no line when
every step passed.

Delete only the download Call 6 created, by the `download_id` taken from its answer, and no other download of the
tenant `default`. Bash, with the recorded id in place of `<download_id>`:

```bash
curl -fsS -X DELETE "http://127.0.0.1:7021/api/v2/web/downloads/<download_id>" -H "X-Ascend-Tenant: default"
```

PowerShell:

```powershell
Invoke-WebRequest -Method Delete "http://127.0.0.1:7021/api/v2/web/downloads/<download_id>" -Headers @{"X-Ascend-Tenant"="default"} | Out-Null
```

Then clear the fake site session of `default`, `e2e-h1` and `e2e-h2`, and `DEL` the tier memory and the three window
results, with the same commands as the Reset state. Confirm the three session keys are gone (`EXISTS` returns `0`).
Do the same for the Part 4 profiles `e2e-ua` and `e2e-short-pass` with the Part 4 commands of the Reset state.
Delete no budget counter.

Remove the answer directory and the password variable.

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

No secrets. The vendor walls use the vendors' public test site keys and secrets, named in
[../fixtures/README.md](../fixtures/README.md#fake-site-fake-site) with the canary word of each kind and the marker
layout the driver reads from `../fake-site/fixtures/novnc-layout.json`. The two Part 4 walls, their canary words and
the lifetime setting `E2E_SHORT_LIFETIME_SECONDS` are described in the same section. Part 3 reads `/gate/canary.pdf` of the fake
site (SHA-256 of `files/canary.pdf` `2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241`).

## Concurrency

- Mutates: Redis keys `session:e2e-fake-site:default`, `session:e2e-fake-site:e2e-h1` and
  `session:e2e-fake-site:e2e-h2`, `tier_memory:e2e-fake-site`, and `novnc_window_result:e2e-fake-site:<profile>` of
  the three profiles, plus `session:e2e-fake-site:<profile>` and `novnc_window_result:e2e-fake-site:<profile>` of
  `e2e-ua` and `e2e-short-pass` in Part 4. Up to two NoVNC window slots while windows are open (`NOVNC_TIMEOUT_SECONDS`, 600 s by default,
  if the driver fails). The in-process read cache of the fake site. Part 3 adds one download of the tenant `default`
  (the canary, removed by its `download_id` at the end). The fake site's request log gains entries, and its captcha
  passes and gate cookie are held in its memory.
- Conflicts with: any spec that opens a NoVNC window (test 7's 428 rows, test 10, the wall rows of spec 19
  ([19-challenge-verdicts-test.md](19-challenge-verdicts-test.md)), spec 20
  ([20-concurrent-interventions-test.md](20-concurrent-interventions-test.md)), step 6 of spec 23
  ([23-downloads-test.md](23-downloads-test.md)), spec 24
  ([24-fake-login-capture-test.md](24-fake-login-capture-test.md)) and any read that escalates to NoVNC), because
  another window on the display can hide the window the driver searches, and the service answers `409`
  `novnc_busy` while every slot is held. Specs 13, 18, 19, 23 and 24, which write or delete the same fake site keys.
  Specs 13, 14, 15, 16, 18 and 23, which empty the fake site request log the driver reads after every solve. Tests 8
  and 17, which compare a scan of `session:*` before and after their run and would see this spec's keys.
- Serial: true. Runs alone. It needs no human, so an `e2e-runner` subagent may run it. The wait of step 26 adds about
  70 seconds.
