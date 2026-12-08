# Changelog: ascend-audio-scribe

All notable changes to this project are documented in this file. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres to
[Semantic Versioning](https://semver.org/). Newest entry on top; the topmost `## [x.y.z]`
version is the current one. The release workflow reads it for the image tag and to guard
against re-publishing an already-released version, so keep it at the top and bump it
before every release. The `version` in `pyproject.toml` is a cosmetic label the release
workflow does not read; if the two ever disagree, this file wins for release purposes.

## [0.9.5] - <release date>

### Added
- `POST /api/v1/transcribe/tracks` and the MCP tool `transcribe_tracks` transcribe one meeting recorded as one audio
  file per speaker, all starting at the same moment, sent as one `.zip`. Examples are a Zoom recording with a separate
  audio file per participant and a Craig per-person download. Every `.m4a`, `.aac`, `.opus`, `.mp3`, `.wav`, `.flac`,
  `.ogg` or `.au` file in the zip is one track (`.aac` and `.opus` on this route only, the `/audacity` list is unchanged), other files and folders are ignored. The lines of all speakers are merged in time
  order as `[HH:MM:SS] [Speaker] text`, the same layout `/api/v1/transcribe/audacity` answers with. The route takes the
  same form fields, defaults, direct file answer (`transcript_tracks.md`), progress events and `RATE_LIMIT_TRANSCRIBE`
  limit as `/audacity`. The tool takes the address of the zip in `audio_uri`, never its bytes (ADR-001 amendment of
  2026-12-08).
- The speaker name is the file name without its extension, used as is, so name the files after the people before
  zipping them. `Anna.m4a` gives `Anna`, while the Zoom file `audioLukkSarna21138848889.m4a` gives
  `audioLukkSarna21138848889`. Two files with the same speaker name, such as `LukkSarna.m4a` and `LukkSarna.flac`, or
  `day1\Anna.m4a` and `day2\Anna.m4a` written with backslash folders, are refused with `400` and code `validation`,
  naming both files. The names are checked on the entry list of the zip before anything is unpacked, and only the audio
  files are unpacked. A zip with no audio file is refused the same way. The upload limit `MAX_UPLOAD_BYTES`, the
  download limit `MAX_DOWNLOAD_BYTES` and the unpacked size limit `MAX_ZIP_UNCOMPRESSED_BYTES`, counted over the audio
  files, apply. Every temporary file is removed on success, on failure and when the request is cancelled during the
  work. The log names a track by its number, never by its speaker name.
- `MAX_ZIP_ENTRIES` (default `1000`) limits the entries of a zip sent to `/audacity`, `/tracks`, `transcribe_audacity`
  or `transcribe_tracks`, checked on the entry list before anything is unpacked. `MAX_SPEAKER_TRACKS` (default `50`)
  limits the audio files of a zip sent to `/tracks` or `transcribe_tracks`. Both refuse with `400` and code
  `validation`, with the detail `The zip holds more than <limit> entries.` or
  `The zip holds more than <limit> speaker tracks.`
- When the graphics card runs out of memory while the local decoder works on a chunk, the chunk is decoded once more
  with `LOCAL_OOM_RETRY_BEAM_SIZE` and `LOCAL_OOM_RETRY_BEST_OF` (default `1` each), with one warning in the log that
  names no audio content and no speaker. Only the segments of the attempt that succeeds are kept. When the retry runs
  out of memory too, the request answers `503` with the new code `gpu_out_of_memory` and a fixed detail that tells the
  operator to free graphics card memory or use a smaller model. The progress stream shows the same detail
  and MCP refuses with `gpu_out_of_memory: `. It used to answer `500` with code `internal` (ADR-003 amendment of
  2026-12-08).

### Changed
- `BEAM_SIZE` now defaults to `5` instead of `10` and `BEST_OF` to `2` instead of `5`, so `large-v3` in float16 fits
  a consumer graphics card beside a desktop. Both are read from the environment and refused at startup outside `1` to
  `20` and `1` to `10`. `compose.yaml` passes them from `AUDIO_SCRIBE_BEAM_SIZE` and `AUDIO_SCRIBE_BEST_OF`, and the
  two retry settings from `AUDIO_SCRIBE_LOCAL_OOM_RETRY_BEAM_SIZE` and `AUDIO_SCRIBE_LOCAL_OOM_RETRY_BEST_OF`.
- When one track of `/audacity`, `/tracks`, `transcribe_audacity` or `transcribe_tracks` fails, the other tracks are
  cancelled and the request waits for them to end before it answers with the error of the failing track. They used to
  keep running after the answer, with their errors lost and their files already removed. A track still waiting for its
  turn is not started. The worker thread of a cancelled track is stopped and waited for with every provider: the local
  decoder stops between two segments, and the OpenAI and Hugging Face tracks send no further chunk to the paid API.
  The `/local` route and the MCP tool `transcribe_local` stop the same way, and a cancelled local transcription keeps
  the graphics card slot until its thread has ended, so the next request no longer starts while the old decode still
  holds memory. The `/local` progress stream logs a refusal such as `gpu_out_of_memory` as one warning with its code and
  no traceback, like the zip routes.
- A file that is not a zip, or a damaged zip, sent to `/audacity` or `/tracks`, with or without `stream`, or to
  `transcribe_audacity` or `transcribe_tracks`, is refused with `400` and code `validation` (a `validation: ` tool
  error on MCP) and the fixed detail `The file is not a valid zip.`, with no path and no inner zip error. It used to
  answer `500` with code `internal` and log a traceback.
- The zip extraction guard and the ffmpeg conversion moved out of the Audacity parser into
  `src/transcription/safe_zip.py` and `src/transcription/audio_conversion.py`, which both zip routes share (ADR-004
  amendment of 2026-12-08). The `413` detail of an oversized zip now reads `Zip uncompressed size exceeds <cap> bytes`
  instead of naming Audacity. The answers of `/audacity` are unchanged otherwise. `transcribe_audacity` and
  `transcribe_tracks` refuse a `provider` other than `local`, `openai` or `huggingface` with
  `validation: Unknown provider. Use one of: local, openai, huggingface.` before they download anything, where
  `transcribe_audacity` used to download and unpack the zip first and then answer `validation: Unknown provider: <value>`.
- A cancelled `/audacity` or `/tracks` request or `transcribe_audacity` or `transcribe_tracks` call no longer leaves its
  unpacked folder behind. The folder is removed when the request ends and again when the worker thread that unpacks
  or converts ends, and the extraction stops instead of creating the removed folder again. The audio length of the
  tracks is measured in a worker thread, so it no longer blocks other requests.
- A failed ffmpeg or ffprobe call is logged once, as one warning that names the binary and its exit code, with no
  traceback, no command line and no path. It still answers `500` with code `internal`. The Audacity parser no longer
  logs the path of the zip, and the merger logs the track number instead of the speaker name. The progress stream of a
  zip route logs only the error code of a refusal, not its detail.
- The Audacity parser logs a track by its number, such as `Track 1/2 extracted in 0.85s`, and a missing file by its
  track or clip number, never the track name or the file name, which are the names of the people in the recording.
  The answers and progress events of `/audacity` and `transcribe_audacity` are unchanged.
- `/local`, `/openai`, `/hf` and the MCP tools `transcribe_local`, `transcribe_openai` and `transcribe_hf` measure the
  audio length with ffprobe in a worker thread, with and without `stream`, so it no longer blocks other requests.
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
- The service no longer logs two pydantic `UserWarning` lines at every start about `MCP_DOWNLOAD_TIMEOUT_SECONDS` and `FETCH_MAX_REDIRECT_HOPS` shadowing the shared `McpFetchSettings`. Both settings keep their names, defaults and limits.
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
