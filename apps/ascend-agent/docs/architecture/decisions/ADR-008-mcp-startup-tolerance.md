# ADR-008: MCP Startup Tolerance

**Status:** Accepted

**Date:** 2026-06-15

**OpenSpec change:** `openspec/changes/add-mcp-startup-tolerance`

---

## Context

ascend-ai-agent configures three MCP servers (ascend-audio-scribe, ascend-weather-mcp, ascend-web-hunter) via
`spring.ai.mcp.client.streamable-http.connections`. Spring AI 1.1.5's `McpClientAutoConfiguration` calls
`McpSyncClient.initialize()` on every configured client during context refresh. If any server is unreachable at
startup, the entire Spring context fails to refresh, taking the whole API gateway offline for a peripheral
dependency.

Spring AI's own MCP Security documentation calls out this initialise-at-startup behaviour as a "known limitation
requiring workarounds for user-based authentication." No `failure-tolerance` flag exists in either 1.1.x or 2.0.x.

## Decision

Use Spring AI's built-in `spring.ai.mcp.client.initialized=false` deferral flag combined with a small
`McpClientStartupInitializer` component that performs the initialisation loop after the context refreshes.

This was chosen over the alternative of replacing the `mcpSyncClients` bean entirely with a custom implementation
that wraps `McpClientAutoConfiguration`'s transport-building internals. Replacing the bean would require reproducing
Spring AI's internal `McpClient.sync(transport).build()` logic including `WebClientStreamableHttpTransport`
construction, per-connection request timeout, name/version metadata, sampling and roots config, and
`WebClient.Builder` propagation. That approach binds the project to Spring AI's exact 1.1.5 class layout and makes
future minor-version upgrades risky.

## Tool callback filtering

`SyncMcpToolCallbackProvider.getToolCallbacks()` calls `mcpClient.listTools()` on all injected clients. Uninitialised
clients throw `IllegalStateException` when `listTools()` is called. The `FilteredToolCallbackProvider` component
(`@Primary`) holds the full `List<McpSyncClient>` and the `McpClientStatusRegistry`. At `getToolCallbacks()` time it
builds a fresh `SyncMcpToolCallbackProvider` over only the `CONNECTED` clients.

`@Primary` alone is not enough. It governs single-value injection, so a `List<ToolCallbackProvider>` injection point
would still collect Spring AI's own `mcpToolCallbacks` bean and see every client's tools, filtered or not. The
project therefore sets `spring.ai.mcp.client.toolcallback.enabled=false`, which switches off
`McpToolCallbackAutoConfiguration` entirely and leaves `FilteredToolCallbackProvider` as the only
`ToolCallbackProvider` bean in the context. `McpStartupToleranceIT` asserts that bean set, so a later re-enable is
caught by a failing test rather than by a silently unfiltered tool list.

`FallbackToolCallbackProvider` supplies an empty provider when `spring.ai.mcp.client.enabled=false`. Its condition
mirrors `FilteredToolCallbackProvider`'s rather than using `@ConditionalOnMissingBean`, because bean-level
`@ConditionalOnMissingBean` is only order-guaranteed inside auto-configuration, not inside a plain
`@Configuration` class.

## Stale sessions after startup

The registry records boot-time state, and an MCP server can die afterwards. A stale session surfaces as a runtime
exception from `listTools()`, so the provider reconnects the client once and retries discovery. That reconnect is
serialised per client behind a lock plus a generation counter, so two concurrent prompts cannot both drive
`initialize()` on the same client, and the second one skips the handshake the first already completed. A client that
still fails after the retry is demoted to `FAILED` in the registry, which drops it out of the connected set so later
requests stop paying for a dead server.

This client-list filter approach avoids a fragile callback-to-client reverse lookup. The Spring AI 1.1.5
`SyncMcpToolCallback` class does not expose its owning client publicly; any reverse lookup would require reflection
or reliance on the tool-name format, both of which are brittle across Spring AI versions.

The `McpSyncClient.getClientInfo()` method returns `McpSchema.Implementation`, whose `title()` field contains the
bare connection name as set by `McpClientAutoConfiguration.connectedClientName()`. The connection name is
`"<spring.ai.mcp.client.name> - <connectionKey>"` as the `name()` field and the bare `<connectionKey>` as
`title()`. `McpConnectionNames.resolve(...)` encapsulates that lookup, falling back to `name()` and then to an
identity-based placeholder, and both `FilteredToolCallbackProvider` and `McpClientStartupInitializer` call it. The
resolved name is the key against `McpStreamableHttpClientProperties.getConnections()`, and
`McpStartupToleranceIT` asserts the names and URLs the registry ends up holding against real Spring AI wiring rather
than against a hand-built `Implementation`.

## Per-client init timeout

The MCP handshake is a single JSON-RPC `initialize` round-trip. The per-client init timeout defaults to `5s`
(configurable via `app.mcp.startup.init-timeout`). This is longer than the 2-second general dependency-probe
timeout defined in `coding-standards` because the MCP handshake is heavier than a TCP connect probe. The
`request-timeout: 300s` value remains unchanged for tool calls (some MCP tools do long-running work like
transcription).

## Consequences

- The Spring context refreshes successfully regardless of MCP server availability at boot time.
- The readiness banner changes from a single `MCP tools:` line to a multi-line `MCP servers:` section. Log-parsing
  tooling that expected the old format needs updating.
- An MCP server that is unreachable at startup requires an agent restart to become available; there is no automatic
  retry (deferred to a future change). Superseded by the 2026-12-07 amendment below.
- Operators can raise `app.mcp.startup.init-timeout` if a healthy server triggers a false-negative due to cold-start
  latency.
- `McpClientStatus` carries `CONNECTED` and `FAILED` only. A `DISABLED` state was considered and dropped: when
  `spring.ai.mcp.client.enabled=false` no client bean and no initialiser exist, so nothing could ever record it.

## Amendment (2026-12-07): a failed server is retried in the background

The live run of 2026-12-03 started ascend-agent before ascend-web-hunter. The agent connected two of its three MCP
servers and had no web search until it was restarted, because a client recorded `FAILED` was never tried again.

### Decision

`McpReconnectScheduler` retries every client the registry holds as `FAILED`, once every `app.mcp.reconnect.interval`
(default `60s`, environment variable `APP_MCP_RECONNECT_INTERVAL`, bound by the record `McpReconnectProperties`). This
follows design D19 of the open change `add-deployment-modules`, decided by the owner on 2026-10-08.

- The retry runs on Spring Boot's auto-configured `TaskScheduler`. `SchedulingConfig` switches on `@EnableScheduling`
  once, and the agent creates no scheduler of its own. D19 describes the retry as a `@Scheduled` method. It is
  registered through `SchedulingConfigurer` instead, as a fixed-delay task on that same scheduler, so the interval is
  read from the `McpReconnectProperties` record and not from a second placeholder in an annotation. A fixed delay means
  a run never starts while the previous one still runs. The first run starts one interval after the context starts.
- `spring.task.scheduling.pool.size` is `2`. Spring Integration's S3 inbound poller runs on the same scheduler every
  second, and a retry against a stalled server holds its thread for up to the init timeout per client. With one thread
  the poller would wait behind the retry.
- A client is contacted only while its registry entry is `FAILED`. A client with no entry and a `CONNECTED` client are
  never contacted.
- Each attempt is the same `initialize()` handshake, bounded by `app.mcp.startup.init-timeout`, behind the same
  per-client gate the stale-session reconnect uses. `McpClientHandshake` owns that gate and the timed handshake, and
  `McpClientStartupInitializer`, `FilteredToolCallbackProvider` and `McpReconnectScheduler` all call it, so a retry and
  a stale-session reconnect of one client never run at the same time.
- Success records the client `CONNECTED` and writes one INFO line that names it. The connected set changes, so the
  tool listing cache of ADR-010 lists again on the next prompt and the server's tools are offered. Failure leaves the
  client `FAILED` and writes one DEBUG line, so a server that stays down adds no WARN line per retry. Every attempt sits
  in its own try and catch, and no chat request waits for a retry.
- The same retry brings back a client that `FilteredToolCallbackProvider` demoted to `FAILED` after a stale session.

Spring AI 1.1.5 has no option for this. `McpClientCommonProperties` holds only the `initialized` flag, and
`McpClientAutoConfiguration` initialises a client once, so the retry stays in the agent. The MCP Java SDK 0.17.0 that
Spring AI 1.1.5 uses clears a failed initialisation, so a later `initialize()` on the same client object starts a new
handshake.

### Alternative considered

Connecting a failed client on the first chat request that lists tools. Rejected, because that request would wait up to
the init timeout for a server that is still down.

### Consequences

- A server that comes up after the agent is connected within one interval, with no agent restart.
- A server that comes up is unused for up to one interval. Lower `app.mcp.reconnect.interval` to shorten that.
- While a server is down the agent makes one handshake attempt to it per interval.
