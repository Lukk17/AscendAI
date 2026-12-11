# web-search-tier-ladder Specification

## Purpose
Defines the order in which ascend-web-hunter escalates a read through its extraction tiers, which tier values a caller may select and which are refused, the URI guard every browser request passes, and the per-domain memory of the tier that last returned accepted content.

## Requirements

### Requirement: Ladder order with two patched-browser tiers

ascend-web-hunter SHALL escalate a read through `1-beautifulsoup`, `2-trafilatura`, `4-playwright_stealth`, `4a-patchright`, `4b-camoufox` (only while enabled), `5-crawlee_adaptive` and `6-novnc`, in that order. Every public tier value from ADR-011 except the removed `3-flaresolverr` SHALL keep its name and meaning. `4a-patchright` and `4b-camoufox` SHALL be accepted as caller-selected starting tiers on REST and MCP. No tier SHALL need a paid external service.

#### Scenario: Patchright blocked escalates to Camoufox

- **WHEN** a read is blocked at `4-playwright_stealth` and at `4a-patchright`
- **THEN** the read runs at `4b-camoufox`
- **AND** if `4b-camoufox` returns accepted content the read answers with it

#### Scenario: Existing tier value still works

- **WHEN** a caller passes `tier` `4-playwright_stealth`
- **THEN** the chain starts at the Playwright tier exactly as before this change

#### Scenario: The ladder goes from trafilatura straight to the browser tiers

- **WHEN** a read is blocked at `1-beautifulsoup` and at `2-trafilatura`
- **THEN** the next tier that runs is `4-playwright_stealth`

### Requirement: A caller who selects the switched-off Camoufox tier is refused with 409

The `4b-camoufox` tier SHALL run only while `CAMOUFOX_ENABLED` is true, and the default SHALL be true. While it is false the ladder SHALL skip it, and a request that selects `4b-camoufox` as its `tier` SHALL be refused with HTTP 409 on REST, as a problem body with `code` `tier_disabled` and a `detail` naming the tier `4b-camoufox`, and with a tool error on MCP that starts with `tier_disabled: ` and names the same tier. No tier SHALL run for that request.

#### Scenario: Caller selects Camoufox while it is switched off on REST

- **WHEN** `CAMOUFOX_ENABLED` is false and a REST caller reads a page with `tier` `4b-camoufox`
- **THEN** the answer is HTTP 409 with `code` `tier_disabled` and a `detail` that names `4b-camoufox`
- **AND** no tier runs

#### Scenario: Caller selects Camoufox while it is switched off on MCP

- **WHEN** `CAMOUFOX_ENABLED` is false and an MCP caller calls `web_read` with `tier` `4b-camoufox`
- **THEN** the tool fails with a text that starts with `tier_disabled: ` and names `4b-camoufox`

### Requirement: Every browser request passes the shared URI guard before the browser connects

Every browser tier (`4-playwright_stealth`, `4a-patchright`, `4b-camoufox`, `5-crawlee_adaptive` and the browser of
`6-novnc`) SHALL check every page load, every redirect hop and every subresource request against `check_fetch_uri` of
the `ascend-python-common` library before the browser connects, through a route handler installed on the browser context
before the first navigation, with service workers blocked. A request the guard refuses SHALL be aborted with no
connection to its address.

#### Scenario: A page that loads a subresource from a private address

- **WHEN** a public page in a browser tier includes an image from `http://10.0.0.5/pixel.png`
- **THEN** that request is aborted with no connection to `10.0.0.5`
- **AND** the page is still read and returned

### Requirement: An allowed request is sent through the pinned fetch and never fulfilled as a redirect

A request the guard allows SHALL be sent by the handler through the pinned curl_cffi fetch, with the request's method,
headers, body and the context's cookies and the TLS fingerprint of the tier's browser family (Chromium or Firefox), and
its answer SHALL reach the browser through `route.fulfill`, with its `Set-Cookie` lines applied to the context. A
fulfilled redirect is followed by the browser without passing the route handler again, so the handler SHALL never
fulfill a redirect.

#### Scenario: An allowed request is answered through route.fulfill

- **WHEN** a page in a browser tier makes a request the guard allows
- **THEN** the handler sends it through the pinned curl_cffi fetch
- **AND** the browser receives the answer through `route.fulfill`

### Requirement: Redirects are checked and pinned hop by hop

A navigation that answers with a redirect SHALL be aborted and its frame SHALL navigate to the next hop, which passes
the handler as a new request, checked and pinned, with the method and body a browser rewrites the redirect to, so the
page's address, its relative links and subresources, its history and the latest main-frame response belong to the final
hop. A subresource redirect SHALL be followed inside the handler, checking and pinning every hop.

#### Scenario: A cross-host redirect shows the final address

- **WHEN** a browser tier reads `http://a.test/start`, which redirects to `http://www.b.test/x`, which redirects to
  `/final`, and every hop sets a cookie
- **THEN** the page's address and `document.location` are `http://www.b.test/final`
- **AND** a relative link or image on the page resolves against `http://www.b.test/final`
- **AND** each hop's cookie is stored for the domain of that hop

#### Scenario: A form post answered with 303 continues as a GET

- **WHEN** a page in a browser tier posts a form and the answer is a 303 to another host
- **THEN** the next hop is requested with `GET` and no body, the page shows the next hop's address, and the history
  gains one entry

#### Scenario: A form post answered with 307 keeps the post

- **WHEN** a page in a browser tier posts a form and the answer is a 307 to another host
- **THEN** the next hop is requested with `POST` and the same body

### Requirement: Hidden hops keep their cookies, and connections are reused within checked addresses

The `Set-Cookie` lines of every hop the browser never sees SHALL be applied to the context for that hop's address.
Requests to one checked host SHALL reuse their connections through one curl_cffi session per pinned address set and
browser context, and a reused connection SHALL never reach an address the request was not checked against.

#### Scenario: A page with many subresources on one host reuses connections

- **WHEN** a page in a browser tier loads fifty images from its own host
- **THEN** the host accepts at most ten connections for the whole page

### Requirement: Large answers, page WebSockets and requests the handler cannot see are stopped

An answer larger than `BROWSER_RESPONSE_MAX_BYTES` SHALL be aborted. Every page WebSocket SHALL be closed, and every
browser SHALL launch with a proxy on `127.0.0.1:1` that refuses the connections the route handler does not see
(speculative prefetch, preconnect, shared and Firefox worker requests, WebRTC).

#### Scenario: A page opens a WebSocket

- **WHEN** a public page in a browser tier opens a WebSocket to any address
- **THEN** the socket is closed before any connection is made to that address
- **AND** the page is still read and returned

### Requirement: A refused navigation ends the read and a refused subresource is blocked

A refused main navigation SHALL end the read with code `unsafe_uri` (HTTP 400 on REST, a tool error on MCP). A refused
subresource SHALL be blocked while the page continues. Owner decision 66 of 2026-10-04, amended by security fix 19 of
2026-11-07.

#### Scenario: A public page that redirects the browser to a private address is refused

- **WHEN** a read of a public page runs in a browser tier and the page answers with a redirect to `http://169.254.169.254/latest/meta-data/`
- **THEN** the browser sends no request to `169.254.169.254`
- **AND** the read answers code `unsafe_uri`

#### Scenario: A script navigation to a private address is refused

- **WHEN** a public page in a browser tier sets `window.location` to `http://127.0.0.1:6379/`
- **THEN** the browser sends no request to `127.0.0.1` and the read answers code `unsafe_uri`

#### Scenario: A private target is refused whatever tier the caller selects

- **WHEN** a caller reads a URL whose host resolves to a private address and passes `tier` `1-beautifulsoup`, `2-trafilatura`, `4-playwright_stealth`, `4a-patchright`, `4b-camoufox` or `5-crawlee_adaptive`
- **THEN** each REST answer is HTTP 400 with media type `application/problem+json`, `code` `unsafe_uri` and a `traceId` of 32 lower case hex characters
- **AND** no request reaches the private address

### Requirement: Per-domain tier memory with decay

ascend-web-hunter SHALL store in Redis, per registrable domain, the tier that last returned accepted content, and SHALL start the next read for that domain at that tier. Each accepted read SHALL overwrite the record with the tier that served it, whether that tier sits earlier or later in the ladder than the one stored.

#### Scenario: Remembered tier is the start point

- **WHEN** a domain last succeeded at `4b-camoufox` within the TTL and a new read for it begins without a `tier`
- **THEN** the read starts at `4b-camoufox`

#### Scenario: The remembered tier is stored per domain

- **WHEN** a read without a `tier` succeeds at a browser tier
- **THEN** Redis holds `tier_memory:<registrable domain>` naming that tier with a TTL no larger than `TIER_MEMORY_TTL_SECONDS`
- **AND** the next read of that domain answers with the same tier as its `mode`

#### Scenario: A later success at a dearer tier replaces the memory

- **WHEN** the memory for a domain names `4-playwright_stealth` and the next read without a `tier` is accepted only at `4b-camoufox`
- **THEN** the memory for that domain names `4b-camoufox`

### Requirement: Which reads write the tier memory, and what takes precedence over it

Only a read with no caller-selected `tier` and with `heavy_mode` off SHALL write the record, because the start point of any other read was chosen by the caller and not found by the ladder. The record SHALL expire after `TIER_MEMORY_TTL_SECONDS`, after which the read starts at the beginning of the ladder. A caller-selected `tier` and a stored session SHALL take precedence over the memory. A Redis failure SHALL NOT fail the read.

#### Scenario: A read with a selected tier or heavy mode leaves the memory alone

- **WHEN** a read passes `tier` `4a-patchright`, or passes `heavy_mode` true, and is accepted
- **THEN** the memory for that domain is not written by that read

#### Scenario: Memory expires

- **WHEN** `TIER_MEMORY_TTL_SECONDS` has passed since the last record for a domain
- **THEN** the next read starts at `1-beautifulsoup`

#### Scenario: Redis unavailable

- **WHEN** the tier memory cannot reach Redis
- **THEN** the read climbs the full ladder and a WARNING is logged

### Requirement: The removed FlareSolverr tier value is refused

`3-flaresolverr` SHALL NOT be an accepted tier value after the FlareSolverr tier is deleted. A request that selects it
SHALL be refused as any value outside the allowed set is refused: with HTTP 400 on REST, as an RFC 7807 problem body
with the validation code of the shared library, and as an invalid argument on MCP, and no tier SHALL run. The value
SHALL never be given to another tier, and no tier SHALL take the number 3.

#### Scenario: Caller selects the removed tier over REST

- **WHEN** a caller passes `tier` `3-flaresolverr` to `POST /api/v2/web/read`
- **THEN** the answer is HTTP 400 with media type `application/problem+json`, `code` `validation` and a `traceId` of 32 lower case hex characters
- **AND** no tier runs

#### Scenario: Caller selects the removed tier over MCP

- **WHEN** a caller passes `tier` `3-flaresolverr` to the `web_read` tool
- **THEN** the tool refuses the argument as a value outside the allowed set
- **AND** no tier runs

#### Scenario: No FlareSolverr anywhere in the running stack

- **WHEN** the stack runs after this change
- **THEN** `/ready` reports no FlareSolverr component and no `flaresolverr` container runs

### Requirement: A pinned fetch to a Unicode name connects to its checked address

Every pinned fetch SHALL check its first address and each redirect location in the form a browser reaches, the host as written mapped to ASCII by the Unicode domain mapping that keeps `ß` and `ς` and maps `Σ` to `σ`, and SHALL send and pin the hop under that name, as libcurl ignores a pin under another. A host with no such form SHALL be refused with `unsafe_uri` before anything is sent. A host-only cookie SHALL reach libcurl under that name.

#### Scenario: A read of a Unicode name

- **WHEN** a read asks for `https://é.com/` and the address check finds an address for it
- **THEN** the request goes to `xn--9ca.com` at that address and libcurl makes no lookup of its own
- **AND** a host-only cookie stored for `xn--9ca.com` goes with it

#### Scenario: A name with a sharp s

- **WHEN** a read asks for `https://faß.de/`, or for the same name in capitals or with a full width full stop
- **THEN** the address check is made for `xn--fa-hia.de`, the name Chromium, Camoufox and libcurl reach, never for `fass.de`
- **AND** a redirect to `//ςa.com/next` is checked as `xn--a-xmb.com`

#### Scenario: A name with a capital sigma

- **WHEN** a read asks for `https://ΟΔΟΣ-a.gr/`
- **THEN** the address check is made for `xn---a-k9b7bby.gr`, the name Chromium reaches and a URL field gives

#### Scenario: A name with no ASCII form

- **WHEN** a hop names a host whose label is too long for an ASCII form, or a redirect names `http://%65vil.example/`
- **THEN** the hop is refused with `unsafe_uri` and nothing is sent

### Requirement: Every address check judges the address a browser reaches

Every check of the address guard SHALL judge the address in the form a browser reaches, on REST and MCP, for crawl seeds and links, for downloads and in the browser tiers, and SHALL hand that form on. The browser tunnel SHALL connect, directly or through a chained proxy, to the host the guard checked. A host in brackets SHALL be an IPv6 address. A host with no such form, ASCII or not, SHALL be refused with `unsafe_uri`, or with `validation` where a URL type refuses it first.

#### Scenario: A Unicode address on MCP and for a download

- **WHEN** an MCP read, an MCP session tool or a download names `https://faß.de/page`
- **THEN** the address check is made for `https://xn--fa-hia.de/page`
- **AND** the read, the session and the download record use that address

#### Scenario: A crawl link in a Unicode spelling

- **WHEN** a crawl of the seed `https://faß.de/` finds the links `https://faß.de/` and `https://FAß.DE/b`
- **THEN** the second is checked, queued and read as `https://xn--fa-hia.de/b`
- **AND** the first is the seed already seen and is not read again

#### Scenario: A Unicode name no browser reaches

- **WHEN** a host holds the unassigned code point U+0378
- **THEN** an MCP tool and a download refuse it with `unsafe_uri` before the guard runs
- **AND** a REST read, a REST session route and a crawl seed refuse it with `400 validation`

#### Scenario: An ASCII name no browser reaches

- **WHEN** an MCP tool or a download names `https://foo.123/`, `https://%65vil.example/` or `https://127.0.0.1\.evil.example/`
- **THEN** it is refused with `unsafe_uri` before the guard runs

#### Scenario: A bracketed host that is no IPv6 address

- **WHEN** an MCP tool, a download, a redirect or a crawl link names `http://[v1.evil.example]/`
- **THEN** it is refused with `unsafe_uri` and `v1.evil.example` is never fetched

#### Scenario: A numeric host in another spelling

- **WHEN** the browser tunnel is asked for `0x08080808:443` through a chained proxy
- **THEN** the proxy is asked for `8.8.8.8:443`

### Requirement: A NoVNC window opens no local address and no browser starts with the service secrets

Every browser the service launches SHALL start with an environment of only `DISPLAY`, `HOME`, `PATH`, `LANG`, `LANGUAGE`, `TZ`, `TMPDIR`, `XAUTHORITY`, `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS` and the `LC_` locale names. The image SHALL install a managed Chromium policy that blocks `file://`, `chrome://`, `chrome-untrusted://`, `view-source:` and `devtools://` addresses, the file dialog, the guest profile and a new person in every Chromium a human can type into.

#### Scenario: The environment of a window

- **WHEN** the service environment holds `REDIS_URL` and a NoVNC window opens
- **THEN** no process of the window's browser holds `REDIS_URL` or its value

#### Scenario: A local file in the window

- **WHEN** a human opens `file:///proc/self/environ` in a NoVNC window inside the image
- **THEN** the browser refuses it with `ERR_BLOCKED_BY_ADMINISTRATOR`
- **AND** a web page still opens in a new tab

#### Scenario: An untrusted browser page in the window

- **WHEN** a human opens `chrome-untrusted://lens/` in a NoVNC window inside the image
- **THEN** the browser refuses it with `ERR_BLOCKED_BY_ADMINISTRATOR`

### Requirement: A process that runs a page cannot read the service secrets

Every Chromium the service launches SHALL run with its sandbox while `BROWSER_SANDBOX_ENABLED` is `true`, the default. The service SHALL refuse to start, with one message that names the setting, while it is `true` and Chromium cannot start its sandbox, and SHALL log one warning at startup while it is `false`. Both compose files SHALL give the container the seccomp profile the sandbox needs and SHALL add no Linux capability for it.

#### Scenario: A page process opens a secret file

- **WHEN** a browser of the service runs a page inside a container of either compose file
- **THEN** no process that runs the page reaches a file under `/run/secrets/`

#### Scenario: A container without the seccomp profile

- **WHEN** the container starts under the default seccomp profile of Docker with `BROWSER_SANDBOX_ENABLED` unset
- **THEN** it stops with one message that names `BROWSER_SANDBOX_ENABLED`

#### Scenario: The sandbox is turned off

- **WHEN** the service starts with `BROWSER_SANDBOX_ENABLED` set to `false`
- **THEN** it starts without the seccomp profile and logs one warning

### Requirement: A NoVNC window opens no extension page but the PDF viewer

The managed Chromium policy SHALL block every `chrome-extension://` address except the one of the built-in PDF viewer.

#### Scenario: A page of a component extension

- **WHEN** a human opens `chrome-extension://nkeimhogjdpnpccoofpliimaahmaaome/background.html` in a NoVNC window inside the image
- **THEN** the browser refuses it with `ERR_BLOCKED_BY_ADMINISTRATOR`
- **AND** a PDF a page opens still renders in the built-in PDF viewer

### Requirement: x11vnc takes no command from the NoVNC screen

x11vnc SHALL run with `-norc -safer -nocmds`, so it reads no `~/.x11vncrc` and no program that reaches the X screen can query or steer it or make it open a connection.

#### Scenario: A remote control query from the screen

- **WHEN** a program on the NoVNC screen runs `x11vnc -query ping` or sets the `VNC_CONNECT` property of the root window to an address it listens on
- **THEN** x11vnc answers no query and opens no connection

### Requirement: The edge proxy answers no folder listing of the NoVNC files

The edge proxy SHALL pass no NoVNC path that ends in `/` to the NoVNC server of a copy, on its `/novnc/<host name>/` routes and on its NoVNC listener, and SHALL still serve every file and the WebSocket the NoVNC client needs.

#### Scenario: A folder of the NoVNC client

- **WHEN** a caller requests `/novnc/<host name>/app/`, or `/app/` on the NoVNC listener
- **THEN** the answer is 404 and lists no file
- **AND** `vnc.html` still loads and connects

### Requirement: The NoVNC desktop starts no program and its programs hold no service secret

The NoVNC desktop SHALL offer no key, click or menu entry that starts a program, and the image SHALL hold no `fbrun`, `xdg-open` or `x-terminal-emulator`. Xvfb, x11vnc and websockify SHALL start with an empty environment and fluxbox with `HOME` only.

#### Scenario: A run dialog or a menu on the desktop

- **WHEN** a human presses Alt+F1, Alt+F2 or Ctrl+Alt+Delete, or clicks the empty NoVNC desktop with any button
- **THEN** no program starts, no menu opens and the window manager keeps running

#### Scenario: The environment of a desktop program

- **WHEN** the image runs and its environment holds `REDIS_URL`
- **THEN** Xvfb, x11vnc and websockify hold no environment variable and fluxbox holds only `HOME`

### Requirement: The NoVNC Chromium opens no DevTools and no print preview

The managed Chromium policy SHALL also turn printing off, its `devtools://` entry SHALL keep every DevTools entry point of a NoVNC window closed while the service drives the window, and the image build SHALL fail when the Chromium that Patchright or Playwright reports as its executable does not read the policy folder.

#### Scenario: DevTools or print in the window

- **WHEN** a human presses F12, Ctrl+Shift+I, Ctrl+Shift+J, Ctrl+Shift+C or Ctrl+P, or picks Inspect from the context menu, in a NoVNC window inside the image
- **THEN** no DevTools and no print preview opens
- **AND** the service still drives the page of the window

### Requirement: No process of the container holds a service secret

Both compose files SHALL hand `REDIS_URL`, `OBJECT_STORE_S3_ACCESS_KEY`, `OBJECT_STORE_S3_SECRET_KEY`, `EXTRACTION_LLM_API_KEY`, `PROXY_URL` and `CRAWL_PROXY_URL` to the container as compose secret files and never as variables, and the settings SHALL put nothing into the process environment, so neither uvicorn nor any driver or browser it starts holds one in its environment.

#### Scenario: The processes of the container

- **WHEN** the container runs from either compose file with every secret set in `.env`, and the automatic tiers and a NoVNC window run
- **THEN** neither uvicorn nor any Playwright, Patchright or Camoufox driver or browser process holds `REDIS_URL`, `OBJECT_STORE_S3_ACCESS_KEY`, `OBJECT_STORE_S3_SECRET_KEY`, `EXTRACTION_LLM_API_KEY`, `PROXY_URL`, `CRAWL_PROXY_URL` or `VNC_PASSWORD` in its environment

#### Scenario: A proxy with a password

- **WHEN** `PROXY_URL` is `http://user:pa55word@proxy.internal:3128` in `.env` and a read goes through the proxy
- **THEN** the container holds only `PROXY_URL_FILE` in its environment
- **AND** no log line and no error holds `pa55word`, and a dump of the settings shows `PROXY_URL` as `**********`

### Requirement: A proxy URL loads in one form and every fetch uses it

The settings SHALL refuse a `PROXY_URL` or `CRAWL_PROXY_URL` that is not empty and not an `http://` or `https://` URL with a host and a port, nothing after the port, and a user name and password of unreserved or percent-encoded characters, with a message that names the setting and never its value. The fetch of a routed document and the direct fetch of a download SHALL use the proxy of their path, the crawl proxy inside a crawl read and `PROXY_URL` otherwise.

#### Scenario: A password with an unencoded slash

- **WHEN** the service starts with `PROXY_URL` set to `http://user:pa55/word@proxy.internal:3128`
- **THEN** it stops at startup with a message that names `PROXY_URL` and holds neither `pa55` nor `word@`

#### Scenario: A routed document through the proxy

- **WHEN** `PROXY_URL` is set and a read routes a PDF address
- **THEN** the PDF is fetched through the proxy

### Requirement: An AWS key variable stops the service

The settings SHALL refuse to load while `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`, `AWS_SECURITY_TOKEN` or `AWS_CONTAINER_AUTHORIZATION_TOKEN` is in the process environment, even empty, with a message that names the variable and never its value, and SHALL keep the role-based credential chain when both store keys are empty.

#### Scenario: A secret access key in the environment

- **WHEN** the service starts with `AWS_SECRET_ACCESS_KEY` in its environment
- **THEN** it stops at startup with `AWS_SECRET_ACCESS_KEY is set, remove it and give the store keys through OBJECT_STORE_S3_ACCESS_KEY_FILE and OBJECT_STORE_S3_SECRET_KEY_FILE`
- **AND** the refusal holds no part of the value

#### Scenario: A role and no key

- **WHEN** the service starts with `AWS_CONTAINER_CREDENTIALS_RELATIVE_URI` and both store keys empty
- **THEN** it starts and boto3 takes its credentials from the role-based chain

### Requirement: The MiniMax key reaches only the MiniMax endpoint

The development compose file SHALL hand `MINIMAX_API_KEY` to the container as the extraction key only while `EXTRACTION_LLM_API_KEY` is unset or empty and `EXTRACTION_LLM_BASE_URL` is unset, and the standalone compose file SHALL never hand it over.

#### Scenario: A custom extraction endpoint

- **WHEN** `.env` sets `MINIMAX_API_KEY` and `EXTRACTION_LLM_BASE_URL` and leaves `EXTRACTION_LLM_API_KEY` empty
- **THEN** the extraction key file of the container is empty

#### Scenario: The MiniMax default endpoint

- **WHEN** `.env` sets `MINIMAX_API_KEY` and leaves `EXTRACTION_LLM_BASE_URL` and `EXTRACTION_LLM_API_KEY` unset
- **THEN** the extraction key file of the container holds the MiniMax key

### Requirement: A secret is read from the file its file setting names

The settings SHALL read each of those six secrets from the file its `<NAME>_FILE` setting names when that setting is set, once when they load, with the rules of the variable and one final line feed dropped. A secret and its file setting both set, or a file setting naming no regular file of at most 65536 bytes, after its links are followed, that the service can read as UTF-8 text, SHALL stop the service at startup with a message that names the setting and never the value or the path.

#### Scenario: A secret read from a file

- **WHEN** `OBJECT_STORE_S3_ACCESS_KEY_FILE` names a file holding `admin` and one line feed
- **THEN** the service signs object store calls with the access key `admin`
- **AND** the process environment holds no `OBJECT_STORE_S3_ACCESS_KEY`

#### Scenario: A secret set both ways

- **WHEN** `REDIS_URL` and `REDIS_URL_FILE` are both set
- **THEN** the service stops at startup with `REDIS_URL and REDIS_URL_FILE are both set, set only one of them`
- **AND** the refusal holds no part of the value

#### Scenario: A secret file the service cannot read

- **WHEN** `OBJECT_STORE_S3_SECRET_KEY_FILE` names a missing file, a folder or a file the service user cannot read
- **THEN** the service stops at startup with `OBJECT_STORE_S3_SECRET_KEY_FILE names no file the service can read`
- **AND** the refusal holds neither the path nor a value

#### Scenario: A secret file that is no regular file or too large

- **WHEN** `PROXY_URL_FILE` names a FIFO, a device or a file of more than 65536 bytes
- **THEN** the service stops at startup with `PROXY_URL_FILE names no file the service can read`, without waiting on the FIFO or reading past 65537 bytes

#### Scenario: A Kubernetes secret link

- **WHEN** `REDIS_URL_FILE` names a link that leads through `..data` to a regular file
- **THEN** the service reads the secret from that file

### Requirement: The NoVNC Chromium installs no extension

The managed Chromium policy SHALL set `ExtensionInstallBlocklist` to `*`, so no extension installs in a NoVNC window, from the Chrome Web Store or from any other source.

#### Scenario: The Chrome Web Store in the window

- **WHEN** a human opens the Chrome Web Store page of an extension in a NoVNC window inside the image
- **THEN** the store reports the extension as blocked by policy and its Add to Chrome button is disabled

#### Scenario: An extension on the command line

- **WHEN** the Chromium of a NoVNC window starts with an unpacked extension on its command line inside the image
- **THEN** the extension runs no worker
- **AND** a web page still opens in the window
