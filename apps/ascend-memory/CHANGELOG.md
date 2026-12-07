# Changelog: ascend-memory

All notable changes to this project are documented in this file. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres to
[Semantic Versioning](https://semver.org/). Newest entry on top; the topmost `## [x.y.z]`
version is the current one. The release workflow reads it for the image tag and to guard
against re-publishing an already-released version, so keep it at the top and bump it
before every release. The `version` in `pyproject.toml` is a cosmetic label the release
workflow does not read; if the two ever disagree, this file wins for release purposes.

## [0.1.5] - <release date>

### Fixed
- An unreachable Qdrant or embedding API (LM Studio off, for example) no longer fills the log with tracebacks. The
  memory client turns a failed connection into `DependencyUnavailableError`, which REST answers with `503` and code
  `dependency_unavailable` instead of `500` `internal`, and MCP with `dependency_unavailable: <detail>`. Each request
  logs one WARNING line naming the dependency and the reason, and the warmup loop logs one WARNING line per attempt,
  its last attempt included. Every other failure keeps its traceback. A registered MCP refusal no longer adds an
  ERROR line `Error calling tool` from FastMCP.
- `DependencyUnavailableError` is raised after its `except` block, with no `__cause__` and no `__context__`, so no inner error text can
  reach a traceback or a log. Its reason masks secrets and URL credentials.
- A wipe without `provider` no longer answers success when a collection could not be wiped. It still wipes every
  other collection, then answers `503` `dependency_unavailable` naming each collection it could not reach, or `500`
  `internal` for any other failure. A collection that no provider with an API key reaches is skipped with one INFO
  line instead of an ERROR traceback per missing key.

### Changed
- `qdrant-client` is raised from 1.16.2 to 1.19.1, within one minor version of the Qdrant server 1.19.0 and of the
  planned 1.18.0 server of the continuous integration job, so neither logs a version warning.
  mem0ai 2.0.4 asks for `qdrant-client>=1.12.0`. `openai==3.57.0` is pinned, because the service now imports its
  exception types. Before, it came only through mem0ai.
- The service pins `ascend-python-common==2.2.0`. `compose.yaml` hands `REDIS_URL` to the container as the compose
  secret file `/run/secrets/redis_url`, which the service reads through the new `REDIS_URL_FILE`, so it is no longer in
  the environment of any process. A run without Docker still reads `REDIS_URL`. An empty value, `memory://`, or a value
  redis-py cannot read whole now refuses startup, naming no part of it.
- `compose.yaml` hands `LMSTUDIO_API_KEY`, `OPENAI_API_KEY` and `GEMINI_API_KEY` over the same way, each through its
  own `_FILE` setting, and the settings hold them as secret values. The variable names in `.env` and the defaults are
  the same.
- Log lines and spans show every secret setting and the user part of any URL as `****`, through
  `ascend-python-common==2.2.0`.
- `ascend-python-common==2.1.0` adds information-only readiness probes
  (`advisory_probes`). This service passes none, so its `/ready` body is unchanged.
  Through 2.1.1 the MCP endpoint is counted under `handler="/mcp"` instead of `handler="none"` in
  the request metrics.
- The service follows the shared library version set through `ascend-python-common==2.0.0`
  (FastAPI 0.147.0, Starlette 1.9.0, uvicorn 0.54.0, FastMCP 4.1.1, MCP SDK 2.3.0,
  httpx2 2.14.0). The service's own `httpx2` dev pin is gone.
- The MCP server reports the service name and version in `initialize`.
- The `/mcp` endpoint accepts only allowed `Host` headers (`ascend-memory,localhost,127.0.0.1`)
  and no `Origin` header; a refused `Host` answers 421, a refused `Origin` answers 403.
- Every exported span carries the installed package version as `service.version`, read by the shared
  library. `compose.yaml` no longer sets `OTEL_RESOURCE_ATTRIBUTES` by hand, so the two cannot drift.

## [0.1.4] - <release date>

### Changed
- The service is built on `ascend-python-common==1.0.0` via `create_service_app`: shared problem bodies, settings
  base, logging, request correlation, tracing, readiness aggregation, rate limiting, security headers, and the
  startup banner frame. `Settings` subclasses `ServiceSettings`; the error registry maps `ValueError` to
  `validation` and everything else to `internal`.
- REST errors are problem bodies (`application/problem+json`) with `code` and `traceId`. Request validation
  failures answer `400` with code `validation` and an `errors` array sorted by `field` (was FastAPI's default
  unprocessable-content envelope). Unknown paths answer a problem `404` and wrong methods a problem `405` with `Allow`. Unexpected
  failures answer `500` with code `internal` and a fixed generic detail.
- MCP refusals are tool errors whose text starts with `<code>: ` (`validation: `, `internal: `). The previous
  `{"status": "error", "code": ...}` result objects are gone. The FastMCP server name is `ascend-memory`.
- `/health` answers `{"status": "ok", "service": "ascend-memory", "version": ...}`. `/ready` aggregates the
  `qdrant`, `embedding_api`, and `mem0_client` probes (3 s budget each, run at once) and answers `200`
  `{"status": "ready", ...}` or `503` `{"status": "not-ready", ...}`. `/health/legacy` is unchanged.
- Logging comes from the library: `LOG_LEVEL` is honoured, `LOG_FORMAT` selects `json` or `color`, lines start
  with `[ascend-memory]`. `src/config/logging_config.py`, `src/observability/request_context.py`, and the
  `log_config` argument of `uvicorn.run` are deleted.
- `RATE_LIMIT_DEFAULT` defaults to `6000/minute` on REST routes and MCP tools; `/health`, `/ready`, `/metrics`,
  and `tools/list` are never limited.
- Docs updated: `AGENTS.md`, `README.md`, arc42 pages 05, 08, 09, ADR-005, and e2e spec 1 with its template now
  assert the `400` problem body.

### Fixed
- The standalone `docker run` in `README.md` declares `--add-host=host.docker.internal:host-gateway`, so the container reaches LM Studio on Docker Engine for Linux. `fix-linux-docker-host-access`.
- The `QDRANT_HOST` row names the host gateway mapping. `fix-linux-docker-host-access`.
- The IDE Docker run configuration declares `--add-host=host.docker.internal:host-gateway`. `fix-linux-docker-host-access`.
- The configuration reference names `LOG_FORMAT`, `OTEL_SERVICE_NAME` and `OTEL_RESOURCE_ATTRIBUTES`. `fix-linux-docker-host-access`.

## [0.1.3] - 2026-10-01

### Changed
- OpenTelemetry goes from 1.42.1 to 1.44.0 (opentelemetry-api, opentelemetry-sdk,
  opentelemetry-exporter-otlp) and opentelemetry-instrumentation-fastapi from 0.63b1 to 0.65b0.
- httpx2 2.13.1 joins the development extras, because Starlette's test client, which the readiness tests
  use, now asks for httpx2 instead of httpx.
- The source is reformatted with ruff format at the configured 110 character line length. No behaviour
  changes.
- The test suite carries type annotations on its fixtures and tests, and patches mem0 and httpx directly
  instead of through the names the service modules import.

### Fixed
- The end-to-end prerequisites said the embedding backend could be LM Studio or OpenAI. Every insert and
  search request in the suite pins provider=openai, so the list now requires OpenAI and OPENAI_API_KEY on
  the container and says LM Studio is not needed.
- AGENTS.md gained the Linux and macOS commands beside the Windows ones, and the README gained a step that
  runs the tests with the 100 percent branch coverage gate.
- The install commands quote ".[dev]", because zsh reads an unquoted [dev] as a glob.
- Dashes in comments, docstrings, documentation, the Dockerfile, the agent skill file and the end-to-end
  specs are plain hyphens or commas now.
- The end-to-end README points at this module's own entry under the service suites of
  docs/E2E_RUN_SCENARIOS.md.

## [0.1.2]

### Fixed
- The MCP specs and templates described the session id as a UUID. The value is a 32 character
  hexadecimal id without hyphens, and the wording now says so.
- The PowerShell form of the MCP specs' JSON-body curl.exe blocks failed on pwsh 7.6.5 with a
  nested brace error and HTTP 400. Those blocks pass the body single-quoted now.
- The version in pyproject.toml and AGENTS.md lagged this changelog at 0.1.0. Both say 0.1.2.
- The MCP tools/list Bruno request only checked the four tool names, while end-to-end spec 4
  requires each tool to advertise a non-empty input schema, user_id on the three user-scoped tools
  and memory_id without user_id on memory_delete. The script asserts all of that now.

## [0.1.1]

### Fixed
- The documentation claimed three environment variables the code has never read, and named a
  Qdrant collection that exists only as an empty leftover while the live data sits in the
  dimension-suffixed collections. It now describes the provider table the code actually uses,
  which pins the embedding model, the dimension count and the collection per provider.
- Every command in the end-to-end specifications gained a Unix shell form beside the PowerShell
  one, so the runner no longer improvises a translation on each run, and the requests those specs
  drive assert response bodies rather than only a status code.

## [0.1.0]

### Added
- Changelog introduced for this module. No prior per-version history was tracked before
  this file, so consult git history for changes before this entry. This module is a
  semantic memory service exposing REST and MCP interfaces for storing, searching, and
  managing user-scoped memories, backed by mem0ai and a Qdrant vector database.
