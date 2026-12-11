# ADR-012: Pin the validated address through to connect time, for the tiers that connect in-process

## Status

Accepted, 2026-09-18

## Amendment, 2026-10-04 (owner answer 63.2)

The rule is unchanged and now lives in the library: `check_fetch_uri`,
`follow_guarded_redirects` and the `CURLOPT_RESOLVE` send hop of
`ascend-python-common` (`openspec/changes/add-ascend-python-common/design.md`
D21). `is_safe_external_url`, `pin_safe_host` and their helpers left
`src/validator/url_validator.py`, keeping `URLValidator` and the
`url_validator` singleton, which apply the ad blocklist. A host on
`ALLOWED_PRIVATE_HOSTS` skips the address check, a setting no production
file sets (owner answer 67.3). The rest of this record is unchanged.

## Amendment, 2026-10-19 (enhance-web-search-tier-ladder)

The browser and out-of-process tiers no longer keep only pre-dispatch validation: `src/reader/browser_guard.py`
installs one guarded route handler on every browser context (`4-playwright_stealth`, `4a-patchright`,
`4b-camoufox`, `5-crawlee_adaptive`, the browser of `6-novnc`), with `service_workers="block"`, before the
first navigation. The handler applies the ad blocklist, then `check_fetch_uri` with the web-hunter policy,
aborts refusals with `route.abort("blockedbyclient")`, and fetches passes through
`route.fetch(max_redirects=0)` handed to the browser with `route.fulfill(response=...)`, so every redirect
hop re-enters the handler. The residual window below is unchanged in kind: `route.fetch` resolves the host
again, so the connect-time address pinning of D1 and D2 is still not applied inside the browser path. That
residual DNS rebinding window is accepted for the same reason D4 accepted it. See
[ADR-015](ADR-015-patched-browser-tiers-and-tier-memory.md) D4.

## Amendment, 2026-10-20 (remove-flaresolverr-tier)

FlareSolverr leaves the out-of-process tier list: the tier that fetched
through it is deleted, so only Crawlee still fetches out of process. The
pinning rule and the residual window are unchanged. The rest of this record
is unchanged. See [ADR-018](ADR-018-flaresolverr-tier-removed.md).

## Amendment, 2026-11-07 (security fix 19, owner approved): the browser tiers are pinned too

The residual window of D4 and of the 2026-10-19 amendment is closed for every browser tier
(`4-playwright_stealth`, `4a-patchright`, `4b-camoufox`, `5-crawlee_adaptive`, the browser of `6-novnc`, and the
screenshot capture). `route.fetch` resolved the host again in the Playwright driver, so a name that answered a
public address to `check_fetch_uri` could answer a private one to the fetch. That second lookup is gone.

Measured on 2026-11-07 with Playwright 1.60.0 and Chromium 148, Patchright 1.60.0, and Camoufox 0.5.8 on Firefox
156, each against local test servers:

- A response handed over with `route.fulfill` that is a 3xx is followed by the browser itself and the next hop
  does not enter routing again, in all three engines. The handler therefore never fulfills a redirect.
- `route.request.all_headers()` carries the browser's own `Cookie` header in all three engines, and the
  `Set-Cookie` lines of a fulfilled answer, joined with a newline, land in the browser context in all three.
- Requests Playwright routing never sees: a speculation rules prefetch in Chromium, the requests of a shared
  worker in all three engines, the requests of a dedicated worker in Camoufox, page WebSockets in Camoufox,
  `<link rel=preconnect>` in Camoufox, and WebRTC STUN over UDP and TURN over TCP in Chromium. Each of them
  reached a local listener. A dedicated worker's requests in Chromium are routed. Patchright's
  `route_web_socket` makes the page's `WebSocket` constructor throw.

Decision:

- Pinned fetch for every routed request. On a pass, `src/reader/browser_guard.py` sends the request itself
  with `send_pinned_request` from `src/fetch/pinned_fetch.py`: the method, the browser's own headers in the
  browser's order (no curl_cffi default headers), and the body, pinned through `CURLOPT_RESOLVE` to the addresses
  the guard checked, through the configured proxy when one is set. The answer goes back with `route.fulfill`
  (status, headers without the transfer framing, decoded body). `route.fetch` and `route.continue_` are no longer
  used for a network URL, and `continue_` remains only for `data:` and `blob:`.
- Redirects. No redirect is followed by curl, and every hop is checked and pinned before anything connects to
  it, up to `FETCH_MAX_REDIRECT_HOPS`. A 303, and a 301 or 302 answering a `POST`, become a `GET` without the
  body, a 307 or 308 keeps both, and a hop to another origin drops `Authorization`. A refused hop still aborts
  with `blockedbyclient` after exactly one request to the site, which spec 18 checks.
  - A navigation (a page load, a form post, a link, a frame) that answers with a redirect is aborted with
    `aborted`, and its frame navigates to the next hop, so the browser itself shows the final address: the
    page's URL, `document.location`, the base for relative links and subresources, the history entry, and the
    latest main-frame response all belong to the last hop. `guarded_goto` follows the hops of a navigation it
    awaits within the caller's one timeout, and every tier navigates through it. Crawlee calls `page.goto`
    itself, so its pre-navigation hook makes `page.goto` follow the hops with `guard_page_goto`. Any other
    navigation is sent on by the handler with a `frame.goto` of its own. The hop arrives at the handler as an
    ordinary routed request and is sent with the rewritten method and body, the first request's headers and the
    context's cookies for its URL.
  - A subresource follows its hops inside the handler through the library's `follow_guarded_redirects` and is
    fulfilled at its first address, so a redirected script, style sheet or `fetch()` keeps its first address as
    its own URL.
- Cookies. A request sends the browser's own `Cookie` header, and a hop the handler sends sends the context's
  cookies for its URL. The `Set-Cookie` lines of every hop the browser never sees, and those of a subresource's
  last hop when it had a redirect, are written into the context for that hop's URL by
  `src/reader/route_cookies.py`, and an already expired one is cleared. Every other answer's `Set-Cookie` lines go
  through `route.fulfill`, which the browser applies to the address it requested. Logins, Cloudflare clearance
  cookies and the NoVNC capture read the context as before.
- Connection reuse. Each context keeps one curl_cffi session per pinned address set, keyed by the
  `CURLOPT_RESOLVE` entries of the checked target, and closes them when the context closes. A session only sends
  targets with its own key, so its connections are reused across requests to that host and can only reach the
  addresses that key was checked with. A host whose check answers other addresses gets a session of its own.
- Fingerprint. The pinned fetch impersonates the tier's browser family: `chrome146` for the Chromium tiers and
  `firefox147` for `4b-camoufox`, the newest targets curl_cffi 0.15.0 offers. `install_browser_guard` and
  `capture_page` take the family as a required argument.
- Everything routing does not see goes nowhere. Every Chromium launch adds `CHROMIUM_GUARD_ARGS` and the
  Camoufox launch adds `FIREFOX_GUARD_PREFS`: the browser's own network path points at a proxy on
  `127.0.0.1:1` that refuses every connection, loopback included, and WebRTC may use only proxied connections. A
  routed request never reaches that path, because it is answered with `route.fulfill`. With the final settings
  none of the requests listed above reached a listener in any engine. A context proxy from
  `proxy_provider.for_playwright()` takes the place of the refusing proxy for that context, so the browser's own
  connections then resolve at the customer proxy, the same as the static tiers. Service workers stay blocked with
  `service_workers="block"` on every context.
- WebSockets. Every page WebSocket is closed in `route_web_socket` before the browser connects, one warning
  each. No engine hands a WebSocket to the handler in a form the pinned fetch can carry.
- Body cap. An answer whose declared length or read bytes pass `BROWSER_RESPONSE_MAX_BYTES` (default
  `52428800`) is aborted with `failed`, because `route.fulfill` needs the whole body in memory.
- Failure codes. A pinned fetch that cannot connect aborts with `addressunreachable`, any other transport
  failure with `failed`, each with one warning. An abort on a closed page is skipped.

What a browser tier can no longer do: a page cannot keep a WebSocket open, a worker in `4b-camoufox` and a shared
worker in any tier cannot reach the network, speculation rules prefetch and preconnect do nothing, WebRTC finds no
route, and no single answer above `BROWSER_RESPONSE_MAX_BYTES` reaches the page. A caller that waits with
`wait_for_url` or `expect_navigation` sees an aborted redirect hop as a failed navigation, so the tiers wait with
`guarded_goto` and load states only.

Measured on 2026-11-07, a local page with fifty images on one host in Chromium 148, median of seven loads: with
one session per request it took 334 ms over HTTP and 2150 ms over HTTPS with 51 connections per load, with one
session per pinned address set 393 ms and 482 ms with 10 connections per load.

The live proof is `test_name_rebound_to_a_private_address_is_still_read_from_the_checked_address` in
`tests/integration/test_browser_ssrf.py`: the guard's lookup answers `localhost` with `127.0.0.2`, standing for a
public address, while every other resolver answers `127.0.0.1`, where a second site listens on the same port. All
four browser tiers read the page, its redirect hop and its script fetch from `127.0.0.2`, and the second site gets
no request. With `route.fetch` in place of the pinned fetch the same test reads the second site in all three
tiers it was run against. `tests/integration/test_browser_guard_fetch.py` proves the redirect behaviour in each
engine, the cookie domains, the 303 and 307 form posts, and the connection reuse.

## Amendment, 2026-11-09 (owner approved): browsers connect through a pinned tunnel

The 2026-11-07 amendment fixed DNS rebinding, but it also replaced the browser's TLS and HTTP stack with curl_cffi for
every routed request, and a protected site can see that. Measured on 2026-11-09 on
`https://www.scrapingcourse.com/cloudflare-challenge`, nobody clicking: Patchright through the pinned fetch stayed
challenged even holding a valid `cf_clearance`, Patchright with no guard passed in about 4 seconds, and Patchright
through a local tunnel that only pins the address passed in 5 seconds. Stock Playwright Chromium through the same
tunnel stayed blocked for 120 seconds.

Decision:

- Tunnel. `src/reader/pinned_tunnel.py` is a local forward proxy on `127.0.0.1` and an ephemeral port, one per process,
  started and stopped with the service. For CONNECT and for plain http absolute-URI requests it resolves the host once
  through `check_fetch_uri` with `web_hunter_fetch_policy()`, so `ALLOWED_PRIVATE_HOSTS` counts exactly as in the guard,
  connects only to the checked address and copies bytes both ways. Nothing resolves the name a second time. It replaces
  the refusing proxy on `127.0.0.1:1`: `chromium_guard_args()` and `firefox_guard_prefs()` point every launch at it,
  loopback included, keep QUIC and HTTP/3 off and keep WebRTC to proxied connections.
- Guard. `src/reader/browser_guard.py` keeps the per-request check, the ad blocklist, service worker blocking and the
  rule that only a refused main frame of the read's own page fails a read. An allowed request uses `route.continue_()`.
  The curl_cffi path, `route.fulfill` of fetched bodies, the redirect rebuilding, the impersonation targets and the
  popup hop handling are removed, with `src/reader/route_cookies.py` and `send_pinned_request`.
- Redirects. Playwright, Patchright and Camoufox do not route redirect hops, measured on 2026-11-09 in all three. The
  tunnel checks a hop when the browser connects to it and answers a refusal with 403. It remembers the refusal for 30
  seconds, and the `requestfailed` and `response` events of the read's main frame compare against that record, so the
  read still answers `unsafe_uri`.
- Limits. `BROWSER_TUNNEL_MAX_CONNECTIONS` bounds the connections carried at once, and one above it answers 503. A
  browser that closes ends its connection at once, on the plain http path as well as on the CONNECT path. A refusal is
  forgotten as soon as a later check of that host and port passes, and a `response` event counts as a refusal only with
  the tunnel's own status 403.
- Headers. Any route makes the driver turn the cache off, so Chromium still sends `pragma` and `cache-control` below
  the level a route can change. A bare `route.continue_()` on a page load made `https://www.reddit.com/` answer a
  reCAPTCHA, a real page in 0 of 22 reads. A Chromium navigation therefore continues with explicit headers, read 5 of 5
  with a real page. On the wire both headers are still there and the header order changes, measured on an HTTP/2 echo,
  so the changed order is what made Reddit serve its page. Why Reddit reacts to the order is not measured. Only
  navigations get the explicit headers, because the override
  follows redirects: a page `fetch` carried its `Authorization` to another origin. Firefox continues bare, because it
  never adds the two headers and the override carried its `Cookie` and `Host` to another origin.
- Customer proxy. A context proxy from `proxy_provider.for_playwright()` is reached through its own tunnel listener, so
  the same refusal check applies to the target before anything is sent to the proxy. Only http and https proxies can
  be chained. A socks proxy answers 502 with a warning. Since the fifth amendment of 2026-12-03 the settings refuse one.
- WebSockets. Chromium closes them in `route_web_socket`. In Camoufox a main-world init script makes the page's
  `WebSocket` constructor throw, because `route_web_socket` and the Firefox preferences did not stop them.
- NoVNC. The human window launches Patchright, with its driver lifecycle, window placement and context settings kept,
  and leaves through the configured `PROXY_URL` like a read. A refused navigation of its main frame closes it with the
  outcome `unsafe_uri`, shown in `last_window`. The 428 answer has already gone by then, because the window runs in the
  background after it.

Accepted costs:

1. The size limit is per connection. `BROWSER_RESPONSE_MAX_BYTES` counts the bytes a site sends on one connection, so
   several answers on one kept connection share it. No limit applies to one answer on its own.
2. Browser background traffic to public sites is no longer stopped. Speculation rules prefetch, shared workers, workers
   in Camoufox and `preconnect` now connect to public addresses through the tunnel, which still refuses private ones.
3. Bytes are counted on the wire. The browser inflates a compressed answer in its own process, so a small body that
   inflates very far is limited there by the browser and by the container memory, not by this setting. The copy into
   the service is bounded: every `page.content()` call goes through `bounded_page_content` in
   `src/reader/strategies/browser_read.py`, which evaluates `document.documentElement.outerHTML.length` in the page and
   fails the read above `BROWSER_RESPONSE_MAX_BYTES` or when the evaluation throws. The markup stays in the renderer.
4. A redirect hop of a navigation is not checked against the ad blocklist, because the route never sees it. The tunnel
   still checks its address.
5. WebSockets of a dedicated worker in Camoufox are not closed by the main-world script. The tunnel still checks their
   address.
6. Plain http requests are carried one per connection. Https connections are reused by the browser as usual.
7. `FETCH_MAX_REDIRECT_HOPS` no longer limits a browser tier. A browser follows redirects itself, so its own limit
   applies, and the tunnel still checks every hop.

Measured on 2026-11-09 on the same page with the guard and the tunnel installed: Patchright in a visible window passed
in 4.6 seconds with nobody clicking, and reusing that state opened the page with HTTP 200 at once. In headless mode it
stayed challenged for 90 seconds. `PLAYWRIGHT_HEADLESS` defaults to `false`, and the compose files do not change it.

## Amendment, 2026-11-11 (add-file-download): downloads use the same pinned fetch and a capped tunnel listener

File downloads (ADR-020) add two fetch paths and both stay under this record:

- The direct download and its retry run through `stream_to_file` of `src/fetch/byte_fetch.py`, the in-process pinned fetch the document routes already use. Its redirect loop is the library's `follow_guarded_redirects` with the `CURLOPT_RESOLVE` send hop, so every hop of a download is checked and pinned like every hop of a read. A replayed cookie goes only to hops on the site of the first address, and never from https to http.
- The browser download step opens its own context with `accept_downloads=True`, the browser guard and `guarded_goto`. Its proxy is a download listener of `src/reader/pinned_tunnel.py`, one per customer proxy and one without, opened only while the module `web-download` is on. A download listener pins every connection like the listener of the browser tiers, and its per-connection cap is `DOWNLOAD_MAX_BYTES` (owner decision 78 of 2026-11-11), while the listener of the browser tiers keeps `BROWSER_RESPONSE_MAX_BYTES`, so page reads are unchanged.

The rest of this record is unchanged.

## Amendment, 2026-11-16 (owner decision 97): stored cookies are matched per request

Until this amendment every in-process fetch replayed the stored session as a flat list of names and values, so libcurl
bound every cookie to the first host, and a host-only cookie, a cookie of a narrower path or a Secure cookie went to
any hop the site check of `cookies_stay_on_site` let through. The site was also counted without the private part of
the public suffix list, so a session stored for `victim.github.io` was found for `attacker.github.io`.

- `cookie_manager.get_stored_cookies` answers `StoredCookies` (`src/session/stored_cookies.py`), each cookie with its
  domain, host-only flag, path, Secure flag and expiry from the stored Playwright state. `get_flat_cookies` is gone.
- `make_send_hop` of `src/fetch/pinned_fetch.py` matches the stored cookies against the address of every hop, the
  first one included, by RFC 6265: a host-only cookie only on its own host, a domain cookie on its domain and the hosts
  under it (never for an address), a path only on request paths under it, Secure only over https, an expired cookie
  never. `curl_cookies` hands the matched cookies to libcurl with their domain, path and Secure flag, so the session
  jar that carries them across hops keeps the same rule. A hop `cookies_stay_on_site` refuses still gets no cookie and
  an emptied jar.
- The callers are the download direct step and its retry (`stream_to_file`), the curl read tiers
  (`src/reader/strategies/curl_cffi_fetcher.py`) and the crawl fetches (`src/crawl/fetcher.py`). The Playwright browser
  restore is unchanged, because the browser applies the cookie attributes itself.
- The site of a host is `registrable_site` of `src/session/site.py`, which counts the private part of the public suffix
  list, and every site rule uses it: `cookies_stay_on_site`, the session import, and everything keyed by
  `cookie_manager.registrable_domain` (the session key, the tier memory, the NoVNC flow keys, the extraction recipe
  keys, the read cache purge and the same-site rule of crawl jobs). So `alice.github.io` and `bob.github.io` are two
  sites everywhere. The domain label of the metrics keeps its own rule and is unchanged.
- 2026-11-17: `curl_cookies` takes the host of the hop and hands a host-only cookie to libcurl bound to exactly that
  host, not to a domain. curl_cffi adds `.local` to a host without a dot when a cookie's domain is empty, so before this
  a host-only cookie of `localhost` or of a compose service name such as `e2e-fake-site` was never sent.

A login stored before this amendment under an owner of a shared suffix, such as `alice.github.io`, was saved under the
key of the suffix owner `github.io` and is no longer found. It must be done once more. The proof on the wire is
`tests/integration/test_stored_cookie_matching.py`, which pins named hosts to a local server and reads the `Cookie`
header of every hop.

## Amendment, 2026-12-03 (security review of commit `a2a467e`): a human window reaches no local address

The tunnel and the guard decide where a browser connects on the network, but a human in a NoVNC window could still type
`file:///proc/self/environ`, a `chrome://` page or `view-source:` into the address bar, which never reach the tunnel.
The window's Chromium was launched with a copy of the service environment, so that page showed `REDIS_URL`, the object
store keys and every other secret of the process.

- Every browser, the NoVNC window and the automatic tiers alike, starts with `browser_environment` of
  `src/reader/browser_environment.py`: only `DISPLAY`, `HOME`, `PATH`, `LANG`, `LANGUAGE`, `TZ`, `TMPDIR`,
  `XAUTHORITY`, `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS` and the `LC_` locale names. The NoVNC window draws on
  `NOVNC_DISPLAY`, the rest on the screen of the process. Measured on 2026-12-02: Chromium 148.0.7778.96 and Camoufox
  start with only `PATH` and `HOME`, and a headful window needs `DISPLAY` too.
- The image installs `novnc/chromium-policy.json` as the managed Chromium policy
  `/etc/opt/chrome_for_testing/policies/managed/ascend-web-hunter.json`. The bundled Playwright and Patchright Chromium
  is Chrome for Testing and reads only that folder, found with `strings` on the binary of revision 1223, and the
  Dockerfile refuses to build when a bundled Chromium binary does not name it. The policy sets `URLBlocklist` to
  `file://*`, `chrome://*`, `view-source:*` and `devtools://*`, and `AllowFileSelectionDialogs` to false, so a file
  dialog acts as cancelled. Chromium 147 and later blocks a `chrome://` page only with an explicit `chrome://*` entry.
  `DeveloperToolsAvailability` is not set, because its value 2 also turns off the remote debugging pipe Playwright
  drives the browser through. Measured on 2026-12-02 with the policy in a private mount: `file:///proc/self/environ`,
  `file:///etc/hostname`, a `FILE:` and a `file://localhost/` address, `chrome://version`, `chrome://newtab`,
  `view-source:` of a file and of a web page and `devtools://devtools/bundled/inspector.html` fail with
  `ERR_BLOCKED_BY_ADMINISTRATOR`, while `about:blank`, `data:` pages and `view-source:` of a `data:` page still open.
  No `chrome://` page is allowed, because the window opens only `about:blank` and the flow address. A new tab the human
  opens shows the blocked page.
- Camoufox gets no Firefox policy, because no human types into it. The address block covers the windows a human
  reaches, and the environment covers every browser.
- The proof is `tests/integration/test_novnc_window_address_block.py`. Its address tests run where the policy is
  installed, inside the image. Its environment test runs anywhere: it starts each renderer of the window's Chromium
  through a command prefix that writes the environment the renderer inherits. `/proc/<id>/environ` of the browser does
  not show it, because Chromium writes its process titles over that memory, and the page `file:///proc/self/environ`
  reads as empty, because the file reports a size of 0.

## Amendment, 2026-12-03 (security review of commit `fcc3bb4`): the human desktop starts no program

The NoVNC desktop ran the stock fluxbox of Ubuntu with its stock keys and menus. A right click on the desktop opened the
root menu and Alt+F2 started `fbrun`, so the human could run any command as `webhunter`, the user of the service, and
read its environment. Keyboard DevTools in the window was not proven blocked, and Ctrl+P opened the print preview.

- Both fluxbox start with `-rc /etc/ascend-web-hunter/fluxbox/init`, the files of `novnc/fluxbox/`, which the image
  installs owned by root and read-only for the service user. The init names its own key file, root menu, window menu,
  apps file and style overlay, turns remote actions off and keeps one workspace. The key file binds no `Exec`, no root
  menu and no workspace menu, only moving, resizing, raising and focusing windows, the window menu of the title bar and
  Alt+Tab. The root menu is empty, the window menu holds maximize, iconify, raise, lower and close, and the overlay holds
  `background: unset`, so the image no longer edits `/etc/X11/fluxbox/overlay`. The image removes `/usr/bin/fbrun`, and
  `xdg-open` and `x-terminal-emulator` are not installed, so no link can start a program either. Measured on 2026-12-03
  in a throwaway container of the image built on 2026-11-23: with the stock files Alt+F2 started `fbrun` and a right
  click opened a menu, with the new files Alt+F1, Alt+F2, Ctrl+Alt+Delete, Super+F1, Alt+Space and the left, middle and
  right click on the desktop started no process and opened no window, and with the stock overlay unedited the new init
  started no `fbsetbg` and no `sh`. fluxbox 1.3.7 still copies its stock files into `~/.fluxbox` at start and reads none
  of them, and it logs that it cannot write the read-only init.
- supervisord starts Xvfb, x11vnc, websockify and both fluxbox with `/usr/bin/env -i`, so none of them holds the service
  environment. fluxbox gets `HOME` only, which keeps the two settings folders apart, and the other programs get nothing.
  Measured: each started and served with that environment, x11vnc listened on port 5900 and websockify answered 200 for
  `vnc.html`, and a window title with Polish letters drew the same with and without `LANG`. Every program still runs as
  `webhunter`, so a program that did start could read `/proc/<id>/environ` of uvicorn. Removing every way to start a
  program is the fix, and the empty environment covers a program that reads only its own.
- The `devtools://*` entry of `URLBlocklist` closes DevTools in the window. Measured with the Chromium of revision 1223
  in the image: without the policy F12, Ctrl+Shift+I, Ctrl+Shift+J, Ctrl+Shift+C and the Inspect entry of the context
  menu each opened `devtools://devtools/bundled/devtools_app.html`, with the policy none of them did, and Patchright
  still drove the page. `DeveloperToolsAvailability` stays unset for the reason above. Chromium reads a policy from its
  command line only on Android (`CommandLinePolicyProvider`), and every Chrome for Testing of the machine reads the same
  managed folder, so no policy can apply to the window alone.
- The policy sets `PrintingEnabled` to false, so Ctrl+P opens no print preview and no print dialog with its file picker.
  No tier prints. Measured: Ctrl+P opened `chrome://print/` without the entry and nothing with it.
- The Dockerfile asks Patchright and Playwright for `chromium.executable_path` and refuses to build when either binary
  is missing or does not name `/etc/opt/chrome_for_testing/policies`. Both name
  `/ms-playwright/chromium-1223/chrome-linux64/chrome` today. Measured: the check passes on that binary and fails the
  build for a folder the binary does not name. The headless shell runs only with `PLAYWRIGHT_HEADLESS=true`, for the
  automatic tiers, which no human sees.
- The proof is `tests/integration/test_novnc_desktop.py`, which presses keys and clicks on the live desktop through
  XTEST inside the image, task 6.2 of `save-indexeddb-login-state`. In a throwaway container of the image with the
  files of this amendment mounted it passed, and with the stock desktop and the policy of commit `fcc3bb4` 10 of its
  tests and the policy test failed. Without any policy its 5 DevTools tests and its print test failed.

## Amendment, 2026-12-03 (security review of commit `eef2e50`): no process holds a service secret and the window installs no extension

`REDIS_URL`, `OBJECT_STORE_S3_ACCESS_KEY`, `OBJECT_STORE_S3_SECRET_KEY` and `EXTRACTION_LLM_API_KEY` reached the container
as variables, so uvicorn and every Playwright and Patchright driver it started held them in `/proc/<id>/environ`, which
any program running as `webhunter` can read. Patchright starts Chromium without `--disable-extensions`, and the Chrome Web
Store offered its Add to Chrome button in the window, so a human could install an extension that reads every page.

- Both compose files hand the four secrets to the container as compose secrets with an `environment:` source, the way
  `VNC_PASSWORD` already arrived, mounted at `/run/secrets/<name>`, and set only `REDIS_URL_FILE`,
  `OBJECT_STORE_S3_ACCESS_KEY_FILE`, `OBJECT_STORE_S3_SECRET_KEY_FILE` and `EXTRACTION_LLM_API_KEY_FILE`. While a
  variable is unset, compose mounts a default file instead, from `infra/web-hunter-secret-defaults/` or
  `deploy-standalone/secret-defaults/`. `src/config/secret_files.py` reads each file once when the settings load, drops
  one final line feed, applies the rules of the variable and writes nothing into `os.environ`. A secret set both ways,
  or a file setting naming no file the service can read as UTF-8 text, stops the service with a message naming the
  setting only. boto3 and the rate limiter get the values as arguments. A native run keeps the plain variables.
  Measured on 2026-12-03 with Docker Compose: an `environment:` source reads `.env` too, the file is owned by root with
  mode 0444 and holds the value with no line feed, and the configured environment of the container holds only the
  `_FILE` variable.
- Measured in throwaway containers of the image built on 2026-11-23, with the files of this change mounted over it. With
  the four secrets as `-e` variables and the policy of `eef2e50`, uvicorn and every Playwright and Patchright driver held
  all four names, and no Chromium or Camoufox process did. Started with the `_FILE` settings and the files mounted at
  `/run/secrets/`, the service read Redis from its file and `/ready` showed Redis ok, and no uvicorn, driver or browser
  process held a secret name. Chromium writes its process titles over the memory `/proc/<id>/environ` shows, so for a
  Chromium process that read is weaker, and the renderer test of the second amendment of this date proves the browser
  environment itself.
- `novnc/chromium-policy.json` sets `ExtensionInstallBlocklist` to `*`. Measured with uBlock Origin Lite on the Chrome
  Web Store: under the policy of `eef2e50` `chrome.webstorePrivate.getExtensionStatus` answered `installable` in a
  default profile and in the window context and Add to Chrome was offered, under the new policy it answered
  `blocked_by_policy` in both and the button was disabled. An unpacked extension given with `--load-extension` ran its
  worker under the old policy and none under the new one. No other setting was needed.
  Under the new policy and the `_FILE` settings the automatic tiers and the window still worked in the same container:
  `tests/integration/test_browser_ssrf.py`, `tests/integration/test_browser_guard_fetch.py`,
  `tests/integration/test_automatic_browser_display.py` and `tests/integration/test_novnc_window_teardown.py` gave 110
  passed in 398.01s.
- `tests/integration/test_process_environment.py` and the extension and policy tests of
  `tests/integration/test_novnc_window_address_block.py` prove this inside the image, and task 6.2 of
  `openspec/changes/archive/2026-12-11-save-indexeddb-login-state/tasks.md` runs them. `tests/runtime/test_compose_secrets.py` proves both
  compose files give the service no secret as a variable.

## Amendment, 2026-12-03 (security review of commit `a09b55e`): x11vnc takes no command and the window opens no untrusted page

x11vnc took remote control commands from any X client of `NOVNC_DISPLAY` through the `X11VNC_REMOTE` property and
opened a reverse connection to any address written into the `VNC_CONNECT` property of the root window, so a program on
that screen could steer it. The window still opened `chrome-untrusted://` pages, and nothing kept a guest profile or a
second person away from the human. `PROXY_URL` and `CRAWL_PROXY_URL` may hold a user name and password and still
reached the container as variables.

- supervisord starts x11vnc with `-safer -nocmds`. `-safer` is `-novncconnect -noremote` and refuses the `-gui` and the
  `-connect` file, and `-nocmds` runs no external command at all. Measured on 2026-12-03 in throwaway containers of the
  image built on 2026-11-23, x11vnc 0.9.16: with the flags of `a09b55e`, `x11vnc -display :99 -query ping` answered
  `ans=ping:<host>:99` and a `VNC_CONNECT` of `127.0.0.1:<port>` made x11vnc connect to that port, with the new flags the
  query got no answer and no connection came within 6 seconds. The viewer still connects through websockify.
- websockify keeps its command line. The brief of this review asked for `--file-only`, so that `/usr/share/novnc/` is
  served without a folder listing, but the websockify 0.10.0 of Ubuntu noble that the image installs refuses the option
  (`websockify: error: no such option: --file-only`, exit 2, measured in the image), while its server class has the
  setting and websockify 0.13.0 on PyPI offers the option. The folder holds only the public noVNC files and one link,
  `vnc_auto.html` to `vnc.html`. The owner decides how to turn the listing off.
- `URLBlocklist` adds `chrome-untrusted://*`, and the policy sets `BrowserGuestModeEnabled` and
  `BrowserAddPersonEnabled` to false. Measured with the window launcher in the image: under the policy of `a09b55e`
  `chrome-untrusted://lens/` opened and `chrome-untrusted://print/`, `chrome-untrusted://new-tab-page/`,
  `chrome-untrusted://terminal/`, `chrome-untrusted://compose/` and `chrome-untrusted://data-sharing/` failed with other
  errors, under the new policy each of them failed with `ERR_BLOCKED_BY_ADMINISTRATOR`.
- `chrome-extension://*` is not blocked, because a tier needs a component extension. Measured with the policy of this
  amendment and Playwright's Chromium started headed on the automatic screen, as the browser pool starts it: a PDF the
  page opens and a PDF it embeds both render in `chrome-extension://mhjfbmdgcfjbbpaeojofohoefgiehjai/index.html`, the
  built-in PDF viewer, and with `chrome-extension://*` added that frame became `about:blank`, the PDF was not shown and
  no download started instead. The window also runs the component extension
  `chrome-extension://nkeimhogjdpnpccoofpliimaahmaaome/background.html`. `ExtensionInstallBlocklist` still keeps every
  installed extension out.
- Both compose files hand `PROXY_URL` and `CRAWL_PROXY_URL` to the service as the secret files
  `/run/secrets/proxy_url` and `/run/secrets/crawl_proxy_url`, an empty file while a variable is unset, and the settings
  read them through `PROXY_URL_FILE` and `CRAWL_PROXY_URL_FILE` like the four secrets above. The proxy provider and the
  tunnel unwrap them only where a tier proxy or a chained listener is built, and the tunnel errors name the proxy host
  only. A secret file must be a regular file of at most 65536 bytes after its links are followed.
- Every NoVNC window of a container shares one display and x11vnc runs with `-shared`, so a human in one window sees the
  others, see ADR-022 Consequences.
- The proof is `tests/integration/test_novnc_desktop.py`, whose two x11vnc tests failed in a throwaway container with the
  `supervisord.conf` of `a09b55e` and passed with the new one, and `tests/integration/test_novnc_window_address_block.py`,
  whose policy test and `chrome-untrusted://lens/` test failed under the policy of `a09b55e` and passed under the new one.
  Task 6.2 of `openspec/changes/archive/2026-12-11-save-indexeddb-login-state/tasks.md` runs both inside the rebuilt image.

## Amendment, 2026-12-03 (security review of commit `6ea6ae4`): the window opens no extension page and the edge proxy lists no folder

The window still opened the pages of the component extensions, x11vnc would read a `~/.x11vncrc`, and websockify still
listed the folders of `/usr/share/novnc/` to everyone who reached the NoVNC address.

- `URLBlocklist` adds `chrome-extension://*` and `URLAllowlist` names
  `chrome-extension://mhjfbmdgcfjbbpaeojofohoefgiehjai`, the built-in PDF viewer, which replaces the open
  `chrome-extension://` of the amendment above. Measured in throwaway containers of the image built on 2026-11-23: with
  the block alone the PDF viewer is refused, with the allowlist a PDF renders in Playwright's and Patchright's Chromium,
  and `chrome-extension://nkeimhogjdpnpccoofpliimaahmaaome/background.html` fails with `ERR_BLOCKED_BY_ADMINISTRATOR`.
- `DeveloperToolsAvailability` stays out of the policy. Measured in the same containers: with the value `2` added and
  nothing else changed, Playwright's Chromium started its process and the launch did not finish within 7 minutes, also
  with `RemoteDebuggingAllowed` true. The service starts its browsers the same way.
  `devtools://*` stays blocked.
- supervisord starts x11vnc with `-norc`, so it reads no `~/.x11vncrc`, a file a program of the service user could write.
- The edge proxy answers no NoVNC path that ends in `/` from websockify: the `/novnc/<host name>/` routes leave such a
  path out, and the listener on port 7900 answers it 404. The NoVNC links of the service name `vnc.html`, and the client
  loads no path that ends in `/`. Measured with the websockify of the image behind a throwaway Caddy: 30 requests got a
  folder listing with the old file and none with the new one, while `vnc.html`, the client files and the WebSocket still
  answered on both listeners.

## Amendment, 2026-12-03 (live run): a PDF renders in a guarded Chromium

The managed policy left the built-in PDF viewer open, but the route guard refused every file the viewer loads, so a PDF
opened in an intervention window showed only a small empty frame.

- `src/reader/browser_guard.py` lets two kinds of request through, never a navigation. The first is a file of the
  extension `mhjfbmdgcfjbbpaeojofohoefgiehjai` or of the host `chrome://resources/`, asked for by an embedded frame whose
  address is exactly the `index.html` of that extension. The second is the stylesheet `pdf_embedder.css` of the
  extension, which sizes the page Chromium wraps around a PDF. Every other request with these schemes stays refused.
- Measured with Playwright and Patchright, Chromium 148, 48 PDFs each, 12 at a time: in both, all 696 requests of the
  viewer reported the viewer's frame, and the stylesheet was the only such request of the page around it.
- A web page cannot put the viewer page into a frame, Chromium refuses it. A viewer page opened by its own address, with
  or without a file address in its query, gets no file. A link in a PDF opens an allowed address and none of a local
  file, a `chrome://` page, another extension or a private address. `tests/integration/test_pdf_in_guarded_window.py`
  checks each of these without the managed policy, which stays the second barrier.
- http and https requests, those of the viewer included, pass the guard and the tunnel as before.

## Amendment, 2026-12-07 (release run 47878265118): the arm64 image installs the policy where its Chromium reads it

The amendments of 2026-12-03 say the bundled Chromium is Chrome for Testing and reads only
`/etc/opt/chrome_for_testing/policies`. That holds on linux/amd64 only. Playwright 1.60.0 downloads Chrome for Testing
for linux/amd64 and its own Chromium build for linux/arm64 (`chrome-linux/chrome`, marked "non-cft build" in its
registry), and that build reads `/etc/chromium/policies`.

- Measured with `strings` on the binaries of revision 1223 in the pinned base image: the amd64
  `chrome-linux64/chrome` names only `/etc/opt/chrome_for_testing/policies`, the arm64 `chrome-linux/chrome` names
  only `/etc/chromium/policies`. The release run failed in the arm64 build at the check that the binary names the
  Chrome for Testing folder, so no arm64 image without the policy was published.
- The image installs `novnc/chromium-policy.json` as `ascend-web-hunter.json` under `managed/` of both folders. The
  build reads the one policy folder each bundled Chromium binary names and refuses the image when a binary names none,
  names more than one, or names a folder without the policy.

## Context

`is_safe_external_url` resolves a hostname with `socket.getaddrinfo`, checks every address it gets back against the
loopback, private, link-local, multicast, reserved and unspecified classes, and then discards the result. The fetch
that follows resolves the same name again. Between those two lookups the authoritative DNS for the name can change
its answer, which is DNS rebinding: the validation sees a public address, the connection lands on
`169.254.169.254`, and the guard has proved nothing about the socket that actually opened.

The archived change `2026-09-18-enhance-web-search-scraping` closed the coarser half of this. Automatic redirect
following is off in the `curl_cffi` tier and each hop's `Location` is re-validated before it is followed. Its own
design records what was left: "Pinning the validated
IP through to connect time was designed but not built: no custom resolver or connector shipped, so the
DNS-rebinding window is narrowed by re-validation rather than closed."

The four tiers do not have the same options. `1-beautifulsoup` and `2-trafilatura` share `fetch_with_curl_cffi`,
which opens the connection inside this process through libcurl. `3-flaresolverr` and `5-crawlee_adaptive` fetch in
other processes. `4-playwright_stealth` and `6-novnc` fetch through a Chromium instance that `browser_pool` launches
once for the whole process.

## Decision

### D1, one lookup both validates and pins

`pin_safe_host(url)` in `src/validator/url_validator.py` resolves the host and the port implied by the URL once,
validates every address against the same predicate `is_safe_external_url` uses, and returns a frozen `PinnedHost`
carrying the host, the port and those addresses. `None` means unresolvable, non-public, no usable host or port, or a
scheme that is not http or https, and a `None` is a refusal to fetch rather than a fall-through. There is no second
resolution to disagree with the first, because the addresses the guard authorised are the addresses handed onward.

### D2, the pin reaches libcurl through `CURLOPT_RESOLVE`

`PinnedHost.curl_resolve_entries()` renders libcurl's `HOST:PORT:ADDRESS[,ADDRESS]` form, bracketing IPv6 literals
as libcurl requires, and `fetch_with_curl_cffi` writes it into the session's `curl_options` before each request it
issues, for the initial URL and for every redirect hop. libcurl consults that list before the system resolver, so
the socket opens against a validated address. curl_cffi frees the entry after each perform, so one hop's pin cannot
leak into the next.

The entry list is empty when the host is already an IP literal. There is no name for a second lookup to answer
differently, so there is nothing to pin, and the address itself was still validated.

Measured against curl_cffi 0.15.0 on 2026-09-18, with a local HTTP server and no external network. A request for a
name that does not resolve at all succeeds when its host and port carry a pin and fails with `Could not resolve
host` without one, which is the pin reaching libcurl. A pin written into `curl_options` after the session was
constructed is honoured, and replacing it for the next request is honoured too: re-pinning the same host and port to
a black-holed address made the next request time out rather than reuse the earlier address, so a later pin beats the
entry the earlier one left in libcurl's per-session DNS cache. A host that carries no new pin can still be served
from that cache within the session, which is safe in the only direction that matters: an address gets into that
cache from a lookup this process validated, during this same call.

### D3, rewriting the URL to the IP was rejected

Replacing the hostname with the validated address and setting a `Host` header is the usual pinning trick for plain
HTTP, and it breaks TLS: SNI and certificate verification both key on the name. `CURLOPT_RESOLVE` keeps the name for
the handshake and changes only where the connection goes.

### D4, the other four tiers keep pre-dispatch validation, and that is residual risk

FlareSolverr and Crawlee resolve in their own processes and expose no equivalent knob. Chromium takes
`--host-resolver-rules` on its command line, so a per-request pin there would mean a browser launch per request,
which is not a trade worth making for a local service whose browser launch already dominates that tier's latency.
All four keep the pre-dispatch `is_safe_external_url` check they have today. The rebinding window stays open for
them and is accepted, for the same reason the archived change accepted it: this service runs locally, it fetches
URLs its own operator asked for, and the metadata endpoints an attacker would aim at are not reachable from the
scrapper stack's network in the deployments this repository ships.

## Alternatives Considered

### Alternative 1: a custom resolver hook in curl_cffi
- Pros: pins without rendering a string, and would cover any future in-process client.
- Cons: `CURLOPT_RESOLVER_START_FUNCTION` is not surfaced by curl_cffi in a usable form, and a hook that must be
  installed per handle in a pooled session is more machinery than the resolve list for the same result.
- Why not: `CURLOPT_RESOLVE` is the supported path and is one line at the call site.

### Alternative 2: launch a browser per request so the browser tiers can pin too
- Pros: closes the window on four more tiers.
- Cons: a Chromium launch per read, which is the cost [ADR-005](ADR-005-strategy-budget-and-singleton-chromium.md)
  exists to avoid, against a threat this deployment does not face.
- Why not: the cost is certain and paid on every read, the benefit is a narrow window in a local service.

### Alternative 3: leave it as re-validation only
- Pros: no change at all.
- Cons: keeps a known, specified, unbuilt defence permanently unbuilt in the one place it is cheap to build.
- Why not: the in-process tiers are the ones that serve the majority of reads, and the fix is a single resolution
  moved rather than added.

## Consequences

### Positive
- Tiers 1 and 2 connect only to addresses this process validated, and a rebound answer never reaches a socket.
- The initial URL is now validated inside the fetcher as well as at the API boundary, which matters because the two
  are separated by the whole strategy chain.
- The hop check costs one resolution instead of two, because validation and pinning are the same lookup.

### Negative
- Four tiers still carry the window, and the ADR now says so in those words rather than leaving it implied.
- A host whose DNS answers legitimately change mid-read, such as a very short TTL behind a load balancer, keeps the
  addresses from the start of that request. The pin lives for one request, so the next read resolves afresh.

### Risks
- `CURLOPT_RESOLVE` is a libcurl behaviour reached through curl_cffi's `curl_options`. The tests assert both that
  the pin is handed to the transport and that a transport honouring it refuses a rebind, so a dependency upgrade
  that changes the mechanism fails the suite rather than silently unpinning the connection.

## Related

- `src/validator/url_validator.py` - `PinnedHost`, `pin_safe_host`, `_resolve_public_addresses`,
  `_is_public_address`, `is_safe_external_url`.
- `src/reader/strategies/curl_cffi_fetcher.py` - `_pin_session_to`, `fetch_with_curl_cffi`.
- `tests/reader/strategies/test_curl_cffi_ip_pinning.py` - the rebinding demonstration.
- [ADR-005](ADR-005-strategy-budget-and-singleton-chromium.md), the singleton Chromium that rules out per-request
  browser pinning.
- `openspec/changes/archive/2026-09-18-enhance-web-search-scraping/design.md`, decision D6 and its open follow-up.
