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

Both compose files SHALL hand `REDIS_URL`, `OBJECT_STORE_S3_ACCESS_KEY`, `OBJECT_STORE_S3_SECRET_KEY` and `EXTRACTION_LLM_API_KEY` to the container as compose secret files and never as variables, and the settings SHALL put nothing into the process environment, so neither uvicorn nor any driver or browser it starts holds one in its environment.

#### Scenario: The processes of the container

- **WHEN** the container runs from either compose file with every secret set in `.env`, and the automatic tiers and a NoVNC window run
- **THEN** neither uvicorn nor any Playwright, Patchright or Camoufox driver or browser process holds `REDIS_URL`, `OBJECT_STORE_S3_ACCESS_KEY`, `OBJECT_STORE_S3_SECRET_KEY`, `EXTRACTION_LLM_API_KEY` or `VNC_PASSWORD` in its environment

### Requirement: A secret is read from the file its file setting names

The settings SHALL read each of those four secrets from the file its `<NAME>_FILE` setting names when that setting is set, once when they load, with the rules of the variable and one final line feed dropped. A secret and its file setting both set, or a file setting naming no file the service can read as UTF-8 text, SHALL stop the service at startup with a message that names the setting and never the value or the path.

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

### Requirement: The NoVNC Chromium installs no extension

The managed Chromium policy SHALL set `ExtensionInstallBlocklist` to `*`, so no extension installs in a NoVNC window, from the Chrome Web Store or from any other source.

#### Scenario: The Chrome Web Store in the window

- **WHEN** a human opens the Chrome Web Store page of an extension in a NoVNC window inside the image
- **THEN** the store reports the extension as blocked by policy and its Add to Chrome button is disabled

#### Scenario: An extension on the command line

- **WHEN** the Chromium of a NoVNC window starts with an unpacked extension on its command line inside the image
- **THEN** the extension runs no worker
- **AND** a web page still opens in the window
