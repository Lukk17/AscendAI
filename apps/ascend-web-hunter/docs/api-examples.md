# API examples

REST and MCP request shapes against a running ascend-web-hunter instance. Swagger UI at
[http://localhost:7021/docs](http://localhost:7021/docs) is the authoritative reference; this doc is the
copy-paste cheat sheet.

Each interactive command is shown twice when bash and PowerShell differ. When the underlying tool is the
same (`docker`, `pip`, `playwright`, `python`), one block covers both shells.

---

### Health and readiness

Liveness.

Bash:

```bash
curl http://localhost:7021/health
```

PowerShell:

```powershell
Invoke-RestMethod -Uri http://localhost:7021/health
```

Readiness (dependency probes).

Bash:

```bash
curl http://localhost:7021/ready
```

PowerShell:

```powershell
Invoke-RestMethod -Uri http://localhost:7021/ready
```

Prometheus metrics.

Bash:

```bash
curl http://localhost:7021/metrics
```

PowerShell:

```powershell
Invoke-RestMethod -Uri http://localhost:7021/metrics
```

---

### Web search (REST)

`GET /api/v1/web/search`.

Bash:

```bash
curl "http://localhost:7021/api/v1/web/search?query=AscendAI&limit=3"
```

PowerShell:

```powershell
Invoke-RestMethod -Uri "http://localhost:7021/api/v1/web/search?query=AscendAI&limit=3"
```

Response is a JSON array of `{title, url, content}` objects.

---

### Web read (REST)

`POST /api/v2/web/read`. The v2 POST endpoint protects complex URL parameters (`&`, `?continue=`, embedded
query strings) from being mangled by the HTTP router.

Plain extraction.

Bash:

```bash
curl -X POST http://localhost:7021/api/v2/web/read -H "Content-Type: application/json" -d '{"url":"https://example.com"}'
```

PowerShell:

```powershell
Invoke-RestMethod -Uri http://localhost:7021/api/v2/web/read -Method Post -ContentType "application/json" -Body '{"url":"https://example.com"}'
```

Extraction with link annotation (returns `content` with inline `[N]` markers plus a numbered link map).

Bash:

```bash
curl -X POST http://localhost:7021/api/v2/web/read -H "Content-Type: application/json" -d '{"url":"https://example.com","include_links":true,"link_filter":"/job-offer/"}'
```

PowerShell:

```powershell
Invoke-RestMethod -Uri http://localhost:7021/api/v2/web/read -Method Post -ContentType "application/json" -Body '{"url":"https://example.com","include_links":true,"link_filter":"/job-offer/"}'
```

Heavy mode (skip cheap tiers, jump straight to Playwright + Crawlee + NoVNC).

Bash:

```bash
curl -X POST http://localhost:7021/api/v2/web/read -H "Content-Type: application/json" -d '{"url":"https://example.com","heavy_mode":true}'
```

PowerShell:

```powershell
Invoke-RestMethod -Uri http://localhost:7021/api/v2/web/read -Method Post -ContentType "application/json" -Body '{"url":"https://example.com","heavy_mode":true}'
```

Structured output. Adds `title`, `author`, `date` and `sitename` next to `content`. Defaults to `text`, and is
rejected with HTTP 400 when combined with `include_links`, because the annotated-links response carries the flat
shape plus a link map.

Bash:

```bash
curl -X POST http://localhost:7021/api/v2/web/read -H "Content-Type: application/json" -d '{"url":"https://example.com","output_format":"structured"}'
```

PowerShell:

```powershell
Invoke-RestMethod -Uri http://localhost:7021/api/v2/web/read -Method Post -ContentType "application/json" -Body '{"url":"https://example.com","output_format":"structured"}'
```

Starting tier. Names where the escalation chain starts: `1-beautifulsoup`, `2-trafilatura`,
`4-playwright_stealth`, `4a-patchright`, `4b-camoufox`, `5-crawlee_adaptive` or `6-novnc`, the same strings a read
returns in `mode`. Escalation continues through the tiers after it. An unknown value is rejected with HTTP 400
(`validation` problem body).

Bash:

```bash
curl -X POST http://localhost:7021/api/v2/web/read -H "Content-Type: application/json" -d '{"url":"https://example.com","tier":"4-playwright_stealth"}'
```

PowerShell:

```powershell
Invoke-RestMethod -Uri http://localhost:7021/api/v2/web/read -Method Post -ContentType "application/json" -Body '{"url":"https://example.com","tier":"4-playwright_stealth"}'
```

An expired session. When a stored login for the target domain and profile no longer validates, the read stops
before any tier runs and answers HTTP 200 with this body. Call `POST /api/v2/web/session/establish` for the same
url and profile, complete the login, then read again.

```json
{
  "url": "https://example.com/feed",
  "content": "",
  "status": "session_expired",
  "profile": "work",
  "message": "Stored session for example.com (profile=work) is no longer valid. Re-establish it with the session establish operation, then read again."
}
```

---

### Session clear (REST)

`POST /api/v2/web/session/clear`. Deletes the stored session for a `url` + optional `profile`, plus any
in-process cached read results for that domain. Idempotent: returns HTTP 200 whether or not a session existed. When
the session store could not delete it, because Redis failed, it answers 503 `storage_unavailable` as a problem body and
purges no cached read. Use this to recover from a poisoned session (stale cookies, a captcha solve that went wrong) without
restarting the service. The clear makes no request to the site, so it runs no address lookup, and a session
stored for a name that no longer resolves is still cleared.

Bash:

```bash
curl -X POST http://localhost:7021/api/v2/web/session/clear -H "Content-Type: application/json" -d '{"url":"https://example.com"}'
```

PowerShell:

```powershell
Invoke-RestMethod -Uri http://localhost:7021/api/v2/web/session/clear -Method Post -ContentType "application/json" -Body '{"url":"https://example.com"}'
```

With a named profile (multi-account sites):

Bash:

```bash
curl -X POST http://localhost:7021/api/v2/web/session/clear -H "Content-Type: application/json" -d '{"url":"https://example.com","profile":"work"}'
```

PowerShell:

```powershell
Invoke-RestMethod -Uri http://localhost:7021/api/v2/web/session/clear -Method Post -ContentType "application/json" -Body '{"url":"https://example.com","profile":"work"}'
```

Response:

```json
{
  "status": "cleared",
  "url": "https://example.com/",
  "existed": true,
  "cleared_cache_entries": 0
}
```

`existed` is `false` when no session was stored for that `url` + `profile`. The call still returns HTTP 200.

---

### Session status (REST)

`POST /api/v2/web/session/status`. Reports whether a saved login exists for a `url` + optional `profile`. A saved
login counts while it holds a cookie, or a localStorage entry or IndexedDB record the site set on its own origin (a
site that keeps its login only in browser storage sets no cookie, and Firebase Authentication keeps it in IndexedDB).
Analytics and consent cookie and localStorage keys, the Firebase databases that hold no login (`firebase-heartbeat-database`,
`firebase-installations-database`, `firebase-messaging-database`, `fcm_token_details_db`, `fcm_vapid_details_db`,
`firebase-app-check-database`, `firebase_remote_config`, `validate-browser-context-for-indexeddb-analytics-module` and
every database whose name starts with `firestore/`), and other sites' origins do not count.
`last_window` tells how the last intervention window for that site and profile ended, or is `null` when none ended
within `SESSION_AUTH_TTL_SECONDS`. Its `outcome` is one of `resolved`, `already_authenticated`, `timeout`,
`rejected`, `browser_closed`, `cancelled` or `unsafe_uri`. When the session store could not be read, because Redis
failed, it answers 503 `storage_unavailable` as a problem body, never `none`, and the `session_status` MCP tool fails
with `storage_unavailable: `.

Bash:

```bash
curl -X POST http://localhost:7021/api/v2/web/session/status -H "Content-Type: application/json" -d '{"url":"https://example.com","profile":"work"}'
```

PowerShell:

```powershell
Invoke-RestMethod -Uri http://localhost:7021/api/v2/web/session/status -Method Post -ContentType "application/json" -Body '{"url":"https://example.com","profile":"work"}'
```

Response:

```json
{
  "url": "https://example.com/",
  "status": "active",
  "auth_ttl_remaining_seconds": 86312.4,
  "last_validated": 1762480000.5,
  "profile": "work",
  "last_window": {
    "flow_id": "9f2c41ab77de",
    "intervention_type": "login",
    "outcome": "already_authenticated",
    "finished_at": 1762480012.1
  }
}
```

The `session_status` MCP tool answers the same fields.

---

### Close an intervention window (REST)

`DELETE /api/v2/session/interventions/{flow_id}`. Closes one open NoVNC window, frees its slot at once and saves
nothing from it. The flow ends with the outcome `cancelled`, which `last_window` of the session status then shows.
A window owned by another container is closed by that container within one `NOVNC_COOKIE_SYNC_POLL_SECONDS`, and it
leaves the listing at once. Answers HTTP 204 with no body, or HTTP 404 with code `flow_not_found` when no open window
has that `flow_id`. Take the `flow_id` from `GET /api/v2/session/interventions` or from a 428 answer.

Bash:

```bash
curl -i -X DELETE http://localhost:7021/api/v2/session/interventions/9f2c41ab77de
```

PowerShell:

```powershell
Invoke-WebRequest -Uri http://localhost:7021/api/v2/session/interventions/9f2c41ab77de -Method Delete
```

Unknown or already finished flow:

```json
{
  "type": "https://ascend.ai/errors/flow-not-found",
  "title": "Not Found",
  "status": 404,
  "detail": "No open intervention window has flow_id 9f2c41ab77de.",
  "instance": "/api/v2/session/interventions/9f2c41ab77de",
  "code": "flow_not_found",
  "traceId": "4bf92f3577b34da6a3ce929d0e0e4736"
}
```

The `session_cancel_intervention` MCP tool takes `flow_id`, answers `{"status": "cancelled", "flow_id": "..."}`,
and fails with a tool error starting `flow_not_found: ` for an unknown flow.

---

### Downloads (REST)

These eight routes exist only while `ASCEND_MODULES` holds `web-download`. Without it every one answers 404. Each
request names its tenant in the `X-Ascend-Tenant` header, and a missing header means the tenant `default`. A
`download_id` is the 64 character lower-case hex SHA-256 of the content. Anything else answers 404 with code
`download_not_found`. Every record carries a fresh `download_url`, presigned for `OBJECT_STORE_S3_PUBLIC_ENDPOINT` and
valid until `link_expires_at`. A download is deleted 24 hours after its last download unless it is kept. Stored
logins serve only the tenant `default`: a download of any other tenant uses no stored session and gets no NoVNC help,
so a wall no automated step passes answers 502 with code `download_failed`.

#### Download a file

`POST /api/v2/web/downloads`. The body holds `url`, and optionally `expected_type` (`pdf`, `image`, `archive`, `text`
or `office`), `file_name` and `profile`. A new file answers HTTP 201 with a `Location` header. A file whose content
the tenant already holds answers HTTP 200 with `deduplicated` true and starts its 24 hours again.

Bash:

```bash
curl -i -X POST http://localhost:7021/api/v2/web/downloads -H "Content-Type: application/json" -H "X-Ascend-Tenant: default" -d '{"url":"https://www.ti.com/lit/ds/symlink/lm317.pdf","expected_type":"pdf"}'
```

PowerShell:

```powershell
Invoke-WebRequest -Uri http://localhost:7021/api/v2/web/downloads -Method Post -ContentType "application/json" -Headers @{"X-Ascend-Tenant"="default"} -Body '{"url":"https://www.ti.com/lit/ds/symlink/lm317.pdf","expected_type":"pdf"}'
```

Answer, HTTP 201 with `Location: /api/v2/web/downloads/9f2c41ab77de5f3c0d1e2a4b6c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708e1`:

```json
{
  "download_id": "9f2c41ab77de5f3c0d1e2a4b6c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708e1",
  "file_name": "lm317.pdf",
  "family": "pdf",
  "content_type": "application/pdf",
  "size_bytes": 1843200,
  "sha256": "9f2c41ab77de5f3c0d1e2a4b6c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708e1",
  "source_url": "https://www.ti.com/lit/ds/symlink/lm317.pdf",
  "source_host": "www.ti.com",
  "first_fetched_at": "2026-11-11T09:12:44Z",
  "last_fetched_at": "2026-11-11T09:12:44Z",
  "fetch_count": 1,
  "fetch_path": "direct",
  "scan": {"status": "skipped"},
  "download_url": "http://localhost:4566/web-hunter-downloads/tenant/default/downloads/9f2c41ab77de5f3c0d1e2a4b6c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708e1/content?X-Amz-Algorithm=AWS4-HMAC-SHA256&...",
  "link_expires_at": "2026-11-12T09:12:44Z",
  "deduplicated": false
}
```

A web page instead of a file, HTTP 422:

```json
{
  "type": "https://ascend.ai/errors/not-a-file",
  "title": "Unprocessable Entity",
  "status": 422,
  "detail": "The address serves a web page, not a file. Read the page with web_read and include_links to find the file link.",
  "instance": "/api/v2/web/downloads",
  "code": "not_a_file",
  "traceId": "4bf92f3577b34da6a3ce929d0e0e4736"
}
```

A site that needs a person answers the same HTTP 428 `human_intervention_required` and HTTP 409 `novnc_busy`
problem bodies as a read (see [Response shapes](#response-shapes)). An expired captured login answers HTTP 409 with
code `session_expired` and the extension members `profile` and `message`. The other refusal codes are
`invalid_file_name` (400), `file_type_not_allowed`, `type_mismatch`, `file_too_large` and `malware_detected` (422),
`download_budget_exceeded` (429, with `Retry-After` for the monthly budget of the tenant or of all tenants), `download_failed` (502), `download_timeout` (504), and
`too_many_downloads`, `scanner_unavailable` and `storage_unavailable` (503, `too_many_downloads` with `Retry-After`).

#### List downloads

`GET /api/v2/web/downloads`, newest first. `limit` is 1 to `DOWNLOAD_LIST_MAX_LIMIT` and defaults to
`DOWNLOAD_LIST_DEFAULT_LIMIT`. Pass the `next_cursor` of one page as `cursor` to read the next. It is `null` on the
last page.

Bash:

```bash
curl "http://localhost:7021/api/v2/web/downloads?limit=20" -H "X-Ascend-Tenant: default"
```

PowerShell:

```powershell
Invoke-RestMethod -Uri "http://localhost:7021/api/v2/web/downloads?limit=20" -Headers @{"X-Ascend-Tenant"="default"}
```

Answer, HTTP 200, each item the record above without `storage`:

```json
{
  "items": [ { "download_id": "...", "file_name": "lm317.pdf", "download_url": "...", "deduplicated": false } ],
  "next_cursor": null
}
```

#### Read one download

`GET /api/v2/web/downloads/{download_id}`. Answers the record with a fresh link and the `storage` member naming its
bucket and key.

Bash:

```bash
curl http://localhost:7021/api/v2/web/downloads/9f2c41ab77de5f3c0d1e2a4b6c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708e1 -H "X-Ascend-Tenant: default"
```

PowerShell:

```powershell
Invoke-RestMethod -Uri http://localhost:7021/api/v2/web/downloads/9f2c41ab77de5f3c0d1e2a4b6c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708e1 -Headers @{"X-Ascend-Tenant"="default"}
```

Answer, HTTP 200, the record above plus:

```json
{
  "storage": {
    "bucket": "web-hunter-downloads",
    "key": "tenant/default/downloads/9f2c41ab77de5f3c0d1e2a4b6c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708e1/content"
  }
}
```

#### Delete one download

`DELETE /api/v2/web/downloads/{download_id}`. Answers HTTP 204 with no body. A kept copy stays.

Bash:

```bash
curl -i -X DELETE http://localhost:7021/api/v2/web/downloads/9f2c41ab77de5f3c0d1e2a4b6c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708e1 -H "X-Ascend-Tenant: default"
```

PowerShell:

```powershell
Invoke-WebRequest -Uri http://localhost:7021/api/v2/web/downloads/9f2c41ab77de5f3c0d1e2a4b6c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708e1 -Method Delete -Headers @{"X-Ascend-Tenant"="default"}
```

#### Keep a download

`POST /api/v2/web/downloads/{download_id}/keep`, with an optional body `{"file_name": "..."}`. Copies the download
into `DOWNLOAD_KEPT_S3_BUCKET`, which has no expiry. The first keep answers HTTP 201 with
`Location: /api/v2/web/downloads/kept/{download_id}`, a repeated keep HTTP 200 with the same record. A keep that
would pass `DOWNLOAD_KEPT_MAX_BYTES` for the tenant answers HTTP 429 `download_budget_exceeded` without `Retry-After`,
because only deleting kept files makes room.

Bash:

```bash
curl -i -X POST http://localhost:7021/api/v2/web/downloads/9f2c41ab77de5f3c0d1e2a4b6c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708e1/keep -H "Content-Type: application/json" -H "X-Ascend-Tenant: default" -d '{"file_name":"lm317-kept.pdf"}'
```

PowerShell:

```powershell
Invoke-WebRequest -Uri http://localhost:7021/api/v2/web/downloads/9f2c41ab77de5f3c0d1e2a4b6c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708e1/keep -Method Post -ContentType "application/json" -Headers @{"X-Ascend-Tenant"="default"} -Body '{"file_name":"lm317-kept.pdf"}'
```

Answer, HTTP 201, the record of the kept file with `kept_at`, its own link into `web-hunter-files`, and no
`deduplicated` member:

```json
{
  "download_id": "9f2c41ab77de5f3c0d1e2a4b6c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708e1",
  "file_name": "lm317-kept.pdf",
  "family": "pdf",
  "kept_at": "2026-11-11T09:15:02Z",
  "download_url": "http://localhost:4566/web-hunter-files/tenant/default/files/9f2c41ab77de5f3c0d1e2a4b6c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708e1/content?X-Amz-Algorithm=AWS4-HMAC-SHA256&...",
  "link_expires_at": "2026-11-12T09:15:02Z"
}
```

#### List kept files

`GET /api/v2/web/downloads/kept`, with the same `limit` and `cursor` as the download list.

Bash:

```bash
curl "http://localhost:7021/api/v2/web/downloads/kept?limit=20" -H "X-Ascend-Tenant: default"
```

PowerShell:

```powershell
Invoke-RestMethod -Uri "http://localhost:7021/api/v2/web/downloads/kept?limit=20" -Headers @{"X-Ascend-Tenant"="default"}
```

Answer, HTTP 200: `{"items": [ ...kept records... ], "next_cursor": null}`.

#### Read one kept file

`GET /api/v2/web/downloads/kept/{download_id}`. Answers the kept record with a fresh link and `storage`.

Bash:

```bash
curl http://localhost:7021/api/v2/web/downloads/kept/9f2c41ab77de5f3c0d1e2a4b6c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708e1 -H "X-Ascend-Tenant: default"
```

PowerShell:

```powershell
Invoke-RestMethod -Uri http://localhost:7021/api/v2/web/downloads/kept/9f2c41ab77de5f3c0d1e2a4b6c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708e1 -Headers @{"X-Ascend-Tenant"="default"}
```

Answer, HTTP 200, the kept record plus `"storage": {"bucket": "web-hunter-files", "key": "tenant/default/files/9f2c41ab77de5f3c0d1e2a4b6c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708e1/content"}`.

#### Delete one kept file

`DELETE /api/v2/web/downloads/kept/{download_id}`. Answers HTTP 204 with no body. The download, if it still
exists, stays.

Bash:

```bash
curl -i -X DELETE http://localhost:7021/api/v2/web/downloads/kept/9f2c41ab77de5f3c0d1e2a4b6c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708e1 -H "X-Ascend-Tenant: default"
```

PowerShell:

```powershell
Invoke-WebRequest -Uri http://localhost:7021/api/v2/web/downloads/kept/9f2c41ab77de5f3c0d1e2a4b6c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708e1 -Method Delete -Headers @{"X-Ascend-Tenant"="default"}
```

#### The same operations over MCP

The tools `web_download_file`, `web_download_list`, `web_download_get`, `web_download_delete`, `web_download_keep`,
`web_download_kept_list`, `web_download_kept_get` and `web_download_kept_delete` take the same fields as the routes
above and answer the same records. They take no tenant argument: the tenant comes from the `ascend.ai/tenant_id` entry
of the request's `_meta`. The delete tools answer `{"status": "deleted", "download_id": "..."}`. A site that needs a
person answers the status objects `human_intervention_required`, `novnc_busy` and `session_expired` that `web_read`
answers, and every other refusal is a tool error starting with its code, for example `not_a_file: `.

Bash:

```bash
curl -X POST http://localhost:7021/mcp -H "Content-Type: application/json" -d '{"jsonrpc":"2.0","method":"tools/call","params":{"name":"web_download_file","arguments":{"url":"https://www.ti.com/lit/ds/symlink/lm317.pdf","expected_type":"pdf"}},"id":4}'
```

PowerShell:

```powershell
Invoke-RestMethod -Uri http://localhost:7021/mcp -Method Post -ContentType "application/json" -Body '{"jsonrpc":"2.0","method":"tools/call","params":{"name":"web_download_file","arguments":{"url":"https://www.ti.com/lit/ds/symlink/lm317.pdf","expected_type":"pdf"}},"id":4}'
```

---

### MCP tools over HTTP

The MCP server accepts JSON-RPC `tools/call` requests on `/mcp`.

`web_search`.

Bash:

```bash
curl -X POST http://localhost:7021/mcp -H "Content-Type: application/json" -d '{"jsonrpc":"2.0","method":"tools/call","params":{"name":"web_search","arguments":{"query":"AscendAI","limit":1}},"id":1}'
```

PowerShell:

```powershell
Invoke-RestMethod -Uri http://localhost:7021/mcp -Method Post -ContentType "application/json" -Body '{"jsonrpc":"2.0","method":"tools/call","params":{"name":"web_search","arguments":{"query":"AscendAI","limit":1}},"id":1}'
```

`web_read`.

Bash:

```bash
curl -X POST http://localhost:7021/mcp -H "Content-Type: application/json" -d '{"jsonrpc":"2.0","method":"tools/call","params":{"name":"web_read","arguments":{"url":"https://example.com"}},"id":2}'
```

PowerShell:

```powershell
Invoke-RestMethod -Uri http://localhost:7021/mcp -Method Post -ContentType "application/json" -Body '{"jsonrpc":"2.0","method":"tools/call","params":{"name":"web_read","arguments":{"url":"https://example.com"}},"id":2}'
```

`session_clear`. Same contract as the REST endpoint above: idempotent, `existed` tells the caller whether a session
was actually removed. When Redis failed and nothing was deleted, the tool fails with a text that starts with
`storage_unavailable: `.

Bash:

```bash
curl -X POST http://localhost:7021/mcp -H "Content-Type: application/json" -d '{"jsonrpc":"2.0","method":"tools/call","params":{"name":"session_clear","arguments":{"url":"https://example.com"}},"id":3}'
```

PowerShell:

```powershell
Invoke-RestMethod -Uri http://localhost:7021/mcp -Method Post -ContentType "application/json" -Body '{"jsonrpc":"2.0","method":"tools/call","params":{"name":"session_clear","arguments":{"url":"https://example.com"}},"id":3}'
```

---

### Response shapes

Successful extraction:

```json
{
  "url": "https://example.com",
  "content": "Page text...",
  "status": "success",
  "mode": "1-beautifulsoup"
}
```

All tiers failed:

```json
{
  "url": "https://example.com",
  "content": "",
  "status": "error",
  "reason": "all_tiers_failed",
  "error": "All extraction methods failed for https://example.com"
}
```

Wall-clock budget hit before any tier resolved:

```json
{
  "reason": "budget_exhausted"
}
```

A document address refused for its size (above `DOCUMENT_MAX_BYTES`). No HTML tier and no human tier runs:

```json
{
  "url": "https://example.com/big.pdf",
  "content": "",
  "status": "error",
  "reason": "routing_error",
  "route": "pdf",
  "routing_error": "file_too_large"
}
```

A PDF that could not be converted, for example because `DOCLING_SERVE_URL` is empty. No human tier runs:

```json
{
  "url": "https://arxiv.org/pdf/2301.00001",
  "content": "",
  "status": "error",
  "reason": "all_tiers_failed",
  "error": "All extraction methods failed for https://arxiv.org/pdf/2301.00001",
  "route": "pdf",
  "routing_error": "route_disabled"
}
```

Human intervention required (HTTP 428 problem body on REST, structured result on MCP):

```json
{
  "type": "https://ascend.ai/errors/human-intervention-required",
  "title": "Precondition Required",
  "status": 428,
  "code": "human_intervention_required",
  "detail": "Manual Captcha resolution required. Please visit: https://abc123.ngrok.app/vnc.html?autoconnect=true&v=0.0.16",
  "instance": "/api/v2/web/read",
  "traceId": "4bf92f3577b34da6a3ce929d0e0e4736",
  "intervention_type": "captcha",
  "vnc_url": "https://abc123.ngrok.app/vnc.html?autoconnect=true&v=0.0.16"
}
```

Agents should surface the `vnc_url` to the user, wait for them to confirm the challenge is solved, then re-call
`web_read` with the same URL. The cached Redis session lets the second call succeed without re-triggering
NoVNC.

An address whose host has no form a browser reaches, such as `https://foo.123/` or `https://%65vil.example/`,
is refused before any lookup. The code depends on the type of the field. A field typed as a URL (the `url` of
the REST read and session routes and every crawl seed, on both surfaces) answers `400` with code `validation`,
because the URL type refuses the host itself. A URL type reads `%65vil.example` as `evil.example`, as a browser
does, and the guard then judges that name. A plain string field (the `url` of a download and of the MCP read
and session tools) answers `400` with code `unsafe_uri`, on MCP a tool error starting `unsafe_uri: `. A client
treats both codes as "fix the address".
