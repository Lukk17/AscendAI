## Context

Build group 2, position 11 of the owner build order of 2026-10-04 (owner answer 96 of
2026-10-08). The owner deploys ascend-web-hunter on its own through `apps/ascend-web-hunter/deploy-standalone/` right
after group 2 and runs it as several containers, so nothing it needs may wait for group 3.

What is true when this change starts, read on 2026-10-08 and read again in task 1.1 on 2026-11-18, because the ten
changes before it edit the same files. The line numbers below are those of 2026-11-18:

- `compose.ascend-web-hunter.yaml` (lines 173 to 371) and `deploy-standalone/compose.yaml` (lines 166 to 358) fix
  `container_name: ascend-web-hunter`, `hostname: ascend-web-hunter` and `ports: "7021:7021"` on the service, and carry
  the network alias `ascend-web-hunter`. Docker refuses a second container with the same name, and a fixed host name
  would give every copy the same name.
- `ngrok-ascend-web-hunter` runs `http ascend-web-hunter:7900`, a direct tunnel to the NoVNC server of the one
  container. With several copies that name answers with a different copy each time.
- `open-several-novnc-windows-at-once` Decision 11 (owner answers 94.4 and 95.1) builds every `vnc_url` as
  `<NOVNC_PUBLIC_URL>/novnc/<hostname>/vnc.html?autoconnect=true&path=novnc/<hostname>/websockify` and leaves the router
  to the platform gateway of `harden-cloud-deployment` (build group 3, task 2.7), and leaves open which change removes
  the three fixed lines. The image's NoVNC server listens on 7900 (`supervisord.conf` line 24) and noVNC 1.3.0 opens its
  WebSocket at `/<path>` from the root of the host.
- `infra/observability/prometheus/prometheus.yaml` scraped the one static target `ascend-web-hunter:7021` on
  2026-10-08. An earlier change already replaced it with `dns_sd_configs` of type `A` on `ascend-web-hunter`, port 7021
  (lines 54 to 62 on 2026-11-18), so D7 is a check, not an edit.
- The rate limiter of `ascend-python-common` keys a caller by `get_remote_address` (`rate_limit.py` lines 18 and 102). Behind a
  proxy every host caller would have the proxy's address.
- The agent reaches the service at `http://ascend-web-hunter:7021` (`application-docker.yaml` line 54). The compose
  service name resolves to every copy on the stack network.
- These places addressed the container by the fixed name (grep of 2026-10-08, outside `openspec/`, source and tests,
  line numbers of that day). The grep of 2026-11-18 and its judged hits are recorded under task 6.1:
  `.github/workflows/e2e.yaml` lines 217, 272, 273 and 302, `apps/ascend-agent/e2e/README.md` lines 203, 205 and 245,
  `apps/ascend-web-hunter/README.md` line 48, `docs/running.md` lines 96 and 108, `docs/troubleshooting.md` lines 77
  and 83, `e2e/README.md` lines 166 and 170, `e2e/testing/README.md` line 94, spec 7 lines 208 and 212, spec 10 line 100
  and its template line 14, root `AGENTS.md` line 180, `apps/ascend-web-hunter/AGENTS.md` lines 163 to 166,
  `docs/E2E_RUN_SCENARIOS.md` lines 40 to 48, `docs/DEPLOYMENT.md` line 16 and the IDE run configuration
  `apps/ascend-web-hunter/.run/ascend-web-hunter Run.run.xml` (its own `docker run` with `containerName`
  `ascend-web-hunter` and host port 7021). The Bruno environment `ascend-local.yml` holds no host name of the service:
  every web-hunter request goes to `{{protocol}}://{{baseUrl}}:7021`, which the edge proxy answers.
- Earlier group 2 changes add more such lines before this one runs (for example the `docker exec ascend-web-hunter
  printenv` checks of `add-ascend-python-common` tasks 9.10 and 9.11), so task 6.1 greps again at implementation time.

## Goals / Non-Goals

Goals:

- Any number of ascend-web-hunter copies from one setting, in both compose files, default 1.
- One entry point on port 7021 that spreads requests over the copies and routes a human to the NoVNC window of the copy
  that owns it.
- Today's single container behaviour, the Ngrok tunnel included, keeps working with the setting unset.
- Every multi container mechanism of group 2 proven together by one live check with two copies.
- No document, spec, run configuration or script left that addresses the service by a container name.

Non-Goals:

- No change to the flow records, the crawl claims, the purge channel, the retention lock, the rate limit storage or the
  stateless MCP mode. They belong to the earlier changes and this change only proves them together.
- No platform gateway. `harden-cloud-deployment` keeps its own gateway for the agent and Keycloak, and reuses this
  proxy for NoVNC (D9).
- No scaling of SearXNG, Redis or Ngrok. They keep their fixed names.
- No autoscaling. The owner sets the number of copies. A scaled company deployment of several copies with an
  autoscaler: company plans it later in `plan-scaled-deployment` (build group 5), this change does not wait for it.
- No host port per copy and no host port range (owner answer 98.6 of 2026-10-08). The edge proxy is the one published
  port.

## Decisions

### D1: One setting for the number of copies

`deploy.replicas: ${WEB_HUNTER_REPLICAS:-1}` on the `ascend-web-hunter` service of both compose files, next to its
existing `deploy.resources`. The name follows `OPENCLAW_HOST_APPS_REPLICAS` of `add-openclaw-plugin-host` (service name
without the `ascend-` prefix, then `_REPLICAS`) and `WEB_HUNTER_ALLOWED_PRIVATE_HOSTS` of `add-ascend-python-common`. The
count lives in `.env`, so every command still runs against the main compose file with no `-f` and no `--scale` flag.

The service loses `container_name`, `hostname` and its `ports` entry. It keeps its network alias `ascend-web-hunter`,
which applies to every copy. Docker names the copies `<project>-ascend-web-hunter-<n>` and gives each its short container
ID (12 lower case hexadecimal characters) as host name, which the stack network resolves (checked on 2026-10-08 in
`open-several-novnc-windows-at-once` Decision 11). With one copy the host name is that ID too.

Every other service keeps its fixed name: `searxng`, `ngrok-ascend-web-hunter`, the profile gated Redis
(`ascend-scrapper-redis` in development, `redis` in the bundle) and any service an earlier group 2 change added. None of
them must scale.

### D2: The edge proxy

A new compose service `ascend-web-hunter-edge` in both compose files: the official Caddy image, Alpine variant, pinned by
version and digest read at implementation time with `docker buildx imagetools inspect` (never guessed), the
configuration mounted read only from `infra/web-hunter-edge/Caddyfile` (development) and `edge/Caddyfile` next to the
bundle's `compose.yaml`, with no fixed `container_name` (nothing addresses it by container name, and a fixed name would
add one more collision between the two projects), `restart: unless-stopped`, `logging: *default-logging`,
`depends_on: ascend-web-hunter: condition: service_healthy`, `read_only: true` with a tmpfs for Caddy's data and
configuration folders, `cap_drop: [ALL]` with `cap_add: [NET_BIND_SERVICE]` (the official Caddy binary carries
`cap_net_bind_service` as a file capability, and the kernel refuses to start a binary whose file capability is outside
the bounding set), `security_opt: ["no-new-privileges:true"]`, the network `web-hunter-edge` and no other, and a healthcheck
`wget -q -O /dev/null http://127.0.0.1:${WEB_HUNTER_API_PORT:-7021}/health` (the image ships BusyBox `wget`, checked in
task 2.1), healthy when at least one copy answers. The edge service receives `WEB_HUNTER_API_PORT` in its environment,
because its API listener follows that setting (owner decision 1 of 2026-11-18). Resource limits start at the Ngrok container's shape, 0.25 CPU and 128M with 0.05 CPU and 32M
reserved, and task 2.6 measures the real peak and adjusts them.

The Caddyfile, the same bytes in both places:

- Global options: `admin off` and `auto_https off`. The proxy speaks plain HTTP inside the stack. TLS in a deployment is
  the platform gateway's job (D9) or the operator's own reverse proxy (bundle README). The `servers` header timeout, the
  hop header of the NoVNC route, the stream timeouts and the access log of `:7900` come from the security review fixes
  of 2026-11-18 at the end of this document, and so do the edge service's `dns_search`, `dns_opt` and `pids` limit.
- API listener `:{$WEB_HUNTER_API_PORT:7021}`, the container port of the copies (decision D26 of
  `add-ascend-python-common`, default 7021), published as
  `127.0.0.1:${WEB_HUNTER_HOST_PORT:-7021}:${WEB_HUNTER_API_PORT:-7021}` in development and
  `${WEB_HUNTER_HOST_PORT:-7021}:${WEB_HUNTER_API_PORT:-7021}` in the bundle (owner answer 100.6 of 2026-10-09 and owner
  decision 1 of 2026-11-18). The bundle README requires that host port, 7021 by default, and the host port of its
  bundled Floci, `FLOCI_HOST_PORT` (default 4566), which `add-file-download` added:
  - a request whose path matches `^/novnc/(ascend-web-hunter|[0-9a-f]{12})/` has the prefix `/novnc/<name>` removed and
    goes to `<name>:7900`, WebSocket upgrades passed through (Caddy's `reverse_proxy` passes them by default). An
    upstream address with a placeholder needs the port written after it, which `<name>:7900` does (Caddy
    `reverse_proxy` documentation, "Upstream addresses", Context7 `/caddyserver/website`, checked 2026-10-08).
  - any other path under `/novnc/` answers 404 with no upstream contacted.
  - every other request goes to the dynamic upstreams `dynamic a ascend-web-hunter {$WEB_HUNTER_API_PORT:7021}` with
    `refresh {$WEB_HUNTER_EDGE_DNS_REFRESH_SECONDS:5}s`, `lb_policy round_robin` and
    `lb_try_duration {$WEB_HUNTER_EDGE_TRY_DURATION_SECONDS:5}s` (both settings of D13, default 5 seconds), so a new
    copy gets traffic within that many seconds of its DNS entry and a request that cannot connect to a stopping copy is
    tried on the next one. With no `lb_retry_match`, Caddy retries a request only when a copy cannot be reached, and a
    `GET` request also when its round trip failed. No passive health check is configured. The A record module is in the standard Caddy build (same documentation, "Dynamic upstreams",
    checked 2026-10-08).
- Listener `:7900`, never published: the same `/novnc/<name>/` route and the same 404, and every other path goes to
  `dynamic a ascend-web-hunter 7900` with the same two settings. This listener is the Ngrok target (D5). It carries no route to port 7021, so
  nothing that reaches it reaches the API.

The prefix is removed with `uri path_regexp ^/novnc/[^/]+ ""`, and the captured name reaches the upstream as
`{re.novnc.1}:7900`. The two routes live in one Caddyfile snippet both listeners import, and the copy upstreams in a
second snippet that takes the port as its argument. Both NoVNC routes sit inside one `handle /novnc/*` block, the
allowed name route first and a plain `handle` with the 404 after it, because the Caddyfile adapter orders sibling
`handle` blocks by their matcher and puts a single path matcher before a `path_regexp` matcher, so a 404 route beside
the allowed name route would answer every `/novnc/` request (found in review, 2026-11-18). Task 2.1 checks the order
with `caddy adapt --pretty`. Task 2.2 proves the routes with requests, not by reading.

Rejected: Traefik (needs the Docker socket or labels on the copies to find them), nginx (its open source build resolves
an upstream name once at start and needs a resolver block and a variable to follow the copies), and no proxy at all with
DNS round robin to the copies (a host caller has no DNS view of the stack network, and nothing would route NoVNC).

### D3: The proxy keeps the request as the caller sent it

Caddy keeps the incoming `Host` header and sets `X-Forwarded-For`, `X-Forwarded-Proto` and `X-Forwarded-Host`, replacing
any `X-Forwarded-For` a caller sent, because no trusted proxy is configured in front of it. So the `MCP_ALLOWED_HOST_HEADERS`
check of `add-python-runtime-upgrades` (D14 there) sees `localhost:7021` or `127.0.0.1:7021` exactly as without the proxy.

Each copy sets `FORWARDED_ALLOW_IPS=${FORWARDED_ALLOW_IPS:-*}` (a setting of D13), which uvicorn reads as the default of its trusted proxy list, so
`request.client.host` and therefore the rate limit key of `get_remote_address` is the caller in front of the proxy. The
proxy rewrites the header of every caller that comes through it. Owner decision 118 of 2026-11-19 keeps `*` and adds no
fixed address range for `web-hunter-edge`, with an accepted risk: no copy publishes a port, but in the main stack every
service of `compose.yaml` and every process on the host can reach a copy directly and send its own header (Risks). Task 1.3 confirms in the
installed uvicorn that the environment variable is read, and the e2e check of D10 proves the key. Read on 2026-11-18 in
uvicorn 0.54.0, the version `ascend-python-common` pins: `config.py` line 363 reads `FORWARDED_ALLOW_IPS` from the
environment with the default `127.0.0.1,::1`, and supervisord starts uvicorn without `--forwarded-allow-ips`, so the
environment value applies.

### D4: In-stack callers keep the service name

The agent keeps `http://ascend-web-hunter:7021`. Docker's DNS answers that name with every copy, and stateless MCP lets
any copy answer any request, so the agent needs no change and no extra hop. The spread is per connection, not per
request, which is enough for tool calls of seconds. The edge proxy is the entry point of host callers, Bruno, the e2e
runner and the bundle's users. The same holds for the reverse path: a copy reaches SearXNG, Redis and the object store as
before.

### D5: Ngrok points at the proxy's NoVNC listener

Both files change the Ngrok command from `http ascend-web-hunter:7900` to `http ascend-web-hunter-edge:7900`, and its
`depends_on` from `ascend-web-hunter` to `ascend-web-hunter-edge`. The tunnel therefore never exposes the API or the
metrics, only NoVNC, as today. Ngrok joins only the network `web-hunter-edge` (security review fix F of 2026-11-18), so
only the copies, the proxy and the gateway of D9 reach its agent API on port 4040.

- One copy and `NOVNC_PUBLIC_URL` unset (today's default): `PUBLIC_VNC_URL` resolves the tunnel address through the Ngrok
  API exactly as today, the `vnc_url` names the root `vnc.html`, and the `:7900` listener sends the root path to the one
  copy. Nothing the human sees changes.
- Several copies: the root path would reach a copy chosen by DNS, so several copies need `NOVNC_PUBLIC_URL`, as Decision
  11 of `open-several-novnc-windows-at-once` already says. On the host itself that is the proxy,
  `NOVNC_PUBLIC_URL=http://127.0.0.1:7021` in development and `http://<host>:7021` in the bundle, and the `/novnc/<name>/`
  route of either listener reaches the right copy. A public address for several copies needs a fixed tunnel address,
  because the random Ngrok address changes on every restart.
- Fixed tunnel domain (owner answer 97 of 2026-10-08): the optional setting `NGROK_DOMAIN` holds a domain the owner's
  ngrok account holds, host name only, no scheme. When it is set, the Ngrok command of both files starts the tunnel on
  that domain, and the owner sets `NOVNC_PUBLIC_URL=https://<that domain>`, so every `/novnc/<name>/` route of the `:7900`
  listener is reachable from the internet, still behind the VNC password (D6). When it is empty, the command carries no
  extra flag and Ngrok keeps today's random address, which works with one copy.
  - The flag is `--url`. The ngrok agent command line reference shows `ngrok http 8080 --url https://bar.ngrok.dev` as
    "choose your endpoint URL instead of it being assigned" (https://ngrok.com/docs/gateway/agent/cli), and the agent
    changelog entry of agent 3.15.0 (2024-08-29) reads "Added `--url` agent CLI flag for creation of HTTP(S), TLS, and
    TCP protocol endpoints" and "Deprecated `--domain`, `--scheme`, and `--remote-addr` agent CLI flags, which have been
    replaced by `--url`" (https://ngrok.com/docs/gateway/agent/changelog). Both read through Context7 `/websites/ngrok`
    on 2026-10-08. The deprecated `--domain` is not used. Tasks 2.2 and 2.3 check that the Ngrok image of each file runs
    agent 3.15.0 or newer.
  - The flag is passed only when the setting is set through the Compose alternative value form: the command becomes
    `http ascend-web-hunter-edge:7900 ${NGROK_DOMAIN:+--url https://${NGROK_DOMAIN}}`. The Compose interpolation
    reference reads "`${VAR:+replacement}` -> `replacement` if `VAR` is set and non-empty, otherwise empty" and allows
    nested interpolation (https://docs.docker.com/reference/compose-file/interpolation/, read through Context7
    `/docker/docs` on 2026-10-08). Measured on 2026-10-08 with Docker Compose v5.1.0 and `docker compose config` on a
    scratch file outside the repository: with `NGROK_DOMAIN` empty the command is the two arguments `http` and
    `ascend-web-hunter-edge:7900`, and with `NGROK_DOMAIN=foo.ngrok-free.app` it gains the two arguments `--url` and
    `https://foo.ngrok-free.app`.
  - The sync rule applies: `NGROK_DOMAIN=` with a one line comment goes into the root `.env.example`, into
    `deploy-standalone/.env.example` and into the configuration table of the bundle README in the same task.

### D6: The VNC password stays

Every copy starts its own x11vnc with the `VNC_PASSWORD` of the stack, as today. The proxy adds no login of its own.
Optional in the bundle and in development (owner decision of 2026-11-07). The bundle's NoVNC is now also reachable on
port 7021 of the host under `/novnc/`, behind that password when one is set, which the bundle README states.

### D7: Prometheus discovers every copy

Already in place on 2026-11-18 (Context), so this change only checks it and documents it in
`infra/observability/README.md` (task 2.5). The text below is the shape that check confirms.

`prometheus.yaml` replaces the static target `ascend-web-hunter:7021` with `dns_sd_configs` of type `A` on the name
`ascend-web-hunter`, port 7021, keeping the job name, the metrics path and the `service` relabel to `ascend-web-hunter`.
Each copy becomes its own target with its own `instance` label. The dashboards that `sum by (service)` keep their
meaning. The OpenTelemetry resource of every copy keeps `service.name=ascend-web-hunter`, so traces of two copies share
one service name, which is accepted (Risks).

### D8: Commands name the compose service

A command that needs the inside of a copy uses the compose form: `docker compose exec ascend-web-hunter <command>`,
`docker compose cp <file> ascend-web-hunter:<path>`, `docker compose logs ascend-web-hunter` and
`docker inspect $(docker compose ps -q ascend-web-hunter)`. With one copy they act on it. With several, `exec` and `cp`
act on the first copy and take `--index <n>` for another, and `logs` and `ps` cover every copy. Every compose command
runs against the main file with no `-f` flag (root `AGENTS.md`), with one exception: while the scraping file runs alone
(project `ascend-scrapper`), a command against it takes a `-f` that names `compose.ascend-web-hunter.yaml` by its path
from the current folder (`-f compose.ascend-web-hunter.yaml` at the repository root), the same flag its `up` takes,
because the main file's project does not reach that project's containers. The `ai-driven-e2e-runner` delta
states both for the e2e suites.

The IDE run configuration `ascend-web-hunter Run` starts its own container from the module's Dockerfile, outside
compose, with the container name `ascend-web-hunter` and host port 7021, on the network `ascend-ai_default`. It addresses
no compose container, so it keeps its name. Owner decision 3 of 2026-11-18: that container name resolves on the stack
network beside the copies, so it would join the pool of names the agent reaches (the edge proxy is not on that
network), and its host port meets the edge proxy. `docs/running.md` therefore says to stop both first with
`docker compose stop ascend-web-hunter ascend-web-hunter-edge` (task 6.3).

### D9: harden-cloud-deployment reuses the proxy

The NoVNC site of `harden-cloud-deployment` task 2.7 (build group 3) no longer routes names itself. It forwards
`/novnc/*` unchanged to `ascend-web-hunter-edge:7900`, which applies the name rule of D2, answers 404 for every other
path, and keeps the gateway's TLS. The gateway joins the network `web-hunter-edge` for that, beside its own, because
the edge proxy is on no other network. `NOVNC_PUBLIC_URL` in a deployment is that site's address. Its task 1.2 moves the
`${EXPOSE_BIND:-127.0.0.1}:7021:7021` form to the edge proxy, because the `ascend-web-hunter` service no longer
publishes a port. Edited in its tasks 1.2, 2.7, 5.2 and 11.4 and its design D2 by this round.

### D10: One live check runs two copies

The automated spec `<N>-concurrent-interventions-test.md` of `open-several-novnc-windows-at-once` task 11.3 already runs
alone and owns the NoVNC slots, so it gets a Part B, updated in place, that runs two copies and touches every mechanism
once. It recreates the service once at its start with `WEB_HUNTER_REPLICAS=2`, `NOVNC_PUBLIC_URL=http://127.0.0.1:7021`
and the sweep's `WEB_HUNTER_ALLOWED_PRIVATE_HOSTS=e2e-fake-site` in the shell of one `docker compose up -d` command
(none is a secret, owner answer 85.1 covers keys only), and once at its end, always, with only the sweep's allow list
set. A request aimed at one copy runs inside it through `docker compose exec --index <n> ascend-web-hunter curl ...`
against `localhost:7021`, a request through the proxy goes to `127.0.0.1:7021`. Every assertion is an HTTP status, a
body, a header, a per copy `/metrics` value or a Redis key, never a log line. The steps are in task 5.1.

Written on 2026-11-18, two facts read from the code changed two steps of task 5.1. The library wires the request counter
`http_requests_total` with `excluded_handlers` `/metrics`, `/health` and `/ready` (`create_service_app` in
`libs/ascend-python-common`), so `/ready` is never counted and the spread step counts ten requests of the interventions
listing route instead, with `/ready` through the proxy checked once in the prerequisites. And Part A now closes its
windows with `DELETE /api/v2/session/interventions/{flow_id}` instead of waiting for the lease, so the Part B cleanup
closes its one window the same way. A step aimed at one copy runs `docker compose exec -T --index <n>`, because `-T`
keeps the output free of terminal control characters when it is piped. The review of 2026-11-18 added two checks: a
listing call through the proxy with a forged `X-Forwarded-For` header lands in the caller's one window key and leaves no
key for the forged address, and a search sent from inside a copy to `ascend-web-hunter-edge:7900` answers anything but
200, so the tunnel listener carries no API (step B8).

The retention lock step needs a short sweep interval. The spec sets `DOWNLOAD_RETENTION_SWEEP_SECONDS=10` in the same
one command, which needs the development compose line to read `${DOWNLOAD_RETENTION_SWEEP_SECONDS:-900}`. Task 1.1 checks
the line `add-file-download` task 8.5 wrote and task 2.4 adds that form if it is not there. The step needs the module
`web-download`, so it runs only when `COMPOSE_PROFILES` holds it and is reported as not run otherwise, never as passed.

### D11: The bundle runs the same shape

The bundle gets the same `ascend-web-hunter-edge` service, the same Caddyfile bytes (`edge/Caddyfile`, a copy of
`infra/web-hunter-edge/Caddyfile` kept byte identical like `searxng/settings.yml`, so `diff` is the whole check), the same
`WEB_HUNTER_REPLICAS` and the same Ngrok target. The intended differences are only the published address of the API port
(all interfaces in the bundle, `127.0.0.1` in development), the mount path of the Caddyfile and the ones the list
already holds. Its image tag is not
changed by this change: it moves to `lukk17/ascend-ai-ascend-web-hunter:v0.0.16` in the shared release (D12). The
bundle's Redis is already bundled and always on, which every shared mechanism needs.

Superseded on 2026-12-07 by owner order, see "Owner order of 2026-12-07" at the end: the bundle runs one container and
no edge proxy.

### D12: Version

Owner decision 83 of 2026-11-11, which replaces "one named version per change, in build order" of 2026-10-08 for the
last three changes of group 2: `add-file-download`, this change and `separate-automatic-browsers-from-novnc-display`
ship as one release, ascend-web-hunter `0.0.16`, after the last of them. `add-file-download` sets `0.0.16` in
`pyproject.toml`, the `Version` line of `apps/ascend-web-hunter/AGENTS.md` and
`docs/architecture/arc42/02-constraints.md`, and writes the shared `## [0.0.16]` entry at the top of `CHANGELOG.md`.
This change bumps no version and adds its own lines to that entry (task 7.2). It publishes no image, runs no release
workflow, moves no image tag in the bundle and updates no homelab deployment. The image publish through the release
workflow, the check of the bundle's image tag `v0.0.16` and the homelab update are the final tasks of
`separate-automatic-browsers-from-novnc-display`, each with the owner's approval at run time. The development compose
file of ascend-web-hunter carries no `service.version` line today (checked on 2026-11-11), so nothing there moves.

### D13: Every value with a default is a setting (owner rule 98 of 2026-10-08)

| Setting | Read by | Default | Meaning |
| :--- | :--- | :--- | :--- |
| `WEB_HUNTER_REPLICAS` | compose (`deploy.replicas`) | `1` | Number of ascend-web-hunter copies (D1) |
| `FORWARDED_ALLOW_IPS` | uvicorn in each copy | `*` in both compose files | Addresses whose `X-Forwarded-For` a copy trusts (D3) |
| `WEB_HUNTER_EDGE_DNS_REFRESH_SECONDS` | Caddy in `ascend-web-hunter-edge` | `5` | How often the proxy looks up the copies under the service name (D2) |
| `WEB_HUNTER_EDGE_TRY_DURATION_SECONDS` | Caddy in `ascend-web-hunter-edge` | `5` | How long the proxy tries other copies for one request when a copy cannot be reached (D2) |
| `WEB_HUNTER_EDGE_STREAM_TIMEOUT_SECONDS` | Caddy in `ascend-web-hunter-edge` | `900` | After how long the proxy closes a NoVNC WebSocket, on the NoVNC routes and the copies route of `:7900` (security review fix C of 2026-11-18) |
| `WEB_HUNTER_EDGE_READ_HEADER_TIMEOUT_SECONDS` | Caddy in `ascend-web-hunter-edge` | `10` | How long the proxy waits for the request headers of one request, on both listeners (security review fix C of 2026-11-18) |
| `NGROK_DOMAIN` | the Ngrok command | none, optional | Fixed tunnel domain (D5, owner answer 97) |

The hop header value `X-Web-Hunter-Edge-Hop: 1`, the DNS options `dns_search: .` and `ndots:1`, and the `0` the API
listener passes as its stream timeout are mechanisms (a loop marker, a resolver switch and Caddy's way to say no
timeout), not operational values, so rule 98 does not apply to them.

Both compose files pass each setting with a default as `- VAR=${VAR:-default}` on the service that reads it, and
`WEB_HUNTER_REPLICAS` as `replicas: ${WEB_HUNTER_REPLICAS:-1}`. The Caddyfile reads the four edge settings as
`{$VAR:<default>}`, Caddy's environment placeholder with a default, so the file's own default equals the compose default. The
sync rule of `apps/ascend-web-hunter/AGENTS.md` applies to each: a commented `# VAR=default` line with a one line comment
in the root `.env.example` and in `deploy-standalone/.env.example` (`NGROK_DOMAIN=` stays an empty line, it has no
default), and a row in the configuration table of the bundle README. Each gets a row in
`apps/ascend-web-hunter/docs/configuration.md` whose description ends with "Added by
`scale-web-hunter-across-containers`.", in the same commit as the setting. The edge proxy and Ngrok rows go into its
"Container-only variables" section, where the variables of the sibling containers of the scrapper stack already live
(`NGROK_AUTHTOKEN`, `SEARXNG_SECRET`), so the scrapper stack keeps one reference.

`FORWARDED_ALLOW_IPS` has two defaults on purpose. uvicorn's own default, `127.0.0.1,::1`, stays for a native run, where
the copy publishes its port and no proxy writes the header, so `*` would let any caller choose its address. The compose
default `*` is meant for callers behind the edge proxy, and a caller that reaches a copy directly is an accepted risk of
owner decision 118 (D3). This is the same split `OBJECT_STORE_S3_ENDPOINT` and `REDIS_URL` have
(native default in code, container default in compose, owner answer 94.3).

Values that stay fixed, with the reason:

- The listener port `:7900` of the proxy and the upstream port 7900 of the copies, fixed by the image's
  `supervisord.conf`, which Ngrok and the gateway of `harden-cloud-deployment` name. The API listener and the copies'
  API port are not fixed: they follow `WEB_HUNTER_API_PORT` (decision D26 of `add-ascend-python-common`, default 7021),
  which the edge service receives and the Caddyfile reads as `{$WEB_HUNTER_API_PORT:7021}` (owner decision 1 of
  2026-11-18).
- `lb_policy round_robin`, the name rule `^(ascend-web-hunter|[0-9a-f]{12})$`, the path prefix `/novnc/` and the
  service names: a policy name, a name format and API paths.
- The edge's resource limits, measured in task 2.6, its process limit `pids: 64` and its healthcheck: compose resource
  limits and healthchecks stay fixed like those of every other service of the stack.
- The Caddy and Ngrok image versions: read at implementation time (tasks 1.2, 2.2 and 2.3).
- The counts and waits of the e2e Part B (ten requests, three sweep intervals and the like): test-only values.

## Risks / Trade-offs

- [Each copy carries its own Chromium pool, Xvfb, NoVNC and `shm_size`] → memory grows with the count. The development
  limit is 4G per copy and the bundle's 2560M per copy, so the bundle README's 8 GB arithmetic holds for one copy only,
  and the README says what each extra copy adds.
- [The agent's spread is per connection] → D4. A long lived connection pool may keep one copy busier. Accepted, the
  agent's calls are few and long.
- [Several copies with Ngrok and no fixed tunnel address] → the root NoVNC path reaches a copy chosen by DNS. With
  several copies the owner sets `NOVNC_PUBLIC_URL`, either to port 7021 of the host or, with `NGROK_DOMAIN` set, to
  `https://<NGROK_DOMAIN>` (D5), and the README says so next to both settings.
- [`NGROK_DOMAIN` set to a domain the ngrok account does not hold, or written with a scheme] → the tunnel is expected not to
  start (not measured, no such domain was tried). The `.env.example` comment and the README row say host name only and a
  domain of the owner's account.
- [`FORWARDED_ALLOW_IPS=*`] → accepted by owner decision 118 of 2026-11-19. A caller that reaches a copy directly can
  send its own `X-Forwarded-For` and choose the address its rate limit counts under. No copy publishes a port, but in
  the main stack every service of `compose.yaml` and every process on the host can reach a copy directly, so this is not
  limited to trusted services. No fixed address range is set for `web-hunter-edge`.
- [The edge proxy runs as the root user of its image] → accepted by owner decision 119 of 2026-11-19. Every capability
  is dropped except `NET_BIND_SERVICE` and `no-new-privileges` is set, so code run through a future Caddy bug runs as
  root inside the container, still without any special rights.
- [A name that looks like a short container ID but is not a copy] → joining only the network `web-hunter-edge` is
  not enough on its own. Docker's embedded DNS forwards a name it does not hold to the host's resolvers, and Caddy's Go
  resolver also tries the host's search domains, so such a name could resolve to a device of the local network and be
  proxied to its port 7900, also through the Ngrok listener. And the proxy's own short container ID resolves, so the
  route could loop through the proxy. Both are closed by the security review fixes of 2026-11-18 (fixes A and B
  below): the proxy's lookups never leave Docker, so a name that is no container on `web-hunter-edge` answers 502,
  and a request that already passed the proxy answers 404. Ngrok, the only other member, listens on 4040, not 7900.
  Any later member that listens on 7900 would be reachable by its short ID, so none may (rule G below). Prometheus and
  the agent keep reaching the copies on the default network.
- [A NoVNC WebSocket open longer than `WEB_HUNTER_EDGE_STREAM_TIMEOUT_SECONDS`] → the proxy closes it, counted from when
  it opened. The default 900 seconds is above a flow's own end, `NOVNC_TIMEOUT_SECONDS` (600) plus
  `NOVNC_FLOW_LEASE_GRACE_SECONDS` (30), so a WebSocket opened when a flow starts outlives the flow. A noVNC tab opened
  earlier may be closed during a later flow and needs a reload.
- [Traces of two copies share one service name] → Prometheus tells copies apart by `instance`. A per copy trace
  attribute is not added, because Compose cannot give each copy a different environment value.
- [A copy that stops, on a scale-down or a recreate, does not drain] → new calls go to the other copies, and calls
  already running on the stopping copy fail. No `stop_grace_period` and no `stopwaitsecs` is added (owner decision 2 of
  2026-11-18). A caller retries a failed call.
- [Redis is down] → each copy falls back to its own memory for the rate limiter, the cookie manager and the tier memory,
  so the copies stop sharing rate budgets, sessions and NoVNC joins until Redis returns. This is the existing fail-open
  behaviour and needs no code change (owner decision 5 of 2026-11-18).
- [Parallel uploads to the bundled Floci grow with the copies] → Floci was measured safe for six parallel 100 MiB uploads
  at its 512M limit. Parallel uploads are copies times `DOWNLOAD_MAX_CONCURRENT` (2 by default), so more than 3 copies
  at the default exceed what was measured. The bundle README footprint says so (owner decision 4 of 2026-11-18).
- [The bundle runs the edge proxy of this change with the image of `0.0.15` until the shared release] → the bundle is
  not deployed between the three changes. The release tasks of `separate-automatic-browsers-from-novnc-display` publish
  `0.0.16` first and only then move the tag and update the homelab (owner decision 83 of 2026-11-11).

## Migration Plan

1. Land the compose, Caddyfile and Prometheus edits with `WEB_HUNTER_REPLICAS` unset, so the stack runs one copy behind
   the proxy. Bruno and the e2e suite keep their address `127.0.0.1:7021`.
2. Recreate the scrapper services with the owner's approval: `docker compose up -d` from the repository root creates the
   proxy and one copy without a fixed name, and removes the old container `ascend-web-hunter`.
3. Rollback is a code revert and the same `docker compose up -d`. No data moves, because every piece of state already
   lives in Redis and object storage.

## Open Questions

None. The fixed public Ngrok address for several copies is decided by owner answer 97 of 2026-10-08 (D5).

## Owner decisions of 2026-10-08

Answer 96: ascend-web-hunter is completely finished in build group 2, running as several containers at once included,
because the owner deploys it on its own through the standalone bundle right after group 2. This change is build group 2,
position 11, after `add-file-download`. It removes the fixed `container_name`, `hostname` and host port 7021 from the
service in both compose files, sets the count with `WEB_HUNTER_REPLICAS` (default 1), adds the Caddy edge proxy that
publishes 7021 and routes `/novnc/{hostname}/*` to port 7900 of that copy only for `ascend-web-hunter` or a 12 hex short
container ID, points `NOVNC_PUBLIC_URL` and Ngrok at it, keeps the VNC password and today's single container Ngrok
path, proves every multi container mechanism of group 2 with one two copy e2e check in an existing spec, makes
`harden-cloud-deployment` task 2.7 reuse the proxy, updates the standalone README and both `.env.example` files by the
sync rule, and names the version `0.0.17`. The version part is replaced by owner decision 83 of 2026-11-11: no version
of its own, lines in the shared `0.0.16` entry (D12).

Answer 97 (2026-10-08): an optional setting `NGROK_DOMAIN` is added. When it is set, the Ngrok container of
`compose.ascend-web-hunter.yaml` and of `deploy-standalone/compose.yaml` starts the tunnel on that fixed domain with the
agent flag `--url https://<NGROK_DOMAIN>`, passed only when the setting is set through the Compose form
`${NGROK_DOMAIN:+--url https://${NGROK_DOMAIN}}`, and the owner then sets `NOVNC_PUBLIC_URL=https://<that domain>`. When
it is empty, Ngrok keeps today's random address, which works with one copy. `NGROK_DOMAIN=` with a one line comment goes
into the root `.env.example`, into `deploy-standalone/.env.example` and into the bundle README configuration table in
the same task, by the sync rule. The open question about a fixed public Ngrok address is closed. Sources and the
measurement are in D5. Tasks 2.2, 2.3, 2.6, 3.1, 3.2, 3.3, 4.2, 7.1 and 7.2 carry it, and no task was added.

Answer 98: every value of this change that has a default is a setting (D13). Made external (name, default):
`WEB_HUNTER_REPLICAS` 1 (already a setting), `FORWARDED_ALLOW_IPS` `*` in both compose files (was the fixed
`FORWARDED_ALLOW_IPS=*`, uvicorn's own `127.0.0.1` stays for a native run), and the new
`WEB_HUNTER_EDGE_DNS_REFRESH_SECONDS` 5 and `WEB_HUNTER_EDGE_TRY_DURATION_SECONDS` 5 (were the fixed `refresh 5s` and
`lb_try_duration 5s` of the Caddyfile), read by Caddy as `{$VAR:5}`. `NGROK_DOMAIN` stays optional with no default.
Each is in both compose files, under the sync rule in both `.env.example` files and the bundle README, and gets a row in
`apps/ascend-web-hunter/docs/configuration.md` ending "Added by `scale-web-hunter-across-containers`." (new task 3.4).
Kept fixed, with the reason in D13: the host port 7021 (stack-wide form, only the bind address is a setting, listed for
the owner, and settled by owner answer 100.6 of 2026-10-09, see below), the container ports 7021 and 7900 (container contract, 7900 fixed by the image), the balancing policy, the
name rule, the paths and service names, the edge resource limits and healthcheck (like every other service), the image
versions (read at implementation time) and the test-only values of the e2e Part B. Tasks 2.1, 2.2, 2.3, 3.1, 3.2, 3.3,
4.2 and 7.1 carry it, and the requirement "One edge proxy is the entry point of every copy" names the two edge settings.
No test or measurement of this change uses LM Studio, and no text of it names the old `e2e` Spring profile, the overlay
mount or `SPRING_CONFIG_ADDITIONAL_LOCATION`.

Answer 98.6 and answer 99.1: no host port per copy and no host port range is planned (Non-Goals). Callers inside Docker
reach every copy by the compose service name `ascend-web-hunter` (D4), and host callers reach them through the one port
of the edge proxy. A scaled company deployment with an autoscaler: company plans it later in `plan-scaled-deployment`
(build group 5), this change does not wait for it.

## Owner decisions of 2026-10-09

Answer 100.6: every published host port is a setting `${<SERVICE>_HOST_PORT:-<today's port>}:<container port>`. `add-ascend-python-common` task 4.18 makes the host port of `ascend-web-hunter` the setting `WEB_HUNTER_HOST_PORT` (default 7021) in both web-hunter compose files. This change moves the published port to the edge proxy, so the setting moves with it: `127.0.0.1:${WEB_HUNTER_HOST_PORT:-7021}:7021` in development and `${WEB_HUNTER_HOST_PORT:-7021}:7021` in the bundle (D2, tasks 2.2 and 2.3), the `.env.example` comments and the bundle README row now name the edge proxy (tasks 3.1 to 3.3), and its row in `docs/configuration.md` changes its description (task 3.4). The spec requirement "One edge proxy is the entry point of every copy" names the setting. The container port 7021 and the listener ports stay fixed. The bullet of the D13 list that kept the host port fixed for the owner is removed. Bruno, the e2e suites and `NOVNC_PUBLIC_URL` keep port 7021, the default.

## Owner decisions of 2026-11-18

Decision 1: the edge follows `WEB_HUNTER_API_PORT` (decision D26 of `add-ascend-python-common`), default 7021. The
Caddyfile writes it as `{$WEB_HUNTER_API_PORT:7021}` and compose passes it to the edge service. D2 and D13 carry it, and
the wording of answer 100.6 that called the container port fixed no longer holds.

Decision 2: a copy that stops, on a scale-down or a recreate, does not drain. New calls go to the other copies, and
calls already running on the stopping copy fail. No `stop_grace_period` and no `stopwaitsecs`. Risks and the spec
scenario "A copy that stops" carry it.

Decision 3: the IDE run configuration `apps/ascend-web-hunter/.run/ascend-web-hunter Run.run.xml` starts a container
named `ascend-web-hunter` on `ascend-ai_default`, which joins the pool of names of the copies. D8 and task 6.3 say to
stop both first with `docker compose stop ascend-web-hunter ascend-web-hunter-edge`.

Decision 4: the footprint text of task 3.3 gains one sentence. Floci was measured safe for six parallel 100 MiB uploads
at 512M. Parallel uploads are copies times `DOWNLOAD_MAX_CONCURRENT`, so more than 3 copies at the default exceed what was
measured.

Decision 5: while Redis is down, each copy falls back to its own memory for the rate limiter, the cookie manager and the
tier memory. Copies then stop sharing rate budgets, sessions and NoVNC joins until Redis returns. This is the existing
fail-open behaviour and needs no code change. Risks carries it.

Decision 6: no shared volume for the download temp folder. Each copy keeps its own `DOWNLOAD_TEMP_DIR`, because a
download streams to a temporary file and ends inside one call on one copy.

Decision 7: the stale plan facts are corrected where they stood. Root and module `AGENTS.md` said three fixed names and
task 4.1 four: the projects share two fixed names, `searxng` and `ngrok-ascend-web-hunter`, plus `ascend-scrapper-redis`
and `clamav` while their profiles are on. The bundle also publishes Floci on `FLOCI_HOST_PORT` (default 4566), so "and
nothing else" in D2 and the task 4.2 quote was wrong. Prometheus already used `dns_sd_configs`, so D7 and task 2.5 became
a check. uvicorn 0.54's default trusted list is `127.0.0.1,::1` (D3, D13). The Context line numbers are those of
2026-11-18.

## Security review fixes of 2026-11-18

A security review of the edge proxy and the tunnel found six defects. ADR-021 D9 records the same fixes for the module.

Fix A (Medium), name lookups stay inside Docker: the edge service of both compose files sets `dns_search: .` and
`dns_opt: [ndots:1]`. With `ndots` set explicitly, Docker's embedded DNS does not forward an A or AAAA question for a
name of one label to the host (moby `daemon/libnetwork/resolver.go`, read 2026-11-18), and the dot leaves the resolver
with no search domain, so a `/novnc/<name>/` name that is no container answers 502. The network is not marked
`internal`, because that would stop the published API port. The Risks bullet about a name that looks like a short
container ID is corrected: it said the network alone kept the route on the copies.

Fix B (Low), no loop through the proxy: `@novnc` is a matcher block with the `path_regexp` and
`not header X-Web-Hunter-Edge-Hop *`, and the NoVNC `reverse_proxy` sets `header_up X-Web-Hunter-Edge-Hop 1`. A request
that comes back to the proxy falls into the 404 `handle` of the same block. The name route stays before the 404 inside
one `handle /novnc/*` block (D2).

Fix C (Low), limits: global `servers { timeouts { read_header {$WEB_HUNTER_EDGE_READ_HEADER_TIMEOUT_SECONDS:10}s } }`
(Caddy 2.11.9's default is 1 minute). The review also asked for `max_header_size 64KB`, but Caddy 2.11.9 already limits
request headers to 16 KiB (`modules/caddyhttp/app.go`), so 64 KB would have loosened the limit, and no line is written
for it. `stream_timeout {$WEB_HUNTER_EDGE_STREAM_TIMEOUT_SECONDS:900}s` is on
the NoVNC `reverse_proxy` and on the copies route of `:7900`. The `copies` snippet takes the timeout as its second
argument and the API listener passes `0`, no timeout, so MCP streams are never cut. Caddy applies the stream timeout
only to connections that switched protocols. Both compose files pass both settings like
`WEB_HUNTER_EDGE_DNS_REFRESH_SECONDS` (D13). No `read_body` timeout is set.

Fix D (Low), a process limit: `deploy.resources.limits.pids: 64` on the edge in both files. The `pids_limit` form of
`clamav` is refused by Compose beside `deploy.resources.limits`, which the edge already has.

Fix E (Low), an audit line: `log` in the `:7900` site, so each request through the public Ngrok listener writes one
access line with Ngrok's `X-Forwarded-For`.

Fix F (pre-existing), the Ngrok agent API: Ngrok leaves the default network and joins only `web-hunter-edge`, with the
alias `ngrok-ascend-web-hunter` there. Its agent API on port 4040 accepts `POST /api/tunnels` and opens a public tunnel
to any address, and every container on the default network reached it. Now only the copies (which still resolve
`PUBLIC_VNC_URL=http://ngrok-ascend-web-hunter:4040/api/tunnels` on that network), the edge proxy and later the gateway
of D9 reach it. `web-hunter-edge` is a normal bridge, so Ngrok keeps its way out to the internet.

Rule G: any service that joins `web-hunter-edge` and listens on port 7900 is reachable through the `/novnc/<name>/`
route by its short container ID, so none may, apart from the copies and the proxy itself. Ngrok listens on 4040 and the
gateway of `harden-cloud-deployment` on 80 and 443.

The live checks of every fix are tasks 9.2 to 9.7. `FORWARDED_ALLOW_IPS` and the edge's user are not changed. The owner
accepted both on 2026-11-19 (decisions 118 and 119 below).

## Owner decisions of 2026-11-19

Decision 118 (owner answer "not needed"): the copies keep `FORWARDED_ALLOW_IPS=*`, and the network `web-hunter-edge`
gets no fixed address range. Accepted risk: any service of the main stack and any process on the host that reaches a
copy directly can send its own `X-Forwarded-For` and choose the address its rate limit counts under. D3, D13 and Risks
carry it, and ADR-021 D3 and D9 record it.

Decision 119 (owner answer "ok"): the edge proxy keeps running as the root user of its image, with every capability
dropped except `NET_BIND_SERVICE` and `no-new-privileges` set. A non-root user needs a derived image with the file
capability of the Caddy binary removed, which the standalone bundle would have to publish with every release. Accepted
risk: code run through a future Caddy bug runs as root inside the container, still without any special rights. Risks
carries it, and ADR-021 D9 records it.

## Owner order of 2026-12-07

The standalone bundle `apps/ascend-web-hunter/deploy-standalone/` runs no edge proxy. "Standalone" means one plain
service container. The edge proxy `ascend-web-hunter-edge` stays only in the development stack
`compose.ascend-web-hunter.yaml` and in the Kubernetes deployment of `plan-scaled-deployment`. This replaces D11 and every
statement of this design that the bundle runs the edge proxy, `WEB_HUNTER_REPLICAS` copies, `NOVNC_PUBLIC_URL` or a
Caddyfile copy. The model is the owner's home server copy, which ran this way and was checked on 2026-12-07.

In the bundle the `ascend-web-hunter` service has the fixed container name and host name `ascend-web-hunter`, publishes
`${WEB_HUNTER_HOST_PORT:-7021}:${WEB_HUNTER_API_PORT:-7021}` itself, has no `deploy.replicas` and no `NOVNC_PUBLIC_URL`,
and `FORWARDED_ALLOW_IPS` defaults to `127.0.0.1,::1`, because the service is published directly and must not trust a
caller's own `X-Forwarded-For`. Ngrok runs `http ascend-web-hunter:7900` on the network `web-hunter-ngrok`, which only
the service shares with it. `deploy-standalone/edge/Caddyfile` is deleted and leaves the sync rule of
`apps/ascend-web-hunter/AGENTS.md`. The bundle keeps its own Redis and Floci. The change ships in ascend-web-hunter
`0.0.17`, and the bundle keeps the image pin `v0.0.16`, which already runs this way.
