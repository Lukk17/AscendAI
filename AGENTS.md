# AGENTS.md

This file provides shared instructions to all AI coding agents working in this repository (Claude Code, Kilo Code,
OpenCode, Codex CLI). Standards and skills are imported from
[agent-standards](https://github.com/Lukk17/agent-standards).

## Skills

This project includes agent skills in `.agents/skills/`. Invoke relevant skills before starting implementation work.
Examples:

- `/code-reviewer` before reviewing code
- `/security-review` before auditing for vulnerabilities
- `/coding-standards` before writing new code
- `/tdd-workflow` before adding features or fixing bugs

Slash commands may appear as `/name` or `/name.md` in your agent's autocomplete - use whichever your agent shows.

## Subagents

This project ships 26 specialised subagents - narrow-scope agents the main session delegates to. Claude Code reads
`.claude/agents/`; OpenCode and Kilo Code both read `.opencode/agents/`. Codex CLI has no per-agent file mechanism - it
sees `AGENTS.md` plus skills only.

These files are generated artifacts pulled from agent-standards. Do **not** hand-edit them - changes will be
overwritten on the next pull. To modify a subagent permanently, edit its canonical source in the agent-standards repo
(`subagents/<name>.md`), regenerate there, and re-import.

A few of the most-used:

- `code-reviewer` - security-aware diff review before merge
- `test-automator` - write missing tests and fix failures without weakening assertions
- `security-auditor` - threat modelling, secure-coding review, compliance gap analysis
- `backend-architect` - contract-first service and API design
- `database-expert` - schema design and query / index optimisation
- `debugger` - root-cause analysis for a single failing test or runtime error
- `devops-troubleshooter` - live incident response with postmortem

Full catalogue: see the agent-standards README's "Subagents catalog" section, or list `.claude/agents/*.md` (or
`.opencode/agents/*.md`) in this project.

## MCP servers

This project may expose MCP tools (Context7 docs, Grafana, Playwright, Chrome DevTools, Redis). Check your tool list at
startup and use them when they're a better fit than re-deriving the answer from local files. Human-side setup lives in
[`docs/MCP_SETUP.md`](docs/MCP_SETUP.md).

## Working With Agents

All supported agents read this `AGENTS.md` from the project root and auto-discover skills from `.agents/skills/`.
Start your agent from the project root:

- **Claude Code** - run `claude`. Reads `.claude/CLAUDE.md`, which imports this file.
- **Kilo Code** - reads `AGENTS.md` automatically. Optional `kilo.jsonc` for extra config.
- **OpenCode** - reads `AGENTS.md` automatically. Optional `opencode.json` at project root.
- **Codex CLI** - run `codex`. Reads `AGENTS.md` automatically. Global settings in `~/.codex/config.toml`.

## Working Principles

Apply these to every task, in order. They govern *how* you work; the `coding-standards` skill governs *what the code
should look like*.

### 1. Think Before Coding

State assumptions explicitly. When the prompt is ambiguous, surface the interpretations and ask - do not pick one
silently and run with it. If a simpler approach exists, propose it before writing code. Stop and ask when genuinely
unsure - a clarifying question costs less than a wrong implementation.

### 2. Simplicity First

Write the minimum code that solves the problem.

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for scenarios that cannot happen.
- If 200 lines could be 50, rewrite it.

Test: would a senior engineer call this overcomplicated? If yes, simplify.

### 3. Surgical Changes

Touch only what the task requires.

- Do not "improve" adjacent code, comments, or formatting.
- Do not refactor code that is not broken.
- Match existing style, even if you would write it differently.
- If you notice unrelated dead code, mention it - do not delete it.
- Remove imports, variables, and helpers that *your* changes orphan. Leave pre-existing dead code alone unless asked.

Test: every changed line should trace directly to the request.

### 4. Goal-Driven Execution

Define success before starting. Convert vague asks into verifiable goals:

| Instead of...       | Transform to...                                                       |
| ------------------- | --------------------------------------------------------------------- |
| "Add validation"    | "Write tests for invalid inputs, then make them pass"                 |
| "Fix the bug"       | "Write a failing test that reproduces it, then make it pass"          |
| "Refactor X"        | "Ensure tests pass before and after, behavior unchanged"              |

For multi-step work, state the plan first:

1. `<step>` → verify: `<check>`
2. `<step>` → verify: `<check>`
3. `<step>` → verify: `<check>`

Then loop until each check passes. Do not claim a task is done without running the verification.

## OpenSpec Workflow

This project uses [OpenSpec](https://github.com/Fission-AI/OpenSpec) for spec-driven development. Specs and changes
live under `openspec/`.

The full lifecycle (run inside your agent shell):

1. **Propose a change** - agent generates proposal, design, and `tasks.md` under `openspec/changes/`:
   ```text
   /opsx:propose add dark mode support
   ```
2. **Apply the code** - after reviewing/editing `tasks.md`, agent implements and checks off tasks:
   ```text
   /opsx:apply
   ```
3. **Verify and refine** - pass back logs or bug reports to refine:
   ```text
   /opsx:verify The toggle button is invisible on mobile. Fix it.
   ```
4. **Archive** - once tested, merge delta specs into `openspec/specs/` and archive the change folder:
   ```text
   /opsx:archive
   ```

Some agents render commands as `/opsx-propose.md` instead of `/opsx:propose` - both work; use what appears in your
autocomplete.

Use multiline prompts when you need to include logs or detailed context with a command.

**Approval gate:** after creating a change proposal, **always wait for explicit user approval** before starting implementation. Do NOT modify source code, configs, or any project files until the user explicitly approves the plan. This is the most important rule in the workflow.

**Living suite:** the change `add-web-search-scraping-e2e` is a living end-to-end suite. It is never archived. No agent run may archive it or propose archiving it (owner decision 2026-10-08, answer 12).

## What This Repo Is

AscendAI is a multi-module AI orchestration platform built with Spring AI and the Model Context Protocol (MCP). It routes user prompts to multiple AI providers (LM Studio, OpenAI, Gemini, Anthropic, MiniMax) with per-request selection, extends LLM capabilities with external tools via MCP, and provides a RAG pipeline with semantic memory.

## Architecture

- **Monorepo-level**: System overview, service interactions, deployment, ADRs - in `docs/architecture/`
- **ascend-ai-agent internals**: Component diagrams, internal arc42, module-specific ADRs - in `apps/ascend-agent/docs/architecture/`

## Monorepo Structure

| Module | Tech Stack | Port | Role |
|---|---|---|---|
| [ascend-ai-agent](apps/ascend-agent/AGENTS.md) | Java 21, Spring Boot 3.5.14, Gradle | 9917 | Main API gateway, multi-provider AI, RAG pipeline, MCP client |
| [ascend-audio-scribe](apps/ascend-audio-scribe/AGENTS.md) | Python 3.11, FastAPI, FastMCP | 7017 | MCP server for audio transcription (Whisper, OpenAI, HF) |
| [ascend-web-hunter](apps/ascend-web-hunter/AGENTS.md) | Python 3.12, FastAPI, FastMCP | 7021 | MCP server for web search and scraping via SearXNG |
| [AscendMemory](apps/ascend-memory/AGENTS.md) | Python 3.11, FastAPI, FastMCP | 7020 | Semantic memory service using mem0ai + Qdrant |
| [ascend-weather-mcp](apps/ascend-weather-mcp/AGENTS.md) | Java 21, Spring Boot 3.5.14, Gradle | 9998 | MCP server for weather data |
| [ascend-ocr](apps/ascend-ocr/AGENTS.md) | Python 3.11, FastAPI, FastMCP | 7022 | OCR service using PaddleOCR |
| [ascend-python-common](libs/ascend-python-common/README.md) | Python 3.11, shared library (no service, no image) | - | Shared platform code (errors, settings, logging, tracing, rate limiting) for the four Python services |

## External Prerequisites

These services must be running before starting docker-compose. In production they map to managed cloud services (e.g., AWS ElastiCache, Qdrant Cloud, S3).

On Docker Engine for Linux each of these services must listen on an address the containers reach (the bridge address or all addresses), see [Reaching the host from a container](docs/DEPLOYMENT.md#reaching-the-host-from-a-container).

| Service | Port(s) | Purpose |
|---|---|---|
| PostgreSQL | 5432 | Persistent metadata, chat history, ingestion state |
| Redis | 6379 | Chat history cache and session persistence |
| Qdrant | 6333 / 6334 | Vector database for RAG embeddings and semantic memory |
| Object storage (locally: Floci) | 4566 | S3-compatible object storage for RAG document ingestion. A store on another address is set in `.env` with `OBJECT_STORE_S3_ENDPOINT` (as a container reaches it) and `OBJECT_STORE_S3_PUBLIC_ENDPOINT` (as the host reaches it) |

## Docker Compose Services

A container that calls the host follows five rules ([Reaching the host from a container](docs/DEPLOYMENT.md#reaching-the-host-from-a-container)): container to container by name on the shared network, host to container by `127.0.0.1` and a published port, container to host by `host.docker.internal` only together with `extra_hosts` in compose or `--add-host=host.docker.internal:host-gateway` on a `docker run` (needs Docker Engine 20.10 or newer), `localhost` inside a container meaning that container itself, and a `docker run` that calls no other service needing none of this.

Compose is split into two project files. The second is reached only through the main file's `include:`, so every command runs against the main file with no `-f` flag and the merge puts both stacks in one Docker Desktop group:

- **`compose.yaml`** (project `ascend-ai`) - main application stack. Top-level `include:` pulls in the scrapper file, so `docker compose up` from the repo root brings up everything (merged into one project).
- **`compose.ascend-web-hunter.yaml`** (project `ascend-scrapper`) - web-scraping stack, pulled in by the main file's `include:`.

The main file's `include:` also merges `compose.ascend-web-hunter.platform.yaml` over the scraping file. It only points `ascend-web-hunter` at the platform's `otel-collector`, so the scraping file alone exports no telemetry, and a value of `OTEL_EXPORTER_OTLP_ENDPOINT` in `.env` wins in both projects.

Both projects create the same containers with fixed names, `searxng` and `ngrok-ascend-web-hunter`, plus `ascend-scrapper-redis` and `clamav` while their profiles are on, and both publish the host ports 7021 (the edge proxy `ascend-web-hunter-edge`) and 9020 (SearXNG). `ascend-web-hunter` itself has no fixed container name: it runs as `WEB_HUNTER_REPLICAS` copies (default 1) of one compose service, and a command inside it names the service, for example `docker compose exec ascend-web-hunter <command>`, never a container. So only one of the two projects runs at a time: the main stack (project `ascend-ai`, which already includes the scraping file) or the scraping file alone (project `ascend-scrapper`). Switching means `docker compose down` on the project you leave, which removes its containers. `stop` is not enough, because a stopped container still holds its name and the other project then refuses to create its containers with a name conflict. Running the scraping file alone on a host without its own Redis also needs `COMPOSE_PROFILES=redis` and `REDIS_URL=redis://redis:6379/0` in `.env`, which `.env.example` documents as commented-out lines. To leave the main stack and start the scraping stack alone, from the repo root:

```bash
docker compose down
```

```bash
docker compose -f compose.ascend-web-hunter.yaml up -d
```

To go back to the main stack:

```bash
docker compose -f compose.ascend-web-hunter.yaml down
```

```bash
docker compose up -d
```

`SEARXNG_SECRET` is mandatory in `.env`. Compose names the missing variable and refuses to start without it, and SearXNG will not boot without it either. It must be at least 32 characters, unique per deployment, and never the literal `ultrasecretkey`.

A third, separate artifact exists for deploying the web-search stack to a machine of its own: [`apps/ascend-web-hunter/deploy-standalone/`](apps/ascend-web-hunter/deploy-standalone/README.md). It pulls published images instead of building, targets Docker Engine on Linux, and is not `include:`-d by anything. It runs the service as one container named `ascend-web-hunter` that publishes port 7021 itself, with no edge proxy and no copies: the edge proxy `ascend-web-hunter-edge` is for the development stack and the Kubernetes deployment only (owner order of 2026-12-07). It carries byte-identical copies of `infra/searxng/settings.yml` and of the seccomp profile `infra/web-hunter-seccomp/chromium-sandbox.json` plus its own `.env.example`, and all of them must be updated in the same commit as their root counterparts. The intended differences between it and the development stack are listed in its README.

### `ascend-ai` (compose.yaml)

| Service | Port | Purpose |
|---|---|---|
| Docling Serve | 5001 | Document conversion service |
| Unstructured API | 9080 | Document parsing for RAG pipeline |
| AscendMemory | 7020 | Semantic memory REST + MCP |
| ascend-ocr | 7022 | OCR REST + MCP |
| ascend-weather-mcp | 9998 | Weather MCP |
| ascend-audio-scribe | 7017 | Audio transcription MCP |

### `ascend-scrapper` (compose.ascend-web-hunter.yaml)

| Service | Port | Purpose |
|---|---|---|
| SearXNG | 9020 (bound to 127.0.0.1) | Privacy-respecting meta search engine |
| ascend-web-hunter-edge | 7021 (bound to 127.0.0.1) | Edge proxy, the entry point of every ascend-web-hunter copy and the router of each NoVNC window to its copy |
| ascend-web-hunter | - (7021 inside the stack) | Web search & scraping MCP, `WEB_HUNTER_REPLICAS` copies (default 1), no published port |
| ngrok-ascend-web-hunter | - | Ngrok tunnel for NoVNC CAPTCHA intervention, pointed at the NoVNC listener of the edge proxy |
| clamav | - | Optional malware scanner of file downloads, started only while `COMPOSE_PROFILES` holds `clamav` next to `web-download` |

## How to Build and Run

```bash
# 1. Ensure external prerequisites are running (PostgreSQL :5432, Redis :6379, Qdrant :6333, S3-compatible object storage :4566)

# 2. Start application and support services, including ascend-ai-agent itself, as containers
#    (the main file pulls in ascend-scrapper via `include:`)
docker compose up -d --build

# 3. Ensure PostgreSQL has database 'ascend_ai' (user: postgres, password: local)

# 4. ascend-ai-agent is already running as a container on :9917 from step 2. Only run it on the
#    host instead (IDE debugging, breakpoints) if you first stop that one container, since both
#    fight over port 9917:
#    docker compose stop ascend-agent
#    cd apps/ascend-agent
#    ./gradlew bootRun

# 5. Python services run via uvicorn or docker-compose
```

## Cross-Module Conventions

- **Java modules** (ascend-ai-agent, ascend-weather-mcp): Java 21, Spring Boot 3.5.14, Gradle, Spring AI 1.1.5.
- **Python modules** (ascend-audio-scribe, ascend-web-hunter, AscendMemory, ascend-ocr): FastAPI + Uvicorn, pydantic for validation, FastMCP for MCP server mode.
- **Python virtual environments**: every Python module has its own `.venv/` at the module root. Run every `pip`, `pytest`, `uvicorn`, `ruff`, and `mypy` invocation through that module's own `.venv/Scripts/python.exe` (Windows) or `.venv/bin/python` (Linux/macOS) - never the system Python. A bare `pip` or `pytest` resolves to whatever Python is first on `PATH`, which does not have the module's dependencies installed and fails with import errors instead of running the intended command. Each module's own `AGENTS.md` gives the exact commands.
- **Python shared library install order**: every Python service pins `ascend-python-common==2.2.0` and the name is on no package index, so install the library from its folder before the service itself, otherwise pip asks the index and fails. From the repository root, PowerShell:

```powershell
apps/ascend-memory/.venv/Scripts/python.exe -m pip install -e libs/ascend-python-common
```

```powershell
apps/ascend-memory/.venv/Scripts/python.exe -m pip install -e apps/ascend-memory
```

From the repository root, Linux/macOS:

```bash
apps/ascend-memory/.venv/bin/python -m pip install -e libs/ascend-python-common
```

```bash
apps/ascend-memory/.venv/bin/python -m pip install -e apps/ascend-memory
```
- All services expose a `/health` endpoint for Docker healthchecks.
- All services are containerized with Dockerfiles and wired through `compose.yaml` (with `compose.ascend-web-hunter.yaml` included for the web-scraping stack).
- MCP servers use SSE (Server-Sent Events) or Streamable HTTP for communication with the ascend-ai-agent.

## End-to-End Test Suite

Capability-level e2e tests for the ascend-ai-agent live in [`apps/ascend-agent/e2e/`](apps/ascend-agent/e2e/README.md). Eleven numbered specs exercise the agent against a live stack via the Bruno collection at `docs/api/request/AscendAI/`. Each spec is paired with a tasks-template the runner copies into `e2e/testing/runs/` per execution. Pass criteria are observable behavior only - HTTP status, response body, persisted state in the object store / Qdrant / Postgres - never log substrings. See [`apps/ascend-agent/e2e/README.md`](apps/ascend-agent/e2e/README.md) for the full contract and capability matrix.

Before running any end-to-end test, in any of the six suites, ask the owner which run scenario or which service suite from [`docs/E2E_RUN_SCENARIOS.md`](docs/E2E_RUN_SCENARIOS.md) they want. A scenario runs specs across every suite, and a service suite runs one service's specs alone. Always ask, and never assume one: they differ in which compose project is up, whether LM Studio must answer, whether a human needs to be at the keyboard, and how many specs run.

## IDE Compatibility

Always output file edits using strict SEARCH/REPLACE blocks.
Ensure exact matching of existing indentation and formatting for the diff viewer to parse correctly.

## Project-Specific Skills

In addition to the generic skill list above, this project relies on these domain-specific skills. Invoke them before starting work in the matching area:

- `/springboot-patterns` or `/java-coding-standards` for Java/Spring Boot work
- `/python-patterns` for Python work
- `/docker-patterns` for Docker/compose changes
- `/api-design` for REST API design
- `/git-workflow` for branching and commit conventions
- `/database-migrations` for schema changes

Every OpenSpec change proposal must include a **Relevant Skills** section listing all skills that should be loaded before implementing. This ensures the agent always knows which domain-specific standards apply to the work at hand.
