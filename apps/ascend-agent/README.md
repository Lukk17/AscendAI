# ascend-ai-agent

The central hub of the AscendAI platform. A Spring Boot REST API that connects user prompts to a Large Language
Model, extends the LLM with external tools via the Model Context Protocol (MCP), runs a retrieval-gated RAG pipeline
backed by Qdrant, and integrates with the dedicated [ascend-memory](../ascend-memory/) service for long-term semantic
memory.

---

### Table of Contents

- [Architecture Overview](#architecture-overview)
- [Operational Workflow](#operational-workflow)
- [Multi-Provider AI & Model Selection](#multi-provider-ai--model-selection)
- [Prerequisites](#prerequisites)
- [RAG Pipeline & Document Ingestion](#rag-pipeline--document-ingestion)
- [How to Run and Test](#how-to-run-and-test)
- [Configuration](#configuration)
- [Docs map](#docs-map)

---

### Architecture Overview

The agent manages the flow of information between the user, the LLM, persistent storage, and external tools.

```mermaid
flowchart TD
    User["User"] -- "POST /api/v1/ai/prompt" --> AscendAiAgent["ascend-agent"]

    subgraph Core ["Core Orchestration"]
        AscendAiAgent -- "1. Context Retrieval" --> Redis["Redis (Active Memory)"]
        AscendAiAgent -- "2. History Lookup" --> Postgres["PostgreSQL (Long-term)"]
        AscendAiAgent -- "3. Soft-RAG (Thresholded)" --> Qdrant["Qdrant (RAG)"]
        AscendAiAgent -- "4. Memory Search & Insert" --> AscendMemory["ascend-memory"]
    end

    subgraph Providers ["AI Providers (per-request selection)"]
        AscendAiAgent -- "ChatModelResolver" --> ProviderRouter{"provider param"}
        ProviderRouter --> LMStudio["LM Studio (default)"]
        ProviderRouter --> OpenAI["OpenAI"]
        ProviderRouter --> Gemini["Gemini"]
        ProviderRouter --> Anthropic["Anthropic"]
        ProviderRouter --> MiniMax["MiniMax"]
    end

    subgraph MCP ["Model Context Protocol (MCP)"]
        AscendAiAgent -- "Tool Discovery & Calls" --> ExtTools["External Tools"]
        ExtTools --> Weather["ascend-weather-mcp"]
        ExtTools --> Audio["ascend-audio-scribe MCP"]
        ExtTools --> WebHunter["ascend-web-hunter MCP"]
        WebHunter --> Searxng["SearXNG"]
    end

    subgraph Ingestion ["Ingestion Pipeline"]
        ObjectStore["Object Store (S3)"] -- "Syncs Files" --> AscendAiAgent
        AscendAiAgent -- "Route: /obsidian" --> MarkdownParser["CommonMark Parser"]
        AscendAiAgent -- "Route: /documents" --> UnstructuredAPI["Unstructured API"]
        MarkdownParser -- "Chunks & Embeds" --> Qdrant
        UnstructuredAPI -- "Chunks & Embeds" --> Qdrant
    end
```

Full arc42 documentation, ADRs, and C4 diagrams live in [docs/architecture/](docs/architecture/). Entry point:
[arc42/01-introduction-and-goals.md](docs/architecture/arc42/01-introduction-and-goals.md).

#### Core components

1. **Redis.** High-performance caching and "Active Memory". Stores short-term conversation context, user
   instructions, and cached embedding results to reduce latency.
2. **PostgreSQL.** Persistent storage. Archival of chat history and structured user metadata (preferences, profile
   data).
3. **Qdrant.** Vector database for RAG. Stores semantic embeddings of ingested documents (Markdown, PDF, etc.) for
   similarity search.
4. **ascend-memory.** Semantic memory service separate from chat history. The agent retrieves user-scoped facts over
   REST to inject as optional context before generation. Afterward, a background Virtual Thread asynchronously
   extracts new facts from the conversation and `POST`s them back for long-term semantic storage. Provider routing:
   the agent forwards the active `embeddingProvider` to ascend-memory. Each provider maps to a dedicated Qdrant
   collection (`ascend_memory_768` for lmstudio / gemini, `ascend_memory_1536` for openai), ensuring dimension-safe
   storage.
5. **Thinking model response resolution.** Providers using `type: anthropic` (LM Studio, Anthropic, MiniMax) may
   return multi-block responses where the first block is internal chain-of-thought and the last block is the
   answer. Standard `getResult()` returns the first block (thinking text), not the answer. Solution:
   [ChatResponseContentResolver](src/main/java/com/lukk/ascend/ai/agent/service/provider/ChatResponseContentResolver.java)
   resolves the last non-blank `Generation` text from any `ChatResponse`. Works transparently for both
   single-generation (OpenAI-type) and multi-generation (Anthropic-type) responses. Affects both the user-facing
   chat response ([ChatExecutor](src/main/java/com/lukk/ascend/ai/agent/service/chat/ChatExecutor.java)) and the
   asynchronous memory extraction
   ([SemanticMemoryExtractor](src/main/java/com/lukk/ascend/ai/agent/service/memory/SemanticMemoryExtractor.java)).

---

### Operational Workflow

#### 1. Memory vs. tools

The ascend-ai-agent uses a retrieval-gated approach.

- **Soft-RAG (thresholded).** Qdrant is always queried, but RAG context is injected only if the top similarity score
  is above a configured threshold. This prevents context-only refusals and avoids suppressing tool usage.
- **Tools (MCP).** Tools remain available for dynamic or external information (weather, web search, transcription).
- **Semantic memory (REST).** Retrieval: user-scoped memories are pulled from
  [ascend-memory](../ascend-memory/) and injected as optional context. Storage: after generating a response, the agent
  spawns an asynchronous Virtual Thread that uses a low-cost LLM configuration to deterministically extract facts
  from the conversation and POSTs them to ascend-memory. Extraction adds zero latency to the user's request.
  Embedding provider: ascend-memory uses the same `embeddingProvider` as the agent request. The default (`lmstudio`)
  requires LM Studio running locally on port `1234`. Switching to `openai` or `gemini` eliminates this local
  dependency.

##### Optional upgrade: model router (1 extra LLM call)

For a larger tool set and ambiguous prompts, add a model-router step that returns JSON like
`{"route": "RAG | TOOL | BOTH"}` and drives retrieval / tooling explicitly.

#### 2. Document & image ingestion

- **Direct ingestion.** Users can upload images or documents in the `/prompt` request (`multipart/form-data`).
  These are processed on the fly and added to the temporary context window for the current reply.
- **Background ingestion (S3).** The system monitors an S3 bucket (`knowledge-base`) in the object store. Ingestion is disabled by
  default to avoid startup latency and unexpected cloud embedding costs. Trigger ingestion explicitly via the REST
  endpoint.

---

### Multi-Provider AI & Model Selection

Five chat providers ship enabled by default: LM Studio (local), OpenAI, Gemini, Anthropic, MiniMax. Per-request
selection works through the `provider` and `model` form fields on `/api/v1/ai/prompt`. The embedding provider is
chosen separately via `embeddingProvider`, since chat and embedding can use different backends. Incompatible chat
plus embedding combinations return 400.

The full matrix (per-provider env vars, default models, embedding dimensions, chat-to-embedding compatibility table)
lives in [docs/CONFIGURATION.md](docs/CONFIGURATION.md). Read it before changing provider defaults or onboarding a
new key.

---

### Prerequisites

Before running the application, ensure the support services are reachable.

#### Docker environment

The monorepo's [compose.yaml](../../compose.yaml) brings up the in-stack services. External prerequisites
(PostgreSQL, Redis, Qdrant, object storage) are run on the host or in cloud.

- **Object storage** (locally: Floci). S3-compatible storage for file ingestion. Port `4566` by
  default. When the store listens elsewhere, set `OBJECT_STORE_S3_ENDPOINT` (the address a container reaches) and
  `OBJECT_STORE_S3_PUBLIC_ENDPOINT` (the address the host reaches) in the root `.env`, see
  [docs/CONFIGURATION.md](docs/CONFIGURATION.md).
- **Qdrant.** Vector database for embeddings.
- **Unstructured API.** Document parsing for PDFs / PPTX / etc.
- **PostgreSQL.** Metadata store (schema `ascend_ai`).
- **Redis.** Cache and active memory.
- **SearXNG.** Self-hosted meta-search engine, backend for ascend-web-hunter.
- **ascend-web-hunter.** MCP server providing `web_search` and `read_url` tools.
- **ascend-memory.** Semantic memory service used by the agent over REST.

#### LLM provider

LM Studio (or similar OpenAI-compatible server) running locally on port `1234`. Load an embedding model if you use a
separate embedding service. The default config points at LM Studio for both chat and embeddings.

---

### RAG Pipeline & Document Ingestion

The agent includes an ingestion pipeline for processing S3 bucket files on demand. Full lifecycle in
[docs/INGESTION.md](../../docs/INGESTION.md).

#### 1. S3 Storage

- **Bucket name.** `knowledge-base`. Created automatically on startup if missing.
- **UI.** [http://localhost:4500](http://localhost:4500), served by the separate `floci-ui` container of the local development stack.
- **User / password.** `admin` / `password`. The object store does not validate credentials, so any value works; these match `application.yaml`.
- **Uploads.** Via the object-store web UI, or a plain `curl -X PUT --data-binary "@file" http://localhost:4566/knowledge-base/<path>`. The object store needs no signing and no client.

#### 2. File routing and supported types

The pipeline routes files based on folder name in the S3 bucket.

| Folder path in S3 | Processor          | Supported formats                          | Description                                                                                                  |
| :---------------- | :----------------- | :----------------------------------------- | :----------------------------------------------------------------------------------------------------------- |
| `markdown/`       | Markdown flow      | `.md`                                      | Local CommonMark parser. Optimised for Obsidian vaults and similar markdown notes. Extracts headers as metadata. |
| `documents/`      | Unstructured flow  | `.pdf`, `.docx`, `.pptx`, `.html`, `.txt`  | Sends files to the Unstructured API container. Handles OCR and complex layouts.                              |

#### 3. How it works

1. **Trigger.** Call `POST /api/v1/ingestion/run` to scan the `knowledge-base` bucket.
2. **Routing.** Files containing `obsidian` in their path go to the Markdown processor. Files containing `documents`
   go to the Unstructured processor.
3. **Processing.** Markdown is parsed into text and chunked. Unstructured files are sent to the Unstructured API,
   which returns extracted text, then chunked.
4. **Embedding and storage.** Text chunks are vectorised and stored in Qdrant.

Ingestion is two-step by default. Upload writes to the object store, then `POST /api/v1/ingestion/run` scans and embeds.
Auto-polling exists (`app.ingestion.auto.enabled=true`) but ships off so the agent doesn't spend embedding tokens on
every restart.

---

### How to Run and Test

#### 1. Start support services

From the monorepo root.

```bash
docker compose up -d --build
```

External prerequisites (PostgreSQL, Redis, Qdrant, object storage) must already be running on the host. They aren't part of
compose. Compose itself brings up the application services (ascend-memory, ascend-web-hunter, ascend-audio-scribe, etc.)
plus the support stack (SearXNG, Docling, Unstructured).

#### 2. Run the ascend-ai-agent

The default `docker compose up -d --build` already builds and starts ascend-ai-agent as the `ascend-agent` container on
port `9917` using the `docker` Spring profile. See the root [README, Quick Start](../../README.md#quick-start) for the
`.env.example` to `.env` bootstrap.

Rebuild and recreate only this service after a code or Dockerfile change (everything else stays running):

```bash
docker compose up -d --build --force-recreate ascend-agent
```

Tail the logs:

```bash
docker logs --tail 80 -f ascend-agent
```

For active development (hot reload, attached debugger), stop the container and run on the host instead.

Bash:

```bash
docker compose stop ascend-agent
```

```bash
./gradlew bootRun
```

PowerShell:

```powershell
docker compose stop ascend-agent
```

```powershell
.\gradlew.bat bootRun
```

Watch the startup readiness banner ([config/StartupLogConfig.java](src/main/java/com/lukk/ascend/ai/agent/config/StartupLogConfig.java))
for the running port, active profile, dependency probe results (`<url> [Connected | Warning | FAILED]`), observability
URLs, and the registered MCP tools.

#### 3. End-to-end tests

Capability tests live under [e2e/](e2e/). Eleven numbered specs (`1-weather-mcp` through `11-compaction-idempotency`)
exercise the agent end-to-end via the Bruno collection at `../../docs/api/request/AscendAI/`. Each spec has a paired tasks template; the
runner copies it into `e2e/testing/runs/<UTC-timestamp>_<N>-<feature>-tasks.md`, ticks the checkbox list as it
executes, and records token usage plus wall-clock time. Assertions are observable behaviour only: HTTP status,
response body, persisted state in the object store / Qdrant / Postgres. See [e2e/README.md](e2e/README.md) for the full contract,
fixture inventory, and capability matrix.

Install the Bruno CLI once:

```bash
npm install -g @usebruno/cli
```

Run a single test.

Bash:

```bash
cd docs/api/request/AscendAI
```

```bash
bru run "ascend-agent/testing/weather-mcp-prompt.yml" --env ascend-local
```

PowerShell:

```powershell
cd docs/api/request/AscendAI
```

```powershell
bru run "ascend-agent/testing/weather-mcp-prompt.yml" --env ascend-local
```

Run the whole suite.

Bash:

```bash
cd docs/api/request/AscendAI
```

```bash
bru run "ascend-agent/testing" --env ascend-local
```

PowerShell:

```powershell
cd docs/api/request/AscendAI
```

```powershell
bru run "ascend-agent/testing" --env ascend-local
```

#### 4. Contract test with ascend-ocr

[AscendOcrClientPactTest](src/test/java/com/lukk/ascend/ai/agent/service/ingestion/client/AscendOcrClientPactTest.java)
is the consumer half of a Pact contract between this service (`ascend-agent`) and ascend-ocr. It drives the real
`AscendOcrClient` against a Pact mock server and writes every interaction the client depends on to
`contracts/pacts/ascend-agent-ascend-ocr.json` at the repository root, overwriting the previous file. The ascend-ocr
provider verification replays that file against the real service. It runs as part of `test` and needs no Docker and no
running service. See [contracts/README.md](../../contracts/README.md).

Run only the contract test, from `apps/ascend-agent`.

Bash:

```bash
./gradlew test --tests "com.lukk.ascend.ai.agent.service.ingestion.client.AscendOcrClientPactTest"
```

PowerShell:

```powershell
.\gradlew.bat test --tests "com.lukk.ascend.ai.agent.service.ingestion.client.AscendOcrClientPactTest"
```

##### Recorded OCR result fixture

[AscendOcrClientLiveContractTest](src/test/java/com/lukk/ascend/ai/agent/service/ingestion/client/AscendOcrClientLiveContractTest.java)
hands `AscendOcrClient` a result object recorded from a live ascend-ocr, so the text the client indexes is text the
engine really produced. The fixture is
[src/test/resources/ascend-ocr/real-ocr-result.md](src/test/resources/ascend-ocr/real-ocr-result.md). It is the
Markdown object ascend-ocr writes to the `ocr-results` bucket for one finished job, byte for byte, because that object
is the only part of a finished job the client reads. `.gitattributes` keeps it on LF line endings, the same bytes
ascend-ocr writes.

The committed bytes were captured on 2026-10-01 from ascend-ocr 0.3.0 with the procedure below: 31 lines of the
Polish page read with `lang=pl`. Repeat the capture whenever the OCR engine, its models or `render_markdown` in
`apps/ascend-ocr/src/service/result_store.py` change, so the fixture stays text the current engine produces. Entry F59
in [docs/DEFECT_REGISTER.md](../../docs/DEFECT_REGISTER.md) records the run.

The capture reads one page on the OCR engine, so it runs alone, with no end-to-end runner of any suite active. It needs:

- ascend-ocr on port 7022, answering `ready` on `/ready`.
- The object store on port 4566. The compose stack signs result links for `http://localhost:4566`
  (`OCR_RESULT_S3_PUBLIC_ENDPOINT`, set from `OBJECT_STORE_S3_PUBLIC_ENDPOINT` in the root `.env`), so the link
  works from the host.
- `curl`. In PowerShell, call it as `curl.exe`, because `curl` in Windows PowerShell 5.1 is an alias for
  `Invoke-WebRequest`. On Unix, `jq` reads the answers.

The input is fixed: `apps/ascend-ocr/e2e/fixtures/argent-saga-chronicles-page1-polish.png`, language `pl`, quality
`high`, `straighten` off. These are the calls the Bruno requests `ocr/testing/ocr-polish.yml`,
`ocr/ocr-job-status.yml` and `ocr/testing/ocr-polish-result.yml` in `docs/api/request/AscendAI/` make. Bruno cannot
write the object's raw bytes to a file, so the capture uses curl. Run every command from the repository root. Run
steps 3 to 7 in one shell session, because steps 4 to 7 read the job identifier and the link that steps 3 and 5 keep
in shell variables.

1. Record the service version, which goes into the register entry that records the capture.

Bash:

```bash
curl -sS http://localhost:7022/health
```

PowerShell:

```powershell
curl.exe -sS http://localhost:7022/health
```

2. Confirm the service is ready. The answer must say `"status":"ready"`.

Bash:

```bash
curl -sS http://localhost:7022/ready
```

PowerShell:

```powershell
curl.exe -sS http://localhost:7022/ready
```

3. Submit the page and keep the job identifier. The variable must hold a 22-character identifier. If it is empty, the
   service refused the submission, so print the answer without the pipe and read its `code`.

Bash:

```bash
JOB_ID=$(curl -sS -F "file=@apps/ascend-ocr/e2e/fixtures/argent-saga-chronicles-page1-polish.png;type=image/png" -F "lang=pl" -F "quality=high" -F "straighten=false" http://localhost:7022/v1/ocr/jobs | jq -r .job_id)
```

PowerShell:

```powershell
$jobId = (curl.exe -sS -F "file=@apps/ascend-ocr/e2e/fixtures/argent-saga-chronicles-page1-polish.png;type=image/png" -F "lang=pl" -F "quality=high" -F "straighten=false" http://localhost:7022/v1/ocr/jobs | ConvertFrom-Json).job_id
```

4. Read the job state. Repeat after the `poll_after_seconds` the answer names until `state` is `succeeded`. Then check
   that `result.language` is `pl`, `result.quality` is `high` and `result.straighten` is `false`. If the state is
   `failed` or `cancelled`, stop. Submit again only when `retryable` is `true`.

Bash:

```bash
curl -sS "http://localhost:7022/v1/ocr/jobs/$JOB_ID"
```

PowerShell:

```powershell
curl.exe -sS "http://localhost:7022/v1/ocr/jobs/$jobId"
```

5. Keep the time-limited link to the stored object. It expires with the job record, one hour after the reading
   finished at the default retention.

Bash:

```bash
RESULT_URL=$(curl -sS "http://localhost:7022/v1/ocr/jobs/$JOB_ID" | jq -r .result.url)
```

PowerShell:

```powershell
$resultUrl = (curl.exe -sS "http://localhost:7022/v1/ocr/jobs/$jobId" | ConvertFrom-Json).result.url
```

6. Save the object over the fixture. `curl -o` writes the bytes exactly as the store holds them, with LF line endings.
   Never use `>` for this in PowerShell: it decodes the output into lines and writes them back with CRLF endings.

Bash:

```bash
curl -sS -f -o apps/ascend-agent/src/test/resources/ascend-ocr/real-ocr-result.md "$RESULT_URL"
```

PowerShell:

```powershell
curl.exe -sS -f -o apps/ascend-agent/src/test/resources/ascend-ocr/real-ocr-result.md $resultUrl
```

7. Delete the job, which also removes its stored object, the same way `AscendOcrClient` cleans up after itself.

Bash:

```bash
curl -sS -X DELETE "http://localhost:7022/v1/ocr/jobs/$JOB_ID"
```

PowerShell:

```powershell
curl.exe -sS -X DELETE "http://localhost:7022/v1/ocr/jobs/$jobId"
```

8. Check the file carries no carriage return. Bash must print `0`, PowerShell must print `False`.

Bash:

```bash
grep -c $'\r' apps/ascend-agent/src/test/resources/ascend-ocr/real-ocr-result.md
```

PowerShell:

```powershell
(Get-Content -Raw apps/ascend-agent/src/test/resources/ascend-ocr/real-ocr-result.md).Contains("`r")
```

9. Check that the first line is `## Page 1` and that the text still carries `Aenaria` and `Halen Veyr`, which the test
   asserts. The first command must print `## Page 1`. Bash must print a number above `0` for each word, PowerShell must
   print `True`. If a word the test asserts is gone, change the assertion in the same commit as the fixture, to a word
   the new text really carries.

Bash:

```bash
head -n 1 apps/ascend-agent/src/test/resources/ascend-ocr/real-ocr-result.md
```

```bash
grep -c "Aenaria" apps/ascend-agent/src/test/resources/ascend-ocr/real-ocr-result.md
```

```bash
grep -c "Halen Veyr" apps/ascend-agent/src/test/resources/ascend-ocr/real-ocr-result.md
```

PowerShell:

```powershell
Get-Content apps/ascend-agent/src/test/resources/ascend-ocr/real-ocr-result.md -TotalCount 1
```

```powershell
(Get-Content -Raw apps/ascend-agent/src/test/resources/ascend-ocr/real-ocr-result.md).Contains("Aenaria")
```

```powershell
(Get-Content -Raw apps/ascend-agent/src/test/resources/ascend-ocr/real-ocr-result.md).Contains("Halen Veyr")
```

10. Run the test, from `apps/ascend-agent`.

Bash:

```bash
./gradlew test --tests "com.lukk.ascend.ai.agent.service.ingestion.client.AscendOcrClientLiveContractTest"
```

PowerShell:

```powershell
.\gradlew.bat test --tests "com.lukk.ascend.ai.agent.service.ingestion.client.AscendOcrClientLiveContractTest"
```

#### 5. Verify persistence and memory

**Redis (chat history and instructions).**

Connect.

```bash
docker exec -it redis redis-cli
```

List keys.

```text
KEYS *
```

```text
KEYS "user:user1:*"
```

View history.

```text
LRANGE user:user1:history 0 -1
```

View instructions.

```text
GET user:user1:instructions
```

**PostgreSQL (long-term storage).**

Connect.

```bash
docker exec -it postgres psql -U postgres -d ascend_ai
```

Check history.

```sql
SELECT * FROM chat_history WHERE user_id = 'user1' ORDER BY created_at DESC LIMIT 5;
```

Check instructions.

```sql
SELECT * FROM user_instructions WHERE user_id = 'user1';
```

---

### Configuration

Runtime configuration lives in two places:

- Application properties in [src/main/resources/application.yaml](src/main/resources/application.yaml) (server port,
  RAG, S3, datasource, MCP client URLs).
- The provider, model, embedding, and per-purpose YAML knobs documented in
  [docs/CONFIGURATION.md](docs/CONFIGURATION.md), including the env-var matrix and the compatibility table.

Spring Boot's standard env-var binding applies: uppercase the YAML key, replace dots and dashes with underscores.

#### MCP startup tolerance

The agent boots successfully even if some or all configured MCP servers are unreachable. `initialized: false` in
`application.yaml` tells Spring AI to build the MCP clients without calling `.initialize()` during context refresh.
`McpClientStartupInitializer` performs the init loop after the context is ready and records each client as
`CONNECTED` or `FAILED` in `McpClientStatusRegistry`.

The `app.mcp.startup.init-timeout` property (default `5s`) caps how long the agent waits for each MCP server's
handshake. Raise it if a healthy server triggers a false negative due to cold-start latency:

```yaml
app:
  mcp:
    startup:
      init-timeout: 15s
```

The readiness banner lists each configured MCP server with a `[Connected]` or `[FAILED]` status marker under
`MCP servers:`, followed by an `Aggregate: N/M connected` counter. FAILED clients' tools are not advertised to the
LLM; the agent still serves requests using the remaining providers and MCP servers.

A `FAILED` server is retried in the background every `app.mcp.reconnect.interval` (default `60s`, environment variable
`APP_MCP_RECONNECT_INTERVAL`), so a server that starts after the agent is connected within one interval with no agent
restart. A successful retry writes one INFO line naming the server, and its tools are offered from the next prompt on.
See [ADR-008](docs/architecture/decisions/ADR-008-mcp-startup-tolerance.md).

`spring.ai.mcp.client.toolcallback.enabled` is set to `false` so Spring AI's own unfiltered tool-callback provider
never enters the context. `FilteredToolCallbackProvider` is then the only `ToolCallbackProvider` bean, and a FAILED
server's tools have no route to the model. A client whose session goes stale is reconnected once per tool listing,
serialised per client, and demoted to `FAILED` when that reconnect or the retry after it also fails.

The tool listing is cached for `app.mcp.tool-cache.ttl` (default `60s`), keyed on the set of connected servers, so a
prompt does not pay one `listTools()` round trip per server. A server dropping out or reconnecting changes the key and
the next prompt relists at once. An MCP `tools/list_changed` notification also clears the cache. `0s` turns the cache
off. See [ADR-010](docs/architecture/decisions/ADR-010-mcp-tool-listing-cache.md).

---

### Docs map

| File                                                                                                                          | What's in it                                                  |
| :---------------------------------------------------------------------------------------------------------------------------- | :------------------------------------------------------------ |
| [AGENTS.md](AGENTS.md)                                                                                                        | Module-level instructions for AI coding agents.               |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md)                                                                                | Provider + embedding env-var matrix, per-purpose model table, compatibility matrix. |
| [build.gradle.kts](build.gradle.kts)                                                                                          | Gradle build, dependency versions.                            |
| [src/main/resources/application.yaml](src/main/resources/application.yaml)                                                    | Server port, provider config, RAG, ingestion, MCP client.     |
| [src/main/resources/db/changelog/](src/main/resources/db/changelog/)                                                          | Liquibase changelog files.                                    |
| [src/main/java/com/lukk/ascend/ai/agent/](src/main/java/com/lukk/ascend/ai/agent/)                                            | Source root (controllers, services, config, ingestion).       |
| [src/main/java/com/lukk/ascend/ai/agent/config/StartupLogConfig.java](src/main/java/com/lukk/ascend/ai/agent/config/StartupLogConfig.java) | Startup readiness banner.                                |
| [docs/architecture/](docs/architecture/)                                                                                      | Arc42 documentation, ADRs, C4 diagrams for the agent.         |
| [e2e/README.md](e2e/README.md)                                                                                                | E2E test contract, capability matrix, fixtures.               |
| [../../README.md](../../README.md)                                                                                                  | Monorepo overview, architecture, ports.                       |
| [../../docs/INGESTION.md](../../docs/INGESTION.md)                                                                                  | RAG ingestion lifecycle.                                      |
| [../../docs/DEPLOYMENT.md](../../docs/DEPLOYMENT.md)                                                                                | Docker Compose recipes, image publishing.                     |
| [../../docs/TROUBLESHOOTING.md](../../docs/TROUBLESHOOTING.md)                                                                      | Reset recipes for Qdrant / object store / Postgres / Redis.   |
