# web-search-concurrent-human-intervention Specification

## Purpose
Bounds how many human-intervention flows the service runs at once, and what each one owns exclusively, so that a
human working on one site does not make every other site unavailable, and so that a flow that dies costs one flow
rather than all of them.

## Requirements

### Requirement: Several intervention flows run at once, up to a configured maximum

The service SHALL support more than one human-intervention flow being in progress simultaneously. The maximum number
of simultaneous flows on one container SHALL come from a single configured value. A request that arrives at a
container while fewer than the maximum are in progress there SHALL be given a flow of its own rather than being
refused.

#### Scenario: A second site while the first is still being solved

- **WHEN** an intervention flow is in progress for one site and a read for a different site requires intervention
- **THEN** the second read receives the human-intervention response with a flow of its own
- **AND** the first flow is unaffected

#### Scenario: Up to the configured maximum

- **WHEN** requests requiring intervention arrive for as many distinct sites as the configured maximum allows
- **THEN** each receives a flow of its own

#### Scenario: The maximum is one

- **WHEN** the configured maximum is one and a flow is already in progress for a different site
- **THEN** the second request is refused with the busy response

### Requirement: Each flow owns its browser, its window, its monitor and its session key exclusively

Every intervention flow SHALL have its own browser process, its own browser context, its own page, its own capture
monitor and its own window on the display. No two simultaneous flows SHALL share any of those. No two simultaneous
flows SHALL write to the same stored session record.

#### Scenario: Two flows launch two browsers

- **WHEN** two intervention flows are in progress
- **THEN** two separate browser processes are running
- **AND** each flow's page is in its own browser context

#### Scenario: Two flows write two records

- **WHEN** two intervention flows for two different sites both complete successfully
- **THEN** each captured session is stored under its own key
- **AND** neither capture overwrites or removes the other

### Requirement: Concurrent launches never contend for a debugging port

The service SHALL NOT launch an intervention browser on a fixed remote-debugging port. Each launch SHALL obtain a
port that no other launch can be using. The debugging port SHALL NOT be reachable from outside the container.

#### Scenario: Two launches at once

- **WHEN** two intervention flows launch their browsers while both are in progress
- **THEN** neither launch fails because a debugging port is already in use
- **AND** the two launches do not request the same port

#### Scenario: Debugging port reachability

- **WHEN** an intervention browser is running
- **THEN** its debugging port is bound to the container's loopback interface only

### Requirement: A repeat request for a site and profile that already has a flow joins it

The flow identity SHALL be the registrable domain and the profile, which is the same pair the stored session record is
keyed by. When a request requires intervention for a domain and profile that already has a flow in progress, on the
container that received the request or on any other container of the deployment, the service SHALL return that flow's
details rather than opening a second window and rather than refusing the request. The response SHALL indicate that an
existing flow was joined.

#### Scenario: Two callers want the same site

- **WHEN** a second request requires intervention for a domain and profile that already has a flow in progress
- **THEN** the response carries the existing flow's identifier and its intervention address
- **AND** the response indicates the flow was joined rather than newly opened
- **AND** no second window, browser or monitor is created

#### Scenario: A joined flow serves both callers

- **WHEN** the human completes a joined flow
- **THEN** the captured session is stored under the key both callers were waiting on

#### Scenario: Two containers, one site

- **WHEN** a flow is in progress on one container and a request for the same domain and profile reaches another
  container
- **THEN** the response carries the existing flow's identifier, its intervention address and its window
- **AND** the response indicates the flow was joined
- **AND** no window, browser or monitor is created on the second container

#### Scenario: Two containers at the same moment

- **WHEN** two containers receive a request for the same domain and profile at the same moment and neither has a flow
  for it
- **THEN** exactly one flow is opened
- **AND** the other request joins it

#### Scenario: The same site under a different profile

- **WHEN** a request requires intervention for a domain that already has a flow, under a different profile
- **THEN** a separate flow is opened with its own window and its own session key
- **AND** it counts against the configured maximum

### Requirement: Every answer about a flow gives the NoVNC address of the owning container

Every answer about a flow SHALL give the NoVNC address of the container that owns its window, built when
`NOVNC_PUBLIC_URL` is set from that one shared base address and the host name of the owning container as
`<NOVNC_PUBLIC_URL>/novnc/<hostname>/vnc.html`, and never the address of the container that answers.

#### Scenario: A join on another container gives the owner's address

- **WHEN** two containers share the `NOVNC_PUBLIC_URL` `https://gateway.example`, a flow is in progress on the container with the host name `web-a`, and a request for the same domain and profile reaches the container with the host name `web-b`
- **THEN** the 428 the second container answers carries a `vnc_url` that starts with `https://gateway.example/novnc/web-a/vnc.html`
- **AND** the listing read through the second container gives the same `vnc_url` for that flow

### Requirement: Refusal happens only when the maximum is reached

The service SHALL refuse an intervention request with HTTP 409 and the busy code `novnc_busy` (an RFC 7807 problem body
on HTTP, the busy status object on the tool surface) only when every one of the configured maximum flows is in progress
on the container that received the request. No other condition SHALL produce that refusal.

#### Scenario: A duplicate is never refused

- **WHEN** a request requires intervention for a domain and profile that already has a flow in progress
- **THEN** it is not refused with the busy code, whatever the number of flows in progress

#### Scenario: A slot freed by a completed flow is reusable

- **WHEN** a flow ends and a further request requiring intervention arrives
- **THEN** it is given a flow rather than refused

### Requirement: The busy refusal carries a retry hint and the flows in progress

The refusal SHALL carry a retry hint, the number of flows in progress on that container, the configured maximum, and a
description of each of those flows in the same flow shape the listing uses.

#### Scenario: Refused at the maximum

- **WHEN** every one of the configured maximum flows is in progress and a further distinct site requires intervention
- **THEN** the response is HTTP 409 with the busy code
- **AND** it states how many flows are in progress and what the maximum is
- **AND** it carries a retry hint

#### Scenario: Busy refusal over HTTP is a problem body

- **WHEN** four flows are in progress under a configured maximum of four and a read under a fifth profile of the same site requires intervention over HTTP
- **THEN** the response is HTTP 409 with media type `application/problem+json`, `code` `novnc_busy`, `type` `https://ascend.ai/errors/novnc-busy` and a `traceId` of 32 lower case hex characters
- **AND** it carries a `Retry-After` header, `active_flows` 4, `max_concurrent_flows` 4 and four entries in `flows`

### Requirement: A flow's failure is contained within that flow

A flow that fails, is cancelled, times out, or loses its browser SHALL close its own browser, release its own slot and
record its own outcome, and SHALL NOT affect any other flow's window, browser, monitor, slot or stored session. A
session already captured SHALL remain stored regardless of what later happens to the flow that captured it. A flow's
teardown SHALL NOT remove any stored session.

#### Scenario: One flow raises while others are in progress

- **WHEN** one flow fails with an error while two others are in progress
- **THEN** the other two continue, keeping their windows, their slots and their monitors
- **AND** the failed flow's slot is released

#### Scenario: Teardown fails part way

- **WHEN** a flow's browser cannot be closed during teardown
- **THEN** its slot is still released
- **AND** its outcome is still recorded

#### Scenario: A capture survives a later failure

- **WHEN** a flow stores a captured session and then fails before it ends
- **THEN** the stored session remains present and unmodified

### Requirement: A flow that stops without releasing is reclaimed, window included

Each flow SHALL carry a lease running from its own start, of the intervention timeout plus a grace that a setting gives.
When a flow's lease expires, the service SHALL cancel that flow, which SHALL close its browser and remove its window
from the display, and SHALL free its slot.

#### Scenario: A wedged flow is reclaimed

- **WHEN** a flow stops making progress and never releases its slot, and its lease expires
- **THEN** that flow is cancelled, its browser closed and its slot freed
- **AND** no other flow is cancelled

### Requirement: Each container reclaims its own flows on an interval, within a bounded grace

Each container SHALL attempt reclamation of its own flows on an interval that a setting gives, so a dead flow is
reclaimed without a further request. Reclamation SHALL be bounded: a flow that does not finish within a cancellation
grace that a setting gives SHALL have its slot freed regardless, and the fact recorded.

#### Scenario: Reclamation without a new request

- **WHEN** a flow's lease expires and no further request arrives
- **THEN** the flow is still reclaimed within the sweep interval

#### Scenario: A browser that will not close

- **WHEN** a cancelled flow does not finish within the cancellation grace
- **THEN** its slot is freed regardless
- **AND** the unfinished teardown is recorded

### Requirement: The shared record of a flow expires with its lease

The shared record of a flow SHALL expire with its lease, so the flow of a container that stopped without a shutdown is
not joined after its lease ends.

#### Scenario: A container stops without a shutdown

- **WHEN** a container stops while it runs a flow and does not run its shutdown
- **THEN** after the flow's lease no request on any other container joins that flow
- **AND** a new request for that site and profile opens a new flow

### Requirement: An open window can be closed by its flow_id

The service SHALL close one open intervention flow on request, over REST as
`DELETE /api/v2/session/interventions/{flow_id}` and over MCP as the tool `session_cancel_intervention`, with the same
rate limit as the listing and the same `Host` header check as every MCP tool. The close SHALL save nothing from the
window, free its slot, and end the flow the way a timeout ends it, with the outcome `cancelled`.

#### Scenario: Close an open window

- **WHEN** a caller sends `DELETE /api/v2/session/interventions/{flow_id}` for an open flow of the container it reaches
- **THEN** the answer is `204` with no body, the browser is closed, and the listing no longer shows the flow and its
  slot is free before the answer
- **AND** nothing from that window is saved and the session status shows `last_window.outcome` `cancelled`

#### Scenario: Close over MCP

- **WHEN** a caller calls `session_cancel_intervention` with the `flow_id` of an open flow
- **THEN** the result is `{"status": "cancelled", "flow_id": "<flow_id>"}` and the flow is closed as over REST

#### Scenario: Close an unknown or finished flow

- **WHEN** a caller sends `DELETE /api/v2/session/interventions/{flow_id}` for a `flow_id` no open flow carries
- **THEN** the answer is `404` with an RFC 7807 problem body and code `flow_not_found`
- **AND** over MCP the tool error text starts with `flow_not_found: `

#### Scenario: Close a window of another container

- **WHEN** the close request reaches a container that does not own the flow
- **THEN** the answer is `204`, the flow's shared record is removed at once so no container lists or joins it
- **AND** the owner closes the window, saves nothing and frees its slot on its next poll

### Requirement: Shutdown ends every flow in progress

On shutdown a container SHALL cancel every flow in progress on it and wait, within a bounded time, for each to close
its browser and remove its shared record. It SHALL NOT abandon a browser process at shutdown and SHALL NOT touch the
flows of another container.

#### Scenario: Shutdown with flows in progress

- **WHEN** the service shuts down while flows are in progress
- **THEN** each flow is cancelled and its browser closed
- **AND** the shutdown completes within the bounded time even if a teardown does not finish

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
