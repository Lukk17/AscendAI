# CAPTCHA solve and capture: run tasks template

Spec: [../11-captcha-solve-and-capture-test.md](../11-captcha-solve-and-capture-test.md)

Copy this file to `../runs/<UTC-timestamp>_11-captcha-solve-and-capture-tasks.md` before starting a run. For a repeated run of the same spec in the same sweep, which shares the sweep's timestamp, add `-rerun<N>` before `.md` (`-rerun2` for the second run, `-rerun3` for the third). Tick boxes
as you go. Record any driver exit 1 with its one-line reason and any 409 retry under Additional tasks I did.

## Tasks

### Prerequisites

- [ ] `bru --version` returns a version string.
- [ ] `curl -fsS http://127.0.0.1:7021/health` returns HTTP 200 with `status` `ok`, `service` `ascend-web-hunter` and a non-empty `version`.
- [ ] `docker exec redis redis-cli PING` returns `PONG`.
- [ ] `docker compose ps -q ascend-web-hunter` prints one line. On the scraping project alone, run `docker compose -f compose.ascend-web-hunter.yaml ps -q ascend-web-hunter` instead.
- [ ] `docker compose exec -T ascend-web-hunter hostname` printed `<host>`, recorded. On the scraping project alone, add `-f compose.ascend-web-hunter.yaml` right after `docker compose`.
- [ ] VNC password check printed `set` or `unset`, recorded. On `set`, `VNC_PASSWORD` was given to the driver shell without printing it. On the scraping project alone, add `-f compose.ascend-web-hunter.yaml` right after `docker compose` in the command that checks it.
- [ ] `E2E_REPO` recorded, and the driver `--help` printed its usage text.
- [ ] `GET /api/v2/web/downloads` as `default` answers 200, so downloads are on for Part 3.
- [ ] Fake site reachable: `curl -fsS http://127.0.0.1:7031/__requests` returns a request list.
- [ ] `E2E_OUT` created as a new private directory.

### Reset state

- [ ] Closed every fake site window of the profiles `default`, `e2e-h1` and `e2e-h2` (one `204` line per window, or no line).
- [ ] `POST /api/v2/web/session/clear` for `http://e2e-fake-site:7031/` returned `status` `"cleared"` for `default`, `e2e-h1` and `e2e-h2`.
- [ ] Deleted `tier_memory:e2e-fake-site` and the three `novnc_window_result:e2e-fake-site:<profile>` keys.
- [ ] `EXISTS` of the three `session:e2e-fake-site:<profile>` keys returns `0`.
- [ ] Deleted only the canary downloads of `default` (by `source_url` or `sha256`) through the REST delete.
- [ ] Part 4: closed every window of `e2e-ua` and `e2e-short-pass`, cleared both sessions, deleted both window results, and `EXISTS` of both session keys returns `0`.

### Part 1 - One window per wall kind

- [ ] `hcaptcha`: kind reset, Call 1 428 printed and recorded, driver exit 0, last window `resolved`, flow gone from the listing, cookie names hold `e2e_captcha_hcaptcha`, Call 2 200 with `OSPREY-LANTERN`.
- [ ] `turnstile`: kind reset, Call 1 428 printed and recorded, driver exit 0, last window `resolved`, flow gone from the listing, cookie names hold `e2e_captcha_turnstile`, Call 2 200 with `TERN-COMPASS`.
- [ ] `recaptcha`: kind reset, Call 1 428 printed and recorded, driver exit 0, last window `resolved`, flow gone from the listing, cookie names hold `e2e_captcha_recaptcha`, Call 2 200 with `GANNET-ANVIL`.
- [ ] `slider`: kind reset, Call 1 428 printed and recorded, driver exit 0, last window `resolved`, flow gone from the listing, cookie names hold `e2e_captcha_slider`, Call 2 200 with `PETREL-SPINDLE`.

### Part 2 - Two windows solved out of order

- [ ] Call 3 (`turnstile` under `e2e-h1`): HTTP 428, `<h1-flow>` and `<h1-window>` recorded.
- [ ] Call 4 (`recaptcha` under `e2e-h2`): HTTP 428, `<h2-flow>` and `<h2-window>` recorded, and the listing showed two different slots.
- [ ] Driver solved `e2e-h2` first with `--window <h2-window>` and exited 0.
- [ ] `e2e-h2` last window `resolved`. The listing holds `<h1-flow>` only.
- [ ] `session:e2e-fake-site:e2e-h2` names hold `e2e_captcha_recaptcha`, `EXISTS` of the `e2e-h1` key returns `0`, `<h2-digest>` recorded.
- [ ] Driver solved `e2e-h1` second with `--window <h1-window>` and exited 0.
- [ ] `e2e-h1` last window `resolved`. The listing holds neither flow.
- [ ] `session:e2e-fake-site:e2e-h1` names hold `e2e_captcha_turnstile`, and the `e2e-h2` digest still equals `<h2-digest>`.

### Part 3 - A download behind a gate

- [ ] Kind reset for the gate done.
- [ ] Call 5 (blocked): `download-gate-blocked.yml` answered HTTP 428, `<gate-flow>` and `<gate-window>` recorded.
- [ ] Driver `click-gate` with `--window <gate-window>` exited 0. The last window carries `<gate-flow>` and the listing no longer holds it.
- [ ] Call 6 (after the click): `download-gate-after-solve.yml` answered HTTP 201, `download_id` recorded.
- [ ] Request log check: `curl -fsS http://127.0.0.1:7031/__requests` read.

### Part 4 - A captcha pass with more than a cookie in it

- [ ] `ua-pass` (`e2e-ua`): area reset, Call 7 428 printed, `<area-flow>` and `<area-window>` recorded, driver `click-gate --area ua-pass` exit 0, last window `resolved`, flow gone from the listing, Call 8 ran.
- [ ] `short-pass` (`e2e-short-pass`): area reset, Call 7 428 printed, `<area-flow>` and `<area-window>` recorded, driver `click-gate --area short-pass` exit 0, last window `resolved`, flow gone from the listing, Call 8 ran and its answer time recorded.
- [ ] Step 26: `<lifetime>` read (60 when nothing was printed), waited `<lifetime>` plus 10 seconds after step 25, `fake-area-expired.yml` ran for `short-pass`.

### Expected

- [ ] Part 1: four kinds, each with a 428 `captcha` answer, a driver exit 0, `outcome` `"resolved"`, the flow gone from the listing, `True 6-novnc` with the kind's cookie name, and a 200 read with the kind's canary word.
- [ ] Part 2 open: two HTTP 428 answers with two different `flow_id` values, two different slots and two different rectangles.
- [ ] Part 2 `e2e-h2` solved first: listing keeps the `e2e-h1` flow only, `e2e-h2` holds `e2e_captcha_recaptcha`, `e2e-h1` key still absent.
- [ ] Part 2 `e2e-h1` solved second: listing holds neither flow, `e2e-h1` holds `e2e_captcha_turnstile`, `e2e-h2` digest unchanged.
- [ ] Part 3: Call 5 HTTP 428 `captcha`, driver exit 0, the gate flow gone. Call 6 HTTP 201 with a `Location` header, `family` `pdf`, the canary `sha256`, `fetch_path` `direct` and `deduplicated` false. The request log holds `/gate/open` and at least two `/gate/canary.pdf` entries.
- [ ] Part 4 `ua-pass`: HTTP 428 `captcha`, driver exit 0, `outcome` `"resolved"`, then HTTP 200 with `GUILLEMOT-RUDDER`.
- [ ] Part 4 `short-pass`: HTTP 428 `captcha`, driver exit 0, `outcome` `"resolved"`, then HTTP 200 with `FULMAR-TILLER`.
- [ ] Step 26: HTTP 200, `status` `"session_expired"`, `content` `""`, `profile` `"e2e-short-pass"`, the message `Stored session for e2e-fake-site (profile=e2e-short-pass) is no longer valid. Re-establish it with the session establish operation, then read again.`, no `FULMAR-TILLER`.
- [ ] Cleanup: no fake site window left for the three profiles.
- [ ] Cleanup: deleted the download Call 6 created by its `download_id`, cleared the fake site session of the three profiles, deleted the tier memory and the three window results, `EXISTS` of the three session keys returns `0`.
- [ ] Cleanup, Part 4: `e2e-ua` and `e2e-short-pass` hold no window, both sessions cleared, both window results deleted, `EXISTS` of both session keys returns `0`.
- [ ] Cleanup: removed `E2E_OUT` and the `VNC_PASSWORD` variable.
- [ ] Ran alone: no other spec opened a NoVNC window, emptied the fake site request log or deleted a `session:e2e-fake-site:*` key during this run.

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

<!-- Record any driver exit 1 with its one-line reason and any 409 novnc_busy retry with its holder_url. -->
