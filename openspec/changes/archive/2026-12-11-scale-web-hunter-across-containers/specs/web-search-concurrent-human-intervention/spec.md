## ADDED Requirements

### Requirement: A NoVNC window is reached through the edge proxy by the host name of its copy

The edge proxy SHALL route a request whose path starts with `/novnc/<name>/` to port 7900 of the container `<name>` with
that prefix removed, WebSocket upgrades included, only when `<name>` is `ascend-web-hunter` or 12 lower case hexadecimal
characters. It SHALL answer 404 for any other path under `/novnc/` without contacting an upstream.

#### Scenario: The window of the copy that owns the flow

- **WHEN** two copies run with `NOVNC_PUBLIC_URL` set to the proxy, and a flow is open on the copy with host name `<a>`
- **THEN** `<NOVNC_PUBLIC_URL>/novnc/<a>/vnc.html` answers 200 with the noVNC page of that copy
- **AND** a WebSocket upgrade to `<NOVNC_PUBLIC_URL>/novnc/<a>/websockify` is answered 101

#### Scenario: A name that is not a copy

- **WHEN** a caller asks for `/novnc/ascend-agent/vnc.html` or `/novnc/abc/vnc.html`
- **THEN** the proxy answers 404

### Requirement: The NoVNC route reaches only the copies

The edge proxy SHALL resolve a `/novnc/<name>/` name only inside Docker, so a name that is no container on the network
`web-hunter-edge` answers 502 without a connection to any address outside that network. A request that already passed
the edge proxy SHALL answer 404 on the `/novnc/` route without contacting an upstream, so the route never loops through
the proxy. No service on `web-hunter-edge` other than the copies and the proxy SHALL listen on port 7900.

#### Scenario: A short ID that no container holds

- **WHEN** a caller asks for `/novnc/<name>/vnc.html` through port 7021 of the host, where `<name>` is 12 lower case
  hexadecimal characters that the host's DNS answers and no container of `web-hunter-edge` holds
- **THEN** the proxy answers 502
- **AND** the proxy makes no connection to an address outside `web-hunter-edge`

#### Scenario: A request that loops through the proxy

- **WHEN** a caller asks for `/novnc/<edge id>/novnc/<edge id>/vnc.html`, where `<edge id>` is the short container ID of
  the edge proxy
- **THEN** the proxy answers 404
- **AND** `/novnc/<a>/vnc.html` of a copy `<a>` still answers 200 and its WebSocket upgrade still answers 101

### Requirement: A NoVNC WebSocket has a time limit above a flow's life

The edge proxy SHALL close a WebSocket of its NoVNC routes and of its NoVNC listener
`WEB_HUNTER_EDGE_STREAM_TIMEOUT_SECONDS` (default 900) after it opened, a value kept above `NOVNC_TIMEOUT_SECONDS` plus
`NOVNC_FLOW_LEASE_GRACE_SECONDS`, and SHALL set no such limit on the API listener's route to the copies. A WebSocket
opened when a flow starts outlives that flow. A noVNC tab opened earlier may be closed during a later flow and needs a
reload.

#### Scenario: A window opened when its flow starts

- **WHEN** a human opens the `vnc_url` of a flow when the flow starts
- **THEN** the flow of `NOVNC_TIMEOUT_SECONDS` (600) completes through that WebSocket before the proxy closes it

#### Scenario: A tab left open from an earlier flow

- **WHEN** a WebSocket through the NoVNC listener stays open for longer than `WEB_HUNTER_EDGE_STREAM_TIMEOUT_SECONDS`
- **THEN** the proxy closes it, also in the middle of a later flow
- **AND** a reload of the tab opens a new WebSocket to the same display

### Requirement: The edge proxy adds no login and is the NoVNC public address

The VNC password of each display SHALL stay the check a human passes, and the edge proxy SHALL add no login of its own.
`NOVNC_PUBLIC_URL` SHALL be the address of this proxy, or of a gateway that forwards `/novnc/` to it.

#### Scenario: A window behind the VNC password

- **WHEN** `VNC_PASSWORD` is set and a human opens a `vnc_url` through the proxy
- **THEN** the proxy serves the noVNC page without asking for a credential of its own
- **AND** the display asks for the VNC password before it shows the browser

#### Scenario: The address in a 428 answer

- **WHEN** two copies run with `NOVNC_PUBLIC_URL=http://127.0.0.1:7021` and a read on the copy `<a>` needs a human
- **THEN** the 428 answer carries a `vnc_url` starting `http://127.0.0.1:7021/novnc/<a>/vnc.html`

### Requirement: The public tunnel reaches only NoVNC

The Ngrok tunnel SHALL point at a listener of the edge proxy that carries only NoVNC routes and no route to the API or
the metrics. With one copy and `NOVNC_PUBLIC_URL` unset, the tunnel's root path SHALL reach the NoVNC server of that copy,
so today's `PUBLIC_VNC_URL` resolution keeps working.
When the optional setting `NGROK_DOMAIN` is set, the tunnel SHALL start on `https://<NGROK_DOMAIN>`. When it is empty,
the tunnel SHALL start on an address Ngrok assigns, as before this change.

#### Scenario: One copy, no public base address

- **WHEN** one copy runs with `NOVNC_PUBLIC_URL` unset and a read needs a human
- **THEN** the 428 answer carries the tunnel address resolved through `PUBLIC_VNC_URL`, as before this change
- **AND** that address opens the display of the one copy

#### Scenario: The API is not on the tunnel

- **WHEN** a caller requests `/api/v1/web/search` or `/metrics` through the tunnel's listener
- **THEN** the request does not reach the API or the metrics of any copy

#### Scenario: A fixed tunnel domain

- **WHEN** `NGROK_DOMAIN` is set to a domain the ngrok account holds and `NOVNC_PUBLIC_URL` is `https://<NGROK_DOMAIN>`
- **THEN** the tunnel serves `https://<NGROK_DOMAIN>` after every restart of the Ngrok container
- **AND** a 428 answer of any copy carries a `vnc_url` starting `https://<NGROK_DOMAIN>/novnc/<host name of that copy>/vnc.html`

### Requirement: The Ngrok agent API is reachable only on the edge network

The Ngrok container SHALL join only the network `web-hunter-edge`, so its agent API on port 4040 is reachable from the
copies and the edge proxy and from no container of the default network.

#### Scenario: The Ngrok agent API is not on the default network

- **WHEN** a container on the default network of the stack asks for `ngrok-ascend-web-hunter:4040`
- **THEN** it gets no answer
- **AND** a copy still reads the tunnel address from `http://ngrok-ascend-web-hunter:4040/api/tunnels`

### Requirement: Requests through the tunnel are logged

The edge proxy SHALL write one access log line for every request on the tunnel's listener, carrying the
`X-Forwarded-For` header Ngrok sets, and none for requests on the API listener.

#### Scenario: Requests through the tunnel are logged

- **WHEN** a request reaches the tunnel's listener through Ngrok
- **THEN** the logs of `ascend-web-hunter-edge` hold one access line for it with the `X-Forwarded-For` value Ngrok set
