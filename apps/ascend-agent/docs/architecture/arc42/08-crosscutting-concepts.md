# 8. Crosscutting Concepts

---

### Multi-provider AI

The `ChatModelResolver` initialises a `Map<String, ChatModel>` at startup from `app.ai.providers` configuration. Each
enabled provider produces either an `OpenAiChatModel` (for OpenAI-compatible endpoints like Gemini) or an
`AnthropicChatModel` (for LM Studio, Anthropic, MiniMax). Provider selection is per request via the `provider` query
parameter, with a configurable default fallback. The `model` parameter optionally overrides the provider's default
model at runtime.

Each provider also configures a `default-embedding` flag to automatically fall back to a stable vector translation
model (e.g. mapping MiniMax embeddings natively through OpenAI) if the client omits an explicit embedding provider.

Providers using `type: anthropic` may return multi-block responses where the first block contains internal
chain-of-thought reasoning. The `ChatResponseContentResolver` resolves the last non-blank `Generation` text from any
`ChatResponse`, transparently handling both single-generation and multi-generation (thinking model) responses.

---

### Model Context Protocol (MCP)

MCP services expose tools via Streamable HTTP endpoints. The ascend-ai-agent discovers available tools at startup and
attaches them to every `ChatClient` instance. When an LLM decides to use a tool, Spring AI transparently routes the
call to the appropriate MCP service.

Currently registered MCP services:

- **ascend-audio-scribe.** Audio transcription.
- **ascend-weather-mcp.** Current weather data.
- **ascend-web-hunter.** Web search via SearXNG.

#### Startup tolerance

The agent sets `spring.ai.mcp.client.initialized=false` so Spring AI's `McpClientAutoConfiguration` builds each
`McpSyncClient` without calling `.initialize()`. The `McpClientStartupInitializer` component listens for
`ApplicationReadyEvent` and performs the initialisation loop itself - calling `client.initialize()` on each client
with a per-client timeout (default `5s`, configurable via `app.mcp.startup.init-timeout`).

If a client fails to initialise (connection refused, timeout, or any other error), it is recorded as `FAILED` in the
`McpClientStatusRegistry`. Name resolution, URL resolution, and the handshake all sit inside the per-client
try/catch, so nothing escapes the `ApplicationReadyEvent` listener and fails the application start. A `FAILED`
client's error detail is logged at `DEBUG` only; the operator-visible readiness banner shows `[FAILED]` next to the
connection URL.

The `FilteredToolCallbackProvider` wraps the full client list. At `getToolCallbacks()` call time it builds a
`SyncMcpToolCallbackProvider` over only the `CONNECTED` clients, so the LLM never receives a tool definition that
routes to a `FAILED` client. `spring.ai.mcp.client.toolcallback.enabled` is `false`, which keeps Spring AI's own
unfiltered provider out of the context entirely, so the filter cannot be bypassed by an injection point that
collects `List<ToolCallbackProvider>`.

A client whose MCP session has gone stale since boot surfaces as a runtime exception from `listTools()`. The
provider reconnects it once and retries discovery, serialised per client so two concurrent prompts cannot drive
`initialize()` on the same client at the same time. A client that still fails after that is demoted to `FAILED` in
the registry, so it drops out of the connected set instead of costing every later request a failed discovery.

`McpReconnectScheduler` retries every `FAILED` client, whether it failed at boot or was demoted later, once every
`app.mcp.reconnect.interval` (default `60s`) on Spring Boot's task scheduler. It uses the same timed handshake and the
same per-client gate as the stale-session reconnect (`McpClientHandshake`), so the two never initialise one client at
the same time. A success records the client `CONNECTED`, which changes the connected set, so the next prompt is offered
its tools. A failure leaves it `FAILED` and logs at `DEBUG` only. See the 2026-12-07 amendment of ADR-008.

The readiness banner shows one line per configured MCP server under `MCP servers:`, with `[Connected]` or `[FAILED]`
status markers and an `Aggregate: N/M connected` summary line. This replaces the previous `MCP tools:` single-line
summary.

---

### RAG (Retrieval-Augmented Generation)

Documents uploaded to the S3-compatible object store are processed through an ingestion pipeline. The Unstructured API parses the document, a
token splitter chunks it, and embeddings are stored in Qdrant. At prompt time, `RagService` performs a cosine
similarity search and injects the top-k relevant fragments into the system prompt.

---

### Semantic memory

`SemanticMemoryClient` calls AscendMemory's REST API to store and retrieve user-specific context. This enriches the
system prompt with long-term user preferences and interaction patterns. AscendMemory uses Qdrant for its own vector
storage.

> **Prerequisite.** `ascend-memory` requires LM Studio running locally on port `1234` (serving
> `text-embedding-nomic-embed-text-v2-moe`) to generate vector embeddings. If LM Studio is unavailable, memory
> operations fail with a 500 Internal Server Error.

To ensure deterministic extraction without latency penalties, the ascend-ai-agent employs an asynchronous
`SemanticMemoryExtractor` pattern. Following a successful `ChatExecutor` prompt, a Virtual Thread triggers a secondary
LLM request using a low-cost, high-speed model (e.g. `gemini-flash-lite-latest` or `claude-3-5-haiku-20241022`)
configured per provider. This explicitly extracts identity and preference facts from the user's input, bypassing
unpredictable MCP tool calls, and POSTs the JSON payload to AscendMemory for storage. The extractor uses
`ChatResponseContentResolver` to correctly handle thinking-model responses during fact extraction.

---

### Chat history

`ChatHistoryService` maintains conversational context using a dual-store approach.

- **Redis.** Fast cache with configurable max size (5 turns) using a sliding window to align with industry-standard
  context windows and prevent token flooding.
- **PostgreSQL.** Persistent store via Spring Integration JDBC metadata.

---

### Error handling

Global exception handlers return structured error responses. The `ChatExecutor` throws `AiGenerationException` for
null responses. The `ChatModelResolver` throws `IllegalArgumentException` for unknown or disabled providers with a
descriptive message listing available providers.
