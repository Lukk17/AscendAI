# Troubleshooting

Common failure modes and the commands that diagnose them. For architectural rationale see the ADRs under
[architecture/decisions/](architecture/decisions/).

---

### Reinstalling Python dependencies

Run each command from inside an activated venv. The sequence: list installed packages, uninstall them,
remove the list, reinstall. The `python -m pip` commands are identical in both shells; only the file-deletion step
differs between bash (`rm`) and PowerShell (`Remove-Item`).

Step 1: snapshot installed packages.

```bash
python -m pip freeze > uninstall.txt
```

Step 2: uninstall them all.

```bash
python -m pip uninstall -y -r uninstall.txt
```

Step 3: remove the snapshot file.

Bash:

```bash
rm uninstall.txt
```

PowerShell:

```powershell
Remove-Item uninstall.txt
```

Step 4: reinstall.

```bash
python -m pip install -e ".[dev]"
```

---

### Playwright browsers missing

The `playwright` Python package is installed but the Chromium binary it drives is not. Local Python only;
the Docker image bundles them.

```bash
playwright install --with-deps chromium
```

If the install fails on Linux without root, run with `sudo` or use the Docker image instead.

---

### `/ready` reports `redis: error` while `/health` returns 200

`/health` is liveness only and does not touch dependencies. `/ready` runs an actual `PING` through the service's
own Redis client of `REDIS_URL` and logs `/ready: redis probe failed: <type>` with the exception type only. Check the
URL matches what's reachable from inside the container, and that Redis is bound to an interface the container can
see.

For a native run outside Docker, point `REDIS_URL` at `127.0.0.1` rather than `localhost`. Where `localhost`
resolves to the IPv6 address first, as measured on a Windows host, the asyncio Redis client times out against a
Redis that listens on IPv4 only. Every read of a page then runs as if no session was stored, and every save, slide
and clear writes nothing and logs one `[CookieManager] Could not ... Redis failed` error line. A session status,
establish, import or clear, every crawl job route and tool, the close of an intervention window another container
owns, and a download that reaches its budget counter, index or lock then answer 503 `storage_unavailable`, and no
log line of such a failure shows the Redis error text. A NoVNC window whose save fails logs `NoVNC Strategy: the
captcha of flow_id=... could not be saved, the session store failed, polling on to save it again`, or the same for a
login, and saves again at its next poll. A `REDIS_URL` that is no Redis URL redis-py can use, such as a
password with a `/` that is not percent-encoded as `%2F`, a URL with no host, a query key outside the written list in
[configuration.md](configuration.md), such as `?timeout=5` or `?encoding=utf-8`, or a value its rule refuses, such as
`?socket_timeout=-1` or `?socket_keepalive=off`, port 0, a path that is not a database number, such as `/0/extra`,
or `redis+unix` anywhere in the value, stops the service when the settings load with `REDIS_URL is not a
redis:// or rediss:// URL that redis-py can read, percent-encode reserved characters in the password`, and an empty
one with `REDIS_URL is required, ascend-web-hunter needs Redis`. Neither shows any part of the value. The service
reads no certificate file when the settings load, so a `rediss://` URL whose `ssl_ca_certs`, `ssl_certfile` or
`ssl_keyfile` names a missing file, or whose `ssl_password` is wrong, loads, and `/ready` then reports `redis: error`
because the first TLS connection fails.
`127.0.0.1` behaves the same on Windows, Linux and macOS, which is why it is the default.

`docker compose exec` is identical in both shells.

Bash:

```bash
docker compose exec ascend-web-hunter redis-cli -u "$REDIS_URL" PING
```

PowerShell:

```powershell
docker compose exec ascend-web-hunter redis-cli -u "$env:REDIS_URL" PING
```

Redis cannot be left out: crawl jobs, downloads and the rate limit all need it, and an empty `REDIS_URL` stops the
service at startup. The service never moves a session to memory when Redis fails.

---

### The container stops at start because of a secret setting

Both compose files hand `REDIS_URL`, `OBJECT_STORE_S3_ACCESS_KEY`, `OBJECT_STORE_S3_SECRET_KEY`,
`EXTRACTION_LLM_API_KEY`, `PROXY_URL` and `CRAWL_PROXY_URL` to the container as compose secret files and set
`REDIS_URL_FILE`, `OBJECT_STORE_S3_ACCESS_KEY_FILE`, `OBJECT_STORE_S3_SECRET_KEY_FILE`, `EXTRACTION_LLM_API_KEY_FILE`,
`PROXY_URL_FILE` and `CRAWL_PROXY_URL_FILE` to them, so
`docker inspect` and `docker compose exec ascend-web-hunter env` show none of the secrets. The settings refuse to load,
and the container stops before supervisord starts, with one of these lines, which name the setting and never the value
or the path:

- `REDIS_URL and REDIS_URL_FILE are both set, set only one of them`: a `docker run` or an override file set the
  variable next to its file setting. Keep only one.
- `REDIS_URL_FILE names no file the service can read`: the file is missing, is a folder, a FIFO or a device rather
  than a regular file once its symbolic links are followed, holds more than 65536 bytes, or the service user
  `webhunter` cannot read it. A compose secret is readable by every user of the container. A file mounted by hand
  needs read access for user 10001. A Kubernetes secret reached through its symbolic links is read as usual.
- `REDIS_URL_FILE holds no UTF-8 text`: the file holds bytes that are no UTF-8 text.
- `AWS_ACCESS_KEY_ID is set, remove it and give the store keys through OBJECT_STORE_S3_ACCESS_KEY_FILE and
  OBJECT_STORE_S3_SECRET_KEY_FILE`: the environment of the service holds `AWS_ACCESS_KEY_ID`, which boto3 would read
  when the store keys are empty and every process of the container would inherit. The same line names
  `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`, `AWS_SECURITY_TOKEN` or `AWS_CONTAINER_AUTHORIZATION_TOKEN`. Remove the
  variable, even an empty one, and put the keys into the two secret files, or leave both keys empty to use the role-based credential chain.
- `PROXY_URL is not an http:// or https:// proxy URL with a host and a port and nothing after it, percent-encode
  reserved characters in the user name and password`: the value has another scheme such as `socks5://`, no port, a
  path, a trailing `/`, or a user name or password with a character such as `/`, `@` or `!` that is not
  percent-encoded. The same line names `CRAWL_PROXY_URL`.

Each line about a secret reads the same for the other five settings. A file may end with one line feed, which is dropped. Under
compose an unset variable mounts its default file, so leave the variable empty in `.env` rather than writing the
default into it. A native run without Docker reads the plain variables and needs no file.

---

### The service stops at start because of the browser sandbox

The log holds one line that starts with `BROWSER_SANDBOX_ENABLED is true, but Chromium cannot start its sandbox`. The
causes, in the order to check them:

- The container runs without the seccomp profile. Both compose files set it with `security_opt`. A plain `docker run`
  needs `--security-opt seccomp=infra/web-hunter-seccomp/chromium-sandbox.json` from the repository root.
- The container runs with `--security-opt apparmor=unconfined`, or the service runs without Docker, on Ubuntu 23.10 or
  newer. Ubuntu restricts user namespaces there with the kernel setting `kernel.apparmor_restrict_unprivileged_userns`. A
  container under Docker's own AppArmor profile `docker-default`, which both compose files keep, is not restricted, so
  leave that setting at `1` and remove `apparmor=unconfined`.
- The host lets no unprivileged user create a user namespace: `user.max_user_namespaces` or
  `kernel.unprivileged_userns_clone` is `0`, or `kernel.apparmor_restrict_unprivileged_userns_force` is `1`.
- The service runs as root, which Chromium refuses.

Setting `BROWSER_SANDBOX_ENABLED` to `false` starts the service without the sandbox and logs one warning. A page that
takes over its browser process can then read every secret file of the container.

---

### CAPTCHA flow never completes

The NoVNC monitor task captures cookies for `NOVNC_TIMEOUT_SECONDS` (default 600 seconds). If the user takes
longer to solve, the task exits without saving the session.

- Verify the user actually navigated away from the challenge page; the monitor exits early once `page.url`
  changes off the challenge URL.
- Confirm Redis is reachable. While Redis fails, the capture is not saved anywhere, and the log holds one
  `[CookieManager] Could not save the session of ...` error line with the site, the profile and the error type. A
  new login keeps its window open and is saved again at the next poll, until the save succeeds or the window times out.
- Inspect `human_intervention_total` and `redis_ops_total{op="set"}` in `/metrics` to see whether the
  428 actually fired and whether the cookie was persisted.
- The desktop and the window block a few things on purpose, so they are no fault. A click on the empty desktop opens
  no menu, Alt+F2 opens no run dialog, F12, Ctrl+Shift+I and the Inspect entry open no DevTools, Ctrl+P prints
  nothing, a file dialog acts as cancelled, no extension installs, the Add to Chrome button of the Chrome Web Store is
  greyed out, and a new tab shows a page blocked by the administrator, so type the site address in
  it. Move a window by its title bar or with Alt and a drag, and switch windows with Alt+Tab. ADR-012
  records why.

---

### `STRATEGY_DURATION_SECONDS` buckets all show 0 above 60 s

Histogram buckets in [src/observability/metrics.py](../src/observability/metrics.py) cover up to 600 s. If a
strategy takes longer it lands in the `+Inf` bucket. Either widen the buckets and rebuild metrics state, or
investigate why a tier is breaching its own per-call timeout.

---

### Container says "browser is None or disconnected, relaunching"

The singleton Chromium process was lost (OOM, crash, or stopped externally) and the pool brought up a fresh
one. One log line is fine. Repeated relaunches in a short window mean Chromium is dying mid-request; check
container memory limits and `dmesg` for OOM kills.

---

### Want full request tracing

Every response carries an `X-Request-ID` header. Echo it back in client requests to correlate across calls,
or read the auto-generated UUID from the response header. Every log line in the process includes the request
ID via the `CorrelationFilter` in [src/config/logging_config.py](../src/config/logging_config.py).
