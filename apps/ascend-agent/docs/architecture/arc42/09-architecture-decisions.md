# 9. Architecture Decisions

All significant architecture decisions are documented as Architecture Decision Records (ADRs).

| ADR                                                                                    | Decision                                                                          | Status   |
| :------------------------------------------------------------------------------------- | :-------------------------------------------------------------------------------- | :------- |
| [ADR-001](../decisions/ADR-001-multi-provider-ai.md)                                   | Per-request AI provider selection via `ChatModelResolver`.                        | Accepted |
| [ADR-002](../decisions/ADR-002-openai-compatible-gemini-minimax.md)                    | OpenAI-compatible endpoints for Gemini and MiniMax.                               | Accepted |
| [ADR-003](../decisions/ADR-003-semantic-memory-rest-over-mcp.md)                       | Direct REST for AscendMemory instead of MCP.                                      | Accepted |
| [ADR-004](../decisions/ADR-004-mcp-for-tool-integration.md)                            | Spring AI MCP client for tool discovery and invocation.                           | Accepted |
| [ADR-005](../decisions/ADR-005-thinking-model-response-resolution.md)                  | `ChatResponseContentResolver` for thinking-model multi-block responses.           | Accepted |
| [ADR-006](../decisions/ADR-006-multi-provider-semantic-memory-routing.md)              | Multi-provider semantic memory routing.                                           | Accepted |
| [ADR-007](../decisions/ADR-007-ingestion-auto-default-off.md)                          | Ingestion auto-poller off by default.                                             | Accepted |
| [ADR-008](../decisions/ADR-008-mcp-startup-tolerance.md)                              | MCP startup tolerance via `initialized=false` flag and deferred init loop, failed servers retried in the background. | Accepted |
| [ADR-009](../decisions/ADR-009-docling-bounded-retry-fanout-cap.md)                   | Docling conversion: bounded retry on connection failures, fan-out capped at 4.     | Accepted |
| [ADR-010](../decisions/ADR-010-mcp-tool-listing-cache.md)                             | MCP tool listing cached per connected-server set, 60 s expiry, notification invalidation. | Accepted |
