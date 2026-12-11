# web-search-file-download Specification

## Purpose

Lets the assistant fetch a file from the web as bytes through ascend-web-hunter, safely and within limits, reusing the service's sessions, fetch tiers, pinned browser tunnel and human help, so the owner receives files such as datasheets, schematics, PDFs, images and archives.

## Requirements

### Requirement: Download operation on MCP and REST

ascend-web-hunter SHALL expose the MCP tool `web_download_file` and the REST endpoint `POST /api/v2/web/downloads`, both taking `url`, an optional `expected_type` (one of `pdf`, `image`, `archive`, `text`, `office`), an optional `file_name` and an optional `profile`. A stored new file SHALL be answered with the download record, with HTTP 201 and a `Location` header on REST. A file the tenant already holds SHALL be answered with its record marked `deduplicated: true`, with HTTP 200 on REST.

#### Scenario: A PDF is downloaded and stored

- WHEN a caller downloads a URL that serves a 2 MiB PDF
- THEN the REST answer is 201 with `family` `pdf`, `size_bytes` equal to the file size and `sha256` equal to the SHA-256 of the bytes
- AND the answer carries a `download_url` and a `link_expires_at`

#### Scenario: The same file is downloaded twice

- WHEN a caller of one tenant downloads the same file a second time, from the same or another URL
- THEN the answer is 200 with the same `download_id` and `deduplicated` true
- AND no second copy of the content is stored

### Requirement: Download record fields

The download record SHALL carry `download_id`, `file_name`, `family`, `content_type`, `size_bytes`, `sha256`, `source_url`, `source_host`, `first_fetched_at`, `last_fetched_at`, `fetch_path`, `scan`, `deduplicated`, `download_url` and `link_expires_at`. `download_id` SHALL be the 64 character lower case hex SHA-256 of the content.

#### Scenario: The id is the content hash

- WHEN a file is stored
- THEN its `download_id` equals its `sha256`

### Requirement: SSRF guard and connect-time pinning on the in-process fetch

The first URL and every redirect hop of the in-process fetch, a relative redirect resolved against the hop that returned it, SHALL be checked against the private, loopback, link-local, multicast, reserved and unspecified address rules before it is requested, and SHALL be connected to only at the addresses that check resolved. A refused URL or hop SHALL be answered with code `unsafe_uri` (HTTP 400) and SHALL store nothing.

#### Scenario: Private address refused at the start

- WHEN a caller downloads `http://10.0.0.5/firmware.zip`
- THEN the answer is code `unsafe_uri`
- AND no request is sent to that address

#### Scenario: Redirect to a private address refused

- WHEN a public URL answers with a redirect to `http://169.254.169.254/latest/meta-data/`
- THEN the redirect is not followed and the answer is code `unsafe_uri`

#### Scenario: Too many redirects

- WHEN a URL redirects more times than `FETCH_MAX_REDIRECT_HOPS` allows
- THEN the hop past the limit is not requested and nothing is stored

### Requirement: Only http and https without user info

A download SHALL accept only `http` and `https` URLs without user info, and SHALL answer any other URL with code `unsafe_uri` (HTTP 400) before anything is fetched.

#### Scenario: User info refused

- WHEN a caller downloads `https://user:secret@files.example.com/a.pdf`
- THEN the answer is code `unsafe_uri`

#### Scenario: Other scheme refused

- WHEN a caller downloads `ftp://files.example.com/a.pdf`
- THEN the answer is code `unsafe_uri`

### Requirement: Browser connections of a download are guarded and pinned

Every request a browser makes during a download SHALL pass the guarded route of the browser tiers before it is sent, and every connection SHALL go through the pinned browser tunnel, which connects only to the address it checked. A refused navigation of the download page's main frame, a redirect hop included, SHALL end the download with code `unsafe_uri` and SHALL store nothing.

#### Scenario: Browser redirect to a private address

- WHEN the browser step navigates to a public page that redirects to a private address
- THEN the tunnel refuses the connection and the answer is code `unsafe_uri`
- AND nothing is stored

### Requirement: Cookies stay on the site

A replayed cookie SHALL be sent only to a hop on the registrable site of the first URL, and never to an `http` hop when the first URL was `https`. The registrable site SHALL count the private part of the public suffix list, so `alice.github.io` and `bob.github.io` are two sites.

#### Scenario: Redirect to another site

- WHEN a download with stored cookies for `files.example.com` is redirected to `cdn.other.test`
- THEN the request to `cdn.other.test` carries no cookie

#### Scenario: Another owner of a shared suffix

- WHEN a session is stored for `victim.github.io` and a download asks for a file on `attacker.github.io`
- THEN the request to `attacker.github.io` carries no cookie of that session

### Requirement: Cookies match the hop's address

On every hop, the first one included, a stored cookie SHALL be sent only when it matches the hop's address by RFC 6265: a host-only cookie only to its own host, a domain cookie to its domain and the hosts under it, a cookie with a path only to request paths under that path, and a cookie marked Secure only over `https`.

#### Scenario: Host-only cookie stays on its host

- WHEN the stored login holds a host-only cookie of `login.example.com` and the file is on `files.example.com`
- THEN the request to `files.example.com` carries no such cookie

#### Scenario: Secure cookie and plain http

- WHEN the stored login holds a cookie marked Secure and the file address is `http`
- THEN the request carries no such cookie

#### Scenario: Domain cookie on a subdomain

- WHEN the stored login holds a domain cookie of `.example.com` and the file is on `https://files.example.com`
- THEN the request carries that cookie

### Requirement: Streaming with a size limit

The body SHALL be written to a temporary file in `DOWNLOAD_TEMP_DIR` as it arrives, and the whole file SHALL never be held in memory. A response whose `Content-Length` is above `DOWNLOAD_MAX_BYTES` SHALL be refused before its body is read. A body that grows past `DOWNLOAD_MAX_BYTES` SHALL be cut off at once. Both SHALL be answered with code `file_too_large` (HTTP 422). The temporary file SHALL be deleted when the call ends, whatever the outcome.

#### Scenario: Declared size over the limit

- WHEN the server declares a `Content-Length` one byte over `DOWNLOAD_MAX_BYTES`
- THEN the answer is `file_too_large` and no body byte is read

#### Scenario: Undeclared size over the limit

- WHEN the server sends no `Content-Length` and streams more than `DOWNLOAD_MAX_BYTES`
- THEN reading stops when the count passes the limit and the answer is `file_too_large`
- AND no temporary file is left behind

### Requirement: One size limit on the browser route

The browser context of the download step SHALL use a tunnel listener whose per-connection cap is `DOWNLOAD_MAX_BYTES`, and a size watchdog SHALL cancel a browser download that passes the byte limit. The browser tiers that read pages SHALL keep the per-connection cap `BROWSER_RESPONSE_MAX_BYTES`. A file over the limit on the browser route SHALL be answered with `file_too_large` and SHALL store nothing.

#### Scenario: A 70 MiB file through the browser

- WHEN the browser download step fetches a 70 MiB file with the default settings
- THEN the file is stored, although it is above `BROWSER_RESPONSE_MAX_BYTES`

#### Scenario: Page reads keep their cap

- WHEN a browser tier reads a page whose connection carries more than `BROWSER_RESPONSE_MAX_BYTES`
- THEN the tunnel closes that connection as before

### Requirement: Type decided by content

The file family SHALL be decided from the bytes of the file, never from the server's `Content-Type` header or the file name, as soon as the first bytes arrive. A file whose family is not in `DOWNLOAD_ALLOWED_FAMILIES` SHALL be refused with code `file_type_not_allowed` (HTTP 422) and SHALL store nothing.

#### Scenario: KiCad schematic accepted as text

- WHEN a caller downloads a KiCad schematic file
- THEN the record has `family` `text`

#### Scenario: Family switched off

- WHEN `DOWNLOAD_ALLOWED_FAMILIES` leaves out `archive` and the URL serves a zip archive
- THEN the answer is `file_type_not_allowed`

### Requirement: Zip archives are bounded

A zip SHALL be refused with code `file_type_not_allowed` before the scan when its end record counts more than `DOWNLOAD_ZIP_MAX_ENTRIES` entries, when its central directory is larger than `DOWNLOAD_ZIP_MAX_DIRECTORY_BYTES` (default 8 MiB), or when an entry declares an unpacked size above `DOWNLOAD_ZIP_MAX_ENTRY_BYTES` (default 400 MiB).

#### Scenario: Huge entry list refused unread

- WHEN the end record of a zip says its central directory is 9 MiB
- THEN the answer is `file_type_not_allowed` and the entry list is never read

### Requirement: Zip entries are checked while scanning

While `DOWNLOAD_SCAN_MODE` is `clamav`, every entry that is not encrypted SHALL be unpacked in a stream, never whole in memory, and the zip SHALL also be refused when an entry unpacks to more than `DOWNLOAD_ZIP_MAX_ENTRY_BYTES`, to another size than it declares, or when all entries together unpack to more than 419430400 bytes (owner decision 104 of 2026-11-17).

#### Scenario: Entry that hides its size

- WHEN scanning is on and a zip entry declares 1 MiB but unpacks to 449 MiB
- THEN the answer is `file_type_not_allowed` before clamd sees the file, and nothing is stored

### Requirement: Dangerous types always refused

Executables, Java and Android archives, HTML, XHTML, SVG, text starting with `#!`, macro-enabled Office Open XML files and legacy OLE office files SHALL always be refused with code `file_type_not_allowed` (HTTP 422), whatever the settings, and SHALL store nothing.

#### Scenario: Executable served as a PDF

- WHEN a URL ending in `.pdf` with `Content-Type: application/pdf` serves a Windows executable
- THEN the answer is `file_type_not_allowed` and nothing is stored

#### Scenario: Macro-enabled office file refused

- WHEN the URL serves an Office Open XML file that holds a VBA project part
- THEN the answer is `file_type_not_allowed`

### Requirement: Expected type

When `expected_type` is given and the sniffed family differs, the answer SHALL be code `type_mismatch` (HTTP 422) and nothing SHALL be stored.

#### Scenario: Expected type not met

- WHEN a caller asks for `expected_type` `pdf` and the URL serves a zip archive
- THEN the answer is `type_mismatch`

### Requirement: Web pages are not files

When a URL serves HTML where a file was asked for, the service SHALL decide with its challenge verdict whether the page is a wall. A wall SHALL start the browser escalation. A page that is not a wall SHALL be answered with code `not_a_file` (HTTP 422), and the detail SHALL tell the caller to read the page and pick the file link from it.

#### Scenario: Landing page instead of a file

- WHEN a caller downloads the URL of a product page that links to its datasheet
- THEN the answer is `not_a_file` and the detail names reading the page with its links

### Requirement: Stored session replayed on the direct fetch

A download SHALL replay the stored cookies and user agent of the target domain and profile, an imported session included, on its first request. A login kept only in localStorage SHALL NOT be replayed by that request, so such a download SHALL go on to the browser step, which restores localStorage.

#### Scenario: Imported session used

- WHEN a session with cookies for the target domain and profile was imported and the file needs that login
- THEN the first request carries those cookies and the file is stored with `fetch_path` `direct`

#### Scenario: Login kept only in localStorage

- WHEN the stored login of the target holds no cookie and the file needs that login
- THEN the direct fetch is blocked and the file is taken by a browser step with the stored localStorage restored

### Requirement: Stored sessions serve only the tenant default

Until `add-tenant-isolation` gives each tenant its own stored sessions, the stored sessions SHALL serve only the tenant `default`. A download of any other tenant SHALL behave as if no session were stored: no stored cookie, user agent or localStorage on any step, no `session_expired` answer for a login of `default`, no session saved by a browser tier, and no human help, because a session saved by human help would land under the key every tenant shares.

#### Scenario: Another tenant gets no stored session

- WHEN a login is stored for the target and tenant `e2e-dl-b` downloads the file
- THEN the direct request carries no stored cookie and the browser step restores no stored state

### Requirement: Other tenants get no human help on a wall

When such a download meets a wall that no automated step passes, it SHALL be answered with code `download_failed` and a detail that says human help serves only the tenant `default`.

#### Scenario: Another tenant gets no human help

- WHEN tenant `e2e-dl-b` downloads a file behind a captcha that every automated step meets
- THEN the answer is `download_failed` and no NoVNC window is opened

### Requirement: Browser tiers pass a wall

When the first request is blocked, the download SHALL call the service's browser tiers itself in ladder order to pass the wall, SHALL retry the plain request once with the session they stored, and when still blocked SHALL take the file through the browser. It SHALL NOT run a page read, so a file address is never routed to document conversion and no read cache entry is read or written. `fetch_path` SHALL name the step that produced the file.

#### Scenario: Cloudflare wall passed by a browser tier

- WHEN the plain request gets a challenge wall and a browser tier passes it
- THEN the file is fetched again with the session that tier stored
- AND the record has `fetch_path` `browser_session`

#### Scenario: A walled PDF is not converted

- WHEN a `.pdf` address answers a challenge wall
- THEN no document conversion service is called for it

### Requirement: Human help on a download

When a browser tier meets a captcha or a login, the call SHALL answer the same human help result a read answers: `human_intervention_required` with `intervention_type` and `vnc_url` on MCP, and the HTTP 428 problem body with code `human_intervention_required` on REST. A later call after the human solved it SHALL succeed with the captured session.

#### Scenario: Captcha needs the human

- WHEN every automated step meets a captcha
- THEN the MCP answer is `human_intervention_required` with a `vnc_url`
- AND after the human solves it, the same call returns the stored file

### Requirement: Expired login

A captured login that no longer validates SHALL be answered without an anonymous attempt: on MCP with the `session_expired` status object `web_read` answers, and on REST with a 409 problem body with code `session_expired`, unlike the REST read, which answers it with HTTP 200, because a 200 of the download route means an existing record was returned.

#### Scenario: Expired login on REST

- WHEN a REST download targets a site whose captured login no longer validates
- THEN the answer is HTTP 409 with code `session_expired` and no request is sent to the file's host

### Requirement: Time limit

One download SHALL end within `DOWNLOAD_TIMEOUT_SECONDS` across all automated steps, else it SHALL be answered with code `download_timeout` (HTTP 504) and store nothing. An upstream failure after every automated step SHALL be answered with code `download_failed` (HTTP 502).

#### Scenario: Slow server

- WHEN a server sends the body so slowly that `DOWNLOAD_TIMEOUT_SECONDS` passes
- THEN the answer is `download_timeout` and nothing is stored

### Requirement: Concurrency limit

At most `DOWNLOAD_MAX_CONCURRENT` downloads SHALL run at once in one process. A call beyond that SHALL be answered with code `too_many_downloads` (HTTP 503 with a `Retry-After` of `DOWNLOAD_BUSY_RETRY_AFTER_SECONDS`) without fetching.

#### Scenario: Too many at once

- WHEN `DOWNLOAD_MAX_CONCURRENT` downloads are running and one more is requested
- THEN the answer is `too_many_downloads` with a `Retry-After` header and no request is sent

### Requirement: Download rate limit

`web_download_file` and `POST /api/v2/web/downloads` SHALL share one rate limit per caller, `RATE_LIMIT_DOWNLOAD` (default `60/minute`), across both surfaces and every instance. A call over it SHALL be refused with the library's code `rate_limited` (HTTP 429) without fetching. Every other download operation SHALL keep `RATE_LIMIT_DEFAULT`.

#### Scenario: Limit shared by REST and MCP

- WHEN one caller has used the whole `RATE_LIMIT_DOWNLOAD` budget of the minute through REST and calls `web_download_file` on MCP
- THEN the tool call is refused with code `rate_limited`

### Requirement: Monthly download budget per tenant

Each tenant SHALL be allowed to store at most `DOWNLOAD_MONTHLY_BUDGET_BYTES` (default 10,000,000,000 bytes) through downloads in one calendar month, with the month starting at midnight on its first day in `DOWNLOAD_BUDGET_TIME_ZONE` (default `Europe/Warsaw`). The budget SHALL count the size of every file a download newly stores. A deduplicated download and a keep SHALL add nothing.

#### Scenario: A deduplicated download costs nothing

- WHEN a tenant downloads a file it already holds
- THEN the month's count is unchanged

#### Scenario: New month, new budget

- WHEN a tenant reached its budget in September and downloads a file on 1 October at 00:30 in `Europe/Warsaw`
- THEN the file is stored and counted against October

### Requirement: Budget refusal

A download SHALL be refused before any fetch when the tenant has reached the budget for the current month, and a file that would pass the budget left SHALL be cut off while it streams. Both SHALL be answered with code `download_budget_exceeded` (HTTP 429 on REST, with a `Retry-After` of the seconds until the next month starts in the budget time zone), SHALL name the budget and the bytes used, and SHALL store nothing.

#### Scenario: Budget reached

- WHEN tenant `acme` has stored 10 GB through downloads this month and asks for one more file
- THEN the answer is `download_budget_exceeded` and no request is sent to the file's host
- AND the REST answer carries a `Retry-After` header that ends at midnight on the first day of the next month in `Europe/Warsaw`

#### Scenario: File larger than the budget left

- WHEN tenant `acme` has 1 MiB of its budget left and downloads a 5 MiB file
- THEN reading stops when the count passes 1 MiB and the answer is `download_budget_exceeded`
- AND nothing is stored and the count is unchanged

### Requirement: Monthly download budget of all tenants

All tenants together SHALL be allowed to store at most `DOWNLOAD_MONTHLY_TOTAL_BUDGET_BYTES` (default 50,000,000,000 bytes) through downloads in one calendar month, with the same month boundary, counting and refusal as the budget of one tenant (owner decision 106 of 2026-11-17). The refusal detail SHALL name the budget of all tenants.

#### Scenario: Total budget reached

- WHEN all tenants together have stored 50 GB this month and tenant `acme`, far below its own budget, asks for a file
- THEN the answer is `download_budget_exceeded`, no request is sent to the file's host, and the detail names the budget of all tenants

### Requirement: Kept bytes limit

One tenant SHALL keep at most `DOWNLOAD_KEPT_MAX_BYTES` (default 10,000,000,000 bytes). A keep that would pass it SHALL be refused with code `download_budget_exceeded` (HTTP 429 on REST, without `Retry-After`), SHALL name the setting and the bytes kept, and SHALL copy nothing (owner decision 106 of 2026-11-17). Keeping a file that is already kept SHALL count nothing.

#### Scenario: Keep over the limit

- WHEN tenant `acme` keeps 9.9 GB and keeps one more download of 200 MB
- THEN the answer is `download_budget_exceeded`, no `Retry-After` is sent, and the kept files are unchanged

#### Scenario: Deleting a kept file makes room

- WHEN tenant `acme` deletes a kept file of 200 MB and then keeps the download again
- THEN the keep succeeds

### Requirement: No scanner by default

No virus scanner SHALL run by default anywhere (owner decision 51.2 of 2026-10-03). `DOWNLOAD_SCAN_MODE` SHALL default to `off`, the root `.env.example` SHALL NOT put `clamav` in `COMPOSE_PROFILES`, and no committed setting SHALL turn scanning on. With the scan mode `off` the record SHALL carry `scan.status` `skipped`.

#### Scenario: The shipped settings turn no scanner on

- WHEN the stack starts with the `COMPOSE_PROFILES` line of the root `.env.example`
- THEN `clamav` is not in the list, no `clamav` container starts, and every new download records `scan.status` `skipped`

### Requirement: Scan when switched on

With `DOWNLOAD_SCAN_MODE` `clamav` every new file SHALL be scanned before it is stored. A detection SHALL be answered with code `malware_detected` (HTTP 422). A deduplicated file SHALL keep the scan result recorded when it was first stored, except that a file recorded as `skipped` SHALL be scanned now, and deleted and refused with `malware_detected` when clamd names it.

#### Scenario: Infected file refused

- WHEN scanning is on and clamd reports the EICAR test signature in the file
- THEN the answer is `malware_detected` and nothing is stored

### Requirement: Files clamd could not check whole are refused

A file clamd could not check whole, reported as a signature starting with `Heuristics.Limits.Exceeded` (a scan limit passed) or `Heuristics.Encrypted` (an encrypted archive or document), SHALL be refused the same way with code `malware_detected`.

#### Scenario: Encrypted archive refused

- WHEN scanning is on and clamd answers `Heuristics.Encrypted.Zip` for a password protected zip
- THEN the answer is `malware_detected` and nothing is stored

### Requirement: Scanner failures fail closed

A scanner that cannot be reached or fails SHALL be answered with code `scanner_unavailable` (HTTP 503). Neither a scanner that cannot be reached nor a scanner that fails SHALL store anything.

#### Scenario: Scanner down while scanning is on

- WHEN scanning is on and clamd does not answer
- THEN the answer is `scanner_unavailable` and nothing is stored

### Requirement: ClamAV container placement

The ClamAV container SHALL be the compose service `clamav` under the profile `clamav` in `compose.ascend-web-hunter.yaml` only, started only when `COMPOSE_PROFILES` in `.env` holds `clamav`. The standalone bundle SHALL carry no ClamAV container, SHALL still carry the scan settings with `DOWNLOAD_SCAN_MODE` set to `off`, and its README SHALL list the missing container as an intended difference.

#### Scenario: ClamAV starts only with its profile

- WHEN `COMPOSE_PROFILES` in `.env` holds `web-download` but not `clamav`
- THEN `docker compose up -d` starts no `clamav` container

### Requirement: ClamAV container hardening

The ClamAV container SHALL run with a read-only root file system, every capability dropped except `CHOWN`, `DAC_OVERRIDE`, `SETGID` and `SETUID`, no new privileges, a CPU limit, a process limit, and its own network shared only with `ascend-web-hunter` (owner decision 107.1 of 2026-11-17).

#### Scenario: Only the web hunter reaches clamd

- WHEN another container of the stack opens port 3310 on the host name `clamav`
- THEN the name does not resolve for it, because it is not on the network `clamav-scan`

### Requirement: Caller file names are checked

A caller `file_name` that is empty, longer than `DOWNLOAD_FILE_NAME_MAX_LENGTH` characters (default 200), holds a path separator, a control character or one of `:*?"<>|`, starts with a dot, or ends in a denied executable, script or web page extension SHALL be refused with code `invalid_file_name` (HTTP 400) before anything is fetched.

#### Scenario: Path traversal in the name

- WHEN a caller passes `file_name` `../../etc/passwd`
- THEN the answer is `invalid_file_name` and nothing is fetched

### Requirement: Server file names are cleaned

A name taken from the server SHALL be cleaned by the caller name rules instead of refused.

#### Scenario: Shortcut name on a text file

- WHEN the server names a text file `a.url`
- THEN the stored `file_name` is `a.txt`

### Requirement: Allowed extensions per family

Each family SHALL have an allow list of extensions: `pdf` for `pdf`, the usual image extensions for `image`, the usual archive extensions for `archive`, `docx`, `xlsx` and `pptx` for `office`, and for `text` `txt`, `csv`, `tsv`, `md`, `json`, `log`, the KiCad, Eagle, Gerber, drill, STEP and SPICE extensions.

#### Scenario: KiCad board kept

- WHEN the server names a text file `board.kicad_pcb`
- THEN the stored `file_name` is `board.kicad_pcb`

### Requirement: Stored file names match the content

An extension outside the allow list of the sniffed family, a missing one included, SHALL be replaced by the usual extension of the sniffed type, for a caller name, a server name, a keep and a rename alike.

#### Scenario: Wrong extension corrected

- WHEN a caller names the file `board.pdf` and the content is a zip archive
- THEN the stored `file_name` ends in `.zip`

#### Scenario: XML stored as plain text

- WHEN the server names a text file `feed.xml`
- THEN the stored `file_name` is `feed.txt`, so a browser never opens it as XML

### Requirement: Problem bodies for errors

Every REST error of the download endpoints, the human help 428 and the `novnc_busy` 409 included, SHALL be an `application/problem+json` body with `type` `https://ascend.ai/errors/<code with - for _>`, `title`, `status`, `detail`, `instance`, `code` and `traceId`, built by the shared problem builder of `ascend-python-common`. The MCP tools SHALL raise a tool error whose text starts with the same `code`. A 5xx detail SHALL NOT name an internal host, path or exception text.

#### Scenario: Problem body for a large file

- WHEN a REST download is refused as too large
- THEN the answer has media type `application/problem+json`, `code` `file_too_large` and `type` `https://ascend.ai/errors/file-too-large`

#### Scenario: Human help over REST is a problem body

- WHEN a REST download meets a captcha that needs the human
- THEN the answer is HTTP 428 with media type `application/problem+json`, `code` `human_intervention_required` and a non-empty `vnc_url` extension member

### Requirement: Trace id in error bodies

`traceId` SHALL be the 32 character lower case hex trace id of the current OpenTelemetry span when one is valid, and SHALL be left out otherwise, never empty and never invented.

#### Scenario: Error body carries the trace id

- WHEN tracing is on and a caller reads an unknown `download_id`
- THEN the problem body carries `code` `download_not_found` and a `traceId` equal to the trace id of that request

#### Scenario: Tracing off still names the trace

- WHEN no trace export is configured (`OTEL_EXPORTER_OTLP_ENDPOINT` unset) and a caller reads an unknown `download_id`
- THEN the problem body carries `code` `download_not_found` and a `traceId` of 32 lower case hex characters, the id of the unsampled span the library starts for every request

### Requirement: Download log lines

Every log line of a download SHALL name an address only as scheme, host, port and path, never with its user info, query string, fragment or path parameters, the rule every log line of the service follows. Download log lines SHALL also carry the first 12 hexadecimal characters of the SHA-256 of the full URL. Presigned links and cookie values SHALL never be logged.

#### Scenario: Signed CDN link stays out of the logs

- WHEN a caller downloads `https://cdn.example.com/files/a.pdf?token=abc123`
- THEN no log line contains `abc123`
- AND the download's final log line names `https://cdn.example.com/files/a.pdf` and the 12 character digest of the full URL

### Requirement: Stored source address

The stored `source_url` SHALL be the final URL with its query string, fragment and user info removed, and the full URL SHALL never be stored.

#### Scenario: Token removed from the stored address

- WHEN a caller downloads `https://cdn.example.com/files/a.pdf?token=abc123`
- THEN the stored `source_url` is `https://cdn.example.com/files/a.pdf`

### Requirement: Download metrics

ascend-web-hunter SHALL export counters of downloads by outcome and fetch path and of scans by result, histograms of size and duration, and a gauge of downloads in flight. Refusals SHALL be counted by the library's error counter by code and operation. No metric label SHALL hold a URL or a file name.

#### Scenario: A stored download is counted

- WHEN a download is stored with `fetch_path` `direct`
- THEN `ascendwebhunter_downloads_total{outcome="stored",fetch_path="direct"}` grows by one
