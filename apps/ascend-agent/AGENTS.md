# AGENTS.md - ascend-ai-agent

## Project Overview

The ascend-ai-agent is the central Spring Boot API gateway for the AscendAI platform. It routes user prompts to multiple AI providers with per-request model selection, implements a Soft-RAG pipeline with thresholded retrieval, integrates external tools via MCP, and manages chat history across Redis (short-term) and PostgreSQL (long-term).

## Tech Stack

- **Language**: Java 21
- **Framework**: Spring Boot 3.5.14
- **Build Tool**: Gradle (`build.gradle.kts`)
- **Key Libraries**: Spring AI 1.1.5, Qdrant client 1.13.0, CommonMark 0.28.0, PDFBox 3.0.7, Liquibase

## Build & Run Commands

```bash
# Build
./gradlew build

# Run (port 9917) - only if the monorepo's docker compose stack isn't already running this
# service as a container (compose.yaml's ascend-agent service, also port 9917). Both routes
# genuinely work. Running both at once fights over the port. Check first:
# docker compose ps ascend-agent
./gradlew bootRun

# Run unit tests
./gradlew test

# Run integration tests (Testcontainers - Postgres/Redis/Qdrant/object storage)
./gradlew integrationTest

# Run a single test class
./gradlew test --tests "com.lukk.ascend.ai.agent.service.SomeTest"

# Docker
docker build -t ascend-ai-agent:latest .
```

## Contract test with ascend-ocr

`AscendOcrClientPactTest` is the Pact consumer test for the ascend-ocr REST API. It runs inside `test`, needs no
Docker, and writes `contracts/pacts/ascend-agent-ascend-ocr.json` at the repository root, which the ascend-ocr provider
verification replays. The provider state names in it are shared with that verification, so a renamed state breaks the
provider side. Run only the contract test, from `apps/ascend-agent`.

Linux or macOS:

```bash
./gradlew test --tests "com.lukk.ascend.ai.agent.service.ingestion.client.AscendOcrClientPactTest"
```

Windows PowerShell:

```powershell
.\gradlew.bat test --tests "com.lukk.ascend.ai.agent.service.ingestion.client.AscendOcrClientPactTest"
```

## End-to-end tests

Capability-level e2e tests live in [`e2e/`](e2e/README.md). Eleven numbered specs (`1-weather-mcp` through `11-compaction-idempotency`) exercise the agent against a live stack via the Bruno collection at `docs/api/request/AscendAI/`. Each spec asserts only observable behavior - HTTP status, response body, persisted state in the object store / Qdrant / Postgres - never log substrings. Each spec has a sidecar `<N>-<feature>-tasks.template.md` the runner copies into `e2e/testing/runs/` per run.

Quick invocation:

```bash
cd docs/api/request/AscendAI
```

```bash
bru run "ascend-agent/testing/weather-mcp-prompt.yml" --env ascend-local
```

See [`e2e/README.md`](e2e/README.md) for the full contract, capability matrix, and how to add a new test. If you drive the suite via Claude Code's `e2e-runner` subagent, allowlist the spec-prescribed reset commands in your local [`.claude/settings.local.json`](../../.claude/settings.local.json) per the "Claude Code permission allowlist" section of `e2e/README.md`. Without the allowlist the runner finishes but verdicts are environmental noise from leaked state.

## Architecture

**Package structure**: `com.lukk.ascend.ai.agent`

| Package | Purpose |
|---|---|
| `config/` | Spring configuration, API client beans, properties binding |
| `config/api/` | AI provider client configurations (OpenAI, Anthropic, Gemini, MiniMax, LM Studio) |
| `config/properties/` | `@ConfigurationProperties` classes |
| `controller/` | REST controllers (chat, ingestion, web) |
| `dto/` | Request/response DTOs |
| `exception/` | Global exception handlers |
| `memory/` | Semantic memory integration (calls AscendMemory REST API) |
| `model/` | Domain models |
| `repository/` | Spring Data JPA repositories |
| `service/` | Core business logic (chat, RAG, provider routing) |
| `service/ingestion/` | Document ingestion pipeline (object storage, Markdown, Unstructured) |
| `service/ingestion/client/` | External service clients (Docling, Unstructured API) |
| `service/memory/` | Memory service orchestration |
| `util/` | Utility classes |

**Configuration**: `src/main/resources/application.yaml` - all provider URLs, model names, Qdrant settings, object-storage credentials, Redis, PostgreSQL.

**Secrets in the container**: `compose.yaml` hands the provider keys over as compose secret files under `/run/secrets/` and never as variables. The `docker` profile imports that folder (`optional:configtree:/run/secrets/` in `application-docker.yaml`). Each file is named exactly like the variable its `${...}` placeholder reads, such as `/run/secrets/OPENAI_API_KEY`. A name with a dot would override the Spring property of that name, so a new secret never has one. A variable of the same name wins over the file.

**Database migrations**: Liquibase changelogs in `src/main/resources/db/changelog/`.

**Architecture docs**: `docs/architecture/` contains full arc42 documentation, ADRs, and C4 diagrams.

## Supported AI Providers

Defaults match `application.yaml`. Any other model the provider accepts works at request time via the `model` form field; the values below are what ships out of the box.

- **OpenAI**: `gpt-4o` (chat default), `gpt-4o-mini` (memory extraction + compaction)
- **Anthropic**: `claude-sonnet-4-5` (chat default), `claude-3-5-haiku-20241022` (memory extraction), `claude-haiku-4-5` (compaction)
- **Gemini**: `gemini-flash-latest` (chat default), `gemini-flash-lite-latest` (memory extraction + compaction)
- **MiniMax**: `MiniMax-M2.7` (chat default + memory extraction + compaction)
- **LM Studio**: `meta-llama-3.1-8b-instruct` (chat default, local)

## Key Dependencies

- PostgreSQL (port 5432, database `ascend_ai`) - external prerequisite
- Redis (port 6379) for chat history cache - external prerequisite
- Qdrant (port 6333) for vector embeddings - external prerequisite
- Object storage (locally: Floci, port 4566) for document storage - external prerequisite
- AscendMemory (port 7020) for semantic memory REST API
- MCP servers: ascend-audio-scribe (7017), ascend-weather-mcp (9998), ascend-web-hunter (7021)

## Code Conventions

- Follow standard Spring Boot layered architecture: Controller → Service → Repository
- Use `@ConfigurationProperties` for external configuration binding
- Use constructor injection (no field injection)
- DTOs for API boundaries; domain models internally
- Liquibase for all database schema changes
- ADRs in `docs/architecture/decisions/` for significant architectural choices
- `ChatResponseContentResolver` handles multi-block responses from thinking models (see ADR-005)
- When instrumenting new code (metrics, logs, or spans), follow [../../docs/OBSERVABILITY.md](../../docs/OBSERVABILITY.md)

## Relevant Skills

- `/springboot-patterns`
- `/java-coding-standards`
- `/api-design`, `/database-migrations`
- `/docker-patterns`, `/deployment-patterns`
