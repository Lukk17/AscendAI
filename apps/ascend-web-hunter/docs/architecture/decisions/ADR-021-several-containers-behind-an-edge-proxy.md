# ADR-021: Several containers of the service behind one edge proxy

## Status

Accepted, 2026-11-18. Change `scale-web-hunter-across-containers` (owner answers 96, 97 and 98 of 2026-10-08, answer
100.6 of 2026-10-09, owner decisions 1 to 7 of 2026-11-18, security review fixes of 2026-11-18 in D9, owner decisions
118 and 119 of 2026-11-19).

## Amendment, 2026-12-07 (the standalone bundle runs no edge proxy)

Owner order of 2026-12-07: the standalone bundle `deploy-standalone/` runs no edge proxy. "Standalone" means one plain
service container. The edge proxy `ascend-web-hunter-edge` and the copies of D1 stay only in the development stack
`compose.ascend-web-hunter.yaml` and in the future Kubernetes deployment. Every statement below that the bundle runs the
edge proxy, `WEB_HUNTER_REPLICAS` copies or a Caddyfile copy holds for the development stack only.

In the bundle the service has the fixed container name and host name `ascend-web-hunter`, publishes
`${WEB_HUNTER_HOST_PORT:-7021}:${WEB_HUNTER_API_PORT:-7021}` itself and declares no `deploy.replicas` and no
`NOVNC_PUBLIC_URL`. D3 does not apply there: `FORWARDED_ALLOW_IPS` defaults to `127.0.0.1,::1`, so a caller on port 7021
cannot choose the address its rate limit counts under, and the accepted risk of decision 118 does not exist in the
bundle. Ngrok runs `http ascend-web-hunter:7900` on the network `web-hunter-ngrok`, which only the service shares with
it, so fix F keeps its effect. Fixes A to E and G concern the proxy and have nothing to act on in the bundle.
`deploy-standalone/edge/Caddyfile` is deleted, so `infra/web-hunter-edge/Caddyfile` has no copy, and the Floci
measurement of the Consequences covers the bundle with room to spare, because one container makes at most
`DOWNLOAD_MAX_CONCURRENT` parallel uploads. The owner's home server ran the bundle this way on 2026-12-07 with image
`v0.0.16`, and ascend-web-hunter `0.0.17` records the change.

## Context

The owner deploys ascend-web-hunter on its own through `deploy-standalone/` and runs it as several containers. Every piece
of state a copy needs already lives in Redis or object storage: the NoVNC flow records (ADR-013), the crawl frontier and
claims (ADR-019), the read cache purge channel, the download retention lock (ADR-020), the rate limit windows and the
sessions (ADR-002). MCP runs stateless, so any copy answers any call. What stopped a second copy was the compose service
itself: a fixed `container_name`, a fixed `hostname` and a published host port 7021, and an Ngrok tunnel aimed at port
7900 of the one container.

## Decision

### D1, one setting for the number of copies

`deploy.replicas: ${WEB_HUNTER_REPLICAS:-1}` on the `ascend-web-hunter` service of both compose files. The service has
no `container_name`, no `hostname` and no `ports`, and keeps its network alias. Each copy's host name is its 12 character
short container ID. The other services keep their fixed names (`searxng`, `ngrok-ascend-web-hunter`, the profile gated
Redis and `clamav`), so the development project and the main stack still run one at a time.

### D2, one Caddy edge proxy

The service `ascend-web-hunter-edge` runs the official Caddy image, Alpine variant, pinned by version and digest, with the
same Caddyfile bytes in `infra/web-hunter-edge/Caddyfile` and `deploy-standalone/edge/Caddyfile`. It is the only service
that publishes the API port: `127.0.0.1:${WEB_HUNTER_HOST_PORT:-7021}` in development, every interface in the bundle.

- The API listener follows `WEB_HUNTER_API_PORT` (default 7021, owner decision 1 of 2026-11-18) and sends every request to
  the dynamic A record upstreams of the compose service name on that port, `lb_policy round_robin`, refreshed every
  `WEB_HUNTER_EDGE_DNS_REFRESH_SECONDS`. For `WEB_HUNTER_EDGE_TRY_DURATION_SECONDS` (both default 5) a request goes to
  another copy when a copy cannot be reached, and a `GET` request also when its round trip with a copy failed. No
  passive health check is configured.
- A path `/novnc/<name>/...` goes, with that prefix removed, to port 7900 of `<name>`, WebSocket upgrades included, only
  when `<name>` is `ascend-web-hunter` or 12 lower case hex characters. Any other `/novnc/` path answers 404 with no
  upstream contacted.
- A second listener on 7900, never published, carries the same NoVNC route and otherwise only port 7900 of the copies. It
  is the Ngrok target and has no route to the API or the metrics.
- `admin off`, `auto_https off`, a read only root, `cap_drop: [ALL]` with `cap_add: [NET_BIND_SERVICE]` and
  `no-new-privileges`. The official Caddy binary carries `cap_net_bind_service` as a file capability, and the kernel
  refuses to start a binary whose file capability is outside the container's bounding set.
- The proxy joins only its own network, `web-hunter-edge`, which the copies join beside their other networks and Ngrok
  joins alone (D9, fix F). Joining one network alone does not keep the route on it: Docker's DNS forwards a name it
  does not hold to the host's resolvers, and the proxy's own short container ID resolves too. The route reaches port
  7900 of a copy and nothing else only together with the name lookup and loop fixes of D9 (fixes A and B), also
  through the Ngrok listener. Prometheus and the agent keep reaching the copies on the default network.
- Any service that joins `web-hunter-edge` and listens on port 7900 becomes reachable through the `/novnc/<name>/`
  route by its 12 character short container ID, from the host and through the public Ngrok listener. So no service on
  that network may listen on 7900 except the copies and the proxy itself, whose own loop D9 fix B closes. Ngrok listens
  on 4040 only, and the gateway of D8 on 80 and 443.

Rejected: Traefik, which needs the Docker socket or labels on the copies to find them. nginx, whose open source build
resolves an upstream name once at start. No proxy, with DNS round robin only, because a host caller has no DNS view of
the stack network and nothing would route a human to the right desktop.

### D3, the caller address survives the proxy

Caddy keeps the `Host` header and writes `X-Forwarded-For`, replacing any value a caller sent. Each copy sets
`FORWARDED_ALLOW_IPS=${FORWARDED_ALLOW_IPS:-*}`, which uvicorn 0.54 reads from the environment, so the rate limit key is
the caller in front of the proxy. A native run keeps uvicorn's own default `127.0.0.1,::1`.

Owner decision 118 of 2026-11-19: the copies keep `FORWARDED_ALLOW_IPS=*`, and `web-hunter-edge` gets no fixed address
range that a narrower list could name. Accepted risk: no copy publishes a port, but the proxy is not the only way in. In
the main stack every service of `compose.yaml` and every process on the host can reach a copy directly and send its own
`X-Forwarded-For`, which `*` trusts, so such a caller can choose the address its rate limit is counted under.

### D4, in-stack callers keep the service name

The agent keeps `http://ascend-web-hunter:7021`. Docker's DNS answers with every copy, and stateless MCP lets any copy
answer. Prometheus finds each copy through `dns_sd_configs` of type `A` and scrapes it as its own target.

### D5, the tunnel and the fixed tunnel address

Ngrok runs `http ascend-web-hunter-edge:7900`. With one copy and `NOVNC_PUBLIC_URL` unset, the tunnel's root path reaches
the one desktop, as before. Several copies need `NOVNC_PUBLIC_URL`: the edge proxy on the host
(`http://127.0.0.1:7021`), or, with the optional `NGROK_DOMAIN` set to a domain the owner's ngrok account holds,
`https://<NGROK_DOMAIN>` (owner answer 97). The command adds `--url https://<NGROK_DOMAIN>` only when the setting is set,
through the Compose form `${NGROK_DOMAIN:+--url https://${NGROK_DOMAIN}}`. The `--url` flag needs ngrok agent 3.15.0 or
newer.

### D6, the VNC password stays the check

Every copy starts its own x11vnc with `VNC_PASSWORD`. The proxy adds no login of its own.

### D7, commands name the compose service

A command inside a copy is `docker compose exec`, `cp`, `logs` or `ps` with the service name, and `--index <n>` for one
copy. While the scraping file runs alone, the command takes `-f compose.ascend-web-hunter.yaml`. The IDE run
configuration starts its own container named `ascend-web-hunter` on `ascend-ai_default`, which joins the pool of names
the agent reaches, and its host port 7021 meets the proxy's, so `docs/running.md` stops `ascend-web-hunter` and
`ascend-web-hunter-edge` first (owner decision 3 of 2026-11-18).

### D8, the platform gateway reuses the proxy

The NoVNC site of `harden-cloud-deployment` forwards `/novnc/*` unchanged to `ascend-web-hunter-edge:7900` and keeps its
own TLS, so the name rule lives in one place. The gateway joins the network `web-hunter-edge` for that, beside its own.

### D9, security review fixes of 2026-11-18

A security review of the proxy and the tunnel found six defects. Each is fixed in both compose files and in the one
Caddyfile. Two further findings are accepted by the owner on 2026-11-19 rather than fixed:

- Decision 118: the copies keep trusting the forwarded caller address of any sender (`FORWARDED_ALLOW_IPS=*`), with the
  accepted risk stated in D3.
- Decision 119: the edge proxy keeps running as the root user of its image, with every capability dropped except
  `NET_BIND_SERVICE` and `no-new-privileges` set. A non-root user needs a derived image with the file capability of
  the Caddy binary removed, which the standalone bundle would have to publish with every release. Accepted risk: code
  run through a future Caddy bug runs as root inside the container, still without any special rights.

The six fixes:

- A, name lookups stay inside Docker. Docker's embedded DNS answers the names of the container's networks itself and
  forwards any other name to the host's resolvers, and Caddy's Go resolver also tries the host's search domains. So
  `/novnc/<12 hex characters>/` with a name that is no container could resolve to a device of the local network and be
  proxied to its port 7900, also through the Ngrok listener. The edge service sets `dns_search: .`, so its resolver
  has no search domain, and `dns_opt: [ndots:1]`. With `ndots` set explicitly, Docker's embedded DNS does not forward
  an A or AAAA question for a name of one label (moby `daemon/libnetwork/resolver.go`, read 2026-11-18). Every name
  the route accepts is one label, so such a name gets no address and the route answers 502. `web-hunter-edge` is not
  marked `internal`, because an internal network cannot publish the API port.
- B, no loop through the proxy. The proxy's own short container ID resolves on `web-hunter-edge` and the proxy
  listens on 7900, so `/novnc/<edge id>/novnc/<edge id>/...` went through the proxy again and again. The NoVNC
  `reverse_proxy` adds the request header `X-Web-Hunter-Edge-Hop: 1`, and the name route is a matcher block that
  matches only a request without that header. A request that comes back falls into the 404 `handle` of the same
  `handle /novnc/*` block, and the name route stays before that 404 (D2). A caller who sends the header itself gets
  only the 404.
- C, limits. The global server option `read_header` follows `WEB_HUNTER_EDGE_READ_HEADER_TIMEOUT_SECONDS` (default 10,
  Caddy 2.11.9's own default is 1 minute). The review also proposed `max_header_size 64KB`, but Caddy 2.11.9 already
  limits request headers to 16 KiB (`modules/caddyhttp/app.go`), so 64 KB would have loosened the limit and no line is
  written for it. The
  NoVNC `reverse_proxy` and the copies route of the `:7900` listener close a WebSocket after
  `WEB_HUNTER_EDGE_STREAM_TIMEOUT_SECONDS` (default 900) counted from when it opened, above `NOVNC_TIMEOUT_SECONDS`
  (600) plus `NOVNC_FLOW_LEASE_GRACE_SECONDS` (30). A WebSocket opened when a flow starts outlives the flow. A noVNC tab
  opened earlier may be closed during a later flow and needs a reload. In Caddy 2.11.9 the stream
  timeout applies only to a connection that switched protocols (`handleUpgradeResponse` in
  `modules/caddyhttp/reverseproxy/streaming.go`). The copies route of the API listener gets none, because MCP streams
  may live long. The `copies` snippet takes the timeout as its second argument, and the API listener passes `0`,
  which is no timeout (the same file starts the timer only above zero). No `read_body` timeout is set.
- D, a process limit. `deploy.resources.limits.pids: 64` on the edge. `clamav` writes its 128 as `pids_limit`, but
  the edge already has `deploy.resources.limits`, and Compose refuses `pids_limit` beside them, so the limit sits with
  the other limits.
- E, an audit line. The `:7900` site carries `log`, so every request through the public Ngrok listener writes one
  access line with the `X-Forwarded-For` Ngrok sets. Caddy writes `Cookie` and `Authorization` as `REDACTED`. The API
  listener writes no access line.
- F, the Ngrok agent API. The Ngrok container was on the default network, so every container there could reach its
  agent API on port 4040, which accepts `POST /api/tunnels` and opens a public tunnel to any address it can reach. It
  is now on `web-hunter-edge` only, with the alias `ngrok-ascend-web-hunter` there, so only the copies, which read the
  tunnel address from `PUBLIC_VNC_URL=http://ngrok-ascend-web-hunter:4040/api/tunnels`, the proxy and later the gateway
  of D8 reach it. `web-hunter-edge` is a normal bridge network, so Ngrok keeps its way out to the internet.
- G, folder listings (2026-12-03). websockify lists a folder of the NoVNC client for a path that ends in `/`, so no
  listener of the proxy passes such a path to the NoVNC server of a copy, see the fifth amendment of 2026-12-03 of
  [ADR-012](ADR-012-connect-time-address-pinning.md).

## Consequences

- One setting scales the service, and the default of one copy keeps the single container behaviour, the Ngrok path
  included.
- Memory grows with the copies: each copy carries its own Chromium pool, Xvfb and NoVNC. The bundle README gives the
  arithmetic, and the bundled Floci was measured for six parallel 100 MiB uploads, which is 3 copies at the default
  `DOWNLOAD_MAX_CONCURRENT` (owner decision 4 of 2026-11-18).
- A copy that stops, on a scale-down or a recreate, does not drain. New calls go to the other copies, and calls already
  running on the stopping copy fail (owner decision 2 of 2026-11-18).
- While Redis is down, each copy falls back to its own memory for the rate limiter and keeps a NoVNC flow it opens in
  its own process, so the copies stop sharing rate budgets and NoVNC joins until Redis returns (owner decision 5 of
  2026-11-18). The tier memory and the cookie manager do not: while Redis is down the tier memory remembers no tier, so
  a read climbs the whole ladder, and the cookie manager reads no stored session and saves none, by the nineteenth and
  twenty-eighth amendments of [ADR-022](ADR-022-save-indexeddb-login-state.md).
- Each copy keeps its own download temp folder. No shared volume is added (owner decision 6 of 2026-11-18).
- Traces of all copies share the service name `ascend-web-hunter`. Prometheus tells copies apart by `instance`.
- Part B of the e2e spec `20-concurrent-interventions-test.md` proves every shared mechanism with two copies.
- A NoVNC WebSocket open longer than `WEB_HUNTER_EDGE_STREAM_TIMEOUT_SECONDS` is closed by the proxy. One opened when
  a flow starts outlives the flow, and a tab left open from an earlier flow may be closed during a later one and needs
  a reload.
