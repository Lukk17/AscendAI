# AscendMemory

A persistent semantic memory service for the AscendAI ecosystem. It uses `mem0ai` for long-term memory storage and
retrieval, exposed as both a REST API and an MCP (Model Context Protocol) server on the same port.

---

### Table of Contents

- [API Documentation](#api-documentation)
- [Agent Skill](#agent-skill)
- [Prerequisites](#prerequisites)
- [Configuration](#configuration)
- [Running the Service](#running-the-service)
- [Making API Requests](#making-api-requests)
- [MCP Server Mode](#mcp-server-mode)
- [Troubleshooting](#troubleshooting)
- [Dependencies](#dependencies)
- [Docs map](#docs-map)

---

### API Documentation

The REST API is self-documenting. While the server is running:

- **Swagger UI**: [http://localhost:7020/docs](http://localhost:7020/docs)
- **Redoc**: [http://localhost:7020/redoc](http://localhost:7020/redoc)

---

### Agent Skill

A drop-in skill ships at [skills/ascend-memory/SKILL.md](skills/ascend-memory/SKILL.md). Copy
[skills/ascend-memory/](skills/ascend-memory/) into your agent's skills folder (`.claude/skills/`, `.agents/skills/`,
`.opencode/skills/`, etc.) and the agent will pick it up automatically.

The skill teaches the agent when to search memory before answering, when to insert new memories, how to scope every
call by `user_id`, and when destructive operations like `/wipe` are appropriate. Base URL is left out (varies per
environment); the agent runtime is expected to provide it.

When you change endpoint shapes here, update the SKILL.md so downstream agents stay accurate.

---

### Prerequisites

- **Python 3.11**
- **Qdrant** running on `6333` (local or managed)
- **OpenAI API key** (only when invoking `provider=openai`, for embedding generation by `mem0`)

---

### Configuration

Settings live in [src/config/config.py](src/config/config.py) (pydantic-settings, reads `.env` automatically). Each
embedding provider has its own base URL and API key, so a single deployment can serve `provider=lmstudio`,
`provider=openai`, and `provider=gemini` side by side. Missing API keys only fail when the matching provider is
actually invoked.

The full env-var matrix (service, embedding providers, Qdrant) plus the provider-to-collection mapping table lives in
[docs/CONFIGURATION.md](docs/CONFIGURATION.md). Read it before deploying or onboarding a new provider key.

`REDIS_URL` (default `redis://127.0.0.1:6379/0`, `redis://host.docker.internal:6379/0` in `compose.yaml`) holds the
shared rate limit windows, one budget per caller under the key prefix `ascend-memory`. `compose.yaml` hands it over as a
secret file, which the service reads through `REDIS_URL_FILE`.

---

### Running the Service

#### As a standard Python app

**1. Create a virtual environment.**

Bash:

```bash
python3 -m venv .venv
```

PowerShell:

```powershell
python -m venv .venv
```

**2. Activate it.**

Bash:

```bash
source .venv/bin/activate
```

PowerShell:

```powershell
.\.venv\Scripts\activate
```

**3. Install dependencies.** The `-e` flag installs in editable mode so source edits show up without reinstall.
Install the shared library first so pip never asks an index for it, then the service.

```bash
pip install -e "../../libs/ascend-python-common[dev]"
```

```bash
pip install -e ".[dev]"
```

**4. Run the server.** With no env vars set, [src/config/config.py](src/config/config.py) already defaults to
`provider=lmstudio` against a local LM Studio instance at `http://localhost:1234/v1`.

Bash:

```bash
python src/main.py
```

PowerShell:

```powershell
python src/main.py
```

To route to OpenAI instead, export `OPENAI_API_KEY` and pass `provider=openai` per request (or set
`MEM0_DEFAULT_PROVIDER=openai` to make it the default). `OPENAI_BASE_URL` already defaults to the real OpenAI
endpoint and only needs overriding for a custom OpenAI-compatible gateway, not for LM Studio, which has its own
`LMSTUDIO_BASE_URL`.

Bash:

```bash
export OPENAI_API_KEY="sk-..."
```

```bash
python src/main.py
```

PowerShell:

```powershell
$env:OPENAI_API_KEY="sk-..."
```

```powershell
python src/main.py
```

**5. Run the tests.** The suite enforces 100 percent branch coverage and fails below it. It calls the venv's
interpreter by path, so it works whether or not the venv is activated.

Bash:

```bash
.venv/bin/python -m pytest --cov=src --cov-branch --cov-report=term-missing --cov-fail-under=100
```

PowerShell:

```powershell
.venv\Scripts\python.exe -m pytest --cov=src --cov-branch --cov-report=term-missing --cov-fail-under=100
```

#### With Docker (recommended)

The service is wired into the main `compose.yaml` at the repo root as `ascend-memory`. Run every compose command
against the main file (no `-f` flag); the scrapper file is included transitively.

Start (or rebuild) just this service from the repo root:

```bash
docker compose up -d --build ascend-memory
```

Tail the logs:

```bash
docker logs --tail 80 -f ascend-memory
```

Force a clean recreate after a Dockerfile or env-var change:

```bash
docker compose up -d --build --force-recreate ascend-memory
```

Standalone build, when iterating outside compose:

```bash
docker build -t ascend-memory:latest .
```

Standalone run, when iterating outside compose:

```bash
docker run -d --name ascend-memory --add-host=host.docker.internal:host-gateway -p 7020:7020 -e LMSTUDIO_BASE_URL="http://host.docker.internal:1234/v1" ascend-memory:latest
```

**Tag and push to a registry (optional).**

Bash:

```bash
docker tag ascend-ai-ascend-memory:latest lukk17/ascend-ai-ascend-memory:v0.0.1
```

```bash
docker push lukk17/ascend-ai-ascend-memory:v0.0.1
```

```bash
docker tag ascend-ai-ascend-memory:latest lukk17/ascend-ai-ascend-memory:latest
```

```bash
docker push lukk17/ascend-ai-ascend-memory:latest
```

PowerShell:

```powershell
docker tag ascend-ai-ascend-memory:latest lukk17/ascend-ai-ascend-memory:v0.0.1
```

```powershell
docker push lukk17/ascend-ai-ascend-memory:v0.0.1
```

```powershell
docker tag ascend-ai-ascend-memory:latest lukk17/ascend-ai-ascend-memory:latest
```

```powershell
docker push lukk17/ascend-ai-ascend-memory:latest
```

---

### Making API Requests

#### 1. Insert memory

Inserts a new memory, or infers one from chat messages when `MEM0_INFER_MEMORY=true`.

**Endpoint:** `POST /api/v1/memory/insert`

Bash:

```bash
curl -X POST "http://localhost:7020/api/v1/memory/insert" -H "Content-Type: application/json" -d '{"user_id":"testUser1","text":"The user prefers dark mode in all applications.","provider":"lmstudio","metadata":{"category":"preferences"}}'
```

PowerShell:

```powershell
Invoke-RestMethod -Uri http://localhost:7020/api/v1/memory/insert -Method Post -ContentType "application/json" -Body '{"user_id":"testUser1","text":"The user prefers dark mode in all applications.","provider":"lmstudio","metadata":{"category":"preferences"}}'
```

The `provider` field is optional. Omitting it uses the `MEM0_DEFAULT_PROVIDER` setting.

#### 2. Search memory

Retrieve relevant memories based on a semantic query.

**Endpoint:** `GET /api/v1/memory/search`

Bash:

```bash
curl "http://localhost:7020/api/v1/memory/search?user_id=testUser1&query=dark%20mode&provider=lmstudio"
```

PowerShell:

```powershell
Invoke-RestMethod -Uri "http://localhost:7020/api/v1/memory/search?user_id=testUser1&query=dark%20mode&provider=lmstudio"
```

The `provider` query param is optional.

#### 3. Delete memory

Delete a specific memory by its ID.

**Endpoint:** `DELETE /api/v1/memory`

Bash:

```bash
curl -X DELETE "http://localhost:7020/api/v1/memory?memory_id=abc-123-def"
```

PowerShell:

```powershell
Invoke-RestMethod -Uri "http://localhost:7020/api/v1/memory?memory_id=abc-123-def" -Method Delete
```

#### 4. Wipe user memory

Delete ALL memories for a specific user. Without `provider` the wipe visits every Qdrant collection that a provider
with an API key reaches. When a collection cannot be reached the call answers `503` with code
`dependency_unavailable` and a detail naming each such collection, and the other collections stay wiped. Any other
failure answers `500` `internal`. The MCP tool `memory_wipe` answers the same way.

**Endpoint:** `POST /api/v1/memory/wipe`

Bash:

```bash
curl -X POST "http://localhost:7020/api/v1/memory/wipe?user_id=testUser1"
```

PowerShell:

```powershell
Invoke-RestMethod -Uri "http://localhost:7020/api/v1/memory/wipe?user_id=testUser1" -Method Post
```

---

### MCP Server Mode

The service exposes an MCP server at `/mcp` (mounted via HTTP Streamable). The FastMCP server name is
`ascend-memory`.

#### Tool configuration (e.g. for Claude Desktop)

```json
{
  "mcpServers": {
    "ascend-memory": {
      "type": "sse",
      "url": "http://localhost:7020/mcp"
    }
  }
}
```

#### HTTP Streamable requirements

When invoking the MCP endpoints manually (e.g. via the Bruno collection at [docs/api/request/AscendAI/mcp/memory/](../../docs/api/request/AscendAI/mcp/memory/) or curl):

1. **Endpoints.** The standard `http_app` exposes `/sse` (for connection) and `/messages` (for requests).
   Configuration may expose `/mcp` handling both.
2. **Headers.** You MUST include `Accept: application/json, text/event-stream` in `POST` requests to satisfy the
   server's content negotiation.

#### Available tools

- `memory_insert(user_id, text, provider?, metadata?)`. Add a memory. `provider` selects the embedding provider and
  collection (default: `MEM0_DEFAULT_PROVIDER`).
- `memory_search(user_id, query, limit?, provider?)`. Search memories.
- `memory_delete(memory_id, provider?)`. Delete a specific memory.
- `memory_wipe(user_id, provider?)`. Wipe all user memories.

#### Testing MCP

Example MCP requests live in the Bruno collection. Change to the collection root:

```bash
cd docs/api/request/AscendAI
```

Run a request:

```bash
bru run "memory/testing/insert-reykjavik.yml" --env ascend-local
```

---

### Observability

The service exposes three diagnostic endpoints plus per-operation Prometheus metrics:

- `GET /health` - liveness probe. Always returns `200 {"status": "ok", "service": "ascend-memory", "version":
  ...}` once uvicorn has bound, regardless of upstream state. Targeted by the Docker `HEALTHCHECK` and the
  `docker-compose` healthcheck. Kubernetes liveness probes should hit this.
- `GET /ready` - readiness probe. Probes Qdrant `/healthz`, the default embedding API `/models`, and constructs the
  mem0 client. Returns `200 {"status": "ready", "service": "ascend-memory", "version": ..., "checks": {...}}` when
  every probe is ok or skipped, otherwise `503 {"status": "not-ready", ...}` with the same shape. Per-probe budget
  is 3 s and probes run at once. Kubernetes readiness probes and load-balancer health checks should hit this.
- `GET /health/legacy` - combined liveness+readiness shape kept for callers still on the pre-split contract. Returns
  503 during warmup, 200 after. Scheduled for removal once all callers migrate.
- `GET /metrics` - Prometheus payload. Four counters (`memory_{insert,search,delete,wipe}_total`) labelled by
  `provider` and `outcome`, plus four histograms (`memory_*_duration_seconds`) labelled by `provider`.

Every request echoes (or generates) an `X-Request-ID` header. The same value is injected into every log line for that
request, so logs can be filtered on a single request in Loki without extra plumbing. Log lines start with
`[ascend-memory]` and honour `LOG_LEVEL`; `LOG_FORMAT` selects `json` (containers) or `color` (local runs).

### Error contract

All errors use [RFC 7807](https://www.rfc-editor.org/rfc/rfc7807) problem documents with `Content-Type:
application/problem+json`.

- `400` - validation failure (`ValueError` raised in the request lifecycle, or a request the router cannot
  validate). Body includes `code: "validation"`, `detail` with the human-readable failure reason (authored by the
  service, safe to surface), and an `errors` array sorted by `field` (each entry has `field` and `message`).
- `404` - unknown path (`code: "not_found"`). `405` - wrong method (`code: "method_not_allowed"`, with an `Allow`
  header).
- `503` - Qdrant or the embedding API of the provider cannot be reached (`code: "dependency_unavailable"`). `detail`
  names the dependency and the reason, such as `Qdrant is unavailable: ConnectError: [Errno 111] Connection refused`.
  The service logs one WARNING line with the same text and no traceback.
- `500` - unhandled exception (`code: "internal"`). Body carries a fixed generic detail to prevent leaking upstream
  stack traces or DSNs. Full diagnostics live in the service logs, correlated by `X-Request-ID` and `traceId`.

Every body also carries `type`, `title`, `status`, `instance`, and `traceId` (32 lower case hex characters).

MCP refusals are tool errors instead of HTTP status codes (MCP tool results are JSON). The error text starts with
the registry code: `validation: ...` for refused input, `dependency_unavailable: ...` when Qdrant or the embedding
API cannot be reached, `internal: ...` for unexpected failures.

### Startup readiness banner

On startup, [src/config/startup_banner.py](src/config/startup_banner.py) passes the art text, content lines, and
probe results into the `ascend-python-common` banner frame, which emits a single multi-line INFO log entry with an
ANSI Shadow `ASCEND MEMORY` banner, access URLs, the active embedding provider, a 2 s Qdrant probe, and the list of
observability and REST endpoints. Shared convention with every other long-running service in the repo. See
[.agents/skills/coding-standards/SKILL.md](../../.agents/skills/coding-standards/SKILL.md).

---

### Troubleshooting

- **406 Not Acceptable.** Missing proper `Accept` header. Send specific Accept types instead of `*/*`.
- **No models loaded (LM Studio).** Ensure `MEM0_LLM_MODEL` matches the exact ID of the model loaded in your LM
  Studio instance.
- **PermissionError (Qdrant).** Ensure you're connecting to an external Qdrant instance (localhost or Docker)
  and not trying to initialise an embedded one (default behaviour overridden in
  [src/service/memory_client.py](src/service/memory_client.py)).

#### Reinstalling Python dependencies

Terminal in your activated virtual environment. Lists installed packages, uninstalls them, removes the list, then
reinstalls.

Bash:

```bash
python -m pip freeze > uninstall.txt
```

```bash
python -m pip uninstall -y -r uninstall.txt
```

```bash
rm uninstall.txt
```

```bash
python -m pip install -e ".[dev]"
```

PowerShell:

```powershell
python -m pip freeze > uninstall.txt
```

```powershell
python -m pip uninstall -y -r uninstall.txt
```

```powershell
Remove-Item uninstall.txt
```

```powershell
python -m pip install -e .[dev]
```

---

### Dependencies

Dependency management lives in [pyproject.toml](pyproject.toml). Add a new dependency there, then reinstall with
`python -m pip install -e ".[dev]"`.

---

### Docs map

| File                                                                       | What's in it                                                        |
| :------------------------------------------------------------------------- | :------------------------------------------------------------------ |
| [AGENTS.md](AGENTS.md)                                                     | Module-level instructions for AI coding agents.                     |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md)                             | Full env-var matrix, embedding-provider routing, Qdrant collections.|
| [src/config/config.py](src/config/config.py)                               | Settings, provider routing, defaults.                               |
| [src/service/memory_client.py](src/service/memory_client.py)               | mem0 client wiring, per-provider routing.                           |
| [src/api/rest/rest_endpoints.py](src/api/rest/rest_endpoints.py)           | REST endpoints under `/api/v1/memory/*`.                            |
| [src/api/readiness.py](src/api/readiness.py)                               | `/ready` probe - Qdrant, embedding-API, mem0 client construction.   |
| [src/api/mcp/mcp_server.py](src/api/mcp/mcp_server.py)                     | FastMCP tool definitions.                                           |
| [src/api/exception_handlers.py](src/api/exception_handlers.py)             | Service error registry (`ValueError` to `validation`, an unreachable dependency to `dependency_unavailable`, `internal` for the rest); handlers come from the library.|
| [src/api/mcp/mcp_server.py](src/api/mcp/mcp_server.py)                     | FastMCP tools; refusals are `ToolError("<code>: <detail>")` via the registry. |
| [src/observability/metrics.py](src/observability/metrics.py)               | Prometheus counters and histograms exposed at `/metrics`.           |
| [docs/architecture/decisions/](docs/architecture/decisions/)               | ADRs 1-6 (mem0ai, Qdrant, user_id scope, MCP↔REST, observability, mem0 2.x upgrade). |
| [docs/api/request/AscendAI/memory/](../../docs/api/request/AscendAI/memory/) and [docs/api/request/AscendAI/mcp/memory/](../../docs/api/request/AscendAI/mcp/memory/) | Example REST + MCP requests in the Bruno collection.         |
| [skills/ascend-memory/SKILL.md](skills/ascend-memory/SKILL.md)             | Drop-in agent skill for downstream agents.                          |
| [../../README.md](../../README.md)                                               | Monorepo overview, architecture, ports.                             |
| [../../docs/architecture/README.md](../../docs/architecture/README.md)           | Monorepo architecture, ADRs.                                        |
