# Fake login with save, reuse and revoke: run tasks template

Spec: [../24-fake-login-capture-test.md](../24-fake-login-capture-test.md)

Copy this file to `../runs/<UTC-timestamp>_24-fake-login-capture-tasks.md` before starting a run. For a repeated run of the same spec in the same sweep, which shares the sweep's timestamp, add `-rerun<N>` before `.md` (`-rerun2` for the second run, `-rerun3` for the third). Tick boxes as you
go. Record any driver exit 1 with its one-line reason and any 409 retry under Additional tasks I did. Never write a
password or a cookie value into this record, only cookie names and counts.

## Tasks

### Prerequisites

- [ ] `bru --version` returns a version string.
- [ ] `curl -fsS http://127.0.0.1:7021/health` returns HTTP 200 with `status` `ok`, `service` `ascend-web-hunter` and a non-empty `version`.
- [ ] `docker exec redis redis-cli PING` returns `PONG`.
- [ ] `docker compose ps -q ascend-web-hunter` prints one line. On the scraping project alone, run `docker compose -f compose.ascend-web-hunter.yaml ps -q ascend-web-hunter` instead.
- [ ] `docker compose exec -T ascend-web-hunter hostname` printed `<host>`, recorded. On the scraping project alone, add `-f compose.ascend-web-hunter.yaml` right after `docker compose`.
- [ ] `READ_CACHE_TTL_SECONDS` read, `<ttl>` recorded (300 when nothing was printed). On the scraping project alone, add `-f compose.ascend-web-hunter.yaml` right after `docker compose` in the command that reads it.
- [ ] VNC password check printed `set` or `unset`, recorded. On `set`, `VNC_PASSWORD` was given to the driver shell without printing it. On the scraping project alone, add `-f compose.ascend-web-hunter.yaml` right after `docker compose` in the command that checks it.
- [ ] `E2E_REPO` recorded, and the driver `--help` printed its usage text.
- [ ] Fake site reachable: `curl -fsS http://127.0.0.1:7031/__requests` returns a request list.
- [ ] `E2E_OUT` created as a new private directory.

### Reset state

- [ ] Closed every fake site window of the profile `default` (one `204` line per window, or no line).
- [ ] `POST /api/v2/web/session/clear` for `http://e2e-fake-site:7031/` and `default` returned `status` `"cleared"`.
- [ ] Deleted `tier_memory:e2e-fake-site` and `novnc_window_result:e2e-fake-site:default`.
- [ ] `POST /__revoke` on the fake site returned `{"revoked": true}`.

### Run

- [ ] Step 1: `login-feed-blocked.yml` ran with the reporter file `login-blocked.json`.
- [ ] Step 2: printed the answer, recorded `<first-flow-id>` and `<window>`.
- [ ] Step 3: ran the driver `login` with `--window <window>` and the fixture `login.json`.
- [ ] Step 4: polled the session status until `last_window` carried `<first-flow-id>`.
- [ ] Step 5: printed the fake site listing.
- [ ] Step 6: printed the cookie names of `session:e2e-fake-site:default`.
- [ ] Step 7: `login-feed-solved.yml` ran, the answer time recorded.
- [ ] Step 8: `POST /__revoke` on the fake site.
- [ ] Step 9: waited `<ttl>` plus 10 seconds after step 7.
- [ ] Step 10: `login-feed-blocked.yml` ran with the reporter file `login-revoked.json`, recorded `<second-flow-id>`.
- [ ] Step 11: closed `<second-flow-id>` with `DELETE /api/v2/session/interventions/<second-flow-id>`.
- [ ] Step 12: polled the session status until `last_window` carried `<second-flow-id>`, then printed the listing.

### Expected

- [ ] Step 1: Bruno reports every test passed.
- [ ] Step 2: `428 login <first-flow-id>` and four whole numbers.
- [ ] Step 3: the driver printed `novnc_driver: the wall is gone` and exited 0.
- [ ] Step 4: `status` `"active"`, `last_window` with `<first-flow-id>`, `intervention_type` `"login"`, `outcome` `"resolved"` and a numeric `finished_at`.
- [ ] Step 5: no line carries `<first-flow-id>`.
- [ ] Step 6: `True 6-novnc <count> <names>`, the names hold `e2e_session`.
- [ ] Step 7: HTTP 200, `status` `"success"`, the content holds `WREN-HARBOUR`.
- [ ] Step 8: `{"revoked": true}`.
- [ ] Step 10: `428 login <second-flow-id>`, a `flow_id` different from `<first-flow-id>`.
- [ ] Step 11: `204`.
- [ ] Step 12: `last_window` with `<second-flow-id>`, `intervention_type` `"login"` and `outcome` `"cancelled"`. The listing holds no line with `<second-flow-id>`.
- [ ] Cleanup: no fake site window left for `default`, the session cleared, the tier memory and the window result deleted, `/__revoke` called, `EXISTS` of `session:e2e-fake-site:default` returns `0`.
- [ ] Cleanup: removed `E2E_OUT` and the `VNC_PASSWORD` variable.
- [ ] Ran alone: no other spec opened a NoVNC window, emptied the fake site request log or touched a `session:e2e-fake-site:*` key during this run.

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
