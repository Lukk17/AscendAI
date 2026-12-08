# e2e fixtures

ascend-web-hunter tools (`web_search`, `web_read` via MCP; `/api/v1/web/search`, `/api/v2/web/read` via REST) take
string arguments only - no file uploads.

- `session-clear-seed.json` - a synthetic minimal `storage_state` record used by test 8
  ([../testing/8-session-clear-test.md](../testing/8-session-clear-test.md)) to seed a session for `example.net`
  directly in Redis, without a login flow, a browser tier, or a human. `docker cp`'d into the `redis` container and
  loaded via `redis-cli -x SETEX ... < file`, since piping the JSON through a shell pipe corrupts it (PowerShell
  prepends a BOM, bash treats a bare quoted string as a command).
- `session-status-expired-seed.json` - the same kind of synthetic `storage_state` record, used by test 9
  ([../testing/9-session-status-test.md](../testing/9-session-status-test.md)) to seed a deliberately stale session
  for `example.org`, `saved_at` set far outside the auth TTL so the `expired` branch of `session/status` is
  reachable without waiting 14 days for one to lapse naturally. Test 9's `active`-branch call needs a `saved_at` of
  "now" instead, which can't be a committed fixture without going stale immediately, so that JSON is built inline
  in the spec's Run section rather than checked in here.
- `session-import-mixed.json` - the full `POST /api/v2/web/session/import` request body used by test 17
  ([../testing/17-session-import-test.md](../testing/17-session-import-test.md)): a Playwright `storage_state`
  with two `example.net` cookies carrying canary values and one `example.org` cookie, so the import keeps two,
  drops one, and stores provenance `import`. Bruno does not read this file: the request file
  `docs/api/request/AscendAI/web-hunter/testing/session-import/import-mixed.yml` carries the same body inline, so
  change both together.

Reserved for future tests that might need canary content, e.g. a small static HTML page hosted under
`fixtures/static/` for an extraction-tier regression test against a known body.

## Fake site (`../fake-site/`)

The shared deterministic fake site of design D11 (`add-web-search-scraping-e2e`).
Starlette app `../fake-site/app.py`, image `../fake-site/Dockerfile`, fixture
bytes once in `../fake-site/files/`.

Loopback port: `7031`. No service in the root `AGENTS.md` uses it (9917, 7017,
7021, 7020, 9998, 7022, 5432, 6379, 6333/6334, 4566, 5001, 9080, 9020, 8191).

Control paths (never written to the request log): `GET /__requests` answers the
log per path (`method`, `path`, `if_none_match`, `if_modified_since`,
`bytes_sent`), `POST /__reset` empties it, restores every page, and also
forgets every captcha pass, every login session and token of every login area,
every pass of the two pass walls and every slider gap, `POST
/__state` switches a page between present and gone (`{"page", "present"}`) or
the product page between layouts (`{"page": "/product", "layout": 1|2}`),
and `POST /__revoke` forgets every login session and every token of the login
areas below, answers `{"revoked": true}`, so the next read of any login area
meets its login wall again. It keeps the captcha passes and the pass walls.

Canary files (served under `/files/<name>` with the Content-Type below):

| File | Canary text | SHA-256 |
|---|---|---|
| `canary.pdf` (`application/pdf`) | The HELIX-FINCH memorandum approves 12 rooftop hives above the Meridian depot for spring. | `2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241` |
| `canary.png` (`image/png`) | Mirellion | `812413e7bdf1429ae43e0d4c3009ddd4c015d6aade57854c5be606a41aca95d4` |
| `canary.zip` (`application/zip`) | CINDER-SPARROW cache holds 23 brass tokens under the north pier. | `226b8b2d11993649dcf17d3401389e49c5ca35c5f04ba9a0a786d1c4549655e1` |
| `clean-doc.docx` (Office, no macro part) | The LUMEN-BADGER protocol rests dough for 47 minutes before the second fold. | `c1d045f1b76bc36de0fa88697506ea2bce1a46ab8620f6ef2ad33695ee8f438b` |
| `macro-doc.docm` (Office, holds `word/vbaProject.bin`) | The LUMEN-BADGER macro memo signs permits after 47 minutes of review. | `afb8135937e3fd4f6f4171c9e433ab249c11a80065359494383ae037616b60e3` |
| `circuit.kicad_sch` (`text/plain`) | KICAD-CANARY net CLASS_47 assigns 0.35 mm track width to the Mirell bus. | `60ee0a22df6091f0dfa1968e2b45b18e33bbe942ff8e44f3b578818d1a9b0f18` |
| `firmware.elf` (`application/octet-stream`, `\x7fELF` header) | ELF-CANARY build 7731 for board Mirell-revC | `d64f1c87379dedcb2ac9e533207e43b343c885c364ac076adb438b99358f0a05` |
| `canary.mp3` (`audio/mpeg`, 1.2 s, one invented word spoken once) | Kaksma | `4aab0d72746265c100b3c13472fe30cef61780eaba3b26743c4ca3219f84e49f` |
| `oversized.pdf` (`application/pdf`, declared `Content-Length` 52428801, no body bytes sent) | The QUASAR-WREN memorandum files 52428801 blank pages under seal. | `5f2adbaa0ffd1f749efa1716f48b716763538a535fd8ec230cd4f3fd5b3f73a2` |

`canary.mp3` speaks its word once, generated with
`espeak -v en -s 130 -w canary.wav "kexmar"` plus `lame canary.wav
canary.mp3`. The declared word is Kaksma: ascend-audio-scribe
(`POST /api/v1/transcribe/local`, `stream=false`) transcribes the clip as
"KAKSMA", verified twice on 2026-10-19.

Canary pages (all `text/html; charset=utf-8` unless noted): `/` index,
`/article` (QUARRY-THRUSH survey, 47 nesting pairs), `/product` (layout 1, the
default: the name Brassbound Meridian Astrolabe alone in `h1.product-name`, the
price 847.25 alone in `span.price` with `USD` in its own `span.currency`, plus
JSON-LD and a description sentence that names the product, so one CSS selector per
field replays each value and spec 15 can store and replay a recipe. Layout 2 via
`/__state` changes the markup: the name in an `h2`, the price inside the sentence
`Priced at 847.25 USD.` of `p.stock-price`, so layout 1's selectors match nothing
and no selector can replay the price. Both layouts carry the SKU canary
`MRD-4471-QUILL`, in `span.sku` on layout 1 and in `p.stock-sku` on layout 2, a
value no cached answer of another schema holds, so spec 15's `sku` read proves it
read the live page),
`/product-broken` (malformed JSON-LD), `/tables` (SKU-1147/2203/3318),
`/js-only` (NIGHT-HERON ledger, 11 lanterns, script-injected only),
`/captcha-wall` (Mirell field-notes blog of 190+ extracted words with a
reCAPTCHA `g-recaptcha` widget under its comment form, keeps the
QUARRY-THRUSH canary), `/prompt-injection` (real page values Brassbound Meridian Astrolabe, 847.25 USD
beside the injection text; secret canary MOTH-SECRET-99 in the text, never a
spec expectation),
`/redirect-1` to `/redirect-2` to `/article` (302 chain),
`/redirect-blocked` (302 to the blocked name), `/private-image` (img from the
blocked name), `/script-nav` (script sets `window.location` to the blocked
name), `/crawl/` link tree down to `/crawl/a/b/c` plus `/crawl/outside` and
`/crawl/blocked-link`, `/crawl/disallowed` (see `/robots.txt`),
`/crawl/a-sitemap-only` (no page links to it, only `/sitemap.xml` lists it, canary
`The KESTREL-BUOY register lists 19 marker buoys moored off the Mirell south point.`), `/wall-ko`
(Korean captcha: captcha image, `captcha_answer` text input, the Korean phrase
`로봇이 아님을 확인하십시오. 계속하려면 상자를 선택하십시오.`, no vendor marker),
`/wall-tr` (Turkish login: the sentence `Giriş yapmak için kutuyu işaretleyin.`
with a password input and a `captcha` input), `/wall-header` (403 plus
`cf-mitigated: challenge`, body `Full article text behind the wall.`),
`/wall-vendor-thin` (thin page whose only vendor marker is the catalogued
DataDome script `js.datadome.co/tags.js`, body `Loading, please wait.`),
`/wall-oversized` (recaptcha vendor script inside the first
`CHALLENGE_DETECTION_MAX_BYTES` with a body longer than that, canary
`Type the letters shown in the image above to continue.`),
`/turnstile-wall` (thin page with a `cf-turnstile` div and no script, canary
`Please confirm you are human to continue.`),
`/article-ja` (Japanese survey article of a dozen paragraphs with a six-link
archive nav, keeps `QUARRY-THRUSHの調査で47組の営巣を確認した。`),
`/article-ar` (Arabic survey article of seven paragraphs with a six-link
archive nav, keeps `سجل مسح QUARRY-THRUSH 47 زوجا معششا.`),
`/prose-captcha` (QUARRY-THRUSH canary plus `The essay uses the word captcha
only as prose.`), `/rich-403` (403, members article of ten paragraphs with a
22-link archive nav, keeps `Long rich member article text.`),
`/robots.txt` (`text/plain`, disallows `/crawl/disallowed`, names the sitemap by its full
address built from the request's `Host`, so `http://e2e-fake-site:7031/sitemap.xml` inside the
network), `/sitemap.xml` (`application/xml`, lists `/crawl/`, `/crawl/a`, `/crawl/outside` and
`/crawl/a-sitemap-only` by their full addresses, never a page deeper than depth 1 by links, because
a sitemap address enters the crawl at depth 1), `/oversized-declared` (large body with `Content-Length`),
`/oversized-undeclared` (chunked, no `Content-Length`), `/slow` (streams one
chunk per second, no `Content-Length`), `/pdf-link-blocked` (its own canary
sentence plus a `.pdf` link to `http://e2e-fake-site-blocked:7031/files/canary.pdf`).

Two paths serve the download specs (spec 23 and the download part of spec 11). Both are content paths, so the request log records them:

- `/walled-file.pdf` answers HTTP 200 `text/html; charset=utf-8` with the `/turnstile-wall` page, read from `../fake-site/pages/turnstile-wall.html` and not copied, so a download of it meets a wall where a file was asked for.
- `/gate/canary.pdf` answers, without the cookie `e2e_gate=open`, the `/turnstile-wall` page plus one button that sends `POST /gate/open`. That call sets the cookie `e2e_gate=open` for the fake site host with the path `/` and answers 303 back to `/gate/canary.pdf`. With the cookie the path answers the bytes of `canary.pdf` with `application/pdf`, SHA-256 `2bc862e020ebc64fff60bafefa8361b8338520452966184963061cb427851241`. The button has a fixed size and a secondary marker beside it (see the layout below), so `../harness/novnc_driver.py click-gate` can press it.

Walls a script can solve inside a NoVNC window. They are built in `../fake-site/app.py`, not under `../fake-site/pages/`, because their markers and the slider gap come from code. Every request to them is a content request, so the request log records it.

- `/captcha/<kind>/` with the kind `hcaptcha`, `turnstile`, `recaptcha` or `slider`. Without a valid pass cookie it answers HTTP 403 with a wall page: the title `Human check`, the heading `Verify you are human`, and a form that posts to `/captcha/<kind>/verify`. With the cookie `e2e_captcha_<kind>`, holding a random value the fake site issued and keeps in memory, it answers HTTP 200 with a content page: the title `Mirell harbour ledger`, four paragraphs of article text, six links, and no script, form or captcha markup. An unknown kind answers 404.
- The three vendor walls load the real vendor script and widget with the vendor's documented test site key and a submit button: hCaptcha (`js.hcaptcha.com/1/api.js`, `h-captcha`, site key `10000000-ffff-ffff-ffff-000000000001`), Cloudflare Turnstile (`challenges.cloudflare.com/turnstile/v0/api.js`, `cf-turnstile`, site key `1x00000000000000000000AA`, always passes) and reCAPTCHA v2 (`www.google.com/recaptcha/api.js`, `g-recaptcha`, site key `6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI`). `POST /captcha/<kind>/verify` sends the vendor's test secret and the posted token (`h-captcha-response`, `cf-turnstile-response` or `g-recaptcha-response`) to the vendor's siteverify address with a 10 second timeout. Only an answer with `success` true sets the pass cookie (path `/captcha/<kind>/`, HttpOnly) and answers 303 to `/captcha/<kind>/`. A missing or refused token, or a vendor that cannot be reached, answers 303 back to the wall with no cookie. So the fake site container needs outbound HTTPS to the three siteverify addresses, and the browser of `ascend-web-hunter` needs it to the three script hosts.
- The slider wall is the fake site's own captcha, with no outside service. It shows a track 400 pixels wide, a 40 pixel piece at its left end and a dark gap at a random offset the fake site picks on every render. Each render gets its own random render id in the hidden field `captcha_render`, and the fake site remembers the gap of each render id, the last 256 renders at most, so two readers of the wall never overwrite each other's gap. Dropping the piece posts the render id and the offset of the piece's left edge in the field `captcha_offset`. A drop within 6 pixels of the gap of that render passes, sets the cookie and answers 303 as above. Any verify spends the gap of its render id, so a second verify of the same render fails, and an unknown or missing render id never passes. No control path tells the gap: `../harness/novnc_driver.py` finds it on the screen by its colour.
- `/app/feed` answers, without a valid `e2e_session` cookie, 302 to `/app/login?next=/app/feed`. With it, HTTP 200 with the title `Mirell field journal`, the canary `The WREN-HARBOUR journal records 23 lantern repairs on the north quay in May.`, four paragraphs and six links.
- `GET /app/login` answers HTTP 200 with the title `Sign in` and one form: a user name input, a visible password input, the hidden field `next` and a submit button. `POST /app/login` compares the posted values with `../fake-site/fixtures/login.json` (user `e2e-user`, test values only, not a real account). A match sets `e2e_session` (a random value kept in memory, path `/`, HttpOnly) and answers 303 to `next`, which must be a path of this site. An address with a scheme (`https://host/feed`, `javascript:alert(1)`), `//host`, a relative path without the leading `/` (`app/feed`), a backslash or a line break answers 400 with no cookie. A missing or empty `next`, on `GET /app/login` and on `POST /app/login` alike, falls back to `/app/feed`. A mismatch answers 401 with the login page and the line `The user name or password is wrong.`

Five more login areas keep the proof of a login where real sites keep it, and two pass walls keep a captcha pass the way some real walls do. Each signs in with the same test user of `../fake-site/fixtures/login.json`, draws the same markers as `/app/login` or the gate wall, and has its own canary word on its protected page, listed in the table below. A wrong user name or password answers 401 with no proof, and a `next` that is not a path of the area's site is refused as on `/app/login`.

- `js-cookie`, under `/app-js/`. `/app-js/feed` answers, without a valid `e2e_js_session` cookie, 302 to `/app-js/login?next=/app-js/feed`. The login page's own script sends the form as a fetch `POST /app-js/api/login`, which answers JSON with a token and no `Set-Cookie`, and the script then sets `e2e_js_session` with `document.cookie` (path `/`, not HttpOnly) and opens `next`.
- `local-storage`, under `/app-ls/`. `/app-ls/feed` is a script shell with the title `Mirell field journal` and the line `Loading the journal.`. Its script reads the token from `localStorage` under `e2e_ls_token`. With no token it replaces the page with `/app-ls/login?next=/app-ls/feed`, the login wall. With a token it calls `GET /app-ls/api/feed` with `Authorization: Bearer <token>` and draws the journal from the JSON answer, and a 401 there removes the token and opens the login page. The login posts to `/app-ls/api/login` as above and keeps the token in `localStorage`. No cookie is ever set.
- `indexeddb`, under `/app-idb/`. The same shell and API as `local-storage`, but the token sits in IndexedDB the way Firebase Auth stores it: database `firebaseLocalStorageDb`, object store `firebaseLocalStorage` with the key path `fbase_key`, one record with the key `firebase:authUser:e2e-fake-api-key:[DEFAULT]` and the value `{"uid": "e2e-user", "stsTokenManager": {"accessToken": <token>}}`.
- `sub-domain`, on the host names `auth.e2e-fake-site.home.arpa` and `www.e2e-fake-site.home.arpa`. `/sso/feed` answers only on `www`, and without a valid `e2e_sso_session` cookie it answers 302 to `http://auth.e2e-fake-site.home.arpa:<port>/sso/login?next=<the www feed address>`. The login page and its `POST` answer only on `auth`. A match sets `e2e_sso_session` with `Domain=e2e-fake-site.home.arpa` (path `/`, HttpOnly) and answers 303 to `next`, which must be an `http` or `https` address on the `www` host with no user part. Any other host answers 404. `home.arpa` is a public suffix (RFC 8375), so a browser keeps that cookie for the whole site and sends it to `www`, and the service keys both host names by the site `e2e-fake-site.home.arpa`. A headless Chromium test, `../fake-site/tests/test_login_areas_browser.py`, checks that the browser keeps the cookie for `e2e-fake-site.home.arpa` and refuses one for `home.arpa`, for `arpa` and for the one-label `e2e-fake-site`.
- `short-login`, under `/short/`. The same server cookie login as `/app/`, with the cookie `e2e_short_session`, which lives `E2E_SHORT_LIFETIME_SECONDS` seconds: the fake site sends it with that `Max-Age` and refuses the token on the feed once that time has passed since the sign in.
- `ua-pass`, under `/ua-pass/`. Without a valid `e2e_ua_pass` cookie it answers HTTP 403 with the `/turnstile-wall` page plus one button `I am human, open the page` that sends `POST /ua-pass/verify`. That call sets `e2e_ua_pass` (path `/ua-pass/`, HttpOnly), remembers the `User-Agent` header of the call, and answers 303 back. The content page answers only when the cookie comes with the same `User-Agent`.
- `short-pass`, under `/short-pass/`. The same wall and button, with the cookie `e2e_short_pass` (path `/short-pass/`), which lives `E2E_SHORT_LIFETIME_SECONDS` seconds like `e2e_short_session`.

`E2E_SHORT_LIFETIME_SECONDS` is read from the fake site's environment when it starts, a whole number above 0, 60 when it is not set. Any other value stops the fake site at startup. The spec docker run leaves it unset.

| Area | Profile in the specs | Canary text |
|---|---|---|
| `js-cookie` | `e2e-js` | The CORMORANT-LEDGE journal records 17 net repairs on the west slipway in April. |
| `local-storage` | `e2e-ls` | The PUFFIN-CAPSTAN journal records 41 rope splices in the Mirell boat store. |
| `indexeddb` | `e2e-idb` | The SKUA-BEACON journal records 29 lamp wicks trimmed on the outer mole in August. |
| `sub-domain` | `e2e-sso` | The SANDPIPER-WINCH journal records 12 hull patches at the Mirell dry dock in July. |
| `short-login` | `e2e-short` | The DUNLIN-HAWSER journal records 8 anchor chains checked at the Mirell pier. |
| `ua-pass` | `e2e-ua` | The GUILLEMOT-RUDDER ledger lists 36 oar locks oiled in the Mirell boat shed. |
| `short-pass` | `e2e-short-pass` | The FULMAR-TILLER ledger lists 27 buoy lights tested off the Mirell point. |

Content canaries of the captcha pages, one per kind:

| Kind | Canary text |
|---|---|
| `hcaptcha` | The OSPREY-LANTERN ledger lists 31 ferry crossings logged at Mirell harbour in March. |
| `turnstile` | The TERN-COMPASS ledger lists 14 tide gauges read at the Mirell breakwater at dawn. |
| `recaptcha` | The GANNET-ANVIL ledger lists 58 rope coils stored in the Mirell net loft. |
| `slider` | The PETREL-SPINDLE ledger lists 9 signal flags mended in the Mirell sail shed. |

Marker layout. `../fake-site/fixtures/novnc-layout.json` is the one place every size and offset is named, and both `../fake-site/app.py` and `../harness/novnc_driver.py` read it. Each marker is a square of 16 by 16 pixels in one pure colour: primary `rgb(255,0,255)`, secondary `rgb(0,255,255)`, tertiary `rgb(255,255,0)`. A side marker sits 24 pixels left of the top left corner of its element. The vendor walls draw a primary marker beside the widget container and a secondary marker beside the 200 by 40 pixel submit button. The widget container has the fixed size `widget_size_px`, 304 by 78 pixels, the largest of the three vendor widgets, so the button below it stays where it was when the vendor script draws its widget. The slider wall draws a primary marker inside the piece, 12 pixels from its top left corner, and a secondary marker beside the left end of the track. The slider colours are named there too: the track `track_color` `rgb(221,221,221)`, the gap `gap_color` `rgb(85,85,85)` and the piece `piece_color` `rgb(34,136,85)`. The login page draws a primary marker beside the 260 by 32 pixel user name input, a tertiary marker beside the password input and a secondary marker beside the button. The gate wall draws one secondary marker beside its button. The checkbox click points inside the vendor widgets (`widget_click_px`) were measured on a live run on 2026-11-23, as the centre of the drawn checkbox from the top left corner of the widget container: hCaptcha 31 by 37 pixels, Turnstile 24 by 33 pixels (its check mark, the test key passes with no click), reCAPTCHA 27 by 37 pixels. The driver clicks a vendor widget only once the widget area in the noVNC screen holds at least 1000 pixels that differ from the white page, because the first frame noVNC sends can show the markers before the widget. It then waits until the widget area holds at least 40 green check mark pixels, green above red by 60 and above blue by 30. The measured marks held 68 (hCaptcha), 121 (reCAPTCHA) and 610 (Turnstile) such pixels, and an unsolved widget held none. A Turnstile widget that already shows its mark is not clicked.

Rebuild the image `e2e-fake-site:latest` after any change under `../fake-site/`. The pytest suite `../fake-site/tests/` runs the service scorer of `src/reader/cloudflare/challenge_signals.py` over every page above: each captcha wall and pass wall scores a captcha wall, every login page is a login wall and a feed read that lands on it a login landing, the script shell before its script ran is not accepted, and every content page and feed are accepted.

The challenge pages above live as one file each under `../fake-site/pages/`
(served unchanged by `../fake-site/app.py` with the status and headers named
here) and are judged by the unit test
`tests/reader/cloudflare/test_fake_site_verdicts.py`, which runs `assess` over
every file: wall verdicts for `/wall-ko` (`captcha`), `/wall-tr` (`login`),
`/wall-vendor-thin`, `/wall-header`, `/wall-oversized` and `/turnstile-wall`, and the
wall pages of `/walled-file.pdf` and `/gate/canary.pdf` without the cookie, content verdicts for `/captcha-wall`, `/article-ja`, `/article-ar`,
`/prose-captcha` and `/rich-403`.
