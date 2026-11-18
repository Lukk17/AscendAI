# Downloads: fake-site file download e2e test

## What this verifies

File downloads (ADR-020) against the fake site under its allowed name `e2e-fake-site` (design D12 of `add-web-search-scraping-e2e`, owner answer 67.3 of 2026-10-04), using the fixtures of `e2e/fake-site/files/`. Tenants `e2e-dl-a` and `e2e-dl-b`. The service runs with `web-download` in `COMPOSE_PROFILES`, so `ASCEND_MODULES` holds it, and with `DOWNLOAD_SCAN_MODE=off`.

1. `/files/canary.pdf` for `e2e-dl-a` answers 201 with a `Location` header, `family` `pdf`, `size_bytes` and `sha256` equal to the fixture's, `fetch_path` `direct` and `scan.status` `skipped`. The object store holds `tenant/e2e-dl-a/downloads/<sha256>/` in `DOWNLOAD_S3_BUCKET` (`web-hunter-downloads`), the budget key of the month equals the file size, and `/metrics` shows `ascendwebhunter_downloads_total{fetch_path="direct",outcome="stored"}` one higher.
2. The `download_url`, opened with `curl`, answers the bytes with that SHA-256, `Content-Disposition` `attachment` with the record's `file_name`, a host equal to the host of `OBJECT_STORE_S3_PUBLIC_ENDPOINT` and an `X-Amz-Expires` of at most 86400, and `link_expires_at` is at most 24 hours after the call.
3. The same PDF again, and the same bytes from a second fake site address (`/files/canary.pdf?mirror=2`), each answer 200 with the same `download_id`, `deduplicated` true and a later `last_fetched_at`, and the budget key is unchanged.
4. A get of the `e2e-dl-a` id as `e2e-dl-b` answers 404 `download_not_found`, and then the same PDF for `e2e-dl-b` answers 201 with `deduplicated` false. The get runs first, because the id is the content hash, so once `e2e-dl-b` holds the same file the same id names its own record.
5. `/redirect-blocked`, a fake site address under the allowed name that redirects to `/article` under the blocked name `e2e-fake-site-blocked`, answers 400 `unsafe_uri`, and the request log shows no request to `/article`.
6. `/walled-file.pdf`, which answers the captcha wall page where a file was asked for, answers 428 with `code` `human_intervention_required` and a non-empty `vnc_url` for the tenant `default`, the only tenant that gets human help until `add-tenant-isolation` (design D8 of `add-file-download`, owner decision 99 of 2026-11-16). Cleanup closes the window and waits until `GET /api/v2/session/interventions` reports `active_flows` 0. Then the same file for `e2e-dl-a` answers 502 `download_failed` with the detail "The download failed: no automated step got past the site's wall, and human help serves only the tenant default." and opens no window, so `active_flows` stays 0.
7. A keep of the PDF answers 201 and a second keep 200, the kept list holds it, the object store holds `tenant/e2e-dl-a/files/<sha256>/` in `DOWNLOAD_KEPT_S3_BUCKET` (`web-hunter-files`) and nothing under `files/` in `DOWNLOAD_S3_BUCKET`, and the kept link answers the same bytes.
8. A kept delete answers 204 twice, and the kept link signed in step 7 then answers 404 from the object store.

Every refusal passes the problem body check: `application/problem+json`, `type` `https://ascend.ai/errors/<code with hyphens>`, `code`, `status`, a non-empty `detail` and `instance`, and a 32 character hex `traceId`. Owner decision 91.3 of 2026-10-08 removed the steps for sniffing refusals, `not_a_file`, the size limit, paging, the budget refusal and the expire call, because unit tests prove them. Every assertion is an HTTP status, a response body, an object store listing, a Redis key, `/metrics` or the fake site request log, never a log line.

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

Check downloads are on. The list answers 200 only while `ASCEND_MODULES` holds `web-download`, otherwise 404.

```bash
curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:7021/api/v2/web/downloads -H "X-Ascend-Tenant: e2e-dl-a"
```

Expect `200`.

Check the fake site is reachable from the host.

```bash
curl -fsS http://127.0.0.1:7031/__requests
```

Expect a request list.

Check no NoVNC window is open, because step 6 opens one.

```bash
curl -fsS http://127.0.0.1:7021/api/v2/session/interventions
```

Expect `active_flows` 0.

The object store commands below use `OBJECT_STORE_S3_PUBLIC_ENDPOINT` from the runner's shell, `http://localhost:4566` when it is unset.

## Reset state

Empty the fake site request log.

```bash
curl -fsS -X POST http://127.0.0.1:7031/__reset
```

Expect `{"reset":true}`.

Delete every download and kept file of both tenants through the REST deletes. Bash:

```bash
for t in e2e-dl-a e2e-dl-b; do for area in "" "/kept"; do curl -fsS "http://127.0.0.1:7021/api/v2/web/downloads${area}?limit=100" -H "X-Ascend-Tenant: ${t}" | python3 -c "import json,sys; [print(i['download_id']) for i in json.load(sys.stdin)['items']]" | while read -r id; do curl -fsS -X DELETE "http://127.0.0.1:7021/api/v2/web/downloads${area}/${id}" -H "X-Ascend-Tenant: ${t}"; done; done; done
```

PowerShell:

```powershell
foreach ($t in "e2e-dl-a", "e2e-dl-b") { foreach ($area in "", "/kept") { (Invoke-RestMethod "http://127.0.0.1:7021/api/v2/web/downloads$area`?limit=100" -Headers @{"X-Ascend-Tenant"=$t}).items | ForEach-Object { Invoke-WebRequest -Method Delete "http://127.0.0.1:7021/api/v2/web/downloads$area/$($_.download_id)" -Headers @{"X-Ascend-Tenant"=$t} | Out-Null } } }
```

Delete the budget keys of both tenants.

```bash
docker exec redis redis-cli --scan --pattern "download_budget:e2e-dl-*" | xargs -r docker exec -i redis redis-cli DEL
```

Expect the count of deleted keys, or nothing when no key matched. Confirm both lists are empty and no budget key is left.

```bash
docker exec redis redis-cli --scan --pattern "download_budget:e2e-dl-*"
```

Expect nothing.

A remembered automated browser tier for the fake site makes a download skip the direct step, so step 1 would not answer `fetch_path` `direct`, and a stored login for the site goes through the session gate. Clear the stored session of the fake site. The command is identical in PowerShell and Unix shells.

```bash
curl -fsS -X POST http://127.0.0.1:7021/api/v2/web/session/clear -H "Content-Type: application/json" -d '{"url":"http://e2e-fake-site:7031/","profile":"default"}'
```

Expect HTTP 200 with `status` `"cleared"`. Then delete the remembered tier and the window result of an earlier run. Step 6 runs as the tenant `default` with the profile `default`, so these three keys are also everything its download of the walled file can leave behind: the session a browser tier saves, the tier memory and the `cancelled` window result its closed window writes. It stores no file and no budget for `default`, and the prerequisite check above proves no window is still open.

```bash
docker exec redis redis-cli DEL "tier_memory:e2e-fake-site" "novnc_window_result:e2e-fake-site:default"
```

Expect `0`, `1` or `2`, the number of keys removed.

Read the downloads counter before the run and record it as `stored_before` (0 when the line is missing).

```bash
curl -fsS http://127.0.0.1:7021/metrics | grep 'ascendwebhunter_downloads_total{fetch_path="direct",outcome="stored"}'
```

## Run

Move into the Bruno collection root first, from the repository root.

```bash
cd docs/api/request/AscendAI
```

Every request that reads the download id gets it with `--env-var dlDownloadId=2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241`, the SHA-256 of `e2e/fake-site/files/canary.pdf`, because the id is the content hash and each `bru run` is its own process, so a value one request sets does not reach the next. The shared environment file leaves `dlDownloadId` empty, and each such request fails at once when the value is missing. The `bru run` commands are identical in PowerShell and Unix shells.

Step 1 - store the canary PDF for `e2e-dl-a`.

```bash
bru run "web-hunter/testing/downloads/1-store-canary-pdf.yml" --env ascend-local --env-var dlDownloadId=2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241
```

List the tenant prefix in the download bucket, read the budget key of the month in Europe/Warsaw, and read the counter again.

```bash
curl -fsS "${OBJECT_STORE_S3_PUBLIC_ENDPOINT:-http://localhost:4566}/web-hunter-downloads?list-type=2&prefix=tenant/e2e-dl-a/downloads/"
```

```bash
docker exec redis redis-cli GET "download_budget:e2e-dl-a:$(TZ=Europe/Warsaw date +%Y-%m)"
```

```bash
curl -fsS http://127.0.0.1:7021/metrics | grep 'ascendwebhunter_downloads_total{fetch_path="direct",outcome="stored"}'
```

Step 2 - read the record and open its link with `curl`.

```bash
bru run "web-hunter/testing/downloads/2-read-the-link.yml" --env ascend-local --env-var dlDownloadId=2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241
```

```bash
url=$(curl -fsS "http://127.0.0.1:7021/api/v2/web/downloads/2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241" -H "X-Ascend-Tenant: e2e-dl-a" | python3 -c "import json,sys; print(json.load(sys.stdin)['download_url'])"); curl -fsS -D /dev/stderr "$url" | sha256sum
```

Step 3 - the same PDF again, then the same bytes from a second address.

```bash
bru run "web-hunter/testing/downloads/3a-same-pdf-again.yml" --env ascend-local --env-var dlDownloadId=2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241
```

```bash
bru run "web-hunter/testing/downloads/3b-same-bytes-second-address.yml" --env ascend-local --env-var dlDownloadId=2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241
```

```bash
docker exec redis redis-cli GET "download_budget:e2e-dl-a:$(TZ=Europe/Warsaw date +%Y-%m)"
```

Step 4 - the cross-tenant get, then the same PDF for `e2e-dl-b`.

```bash
bru run "web-hunter/testing/downloads/4a-get-as-other-tenant.yml" --env ascend-local --env-var dlDownloadId=2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241
```

```bash
bru run "web-hunter/testing/downloads/4b-same-pdf-other-tenant.yml" --env ascend-local --env-var dlDownloadId=2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241
```

Step 5 - the redirect to the blocked name, then the request log.

```bash
bru run "web-hunter/testing/downloads/5-redirect-to-blocked-name.yml" --env ascend-local
```

```bash
curl -fsS http://127.0.0.1:7031/__requests
```

Step 6 - the walled file as the tenant `default`. Record the `flow_id` of the 428 answer, close the window and wait for the slot.

```bash
bru run "web-hunter/testing/downloads/6-walled-file.yml" --env ascend-local
```

```bash
curl -fsS -X DELETE "http://127.0.0.1:7021/api/v2/session/interventions/<flow_id from step 6>"
```

```bash
until curl -fsS http://127.0.0.1:7021/api/v2/session/interventions | python3 -c "import json,sys; sys.exit(0 if json.load(sys.stdin)['active_flows'] == 0 else 1)"; do sleep 2; done
```

Step 6b - the same walled file as `e2e-dl-a`, then read the open windows.

```bash
bru run "web-hunter/testing/downloads/6b-walled-file-other-tenant.yml" --env ascend-local
```

```bash
curl -fsS http://127.0.0.1:7021/api/v2/session/interventions
```

Step 7 - keep, keep again, list and read the kept file, then check both buckets and the kept link.

```bash
bru run "web-hunter/testing/downloads/7a-keep.yml" --env ascend-local --env-var dlDownloadId=2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241
```

```bash
bru run "web-hunter/testing/downloads/7b-keep-again.yml" --env ascend-local --env-var dlDownloadId=2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241
```

```bash
bru run "web-hunter/testing/downloads/7c-kept-list.yml" --env ascend-local --env-var dlDownloadId=2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241
```

```bash
bru run "web-hunter/testing/downloads/7d-kept-get.yml" --env ascend-local --env-var dlDownloadId=2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241
```

```bash
curl -fsS "${OBJECT_STORE_S3_PUBLIC_ENDPOINT:-http://localhost:4566}/web-hunter-files?list-type=2&prefix=tenant/e2e-dl-a/files/"
```

```bash
curl -fsS "${OBJECT_STORE_S3_PUBLIC_ENDPOINT:-http://localhost:4566}/web-hunter-downloads?list-type=2&prefix=tenant/e2e-dl-a/files/"
```

```bash
kept_url=$(curl -fsS "http://127.0.0.1:7021/api/v2/web/downloads/kept/2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241" -H "X-Ascend-Tenant: e2e-dl-a" | python3 -c "import json,sys; print(json.load(sys.stdin)['download_url'])"); curl -fsS "$kept_url" | sha256sum
```

Step 8 - delete the kept file twice, then open the kept link of step 7 again.

```bash
bru run "web-hunter/testing/downloads/8-kept-delete.yml" --env ascend-local --env-var dlDownloadId=2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241
```

```bash
bru run "web-hunter/testing/downloads/8-kept-delete.yml" --env ascend-local --env-var dlDownloadId=2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241
```

```bash
curl -s -o /dev/null -w "%{http_code}" "$kept_url"
```

## Expected

1. Step 1: 201, `Location` `/api/v2/web/downloads/2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241`, `family` `pdf`, `sha256` and `download_id` `2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241`, `size_bytes` equal to the size of `e2e/fake-site/files/canary.pdf`, `fetch_path` `direct`, `scan.status` `skipped`, `deduplicated` false. The listing holds `content` and `meta.json` under `tenant/e2e-dl-a/downloads/<sha256>/`. The budget key equals `size_bytes`. The counter is `stored_before` plus 1.
2. Step 2: 200, `X-Amz-Expires` at most 86400, `link_expires_at` at most 24 hours ahead, `storage.key` `tenant/e2e-dl-a/downloads/<sha256>/content`. The link answers 200, its `Content-Disposition` holds `attachment` and the record's `file_name`, its host and port equal those of `OBJECT_STORE_S3_PUBLIC_ENDPOINT`, and the bytes hash to the fixture's SHA-256.
3. Step 3: both calls 200 with the same `download_id`, `deduplicated` true and a `last_fetched_at` later than `first_fetched_at`. The budget key is unchanged from step 1.
4. Step 4: the get answers a 404 problem body with code `download_not_found`. The download for `e2e-dl-b` answers 201 with `deduplicated` false.
5. Step 5: a 400 problem body with code `unsafe_uri`. The request log holds `/redirect-blocked` and no entry with path `/article`.
6. Step 6: a 428 problem body with code `human_intervention_required` and a non-empty `vnc_url` for the tenant `default`. After the close, `active_flows` reads 0. Step 6b: a 502 problem body with code `download_failed`, the detail "The download failed: no automated step got past the site's wall, and human help serves only the tenant default." and no `vnc_url`, and `active_flows` still reads 0.
7. Step 7: the first keep 201 with `Location` `/api/v2/web/downloads/kept/<sha256>` and a `kept_at`, the second 200 with the same id, the kept list holds the id, `storage.key` reads `tenant/e2e-dl-a/files/<sha256>/content`. The `web-hunter-files` listing holds `content` and `meta.json` under `tenant/e2e-dl-a/files/<sha256>/`, the `web-hunter-downloads` listing under `files/` holds no `<Key>`, and the kept link answers the fixture's SHA-256.
8. Step 8: both deletes 204. The kept link answers 404.

PASS when every item holds. FAIL otherwise, naming the first item that did not.

## Fixtures

`/files/canary.pdf` (SHA-256 `2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241`), `/redirect-blocked` and `/walled-file.pdf` from [fixtures/README.md](../fixtures/README.md).

## Concurrency

Mutates the two tenants' downloads, kept files and budget keys, the session, tier memory and window result keys of `e2e-fake-site` with the profile `default`, and the fake site request log. Step 6 runs as the tenant `default`, so it reads and may write the stored session of `e2e-fake-site` with the profile `default`, and it opens a NoVNC flow, so the spec does not run beside [20-concurrent-interventions-test.md](20-concurrent-interventions-test.md) or [21-platform-contract-test.md](21-platform-contract-test.md), which expects `active_flows` 0. Its reset empties the fake site request log and step 5 asserts on it, so not beside 13, 14, 15, 16 or 18, which empty or assert on the same log. Its reset deletes `tier_memory:e2e-fake-site` and `session:e2e-fake-site:default`, so not beside 11, 13, 18 or 19, which write or assert on those keys.

- Serial: false
