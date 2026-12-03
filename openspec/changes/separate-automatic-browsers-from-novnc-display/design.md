## Context

Every statement here was read from the code on 2026-11-08. Task 1.1 read the same lines again on 2026-11-18 at commit `2a906a7`, the edge proxy commit of `scale-web-hunter-across-containers`, and the line numbers below are those of that commit, before this change edited the files.

`scale-web-hunter-across-containers` (task 0.2), read 2026-11-18: every file change of it is applied (commit `2a906a7`), and only its live tasks are open. Its lines sit in the same `ascend-web-hunter` environment blocks of both compose files and the same NoVNC blocks of both `.env.example` files as the lines of this change. Each of its copies runs its own two screens, and the edge proxy routes `/novnc/<host name>/` to the human screen of that copy, the only screen x11vnc shows.

How it works today, under `apps/ascend-web-hunter`:

- `supervisord.conf` starts one screen: `Xvfb :99 -screen 0 %(ENV_NOVNC_DISPLAY_SIZE)sx24 -ac +extension GLX +render -noreset` (line 9), then `x11vnc -display :99` (line 14), `fluxbox -display :99` (line 19), websockify on port 7900, and uvicorn last.
- `Dockerfile` line 82 sets `ENV DISPLAY=:99`. `x11vnc` and fluxbox name their display on the command line, so that `ENV` line matters only to the uvicorn process and the browsers it starts. Line 83 sets `NOVNC_DISPLAY_SIZE=1920x1080`. The runtime image installs `xvfb`, `x11vnc`, `novnc`, `websockify`, `fluxbox`, `dbus-x11` and `supervisor`, and sets `DBUS_SESSION_BUS_ADDRESS=autolaunch:`.
- Nothing in `src/` sets `DISPLAY`. Every browser takes it from the process environment.
- `config.py` holds `NOVNC_DISPLAY_SIZE` (line 128, validated at line 891) and `PLAYWRIGHT_HEADLESS` (default `False`, "keeps the stealth posture").
- `docs/configuration.md` says `false` is the stealth-friendly posture and `true` is only for a host with no display server. `docs/architecture/arc42/09-architecture-decisions.md` records that headless Chromium is detectable by advanced web application firewalls.

Which code opens which browser:

| Tier or path | Launch site | Headed setting | Screen today |
| :--- | :--- | :--- | :--- |
| `1-beautifulsoup`, `2-trafilatura` | no browser, `curl_cffi_fetcher.py` | none | none |
| `4-playwright_stealth` | one shared Chromium, `src/runtime/browser_pool.py` line 75, started at service start (`src/main.py` line 114) | `PLAYWRIGHT_HEADLESS` | `:99` by inheritance |
| `4a-patchright` | one Chromium per read, `patchright_strategy.py` line 86 | `PLAYWRIGHT_HEADLESS` | `:99` by inheritance |
| `4b-camoufox` | one Firefox build per read, `camoufox_strategy.py` line 24 (`_launch_kwargs`), used at lines 50 and 61 | `PLAYWRIGHT_HEADLESS` | `:99` by inheritance |
| `5-crawlee_adaptive` | Crawlee, `crawlee_strategy.py` line 115 | `PLAYWRIGHT_HEADLESS` | `:99` by inheritance |
| `6-novnc` and `POST /api/v2/web/session/establish` (`src/session/session_manager.py` line 91) | one Chromium per flow, `_run_window` in `novnc_strategy.py` line 565, launch at line 568 | `headless=False`, fixed | `:99` by inheritance |

Screenshots go through the `screenshot_page` of the three strategies that have one. Crawl jobs read through `WebReader` (`src/crawl/worker.py` line 150), so they take the same ladder. No automatic launch passes a window position, so the window manager places those windows. NoVNC windows get `--window-position` and `--window-size` from `src/reader/novnc/window_layout.py`. A file download (ADR-020) runs the same browser tiers through `src/download/downloader.py`, its browser download step uses the shared Chromium of `4-playwright_stealth` (`src/download/browser_download.py` line 204), and its human help step hands the target to `6-novnc`.

Library facts read from the installed packages:

- Camoufox 0.5.8 measures the screen from the Python process. `camoufox/display.py` line 55 calls `screeninfo.get_monitors()`, `camoufox/utils.py` line 1105 builds the screen bound from it through `get_screen_cons` (line 461), and lines 1151 and 1152 clamp the claimed screen to that size. Confirmed 2026-11-18 against the installed `camoufox==0.5.8`, the version `pyproject.toml` pins. It does not read a `DISPLAY` passed only to the browser launch.
- Playwright 1.60 replaces the whole environment when `env` is given. In `playwright==1.60.0`, `driver/package/lib/coreBundle.js` line 38345 in `_launchProcess`, the browser launch, reads `options2.env ? envArrayToObject(options2.env) : process.env` (line 42578, named here before, is the same line in the Electron launcher). The NoVNC launch runs through `patchright==1.60.0`, whose `_launchProcess` reads the same expression at line 39686 of its own `coreBundle.js`. `env=None` keeps `process.env`. Confirmed 2026-11-18 against the installed packages, the versions `pyproject.toml` pins.
- `fingerprint.py` sets a 1920x1080 viewport, which equals the default screen.

What is not read from code: that fluxbox gives the input focus to a new window. That is the fluxbox default as far as I know, and the owner reported the symptom. Task 2.1 reproduces the windows on the human screen with a failing test before anything is fixed.

## Goals / Non-Goals

Goals:

- Only NoVNC windows appear on the screen the human sees.
- Every automatic browser keeps its headed posture and its screen shape.
- A browser launch added later is safe by default.

Non-Goals:

- No per-flow screen. ADR-013 already rejected one Xvfb, x11vnc and websockify per flow.
- No change to window placement, the NoVNC address, flow records, or any HTTP or MCP field.
- No readiness probe for either screen. A dead Xvfb is restarted by supervisord exactly as today.
- No change to `PLAYWRIGHT_HEADLESS`.

## Decisions

### D1: The automatic screen is the process default, and only the NoVNC launch names the human screen

`supervisord.conf` gives the uvicorn program `environment=DISPLAY="%(ENV_AUTOMATIC_BROWSER_DISPLAY)s"`, and the Dockerfile drops `ENV DISPLAY=:99`. The NoVNC launch passes `env` with `DISPLAY` set to `settings.NOVNC_DISPLAY` on a full copy of `os.environ`, built by one small pure function, because Playwright replaces the whole environment. With `NOVNC_DISPLAY` empty it passes no `env` at all.

Why this way round:

- The four automatic tier files need no change.
- Camoufox measures the screen from the process environment, so a per-launch `env` on the automatic tiers would give it the wrong screen size.
- The failure mode is safe. A launch that says nothing goes to the invisible screen.

Rejected: setting `DISPLAY` per launch on the automatic tiers (four launch sites plus Crawlee options, wrong for Camoufox, and the unsafe default stays). Rejected: changing `os.environ["DISPLAY"]` around the NoVNC launch (process-wide, so a concurrent automatic launch would race onto the human screen).

Amendment, 2026-12-03, commit `fcc3bb4` (ADR-012). No browser gets a full copy of `os.environ` any more. Every browser launch, the four automatic tiers and the NoVNC window alike, passes `env=browser_environment(os.environ)` of `src/reader/browser_environment.py`, a short list of variables with the `DISPLAY` of the service process in it. The NoVNC launch also passes `display=settings.NOVNC_DISPLAY`, which replaces that `DISPLAY` unless it is empty. The automatic tiers still name no screen of their own, so Camoufox measures the screen it draws on, and only the NoVNC launch names the human screen.

### D2: What must stay headed and what moves

| Browser | Headed | Screen after this change | Reason |
| :--- | :--- | :--- | :--- |
| `4-playwright_stealth` | yes, by `PLAYWRIGHT_HEADLESS` | automatic | Headless Chromium is detectable. No human needs to see it. |
| `4a-patchright` | yes, by `PLAYWRIGHT_HEADLESS` | automatic | Same. |
| `4b-camoufox` | yes, by `PLAYWRIGHT_HEADLESS` | automatic | Same, and it needs a real screen to measure. |
| `5-crawlee_adaptive` | yes, by `PLAYWRIGHT_HEADLESS` | automatic | Same. |
| `6-novnc` | yes, fixed | human | A human has to see and use it. It is the only browser that stays on the human screen. |

Owner decision C of 2026-11-18 adds the file download path of ADR-020 to the spec text beside the read path: its browser tiers and its browser download step, which uses the shared Chromium of `4-playwright_stealth`, draw on the automatic screen, and its human help step opens a `6-novnc` window on the human screen. No download file changes, because every one of those launches already goes through a launch site of the table above.

Headed does not mean visible to a person. It means the browser runs in its normal mode and draws to an X server. The second screen keeps that and removes the viewer.

### D3: The second screen copies the first, including its window manager

A new supervisord program runs Xvfb with the same arguments as the first (`-screen 0 <size>x24 -ac +extension GLX +render -noreset`). A second fluxbox runs on it. With this, the only thing that changes for an automatic browser is the number in `DISPLAY`. Depth, GLX, the render extension and window management stay as they are, so no fingerprint comparison is needed to trust the move.

A screen with no window manager would save one small process, but it changes how windows are mapped and sized, which nobody has measured. It is not worth the risk for that saving.

Review fixes of 2026-11-18. Both fluxbox programs run as `webhunter` and would write their settings into the same `/home/webhunter/.fluxbox` on the first start, at the same moment. The second one gets `environment=HOME="/home/webhunter/.automatic-screen"`, a folder the Dockerfile creates with mode 0700 for `webhunter`, so each keeps its own settings. supervisord starts a program at its priority but does not wait for the Xvfb of the same screen to accept connections, so a fluxbox that starts first exits at once. Both fluxbox programs get `startretries=10`, so supervisord keeps starting them until their screen is up instead of giving up after its default of 3 tries.

Rejected alternatives:

- Headless mode for automatic tiers: detectable, and against `PLAYWRIGHT_HEADLESS`.
- Camoufox `headless="virtual"`: covers one tier only, starts one Xvfb per launch, and its own comment (`camoufox/utils.py` lines 1149 and 1150) says that 1x1 screen is not a real screen.
- A second `-screen` in one Xvfb (`:99.1`): one X server has one input focus, so focus could still be taken.
- A fluxbox rule, another workspace, or an off-screen position: the windows still share the server, and focus or visibility can still leak.

### D4: Settings

Every value with a default is a setting, as in `scale-web-hunter-across-containers` D13.

| Variable | `config.py` default | Image and compose default | Read by |
| :--- | :--- | :--- | :--- |
| `NOVNC_DISPLAY` | empty | `:99` | supervisord (Xvfb, x11vnc, fluxbox) and the NoVNC launch |
| `AUTOMATIC_BROWSER_DISPLAY` | empty | `:98` | supervisord (Xvfb, fluxbox, uvicorn `DISPLAY`) and the startup check |
| `AUTOMATIC_BROWSER_DISPLAY_SIZE` | `1920x1080` | `1920x1080` | supervisord (Xvfb) and the startup banner |

The two screen names default to empty in `config.py` so a native run keeps using the display of its own process, and the NoVNC window still opens on a developer's desktop. The Dockerfile sets all three with `ENV`, as it does `NOVNC_DISPLAY_SIZE`, because supervisord needs them even in a container started without compose. Both compose files pass `${VAR:-default}`.

`AUTOMATIC_BROWSER_DISPLAY_SIZE` is separate from `NOVNC_DISPLAY_SIZE` because an operator who enlarges the human screen to fit more windows should not change what automatic browsers look like. An operator who has already changed `NOVNC_DISPLAY_SIZE` must set the new setting too if automatic browsers should keep that size. The change log says so.

### D5: Startup refusal

`config.py` refuses, in the style of `_validate_novnc_display_size`:

- a screen name that does not match a colon and digits, because the value goes onto a supervisord command line
- the two names being equal, because the isolation would then be silently off
- exactly one name set, because the isolation could not be guaranteed
- a size that is not `<width>x<height>`

`parse_display_size` and the size format check are reused, not copied. Both live in `src/config/display.py` with the pair rule `check_display_pair`. `config.py` calls them for `NOVNC_DISPLAY_SIZE`, `AUTOMATIC_BROWSER_DISPLAY_SIZE` and the pair, and `src/reader/novnc/window_layout.py` takes `parse_display_size` from there instead of its own copy. A size must be two whole numbers above zero, and a screen name may not have a leading zero, so `:099` cannot alias `:99`.

Owner decision A of 2026-11-18: `docker-entrypoint.sh` runs the same check before it hands off to supervisord, so the rule exists once and no copy of it is written in shell. The entrypoint runs `python -m src.config.startup_check`, which imports `src.config.config` and so builds the same `Settings` uvicorn builds. A refused value stops the container with its message before Xvfb or x11vnc receives it. Because the whole settings object is built, every refused setting, not only the screen settings, now stops the container at the entrypoint instead of leaving uvicorn failing under supervisord.

`check_display_pair` takes the keyword `allow_unset`. `config.py` passes `True`, because both names empty is the rule for a run outside the container. `src.config.startup_check` runs only at the container start, and after it builds the settings it calls the same function with `False`, so a container with both names empty stops with a message that names both settings. Without that, both Xvfb would start on the default screen `:0`, x11vnc would take `-forever` as its screen name, and uvicorn would get an empty `DISPLAY`, so every headed browser tier would fail with no clear cause. The rule still lives in one function, and the shell holds no copy of it (decision A).

The refusal message carries the messages of the refused settings only, each with the name of its setting, never the refused value. A pydantic error prints the input value by default, and a value such as an API key would then reach `docker logs`.

### D6: Banner

`startup_banner.py` line 214 prints `NoVNC display` with the size only, and spec 20 parses that line with a pattern for `<width>x<height>`, so it does not change. A new line `Automatic browser display` carries the `DISPLAY` the service process really has and the size, for example `:98 1920x1080`, or `the display of the service process` while `AUTOMATIC_BROWSER_DISPLAY` is empty. The process `DISPLAY` is what the browsers use, so the banner reads it rather than the setting. When the setting is set and the process `DISPLAY` differs from it, which means supervisord did not pass it on, the line shows a warning that names the setting.

### D7: Security

- x11vnc stays attached only to the human screen, so the viewer loses sight of automatic browsers, which can hold pages opened with stored login sessions. Today a person on the viewer can see those.
- A login typed by a human can no longer land in an automatic browser because of a focus change.
- No port is added. The second screen is reachable only by processes inside the container, through its socket in `/tmp/.X11-unix`, the same as the first. It keeps `-ac`, like the first.
- Unit tests pin that only one `x11vnc` program exists and that it names the human screen.

Security check of the startup refusal, 2026-11-18. The entrypoint check of D5 sends every refusal message to `docker logs`, so a message must never carry a value:

- `ascend-python-common` 2.1.0, not yet released, sets pydantic's `hide_input_in_errors` on `ServiceSettings` and gains `url_origin`, which keeps the scheme, host and port of a URL and never its user part, path or query. The refusals of `OTEL_EXPORTER_OTLP_ENDPOINT` in the library and of `NOVNC_PUBLIC_URL` in this service show the value through it, so the rule lives once for all four Python services.
- `src.config.startup_check` prints the setting name and message of each refused setting, the text of a plain `ValueError` (a value that pydantic-settings cannot parse names only the field), and only the type name of any other exception.
- The VNC password reaches x11vnc through a file written by the shell builtin `printf` under `umask 077` and the option `-passwdfile`, never through a command line, and the entrypoint unsets `VNC_PASSWORD` and `VNC_PASSWORD_FILE` before anything else starts. A value the x11vnc password file would read differently is refused, and so is a value of only spaces, a value that starts or ends with a space or a tab, and a value of more than 1000 bytes. Every refusal prints one fixed message and happens before anything is written. Recorded as the 2026-11-18 amendment of ADR-003.
- Security re-check, 2026-11-18. `VNC_PASSWORD` sat in the configured environment of the container, so `docker inspect` and every `docker compose exec` session showed it. Decision of the coordinator: both compose files hand it over as the compose secret `vnc_password_from_env` with the source `environment: VNC_PASSWORD` (Docker Compose 2.6.0 or newer), and set `VNC_PASSWORD_FILE=/run/secrets/vnc_password`. Compose stops the start when the variable of an environment secret is unset and creates no file when it is empty (Docker Compose 5.7.1 source, `pkg/compose/secrets.go`), so the service picks its secret as `vnc_password${VNC_PASSWORD:+_from_env}` and, while `VNC_PASSWORD` is unset or empty, mounts the empty file `infra/web-hunter-vnc/no-password` (`vnc/no-password` in the bundle, a byte-identical copy). `.env` stays as it is. `/run/vnc` becomes a memory-only file system (tmpfs) owned by uid and gid 10001 with mode 0700, so the file x11vnc reads never reaches the host disk. The compose copy at `/run/secrets/vnc_password` still lives in the writable layer of the container, as recorded in the ADR-003 amendment.
- Final security check, 2026-11-18. The bundle image tag moves to `v0.0.16` ahead of the release, because the published `v0.0.15` ignores `VNC_PASSWORD_FILE` and would run the desktop open under the new compose file, while a missing `v0.0.16` fails closed with an image not found error (D10 step 3 and task 11.3 now check the tag). Both `.env.example` files tell the operator to single quote a password holding `$`, `#`, a space or a double quote, because Docker Compose interpolates and cuts an unquoted value. The entrypoint drops one final line feed from a password file and refuses any other line break and a null byte. `require_http_url` with `base_only` also refuses a user part and an empty `?` or `#`. The entrypoint tests run a copy of the script whose password file path points into the test folder and whose `python` is a stand-in that records its environment, so no test can write outside that folder.
- `url_origin` shows nothing when an `@` sits after the host the parser found, because an unencoded `/`, `?` or `#` in a user part ends the host early. `require_http_url` names the rule a refused address broke (scheme, host, or a path, query or fragment) and shows only `url_origin`, and `NOVNC_PUBLIC_URL` now refuses a query or a fragment like a path.

Amendment, 2026-11-24, owner answer 138. Measured 2026-11-23: x11vnc ran as `x11vnc -display :99 -forever -nopw -localhost -xkb`, and while one noVNC viewer was connected, a second viewer of the same copy never connected and showed Disconnected after 20 s. x11vnc now runs with `-shared` as well, so several viewers share the one human screen, and opening the link on a second device does not lock it out. The minus: every viewer drives the same mouse and keyboard, so two people acting at once get in each other's way. `-localhost` and the password rule do not change, so no new way in is added. `tests/runtime/test_supervisord.py` pins `-shared` and `-localhost`, and task 9.5 checks two viewers live.

### D8: Memory and process cost

Two more long-running processes per container: one Xvfb and one fluxbox. There is no second x11vnc or websockify.

The framebuffer is 1920 x 1080 x 4 bytes, 7.9 MiB for one screen. Measured 2026-11-23 on the running copy `ascend-scrapper-ascend-web-hunter-1` of image 0.0.16 (`f7d15ce803c5`), read-only with `ps -eo pid,rss,pcpu,args` and `/proc/<pid>/status` and `smaps_rollup`: `Xvfb :98` RSS about 4 MB, but Pss 3.3 MB plus SwapPss 42.6 MB, so its real cost is about 46 MB, mostly swapped out. `fluxbox -display :98` holds about 1 MB, and `Xvfb :98` used 0.1 percent of one core averaged over its 51 minutes of life. The owner dropped the before comparison on 2026-11-23, because the old image is gone. Rendering memory for automatic browsers moves from the first server to the second, so it is not an added cost. The earlier measurements of 2026-11-21, idle and with four flows open, are in task 6.3.

`DBUS_SESSION_BUS_ADDRESS=autolaunch:` may start one more session bus per X display. That is from memory, not from code, so the same measurement counts `dbus-daemon` processes.

The limits are 4G in `compose.ascend-web-hunter.yaml` and 2560M in the standalone bundle, each with `/dev/shm` charged to it (2 GB and 1 GB). If the measured cost changes the sums in `deploy-standalone/README.md`, that section is updated in the same commit. CPU cost at idle is expected to be close to zero, and task 6.3 records it.

### D9: How the isolation is tested

The integration test starts two private Xvfb servers with `-displayfd`, so display numbers never collide, with a fluxbox on each, because without a window manager the focus check would prove nothing. It opens a real NoVNC window on one and runs real automatic reads with `DISPLAY` set to the other. It lists the top-level windows of the human screen through the X protocol before, during and after each read and compares them. It finds the NoVNC window by its `WM_CLASS` class name `Chromium-browser`, read from the top-level windows of the root and from their children, because fluxbox puts each client window inside a frame window of its own, so a new top-level window alone does not prove which browser opened it. The instance name cannot be matched, because Playwright starts Chromium with a profile folder of its own and Chromium then names the instance `chromium-browser (<profile folder>)`. Measured 2026-11-21 in a throwaway container of the built image with Playwright 1.60.0 and its Chromium 148.0.7778.96: the client window under its fluxbox frame reads `('chromium-browser (/tmp/playwright_chromiumdev_profile-aqGciM)', 'Chromium-browser')`. Both screens are left to settle before the first test, because fluxbox maps its own windows after it answers `_NET_SUPPORTING_WM_CHECK`. Each automatic read must also return the page text, so a read that failed before its browser opened cannot pass.

Listing needs a tool. The image has no `xwininfo`, and adding one to a production image for a test is wrong, so `python-xlib` is added to the development extra only, at a frozen version read at implementation time: `0.33`, the latest on PyPI on 2026-11-18, released 2022-12-25, licence LGPL 2 or later, its one dependency `six`. The test lists the mapped children of the root window and the input focus, and waits for `_NET_SUPPORTING_WM_CHECK` to know fluxbox is up. The existing tests in `tests/integration/test_novnc_window_teardown.py` force `headless=True`, which cannot prove this, so the new test stays headed.

This machine has no Xvfb, and installing one changes system packages, so the test runs in a throwaway `docker run --rm` from the built image, with the supervisord entrypoint overridden. Owner decision B of 2026-11-18: the image holds no test tools, so the container installs pytest and the test dependencies at run time (pytest, pytest-asyncio and pytest-cov at the versions of `ascend-python-common[dev]`, fakeredis and lupa at the versions of the `dev` extra, and `python-xlib==0.33`). It installs as root into the venv of that throwaway container only, then runs pytest as `webhunter` through `runuser`, because the browser builds were fetched for that user, with `tests/` mounted read-only and the cache plugin off. The container gets `--shm-size=1g`, the size the standalone bundle gives, because headed Chromium needs more shared memory than the 64 MB Docker gives by default. The command is in task 6.1. A machine with no Xvfb or fluxbox reports a skip that names the missing program, and a skip never counts as a pass for the task.

### D10: Records and version

The decision goes in an amendment of ADR-013, which recorded one shared display.

Version and release, owner decision 83 of 2026-11-11: `add-file-download`, `scale-web-hunter-across-containers` and this change ship as one release, ascend-web-hunter `0.0.16`, after this change, the last of the three. This change bumps no version. It adds its own lines to the shared `## [0.0.16]` entry of `apps/ascend-web-hunter/CHANGELOG.md` that `add-file-download` wrote, and its final task group holds the release of all three, each step with the owner's approval at run time:

1. The `## [0.0.16]` entry is completed: it holds the lines of all three changes, and the four version places (`pyproject.toml`, the `Version` line of `apps/ascend-web-hunter/AGENTS.md`, `docs/architecture/arc42/02-constraints.md` and the topmost CHANGELOG heading) read `0.0.16`.
2. The image is published through the release workflow `.github/workflows/release.yaml` (`workflow_dispatch` with its input `release_ascend_web_hunter`), which reads the topmost CHANGELOG version for the tag. Starting it is the owner's per-action approval, and nothing is pushed without his word.
3. The image tag of `apps/ascend-web-hunter/deploy-standalone/compose.yaml` already reads `v0.0.16`. The final security check of 2026-11-18 moved it ahead of the release, because `v0.0.15` is published and its entrypoint ignores `VNC_PASSWORD_FILE`, so a bundle started before the release would run the NoVNC desktop with no password. Until `lukk17/ascend-ai-ascend-web-hunter:v0.0.16` exists the bundle fails closed with an image not found error. This step checks the tag and that the published image pulls.
4. The homelab deployment in `/home/lukk/Projects/InstallationHelper/homelab` (`ascend-web-hunter_deploy/` and `ascend_web_hunter.md`) is brought to the released bundle, the `floci` service of `add-file-download` D18 and `OBJECT_STORE_S3_PUBLIC_ENDPOINT` set to the address the owner's browser reaches the Floci port at included, and redeployed on the homelab machine.

## Risks / Trade-offs

- Two fluxbox processes share `/home/webhunter/.fluxbox`. If they race on first start, one may read a half-written file. Task 3.1 checks both start cleanly on a fresh container.
- Uvicorn may start before the second Xvfb is ready, and the shared browser launches at service start. The same race exists today with `:99`. The second Xvfb starts at the same supervisord priority as the first, and `BrowserPool` relaunches on disconnect.
- An operator with a custom `NOVNC_DISPLAY_SIZE` sees automatic browsers return to the default size until the new setting is set. Listed in the change log.
- A tight standalone memory limit gets a little tighter. Measured in task 6.3.

## Migration Plan

1. Build the new image and recreate the container. Nothing is stored on a screen, so nothing moves.
2. To go back, redeploy the previous image. The three settings are ignored by it.

## Open Questions

1. Answered: by owner decision 68 of 2026-11-11 this change is placed in `openspec/BUILD_ORDER.md` as build group 2, position 12, the last change of the group, directly after `scale-web-hunter-across-containers` (position 11). Task 0.1 is done.
2. Answered 2026-11-18 by the review of this change: a container started with both `NOVNC_DISPLAY` and `AUTOMATIC_BROWSER_DISPLAY` set to empty, for example through `docker run -e`, is refused at the entrypoint. `check_display_pair` takes `allow_unset`, `config.py` passes `True` for a run outside the container, and `src.config.startup_check` passes `False`. See D5.
