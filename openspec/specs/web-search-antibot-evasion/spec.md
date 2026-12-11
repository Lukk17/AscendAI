# web-search-antibot-evasion Specification

## Purpose

Defines how ascend-web-hunter presents itself to a target site's anti-bot defences: one internally consistent browser fingerprint shared by every browser tier, an optional and off-by-default proxy egress seam wired into all four fetch tiers, and the deliberate absence of any service-side request throttling, which is left to the deployment stack.

## Requirements

### Requirement: Coherent browser fingerprint across tiers

Every browser-based tier (Playwright, Patchright, Camoufox, Crawlee, NoVNC) SHALL be configured from a single internally consistent fingerprint set - user agent, locale, timezone, geolocation, and viewport chosen as one coherent group. The group SHALL match the tier's browser family: Chromium tiers use a Chromium group and Camoufox uses a Firefox group.

#### Scenario: Browser context uses a consistent fingerprint

- **WHEN** any browser tier creates a context
- **THEN** its locale, timezone, and geolocation belong to the same coherent fingerprint
- **AND** the user agent's implied platform matches the injected navigator fingerprint

#### Scenario: Replaying a stored session

- **WHEN** a browser tier replays a stored session that recorded its own user agent
- **THEN** that recorded user agent is used instead of the fingerprint's default, so the replayed session stays coherent with the identity that earned it

### Requirement: Mismatched fingerprint combinations are never used

Mismatched combinations (e.g. `en-US` locale with `UTC` timezone, a New York timezone with San Francisco coordinates, or a Chromium user agent in Firefox) SHALL NOT be used.

#### Scenario: Camoufox never carries a Chromium identity

- **WHEN** `4b-camoufox` runs for a domain whose stored session recorded a Chromium user agent
- **THEN** the Chromium user agent is not injected into the Camoufox context

### Requirement: Optional proxy egress, disabled by default

The service SHALL support routing fetches through a configurable proxy for all tiers (curl_cffi, Playwright, Patchright, Camoufox, Crawlee) via a single proxy abstraction. Proxy support SHALL be disabled by default and enabled only by configuration.

#### Scenario: Proxy not configured

- **WHEN** no proxy is configured
- **THEN** all tiers fetch over the host's direct egress exactly as today

#### Scenario: Proxy configured

- **WHEN** a proxy is configured
- **THEN** each tier routes its outbound fetch through that proxy

#### Scenario: Crawl proxy used only by crawls

- **WHEN** `CRAWL_PROXY_URL` is set and a crawl job and a single read run
- **THEN** the crawl job's fetches go through the crawl proxy
- **AND** the single read does not

### Requirement: No outbound self-throttling, and inbound limits only per caller

The service SHALL NOT impose per-domain rate limiting or self-throttling on the outbound fetches of single reads. Throughput control of those fetches is delegated to the deployment stack. The only request limit the service applies to callers SHALL be the inbound per-caller limit of `python-service-platform`, read from settings. Crawl jobs are the one exception to the outbound rule: they SHALL apply the per-domain crawl delay and concurrency cap of the crawl frontier.

#### Scenario: Rapid successive reads within the caller's limit

- **WHEN** many read requests are issued in quick succession and stay within the caller's configured limit
- **THEN** the service does not delay, queue, or reject them for rate-limiting reasons

#### Scenario: Reads of one domain are not throttled

- **WHEN** many reads of pages on the same domain arrive within the callers' limits
- **THEN** the service fetches each of them without waiting for an earlier fetch of that domain

#### Scenario: A caller over its limit

- **WHEN** one caller sends more read requests than its configured limit allows in the window
- **THEN** the next request answers HTTP 429 with code `rate_limited`

#### Scenario: Crawl politeness does not slow single reads

- **WHEN** a crawl job is throttling its fetches to one domain and a single read for that domain arrives
- **THEN** the single read is not delayed by the crawl's throttle

### Requirement: The inbound limit keys on the caller in front of the edge proxy

Behind the edge proxy, each copy SHALL take the caller's address from the `X-Forwarded-For` header the proxy writes, so
the inbound per caller limit counts the real caller and not the proxy. A caller SHALL NOT be able to choose its own key
by sending `X-Forwarded-For` to the proxy.

#### Scenario: Two callers behind one proxy

- **WHEN** two callers with different addresses send requests through the edge proxy
- **THEN** each has its own rate limit budget

#### Scenario: A forged header

- **WHEN** a caller sends its own `X-Forwarded-For` value to the edge proxy
- **THEN** its requests count against its real address

### Requirement: Automatic browser tiers keep their posture on their own screen

Automatic browser tiers SHALL follow the same headed or headless setting on their own screen as before, and SHALL NOT become headless because of the move. At the default settings the automatic browser screen SHALL have the same size, colour depth and rendering extensions as the screen the automatic browser tiers used before, and a window manager. A tier that measures its screen to shape its fingerprint SHALL measure the automatic browser screen.

#### Scenario: Headed by default

- **WHEN** an automatic browser tier reads a page at the default settings
- **THEN** its browser runs headed on the automatic browser screen

#### Scenario: The headless setting is still honoured

- **WHEN** `PLAYWRIGHT_HEADLESS` is true and an automatic browser tier reads a page
- **THEN** its browser runs headless and opens a window on neither screen

#### Scenario: The screen has the same shape at the default settings

- **WHEN** the service runs at the default settings
- **THEN** the automatic browser screen has the same size, colour depth and rendering extensions as the screen the human sees

#### Scenario: A browser that measures its screen

- **WHEN** a browser tier that bounds its fingerprint by the size of its screen launches at a custom `AUTOMATIC_BROWSER_DISPLAY_SIZE`
- **THEN** the bound it applies is that custom size and not the size of the screen the human sees
