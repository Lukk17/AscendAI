# web-search-multi-container-deployment Specification

## Purpose

Runs ascend-web-hunter as several copies of one compose service in the development stack, behind one edge proxy that is the entry point of every copy and routes each NoVNC window to the copy that owns it, with every copy sharing the service state, while the standalone bundle runs one container without the edge proxy.

## Requirements

### Requirement: ascend-web-hunter runs as several copies of one compose service

The `ascend-web-hunter` service of the development compose file SHALL declare no fixed
container name, no fixed host name and no published host port. The number of its copies SHALL come from one setting,
`WEB_HUNTER_REPLICAS`, with the default 1. Each copy SHALL have its short container ID as host name. Every service that
existed before this change SHALL keep its fixed container name, and `ascend-web-hunter-edge` SHALL have none.

#### Scenario: Default count

- **WHEN** the stack starts with `WEB_HUNTER_REPLICAS` unset
- **THEN** exactly one `ascend-web-hunter` container runs
- **AND** its host name is 12 lower case hexadecimal characters

#### Scenario: Two copies

- **WHEN** the stack starts with `WEB_HUNTER_REPLICAS=2`
- **THEN** two `ascend-web-hunter` containers run and both report healthy
- **AND** their host names differ

#### Scenario: The development file has the copy shape

- **WHEN** a reviewer reads the `ascend-web-hunter` service of the development compose file
- **THEN** it declares no `container_name`, `hostname` or `ports`
- **AND** it reads the count from `WEB_HUNTER_REPLICAS` with the default 1

### Requirement: One edge proxy is the entry point of every copy

A service `ascend-web-hunter-edge` SHALL be the only service of the development stack that publishes the
ascend-web-hunter API port, on `127.0.0.1`. It SHALL spread requests over
every running copy found under the compose service name, SHALL pass the caller's `Host` header unchanged, SHALL write the
caller's address into `X-Forwarded-For`, and SHALL keep serving when a copy is added or removed.

#### Scenario: Requests reach every copy

- **WHEN** two copies run and a caller sends several requests to port 7021 of the host
- **THEN** each request is answered as without the proxy
- **AND** each copy has answered at least one of them

#### Scenario: A copy that stops

- **WHEN** one of two copies stops, on a scale-down or a recreate, while requests arrive
- **THEN** new requests are answered by the other copy
- **AND** requests already running on the stopping copy fail, because a stopping copy does not drain

### Requirement: The edge proxy's ports and waits are settings

The edge proxy's host port SHALL be the setting `WEB_HUNTER_HOST_PORT` with the default 7021. Its API listener SHALL
follow `WEB_HUNTER_API_PORT`, the container port of the copies, with the default 7021. How often it looks up the copies
and how long it tries other copies for one request SHALL be the settings `WEB_HUNTER_EDGE_DNS_REFRESH_SECONDS` and
`WEB_HUNTER_EDGE_TRY_DURATION_SECONDS`, each with the default 5 seconds. Its configuration SHALL exist once, in
`infra/web-hunter-edge/Caddyfile`.

#### Scenario: The edge waits are settings

- **WHEN** the stack starts with `WEB_HUNTER_EDGE_TRY_DURATION_SECONDS` unset and then with it set to 9
- **THEN** the edge proxy tries other copies for one request for 5 seconds in the first case
- **AND** for 9 seconds in the second case

#### Scenario: The API port follows its setting

- **WHEN** the stack starts with `WEB_HUNTER_API_PORT=7030`
- **THEN** the edge proxy listens on 7030 inside the stack, publishes it on `WEB_HUNTER_HOST_PORT`, and reaches the
  copies on 7030

#### Scenario: One configuration file

- **WHEN** a reviewer searches the repository for a Caddyfile of the edge proxy
- **THEN** only `infra/web-hunter-edge/Caddyfile` exists
- **AND** the standalone bundle carries no copy of it

### Requirement: The edge proxy's NoVNC stream timeout is a setting

How long the edge proxy keeps a NoVNC WebSocket open SHALL be the setting `WEB_HUNTER_EDGE_STREAM_TIMEOUT_SECONDS` with
the default 900 seconds, passed to the edge in the development compose file.

#### Scenario: The stream timeout is a setting

- **WHEN** a reviewer reads the edge service of the development compose file with `WEB_HUNTER_EDGE_STREAM_TIMEOUT_SECONDS` unset
  and then set to 1200
- **THEN** the edge receives `900` in the first case and `1200` in the second case

### Requirement: Every copy shares the service's state

With several copies, every behaviour that depends on state SHALL answer the same whichever copy serves the request: an
MCP call needs no session held by one copy, a caller's rate limit budget is one budget for the whole service, a NoVNC
flow opened on one copy is joined from another, a crawl page is read once, a session clear on one copy drops the cached
reads of that site on every copy, and one retention sweep round deletes an expired download once.

#### Scenario: One check proves all of them together

- **WHEN** the two copy part of the concurrent interventions e2e spec runs
- **THEN** every behaviour of this requirement is observed through HTTP answers, per copy metrics and Redis keys
- **AND** no assertion reads a log line

### Requirement: The edge proxy runs with limits

The edge proxy SHALL run in the development compose file with at most 64 processes, SHALL wait for request headers at most
`WEB_HUNTER_EDGE_READ_HEADER_TIMEOUT_SECONDS` (default 10), and SHALL resolve names with no search domain and an explicit `ndots` option, so Docker's
DNS does not forward a name of one label to the host's resolvers.

#### Scenario: The edge starts with its limits

- **WHEN** the stack starts
- **THEN** `ascend-web-hunter-edge` reports healthy with a process limit of 64
- **AND** the two copy part of the concurrent interventions e2e spec passes through it

### Requirement: The standalone bundle runs one container without the edge proxy

By owner order of 2026-12-07 the standalone bundle SHALL run `ascend-web-hunter` as one container with the fixed
container name and host name `ascend-web-hunter`, publishing `${WEB_HUNTER_HOST_PORT:-7021}:${WEB_HUNTER_API_PORT:-7021}`
itself, and SHALL declare no `ascend-web-hunter-edge` service, no `deploy.replicas`, no `NOVNC_PUBLIC_URL` and no
`WEB_HUNTER_EDGE_` setting.

#### Scenario: The bundle has no edge proxy

- **WHEN** a reviewer runs `docker compose config` in the bundle folder with an `.env` of dummy values
- **THEN** the services are `searxng`, `redis`, `floci`, `ngrok-ascend-web-hunter` and `ascend-web-hunter`
- **AND** `ascend-web-hunter` has the container name `ascend-web-hunter` and publishes port 7021

### Requirement: The standalone bundle trusts no forwarded address and keeps Ngrok private

In the standalone bundle `FORWARDED_ALLOW_IPS` SHALL default to `127.0.0.1,::1`, because the service is published
directly. Its Ngrok container SHALL tunnel to `ascend-web-hunter:7900` and SHALL join only the network
`web-hunter-ngrok`, which the service alone shares with it.

#### Scenario: A forged forwarded address is ignored

- **WHEN** a reviewer reads the rendered bundle configuration with `FORWARDED_ALLOW_IPS` unset
- **THEN** the service receives `FORWARDED_ALLOW_IPS=127.0.0.1,::1`
- **AND** Ngrok runs `http ascend-web-hunter:7900` and joins only `web-hunter-ngrok`
