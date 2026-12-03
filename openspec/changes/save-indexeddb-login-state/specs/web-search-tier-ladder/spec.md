## ADDED Requirements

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

Every browser the service launches SHALL start with an environment of only `DISPLAY`, `HOME`, `PATH`, `LANG`, `LANGUAGE`, `TZ`, `TMPDIR`, `XAUTHORITY`, `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS` and the `LC_` locale names. The image SHALL install a managed Chromium policy that blocks `file://`, `chrome://`, `view-source:` and `devtools://` addresses and the file dialog in every Chromium a human can type into.

#### Scenario: The environment of a window

- **WHEN** the service environment holds `REDIS_URL` and a NoVNC window opens
- **THEN** no process of the window's browser holds `REDIS_URL` or its value

#### Scenario: A local file in the window

- **WHEN** a human opens `file:///proc/self/environ` in a NoVNC window inside the image
- **THEN** the browser refuses it with `ERR_BLOCKED_BY_ADMINISTRATOR`
- **AND** a web page still opens in a new tab
