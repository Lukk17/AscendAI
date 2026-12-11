# web-search-download-storage Specification

## Purpose

Keeps downloaded files in object storage per tenant, found again by their content hash, hands the owner time-limited links to them, deletes temporary downloads on time, and keeps a file for longer when asked, with operations to get, list and delete what was stored.

## Requirements

### Requirement: Objects under the tenant prefix

Every downloaded file SHALL be stored in the bucket `DOWNLOAD_S3_BUCKET`, never in the `knowledge-base` bucket, under `tenant/<tenantId>/downloads/<sha256>/`, as the content and a metadata record of the download record without its link fields. The metadata record SHALL be written only after the content is stored. The bucket SHALL be created at startup when it is missing, and a bucket another instance created first SHALL NOT be an error.

#### Scenario: Keys carry the tenant

- WHEN a caller of tenant `acme` stores a file whose SHA-256 is `h`
- THEN the content and its metadata record are stored under `tenant/acme/downloads/h/`

### Requirement: Tenant from the trusted caller only

The tenant of an operation SHALL come from the MCP request metadata key `ascend.ai/tenant_id` or the REST header `X-Ascend-Tenant`, and SHALL be the fixed tenant `default` when neither names one, by the one tenant resolution the crawl jobs use. No setting SHALL change that default and no tool argument SHALL name a tenant. A tenant outside `[a-z0-9-]{1,64}` SHALL be refused with code `invalid_tenant` (HTTP 400).

#### Scenario: Invalid tenant refused

- WHEN a REST call sends `X-Ascend-Tenant: ../acme`
- THEN the answer is `invalid_tenant` and nothing is read or written

#### Scenario: No tenant named

- WHEN a call names no tenant
- THEN the operation acts on tenant `default`

### Requirement: Deduplication inside one tenant

Before storing a file the service SHALL look for a record with the same SHA-256 under the caller's tenant only. When one exists, the content SHALL NOT be uploaded again, the record's last fetch time, fetch count and place in the newest first list SHALL be updated, and the answer SHALL be that record with `deduplicated` true.

#### Scenario: Same file in two tenants

- WHEN tenant `acme` and tenant `globex` each download the same file
- THEN each tenant gets its own stored copy and neither answer is marked `deduplicated`

### Requirement: Links signed for the public address

Every answer that returns a record SHALL carry a fresh presigned `GET` link to the content, valid for `DOWNLOAD_LINK_TTL_SECONDS` (at most 86400, refused at startup above it), signed for `OBJECT_STORE_S3_PUBLIC_ENDPOINT` by a client that only signs, and asking the browser to save the file as an attachment under the record's `file_name` with the record's content type.

#### Scenario: Link saves under the right name

- WHEN the owner opens the `download_url` of a record named `LM317-datasheet.pdf`
- THEN the browser receives the file with `Content-Disposition` `attachment` and that file name

#### Scenario: Link host is the public address

- WHEN `OBJECT_STORE_S3_ENDPOINT` is `http://host.docker.internal:4566` and `OBJECT_STORE_S3_PUBLIC_ENDPOINT` is `http://localhost:4566`
- THEN the host of every `download_url` is `localhost:4566`

#### Scenario: Link expires

- WHEN `DOWNLOAD_LINK_TTL_SECONDS` has passed since the link was signed
- THEN the object store refuses the link

### Requirement: Public address required while downloads are on

With `web-download` in `ASCEND_MODULES` and `OBJECT_STORE_S3_PUBLIC_ENDPOINT` empty, ascend-web-hunter SHALL refuse to start with a message naming the setting. The setting SHALL be documented as the address ascend-ocr signs its result addresses with and download links are signed for.

#### Scenario: Standalone bundle without a public address

- WHEN the standalone bundle starts with downloads on and `OBJECT_STORE_S3_PUBLIC_ENDPOINT` unset
- THEN ascend-web-hunter does not start and its log names `OBJECT_STORE_S3_PUBLIC_ENDPOINT`

### Requirement: Get a download

ascend-web-hunter SHALL expose `web_download_get` on MCP and `GET /api/v2/web/downloads/{download_id}` on REST, acting only on the caller's tenant. Get SHALL return the record with a fresh link, or code `download_not_found` (HTTP 404) for an unknown id, an id of another tenant, or an id that is not 64 lower case hexadecimal characters.

#### Scenario: Another tenant's id is not found

- WHEN a caller of tenant `globex` gets a `download_id` stored only under tenant `acme`
- THEN the answer is `download_not_found`

### Requirement: List downloads

ascend-web-hunter SHALL expose `web_download_list` on MCP and `GET /api/v2/web/downloads` on REST, acting only on the caller's tenant. List SHALL return records newest first by last fetch time, at most `limit` per page, from 1 to `DOWNLOAD_LIST_MAX_LIMIT` (default 100), `DOWNLOAD_LIST_DEFAULT_LIMIT` (default 20) when the call names none, with an opaque cursor for the next page.

#### Scenario: Newest first

- WHEN a tenant has three downloads fetched at different times
- THEN the list returns them with the most recently fetched first

### Requirement: Delete a download

ascend-web-hunter SHALL expose `web_download_delete` on MCP and `DELETE /api/v2/web/downloads/{download_id}` on REST, acting only on the caller's tenant. Delete SHALL remove the content, the metadata record and the list entry, and SHALL succeed (HTTP 204) whether or not the download existed.

#### Scenario: Delete makes the link stop working

- WHEN a caller deletes a download and then opens a link signed before the delete
- THEN the object store answers that the object does not exist
- AND a get of that id answers `download_not_found`

#### Scenario: Delete is idempotent

- WHEN a caller deletes a download id the tenant does not hold, twice
- THEN both answers are HTTP 204

### Requirement: Malformed download ids are not found

An id that is not 64 lower case hexadecimal characters SHALL be unknown on every route and tool that takes a `download_id` (get, delete, keep, kept get and kept delete) and SHALL be answered with code `download_not_found` (HTTP 404) without touching storage.

#### Scenario: Delete of an id that is no download id

- WHEN a caller sends `DELETE /api/v2/web/downloads/kept` or `DELETE /api/v2/web/downloads/not-a-hash`
- THEN the answer is `download_not_found` (HTTP 404) and nothing is deleted

### Requirement: Storage failures fail closed

When the object store or the list index cannot be reached, a download, get, list, delete or keep SHALL be answered with code `storage_unavailable` (HTTP 503) and SHALL NOT report a file as stored. A lost list index SHALL be rebuilt from the bucket on the next list.

#### Scenario: Object store down during a download

- WHEN the object store refuses the upload of a downloaded file
- THEN the answer is `storage_unavailable` and no record is returned

### Requirement: Retention sweep deletes downloads 24 hours after the last download

ascend-web-hunter SHALL run a retention sweep, with no agent system task, while `web-download` is in `ASCEND_MODULES`. Every `DOWNLOAD_RETENTION_SWEEP_SECONDS` (default 900) it SHALL sweep every tenant with a prefix under `tenant/` in the bucket and delete every download whose last fetch time is at or before the round's time minus `DOWNLOAD_RETENTION_SECONDS` (default and maximum 86400), never a kept file. No route or tool SHALL force it.

#### Scenario: Download older than 24 hours is deleted

- WHEN a file was last downloaded 25 hours ago and the retention sweep runs
- THEN its content, its metadata record and its list entry are gone
- AND a get of its id answers `download_not_found`

#### Scenario: Recent download stays

- WHEN a file was last downloaded 2 hours ago and the retention sweep runs
- THEN the file is still listed and its link still works

#### Scenario: Kept copy survives the deletion

- WHEN a file was kept and its download is deleted by the retention sweep
- THEN the kept file is still listed and readable

### Requirement: Downloading again starts the 24 hours again

A new download of a file the tenant holds SHALL update its last fetch time, so the retention counts from the last download.

#### Scenario: Downloading again starts the 24 hours again

- WHEN a file was first downloaded 30 hours ago, downloaded again 2 hours ago, and the retention sweep runs
- THEN the file is still listed and its link still works

### Requirement: One sweep per round across instances

Several ascend-web-hunter instances MAY run the sweep timer. A Redis lock SHALL let only one of them sweep in a round, and the others SHALL skip that round. A failed sweep of a tenant SHALL be retried at the next round.

#### Scenario: A sweep round while another process sweeps

- WHEN two ascend-web-hunter processes reach a sweep round at the same time
- THEN exactly one of them sweeps and the other skips that round

### Requirement: Lifecycle rule as a safety net

While `web-download` is in `ASCEND_MODULES`, `DOWNLOAD_S3_BUCKET` SHALL carry a lifecycle rule with its own rule id that deletes every object of that bucket `DOWNLOAD_EXPIRY_RULE_DAYS` (default 2) days after its last write. `DOWNLOAD_KEPT_S3_BUCKET` SHALL carry no such rule. A deduplicated download SHALL copy its content object onto itself to refresh its write time. The crawl rule SHALL keep its own id. A store that refuses the rule SHALL be reported, not fail downloads.

#### Scenario: Repeated download refreshes the write time

- WHEN a file stored 30 hours ago is downloaded again
- THEN its content object carries a write time of that second download

#### Scenario: Two rules side by side

- WHEN the download rule is set on a bucket that already holds the crawl rule
- THEN both rules are present, each under its own id

#### Scenario: Store refuses the rule

- WHEN the object store refuses the lifecycle configuration
- THEN downloads still work and the startup banner reports the missing rule

### Requirement: Index entries of removed files are dropped

A get, list or sweep that meets an index entry whose metadata record is gone, for example removed by the lifecycle rule, SHALL drop the entry and SHALL answer the download as not found.

#### Scenario: Object removed behind the index

- WHEN the lifecycle rule removed a download whose id is still in the list index
- THEN the next list leaves it out and a get of its id answers `download_not_found`

### Requirement: A file can be kept in the kept files bucket

ascend-web-hunter SHALL expose `web_download_keep` on MCP and `POST /api/v2/web/downloads/{download_id}/keep` on REST. Keep SHALL copy the stored file server side to `tenant/<tenantId>/files/<sha256>/` in `DOWNLOAD_KEPT_S3_BUCKET` (default `web-hunter-files`), which SHALL differ from `DOWNLOAD_S3_BUCKET`, with a metadata record that adds the keep time, and SHALL answer the kept record with a fresh link: HTTP 201 when kept now, HTTP 200 when already kept.

#### Scenario: The assistant keeps a datasheet

- WHEN the assistant calls `web_download_keep` for a stored download
- THEN the answer carries a fresh link and the file is stored under `tenant/<tenantId>/files/<sha256>/` in `web-hunter-files`
- AND `web_download_kept_list` returns it

#### Scenario: Keep with a refused file name

- WHEN a caller keeps a stored download with the file name `../a.pdf`
- THEN the answer is `invalid_file_name` and nothing is copied

#### Scenario: One bucket name for both refused

- WHEN ascend-web-hunter starts with `DOWNLOAD_KEPT_S3_BUCKET` equal to `DOWNLOAD_S3_BUCKET`
- THEN it does not start and its log names both settings

#### Scenario: Keep an unknown download

- WHEN a caller keeps a `download_id` that the tenant does not hold
- THEN the answer is `download_not_found` and nothing is copied

### Requirement: Kept file operations

ascend-web-hunter SHALL expose `web_download_kept_get`, `web_download_kept_list` and `web_download_kept_delete` on MCP and `GET /api/v2/web/downloads/kept/{download_id}`, `GET /api/v2/web/downloads/kept` and `DELETE /api/v2/web/downloads/kept/{download_id}` on REST, with the tenant, paging, link and idempotent delete rules of the download operations. A kept file SHALL stay until it is deleted, and its links SHALL last at most 24 hours.

#### Scenario: Kept file listed newest first by keep time

- WHEN a tenant kept two files at different times
- THEN `web_download_kept_list` returns the most recently kept first

### Requirement: Downloads and kept copies are independent

Deleting a download SHALL NOT delete its kept copy, and deleting a kept file SHALL NOT delete the download.

#### Scenario: Delete the download, keep the copy

- WHEN a caller deletes a download that was kept
- THEN `web_download_kept_get` of that id still answers the kept record

### Requirement: Download operations follow the module switch

ascend-web-hunter SHALL register the download and kept file MCP tools and the `/api/v2/web/downloads` routes only when `ASCEND_MODULES` holds `web-download`. An unset or empty `ASCEND_MODULES` SHALL mean the feature is off, and no setting of its own SHALL switch it. With the module off, the retention sweep SHALL NOT start and neither bucket SHALL be touched at startup.

#### Scenario: Module off

- WHEN ascend-web-hunter starts without `web-download` in `ASCEND_MODULES`
- THEN no `web_download_*` tool is listed and `GET /api/v2/web/downloads` answers 404

### Requirement: Module switch in both compose files

The development compose file SHALL pass `COMPOSE_PROFILES` from `.env` to ascend-web-hunter as `ASCEND_MODULES`. The standalone bundle, which has no compose profiles, SHALL pass `ASCEND_MODULES` with the default `web-download`, so downloads are on there unless the operator empties it, and SHALL carry every download setting with the defaults of the development stack.

#### Scenario: Standalone bundle defaults

- WHEN the standalone bundle's compose file is rendered with no `ASCEND_MODULES` in its `.env`
- THEN ascend-web-hunter receives `ASCEND_MODULES=web-download`

#### Scenario: Development stack follows its profiles

- WHEN `COMPOSE_PROFILES` in the root `.env` holds `web-download`
- THEN ascend-web-hunter receives `ASCEND_MODULES` equal to that list

### Requirement: The standalone bundle runs its own object store

The standalone bundle SHALL run a `floci` container with a named volume at its data path, reached by ascend-web-hunter by container name through the default `OBJECT_STORE_S3_ENDPOINT`. Its port SHALL be published as `FLOCI_HOST_PORT` (default 4566), so a link signed for `OBJECT_STORE_S3_PUBLIC_ENDPOINT` set to the host's address opens in the owner's browser. Its README SHALL state that this store checks no credential.

#### Scenario: Objects survive a new container

- WHEN the bundle is taken down without removing volumes and started again
- THEN every bucket and object stored before is still there

#### Scenario: Crawl results on the bundle

- WHEN a crawl job finishes on the standalone bundle with its defaults
- THEN its results are stored in the bundled object store

#### Scenario: Download link opens from the owner's network

- WHEN `OBJECT_STORE_S3_PUBLIC_ENDPOINT` is `http://<host address>:4566` and the owner opens a `download_url` from another device of that network
- THEN the browser receives the file
