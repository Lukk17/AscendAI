# Downloads: run tasks template

Spec: [../23-downloads-test.md](../23-downloads-test.md)

Copy this file to `../runs/<UTC-timestamp>_23-downloads-tasks.md` before starting a run. For a repeated run of the same spec in the same sweep, which shares the sweep's timestamp, add `-rerun<N>` before `.md` (`-rerun2` for the second run, `-rerun3` for the third). Tick boxes as you go. Add anything you did beyond the spec under Additional tasks I did.

## Tasks

### Prerequisites

- [ ] Bruno CLI present (`bru --version` returns a version)
- [ ] ascend-web-hunter `/health` returns HTTP 200 with `status` `ok`, `service` `ascend-web-hunter` and a non-empty `version`
- [ ] Downloads on: `GET /api/v2/web/downloads` as `e2e-dl-a` answers 200
- [ ] Fake site reachable: `curl -fsS http://127.0.0.1:7031/__requests` returns a request list
- [ ] `GET /api/v2/session/interventions` reports `active_flows` 0
- [ ] `OBJECT_STORE_S3_PUBLIC_ENDPOINT` in the runner's shell holds the value the root `.env` sets, or is unset so every object store command uses `http://localhost:4566`

### Reset state

- [ ] `POST http://127.0.0.1:7031/__reset` returned `{"reset":true}`
- [ ] Deleted every download and kept file of `e2e-dl-a` and `e2e-dl-b` through the REST deletes. All four lists hold no item
- [ ] Deleted every Redis key matching `download_budget:e2e-dl-*`. The scan returns nothing
- [ ] `POST /api/v2/web/session/clear` for `http://e2e-fake-site:7031/` and the profile `default` returned `status` `"cleared"`
- [ ] Deleted `tier_memory:e2e-fake-site` and `novnc_window_result:e2e-fake-site:default`
- [ ] Recorded `stored_before` from `/metrics`

### Run

- [ ] Passed `--env-var dlDownloadId=2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241` on every `bru run` the spec gives it to
- [ ] Step 1: sent `1-store-canary-pdf.yml`, listed `tenant/e2e-dl-a/downloads/` in `web-hunter-downloads`, read the budget key and the counter
- [ ] Step 2: sent `2-read-the-link.yml` and opened `download_url` with `curl`
- [ ] Step 3: sent `3a-same-pdf-again.yml` and `3b-same-bytes-second-address.yml`, read the budget key
- [ ] Step 4: sent `4a-get-as-other-tenant.yml`, then `4b-same-pdf-other-tenant.yml`
- [ ] Step 5: sent `5-redirect-to-blocked-name.yml` and read the request log
- [ ] Step 6: sent `6-walled-file.yml` as the tenant `default`, closed the window by its `flow_id` and waited for `active_flows` 0
- [ ] Step 6b: sent `6b-walled-file-other-tenant.yml` as `e2e-dl-a` and read `GET /api/v2/session/interventions`
- [ ] Step 7: sent `7a-keep.yml`, `7b-keep-again.yml`, `7c-kept-list.yml` and `7d-kept-get.yml`, listed both buckets and opened the kept link
- [ ] Step 8: sent `8-kept-delete.yml` twice and opened the kept link of step 7 again

### Expected

- [ ] Item 1: 201 with `Location`, `family` `pdf`, fixture `sha256` and `size_bytes`, `fetch_path` `direct`, `scan.status` `skipped`. Listing holds `content` and `meta.json`. Budget key equals `size_bytes`. Counter is `stored_before` plus 1
- [ ] Item 2: `X-Amz-Expires` at most 86400, `link_expires_at` at most 24 hours ahead. Link answers 200 with `attachment` and the `file_name`, the public endpoint's host, and the fixture's SHA-256
- [ ] Item 3: both 200, same `download_id`, `deduplicated` true, later `last_fetched_at`. Budget key unchanged
- [ ] Item 4: get as `e2e-dl-b` 404 `download_not_found`, then 201 with `deduplicated` false
- [ ] Item 5: 400 `unsafe_uri`. Request log holds no `/article`
- [ ] Item 6: 428 `human_intervention_required` with a non-empty `vnc_url` for `default`. `active_flows` back to 0. 6b: 502 `download_failed` with the detail naming human help for the tenant `default` only, no `vnc_url`, `active_flows` still 0
- [ ] Item 7: keep 201 with `Location` and `kept_at`, keep again 200. Kept list holds the id. `web-hunter-files` holds the kept file, `web-hunter-downloads` holds nothing under `files/`. Kept link answers the fixture's SHA-256
- [ ] Item 8: both kept deletes 204. Kept link answers 404
- [ ] Every refusal passed the problem body check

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
