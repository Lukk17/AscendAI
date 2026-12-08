# Changelog: ascend-audio-scribe

All notable changes to this project are documented in this file. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres to
[Semantic Versioning](https://semver.org/). Newest entry on top; the topmost `## [x.y.z]`
version is the current one. The release workflow reads it for the image tag and to guard
against re-publishing an already-released version, so keep it at the top and bump it
before every release. The `version` in `pyproject.toml` is a cosmetic label the release
workflow does not read; if the two ever disagree, this file wins for release purposes.

## [0.9.5] - <release date>

### Changed
- The service pins `ascend-python-common==2.2.0`. `compose.yaml` hands `REDIS_URL` to the container as the compose
  secret file `/run/secrets/redis_url`, which the service reads through the new `REDIS_URL_FILE`, so it is no longer in
  the environment of any process. A run without Docker still reads `REDIS_URL`. An empty value, `memory://`, or a value
  redis-py cannot read whole now refuses startup, naming no part of it.
- `compose.yaml` hands `OPENAI_API_KEY` and `HF_TOKEN` over the same way, each through its own `_FILE` setting, and
  the settings hold them as secret values. The variable names in `.env` and the defaults are the same. `HF_TOKEN_PATH`
  names the same file, so the calls the Hugging Face client makes without a token of its own, such as the lookup of a
  private model, carry it too.
- Log lines and spans show every secret setting and the user part of any URL as `****`, through
  `ascend-python-common==2.2.0`.
- `ascend-python-common==2.1.0` adds information-only readiness probes
  (`advisory_probes`). This service passes none, so its `/ready` body is unchanged.
  Through 2.1.1 the MCP endpoint is counted under `handler="/mcp"` instead of `handler="none"` in
  the request metrics.
- The service follows the shared library version set through `ascend-python-common==2.0.0`
  (FastAPI 0.147.0, Starlette 1.9.0, uvicorn 0.54.0, FastMCP 4.1.1, MCP SDK 2.3.0,
  httpx2 2.14.0). The service's own `fastapi`, `fastmcp`, `uvicorn` and `httpx2` pins are gone.
- The MCP server reports the service name and version in `initialize`.
- The `/mcp` endpoint accepts only allowed `Host` headers (`ascend-audio-scribe,localhost,127.0.0.1`)
  and no `Origin` header; a refused `Host` answers 421, a refused `Origin` answers 403.
- Every exported span carries the installed package version as `service.version`, read by the shared
  library. `compose.yaml` no longer sets `OTEL_RESOURCE_ATTRIBUTES` by hand, so the two cannot drift.

### Fixed
- A transcription answered directly (`stream=false`) no longer leaves its transcript on disk until the download cleanup.
  The answer is built in memory and no file is written, so nothing is left when the client disconnects or sending fails.
  The status, headers, file name, content type and body are the same. A `Range` header on these `POST` routes is now
  ignored, as RFC 9110 requires. Streamed transcriptions (`stream=true`) keep their download file until it expires.
- Successful answers of rate limited routes no longer carry a `Retry-After` header, through
  `ascend-python-common==2.1.0`. A `Retry-After` a refusal sets on purpose is kept exactly as set. The
  `rate_limited` refusal answers the real seconds until the window resets as `Retry-After`, no longer a fixed
  `60`, together with `X-RateLimit-Limit`, `X-RateLimit-Remaining` and `X-RateLimit-Reset`.

## [0.9.4] - <release date>

### Changed
- The service is built on `ascend-python-common==1.0.0` via `create_service_app`: shared problem bodies, settings
  base, logging, request correlation, tracing, readiness aggregation, rate limiting, security headers, URI fetch
  guard, and the startup banner frame. `Settings` subclasses `ServiceSettings` with `McpFetchSettings`; the error
  registry maps `ValueError` to `validation`, `FileSizeExceededError` to `file_too_large`, `UpstreamProviderError`
  to `upstream_provider`, and everything else to `internal`.
- REST errors are problem bodies (`application/problem+json`) with `code` and `traceId`. Request validation
  failures answer `400` with code `validation` and an `errors` array sorted by `field` (was FastAPI's default
  unprocessable-content envelope). Unknown paths answer a problem `404` and wrong methods a problem `405` with `Allow`. Unexpected
  failures answer `500` with code `internal` and a fixed generic detail.
- MCP refusals are tool errors whose text starts with `<code>: ` (`validation: `, `file_too_large: `,
  `upstream_provider: `, `internal: `). The previous result objects with a `status` key are gone.
- `/health` answers `{"status": "ok", "service": "ascend-audio-scribe", "version": ...}`. `/ready` aggregates the
  `ffmpeg` and `tempdir` probes (3 s budget each, run at once) and answers `200` `{"status": "ready", ...}` or `503`
  `{"status": "not-ready", ...}`.
- Logging comes from the library: `LOG_LEVEL` is honoured, `LOG_FORMAT` selects `json` or `color`, lines start
  with `[ascend-audio-scribe]`. `src/config/logging_config.py`, `src/observability/request_context.py`, and the
  `log_config` argument of `uvicorn.run` are deleted.
- `RATE_LIMIT_DEFAULT` defaults to `600/minute` and `RATE_LIMIT_TRANSCRIBE` to `60/minute` on the four
  transcription routes and tools; `/health`, `/ready`, `/metrics`, and `tools/list` are never limited.
- `API_PORT` (default `7017`) is the only port setting. Downloads go through the library guard with redirect
  re-checking and address pinning; `file://` stays jailed to `MCP_FILE_URI_ROOT`.
- The allow list setting is now `ALLOWED_PRIVATE_HOSTS`, renamed on 2026-10-04 (owner answer 68.2, see ADR-001);
  the service refuses to start while the old name is set.
- Docs updated: `AGENTS.md`, `README.md`, ADR-001, ADR-002, and e2e spec 1 with its template now assert the `400`
  problem body.

### Fixed
- The `audio_uri_docker` Bruno variable carries the container-reachable object store address, the unused `audio_uri` is gone, and the README names Bruno instead of Postman. `fix-linux-docker-host-access`.

## [0.9.3] - 2026-10-01

### Changed
- OpenTelemetry goes from 1.42.1 to 1.44.0 (opentelemetry-api, opentelemetry-sdk,
  opentelemetry-exporter-otlp) and opentelemetry-instrumentation-fastapi from 0.63b1 to 0.65b0.
- httpx2 2.13.1 joins the development extras, because Starlette's test client now asks for httpx2
  instead of httpx.
- The source is reformatted with ruff format at the configured 110 character line length. No behaviour
  changes.
- The test suite carries type annotations on its helpers, fixtures and tests.

### Fixed
- The documentation did not say the local backend cannot run on macOS. AGENTS.md and the README now say
  that the pinned CUDA 12.6 PyTorch builds exist only for Windows and Linux on x86_64, that the OpenAI and
  Hugging Face backends work everywhere, and that on macOS the PyTorch step is skipped and the test suite
  still runs. AGENTS.md gains the Linux and macOS commands, and the README gains a step that runs the tests.
- The install commands quote ".[dev]", because zsh reads an unquoted [dev] as a glob.
- Dashes in comments, docstrings, documentation, the agent skill file, the architecture decisions and the
  end-to-end specs are plain hyphens or commas now.
- The end-to-end README points at this module's own entry under the service suites of
  docs/E2E_RUN_SCENARIOS.md.

## [0.9.2]

### Fixed
- An upstream provider failure, such as a gateway timeout from the hosted inference endpoint, was
  answered with 400 as though the caller had sent a bad request. Both hosted providers now answer
  502 through a dedicated upstream exception.
- The egress probe in end-to-end spec 2 told the runner to expect 200 from a request that carries
  no key and therefore always answers 401. The prose now says 401, that the probe proves egress
  only, and that the key itself is proven by the run step.
- The PowerShell form of the MCP specs' JSON-body curl.exe blocks failed on pwsh 7.6.5 with a
  nested brace error and HTTP 400. Those blocks pass the body single-quoted now.
- The three transcribe Bruno requests asserted JSON keys on the markdown file the endpoints
  return. They assert the markdown attachment contract now.
- The three transcribe Bruno requests sent an accept header of application/json while the
  endpoints answer text/markdown. The header now asks for text/markdown.
- The version in pyproject.toml and the FastAPI application lagged this changelog at 0.9.0. Both
  say 0.9.2, and the FastAPI application now reads its version from the installed package
  metadata at import time instead of a hardcoded literal, so pyproject.toml is the only place
  the version lives.
- The egress probe in end-to-end spec 2 still passed -f to curl, which turns the 401 the prose
  expects into exit code 22 and hides the status. The probe drops -f and prints the status.

## [0.9.1]

### Fixed
- Every command in the end-to-end specifications gained a Unix shell form beside the PowerShell
  one, so the runner no longer improvises a translation on each run, and the requests those specs
  drive assert response bodies rather than only a status code.
- The readme pointed at a hand-maintained request file that has been removed. It points at the
  shared Bruno collection that replaced it.
- The Hugging Face transcription path read its token from the raw environment variable while the
  guard that checks that path read the settings object. A token supplied through .env passed the
  guard and then failed at the call. Both now read the settings object, making the credential one
  source of truth, and a token in .env works end to end.

## [0.9.0]

### Added
- Changelog introduced for this module. No prior per-version history was tracked before
  this file, so consult git history for changes before this entry. This module is a
  speech-to-text microservice that selects a transcription backend per request (local
  faster-whisper, the OpenAI API, or Hugging Face Inference), including multi-track
  Audacity project transcription with speaker-tagged chronological merging.
