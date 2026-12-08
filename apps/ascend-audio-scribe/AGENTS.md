# AGENTS.md

This file provides guidance to AI coding agents when working with code in this repository.

## Project Overview

ascend-audio-scribe is a speech-to-text microservice that dynamically selects transcription providers per-request: local (faster-whisper with GPU), OpenAI API, or Hugging Face Inference. It also supports multi-track Audacity project transcription and the transcription of a zip of one audio file per speaker (a Zoom recording with a separate audio file per participant, or a Craig per-person download), both with speaker-tagged chronological merging.

## Build & Run Commands

Every command below runs through this module's own virtual environment at `.venv/` (created via
`python -m venv .venv`, see README.md) - never the system Python or pip. Windows interpreter:
`.venv/Scripts/python.exe`; Linux/macOS: `.venv/bin/python`.

Platform support: `pytorch-requirements.txt` pins CUDA 12.6 builds of PyTorch, which exist only for Windows and Linux
on x86_64 and cannot be installed on macOS. The local (faster-whisper) backend therefore needs Windows or Linux with
an NVIDIA GPU. The OpenAI and Hugging Face backends need no PyTorch and work on any platform, including macOS. The
local backend imports `torch` only when it loads a model, and the test suite replaces `torch` with a stub, so on macOS
skip the PyTorch step and install the project alone. Everything else, the test suite included, then works.

Windows:

```bash
# Install dependencies (pytorch first, then the shared library, then the project)
.venv/Scripts/python.exe -m pip install -r pytorch-requirements.txt
.venv/Scripts/python.exe -m pip install -e ../../libs/ascend-python-common[fetch]
.venv/Scripts/python.exe -m pip install -e .[dev]

# Run the server (port 7017)
.venv/Scripts/python.exe -m uvicorn src.main:app --host 0.0.0.0 --port 7017 --reload

# Run all tests
.venv/Scripts/python.exe -m pytest

# Run a single test file
.venv/Scripts/python.exe -m pytest tests/transcription/test_openai_api_speach_to_text.py

# Run a single test
.venv/Scripts/python.exe -m pytest tests/transcription/test_openai_api_speach_to_text.py::test_name -v
```

Linux/macOS (the extra is quoted because zsh treats an unquoted `[dev]` as a glob):

```bash
# Install PyTorch first (Linux with an NVIDIA GPU only, skip this line on macOS)
.venv/bin/python -m pip install -r pytorch-requirements.txt

# Install the shared library first, then the project
.venv/bin/python -m pip install -e "../../libs/ascend-python-common[fetch]"
.venv/bin/python -m pip install -e ".[dev]"

# Run the server (port 7017)
.venv/bin/python -m uvicorn src.main:app --host 0.0.0.0 --port 7017 --reload

# Run all tests
.venv/bin/python -m pytest

# Run a single test file
.venv/bin/python -m pytest tests/transcription/test_openai_api_speach_to_text.py

# Run a single test
.venv/bin/python -m pytest tests/transcription/test_openai_api_speach_to_text.py::test_name -v
```

Docker, identical on every platform:

```bash
docker build -t ascend-audio-scribe:latest .
```

## Architecture

**Entry point**: `src/main.py` builds the FastAPI app with `create_service_app` from `ascend-python-common`, passing a `ServiceDefinition` with the service name, settings, MCP server, REST router, error registry, the `ffmpeg` and `tempdir` readiness probes, the transcript-cleanup lifespan, `ForceJSONUTF8Middleware`, per-tool transcribe rate limits, and the banner content. REST routes and the MCP server share the same port (7017).

**Dual API surface**:
- REST API (`src/api/rest/rest_endpoints.py`): File upload endpoints at `/api/v1/transcribe/{local,openai,hf,audacity,tracks}`. Supports SSE streaming (`stream=true`) and a direct `.md` file answer (`stream=false`), which is built in memory and never written to disk.
- MCP Server (`src/api/mcp/mcp_server.py`): FastMCP tools exposed at `/mcp` (Streamable HTTP), accepting `audio_uri` (file:// or http://). The tools are `transcribe_local`, `transcribe_openai`, `transcribe_hf`, `transcribe_audacity`, `transcribe_tracks` and `health`. `transcribe_tracks` takes the address of the zip of speaker tracks and never its bytes (ADR-001)

**Orchestration layer**: `src/scribe.py` is a thin facade that delegates to the three transcription backends. REST and MCP endpoints both call through this layer. Supports optional `progress_callback` for SSE streaming.

**Transcription backends** (`src/transcription/`):
- `local_speech_to_text.py` - faster-whisper, async generator yielding segments with timestamps
- `openai_api_speach_to_text.py` - OpenAI Whisper API, handles chunking for files >25MB, supports `progress_callback`
- `huggingface_api_speach_to_text.py` - HF Inference API, supports `progress_callback`
- `audacity_parser.py` - Extracts tracks from zipped Audacity projects (.aup + _data) using ffmpeg subprocess calls, supports both standard wavetracks and Craig Bot imports
- `tracks_parser.py` - Extracts the tracks of a zip of one audio file per speaker, all starting at the same moment, for `/api/v1/transcribe/tracks` and the MCP tool `transcribe_tracks`. Every file with an extension of `TRACK_AUDIO_EXTS` (`.au`, `.flac`, `.wav`, `.ogg`, `.mp3`, `.m4a`, and for this route only `.aac` and `.opus`, built from `VALID_AUDIO_EXTS`, which `/audacity` keeps unchanged) is one track, other files, folders and the macOS helper entries (`__MACOSX/`, names starting with `._`) are ignored. The speaker name is the file name without its extension, used as is, with nothing replaced or trimmed, so the files should be named after the people (`Anna.m4a` gives `Anna`, the Zoom file `audioLukkSarna21138848889.m4a` gives `audioLukkSarna21138848889`, the Craig file `1-LukkSarna.flac` gives `1-LukkSarna`). A backslash in a member name counts as a folder separator. The speaker track count (at most `MAX_SPEAKER_TRACKS`) and the names are checked on the entry list before anything is unpacked, and only the audio files are unpacked. Two files with the same speaker name are refused with a validation error naming both files, and a zip with no audio track is refused by the route or tool with `The zip holds no audio track.` Each track is converted to 16 kHz mono wav with no time offset
- `audio_conversion.py` - The ffmpeg runner and the 16 kHz mono wav conversion shared by both parsers, the ffprobe audio length helpers, plus `VALID_AUDIO_EXTS`. A failed or timed out call is logged once as a warning naming the binary and the exit code, and raised as `MediaToolError`, which carries no inner exception and maps to the fixed `internal` error
- `safe_zip.py` - The zip extraction shared by both parsers: zip-slip guard, `MAX_ZIP_UNCOMPRESSED_BYTES` cap, `MAX_ZIP_ENTRIES` cap checked on the entry list before anything is unpacked, a file that is not a zip or a damaged zip refused as a `ValueError` with the fixed detail `The file is not a valid zip.` and no zip error attached, flag-shaped member names renamed, an optional list of the members to unpack. It never creates the extraction folder, so it stops once the folder was removed. It returns every extracted file keyed by its member name
- `track_zip.py` - `TrackZipKind`, the extractor, temp folder prefix and no-tracks message of each zip kind (`AUDACITY_ZIP`, `TRACKS_ZIP`), shared by the REST routes and the MCP tools
- `conversation_merger.py` - Merges multi-track transcriptions chronologically with `[HH:MM:SS] [Speaker]` format, supports `progress_callback`. `TRANSCRIPTION_PROVIDERS` is the one list of accepted `provider` values, read by the REST form and the MCP tools. Its log lines name a track by its number

**Adapters** (`src/adapters/`):
- `file_service.py` - Temp file management for uploads
- `temp_workspace.py` - `TempWorkspace`, the temp folder and source file of one zip request. It runs the blocking work in worker threads and removes both when the request ends and again when the last worker ends, so a cancelled request leaves nothing behind
- `download_service.py` - Downloads audio from URIs (file://, http/https) for MCP tools
- `download_file_manager.py` - Manages the temporary transcript `.md` files of streamed requests (`stream=true`) for download with TTL-based cleanup

**Configuration**: `src/config/config.py` subclasses `ServiceSettings` with `McpFetchSettings` (`Settings` class), reads from env vars and `.env` file. `API_PORT` (default 7017) is the only port setting.

**Platform behavior** (via `ascend-python-common`, wired in `src/main.py` with `create_service_app`):
- REST errors are RFC 7807 problem bodies (`application/problem+json`) with `code` and `traceId`. Request validation failures answer `400` with code `validation` and an `errors` list sorted by `field`. `FileSizeExceededError` maps to `413` with code `file_too_large`, `UpstreamProviderError` to `502` with code `upstream_provider`, `GpuOutOfMemoryError` to `503` with code `gpu_out_of_memory` and a fixed detail that tells the operator to free graphics card memory or use a smaller model (an expected refusal, logged as one warning with no traceback, also shown as the stream error message), unexpected failures to `500` with code `internal` and a fixed detail. Unknown paths answer `404` with code `not_found`, wrong methods `405` with code `method_not_allowed` and an `Allow` header. Every body also carries `type`, `title`, `status`, and `instance`.
- MCP refusals are tool errors whose text starts with `<code>: ` (`validation: `, `gpu_out_of_memory: `, `internal: `). The MCP app is attached at the `/mcp` path only.
- `/health` answers `200 {"status": "ok", "service": "ascend-audio-scribe", "version": ...}` without touching a dependency. `/ready` aggregates the `ffmpeg` and `tempdir` probes and answers `200 {"status": "ready", ...}` or `503 {"status": "not-ready", ...}`. Probes run at once with a 3 s budget.
- Logging comes from the library (`LOG_LEVEL` honoured, `LOG_FORMAT` selects `json` or `color`, lines start with `[ascend-audio-scribe]`). There is no service `logging_config.py` and no `log_config` argument on `uvicorn.run`.
- `RATE_LIMIT_DEFAULT` defaults to `600/minute` and `RATE_LIMIT_TRANSCRIBE` to `60/minute` on the five transcription routes and tools; `/health`, `/ready`, `/metrics`, and `tools/list` are never limited.
- URI fetches go through the library guard (`check_fetch_uri` plus `guarded_get` with `PinnedResolver`): each redirect hop is re-checked, a public URL that redirects to a private address is refused with `validation`, and `file://` stays jailed to `MCP_FILE_URI_ROOT`.

## Code Conventions

- Always use absolute imports starting from `src` (e.g., `from src.config.config import settings`)
- Every package must have an `__init__.py`
- Use FastAPI for REST, FastMCP for MCP tools
- Type hints (PEP 484) on all function signatures
- Pydantic models for data validation and settings
- Logging format must start with `[ascend-audio-scribe]` (handled by `ascend-python-common` `configure_logging`, always true)
- Use async/await for I/O-bound operations
- Self-documenting code; avoid comments
- No magic numbers; extract to named constants or `Settings`
- Use guard clauses and early returns; avoid deep nesting
- Public methods should be concise; extract complex logic to private helpers
- Use global exception handlers over local try-catch
- When instrumenting new code (metrics, logs, or spans), follow [../../docs/OBSERVABILITY.md](../../docs/OBSERVABILITY.md)

## Key Configuration

- Environment variables: `OPENAI_API_KEY`, `HF_TOKEN`, `HF_HOME`
- `OPENAI_API_KEY_FILE`, `HF_TOKEN_FILE` - Path of a file holding `OPENAI_API_KEY` or `HF_TOKEN`, with the rules of `REDIS_URL_FILE`. Both keys are secret values. `compose.yaml` hands them over as the compose secret files `/run/secrets/openai_api_key` and `/run/secrets/hf_token` and never as variables, an empty file while one is unset (default: unset)
- `HF_TOKEN_PATH` - Path of a file holding the Hugging Face token, read by `huggingface_hub` itself for the model lookup it makes without the token of the service. `compose.yaml` sets it to `/run/secrets/hf_token`, and an empty file means no token (default: `token` in `HF_HOME`)
- `API_HOST` - Bind address (default: `0.0.0.0`)
- `API_PORT` - Service port (default: 7017)
- `AUDIO_SCRIBE_HOST_PORT` - Host port of the service (default: 7017)
- `LOG_LEVEL` - Logging level (default: `INFO`)
- `LOG_FORMAT` - Log format, `json` or `color` (default: `json`)
- `OTEL_EXPORTER_OTLP_ENDPOINT` - OTLP trace export endpoint, export whenever it is set, unset by default
- `OTEL_SDK_DISABLED` - OpenTelemetry's standard switch, `true` turns the SDK off
- `RATE_LIMIT_DEFAULT` - Flood-protection rate limit for REST routes and MCP tools (default: `600/minute`)
- `RATE_LIMIT_TRANSCRIBE` - Stricter limit on the five transcription routes and tools (default: `60/minute`)
- `REDIS_URL` - Shared storage for the rate limit windows, one budget per caller under the key prefix `ascend-audio-scribe` (default: `redis://127.0.0.1:6379/0`). A secret value. It must be a `redis://` or `rediss://` URL redis-py reads whole, with the rules of `ascend-web-hunter`, or the service refuses to start. `compose.yaml` hands it over as a compose secret file and never as a variable, with the default `redis://host.docker.internal:6379/0` when it is unset
- `REDIS_URL_FILE` - Path of a file holding `REDIS_URL`, read once when the settings load. One final line feed is dropped. Setting both is refused, and so is a file that is no regular file of at most 65536 bytes of UTF-8 text, naming the setting and never the value or the path. `compose.yaml` sets it to `/run/secrets/redis_url` (default: unset)
- `READINESS_PROBE_TIMEOUT_SECONDS` - Budget of each readiness probe (default: `3`)
- `STARTUP_PROBE_TIMEOUT_SECONDS` - Time each startup banner check may take (default: `2`)
- `SECURITY_HSTS_MAX_AGE_SECONDS` - `max-age` of the `strict-transport-security` response header (default: `63072000`)
- `FETCH_MAX_REDIRECT_HOPS` - Redirect hops the URI fetch guard follows (default: `10`)
- `ALLOWED_PRIVATE_HOSTS` - Hosts the URI fetch guard may reach even at a private address (default: empty)
- `MCP_ALLOWED_HOST_HEADERS` - Host names the `/mcp` endpoint accepts in the `Host` header, inbound check on the MCP endpoint only (default: `ascend-audio-scribe,localhost,127.0.0.1`). `ALLOWED_PRIVATE_HOSTS` is the outbound direction and one does not replace the other.
- `MCP_FILE_URI_ROOT` - Jail root for `file://` audio URIs (default: unset, `file://` refused)
- `MAX_ZIP_ENTRIES` - Most entries, files and folders together, a zip sent to `/audacity`, `/tracks`, `transcribe_audacity` or `transcribe_tracks` may hold, checked on the entry list before anything is unpacked. A larger zip answers `400` with code `validation` and the detail `The zip holds more than <limit> entries.` (default: `1000`)
- `BEAM_SIZE` - Beam search width of the local faster-whisper decoder, from `1` to `20`, refused at startup outside that range. `compose.yaml` passes it from `AUDIO_SCRIBE_BEAM_SIZE` (default: `5`)
- `BEST_OF` - Candidates the local decoder samples at each fallback temperature, from `1` to `10`, refused at startup outside that range. `compose.yaml` passes it from `AUDIO_SCRIBE_BEST_OF` (default: `2`)
- `LOCAL_OOM_RETRY_BEAM_SIZE` - Beam search width of the one retry of a chunk on which the graphics card ran out of memory, from `1` to `20`. When the retry runs out of memory too, the request answers `503` with code `gpu_out_of_memory`. `compose.yaml` passes it from `AUDIO_SCRIBE_LOCAL_OOM_RETRY_BEAM_SIZE` (default: `1`)
- `LOCAL_OOM_RETRY_BEST_OF` - `BEST_OF` of that one retry, from `1` to `10`. `compose.yaml` passes it from `AUDIO_SCRIBE_LOCAL_OOM_RETRY_BEST_OF` (default: `1`)
- `MAX_SPEAKER_TRACKS` - Most audio files, one per speaker, a zip sent to `/tracks` or `transcribe_tracks` may hold, checked before anything is unpacked. A zip with more answers `400` with code `validation` and the detail `The zip holds more than <limit> speaker tracks.` (default: `50`)

`API_HOST`, `API_PORT`, `LOG_LEVEL`, `LOG_FORMAT`, `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_SDK_DISABLED`, and `RATE_LIMIT_DEFAULT` are defined in the `ascend-python-common` `ServiceSettings` base class and subclassed in `src/config/config.py`.
- Settings singleton: `from src.config.config import settings`
- Default port: 7017
- Requires NVIDIA CUDA 12.6 + cuDNN for local transcription
- Requires `ffmpeg` system dependency for audio processing, Audacity track extraction and the conversion of speaker tracks

## Testing

- pytest with `pytest-asyncio` (asyncio_mode = "auto")
- pythonpath configured as `[".", "src"]` in pyproject.toml
- Test files mirror source structure under `tests/`

## Dependencies

Two-file approach:
- `pytorch-requirements.txt` - PyTorch pinned to CUDA 12.6 builds (install first)
- `pyproject.toml` - All other deps with frozen versions
