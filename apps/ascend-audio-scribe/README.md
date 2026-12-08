# ascend-audio-scribe

A dynamic speech-to-text service supporting local (faster-whisper), OpenAI, and Hugging Face models. The
transcription backend is chosen **per request** so the same deployment can serve all three.

---

### Table of Contents

- [API Documentation](#api-documentation)
- [Agent Skill](#agent-skill)
- [Prerequisites](#prerequisites)
- [Configuration](#configuration)
- [Running the Service](#running-the-service)
- [Making API Requests](#making-api-requests)
- [MCP Server Mode](#mcp-server-mode)
- [Dependencies](#dependencies)
- [Troubleshooting](#troubleshooting)
- [Docs map](#docs-map)

---

### API Documentation

The REST API is self-documenting via Swagger and Redoc. While the server is running:

- **Swagger UI**: [http://localhost:7017/docs](http://localhost:7017/docs)
- **Redoc**: [http://localhost:7017/redoc](http://localhost:7017/redoc)

---

### Agent Skill

A drop-in skill ships at [skills/ascend-audio-scribe/SKILL.md](skills/ascend-audio-scribe/SKILL.md). Copy
[skills/ascend-audio-scribe/](skills/ascend-audio-scribe/) into your agent's skills folder (`.claude/skills/`, `.agents/skills/`,
`.opencode/skills/`, etc.) and the agent will pick it up automatically.

The skill covers the five endpoints (`/local`, `/openai`, `/hf`, `/audacity`, `/tracks`), backend-selection guidance (when to
use which), the streaming SSE flow with `download_url`, the multi-track Audacity / Craig-Bot zip workflow, and the zip of one audio file per speaker. Base
URL is intentionally left out (varies per environment); the agent runtime provides it.

When you change endpoint shapes here, update the SKILL.md so downstream agents stay accurate.

---

### Prerequisites

Platform support: [pytorch-requirements.txt](pytorch-requirements.txt) pins CUDA 12.6 builds of PyTorch, published
only for Windows and Linux on x86_64, so they cannot be installed on macOS. The local (faster-whisper) backend needs
Windows or Linux with an NVIDIA GPU. The OpenAI and Hugging Face backends need no PyTorch and work on any platform,
macOS included. The CUDA, cuDNN and PyTorch items below apply only to the local backend.

- **Python 3.11**
- **Nvidia CUDA 12.6** ([download](https://developer.nvidia.com/cuda-12-6-0-download-archive))
- **cuDNN 9.x** ([download](https://developer.nvidia.com/cudnn-downloads))
- **PyTorch** with CUDA 12.6 builds ([install guide](https://pytorch.org/get-started/locally/))
- **ffmpeg** for audio processing

Linux cuDNN install (Ubuntu 24.04):

```bash
wget https://developer.download.nvidia.com/compute/cudnn/9.16.0/local_installers/cudnn-local-repo-ubuntu2404-9.16.0_1.0-1_amd64.deb
```

```bash
sudo dpkg -i cudnn-local-repo-ubuntu2404-9.16.0_1.0-1_amd64.deb
```

```bash
sudo cp /var/cudnn-local-repo-ubuntu2404-9.16.0/cudnn-*-keyring.gpg /usr/share/keyrings/
```

```bash
sudo apt-get update
```

```bash
sudo apt-get -y install cudnn9-cuda-12
```

ffmpeg install. Linux:

```bash
sudo apt install ffmpeg
```

Windows:

```powershell
choco install ffmpeg
```

Python packages live on [pypi.org](https://pypi.org).

---

### Configuration

Settings live in [src/config/config.py](src/config/config.py) (pydantic-settings, reads `.env` automatically). For
local development, set these in your OS environment so they survive shell restarts and don't end up in source control:

- `OPENAI_API_KEY`. (Secret) OpenAI API key. See [platform.openai.com](https://platform.openai.com/settings/organization/api-keys).
- `HF_TOKEN`. (Secret) Hugging Face token. Required for downloading models and for the Hugging Face provider.
  See [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens).
- `OPENAI_API_KEY_FILE`, `HF_TOKEN_FILE`. Path of a file holding the key, instead of the variable. `compose.yaml` hands
  both keys over this way.
- `HF_TOKEN_PATH`. Path of a file holding the Hugging Face token, read by the Hugging Face client itself when it looks
  up a model. Set it to the same file as `HF_TOKEN_FILE`, otherwise a private model is not found. `compose.yaml` does.
- `HF_HOME`. Local directory where Hugging Face caches downloaded models. Prevents re-downloading large models
  every restart.
- `ALLOWED_PRIVATE_HOSTS`. Comma separated host names the URI fetch guard may reach even at a private address
  (default: empty, so only public addresses are fetched). `compose.yaml` sets `host.docker.internal,localhost,127.0.0.1`
  so an MCP `audio_uri` can reach the host-published S3-compatible object store. It is the outbound direction and a
  different setting from the inbound `MCP_ALLOWED_HOST_HEADERS`.
- `MAX_ZIP_ENTRIES`. Most entries a zip sent to `/audacity`, `/tracks`, `transcribe_audacity` or `transcribe_tracks` may
  hold, files and folders together. It is checked on the entry list before anything is unpacked, and a larger zip is
  refused with `400`, code `validation` and the detail `The zip holds more than <limit> entries.` (default: `1000`).
- `MAX_SPEAKER_TRACKS`. Most audio files, one per speaker, a zip sent to `/tracks` or `transcribe_tracks` may hold. It
  is checked before anything is unpacked, and a zip with more is refused with `400`, code `validation` and the detail
  `The zip holds more than <limit> speaker tracks.` (default: `50`).
- `BEAM_SIZE`. Beam search width of the local faster-whisper decoder, from `1` to `20` (default: `5`). `BEST_OF`.
  Candidates the local decoder samples at each fallback temperature, from `1` to `10` (default: `2`). A value outside
  the range refuses startup. Lower values use less graphics card memory. `compose.yaml` passes them from
  `AUDIO_SCRIBE_BEAM_SIZE` and `AUDIO_SCRIBE_BEST_OF`.
- `LOCAL_OOM_RETRY_BEAM_SIZE`, `LOCAL_OOM_RETRY_BEST_OF`. `BEAM_SIZE` and `BEST_OF` of the one retry of a chunk on which
  the graphics card ran out of memory (default: `1` each, same ranges). When the retry runs out of memory too, the
  request is refused with `503` and code `gpu_out_of_memory`. `compose.yaml` passes them from
  `AUDIO_SCRIBE_LOCAL_OOM_RETRY_BEAM_SIZE` and `AUDIO_SCRIBE_LOCAL_OOM_RETRY_BEST_OF`.

When you POST a transcription request you still pass the public model identifier in the `model` field; the
`transformers` library transparently maps it to the cached files under `HF_HOME`.

Examples. Linux: add this to `~/.profile`.

```bash
export OPENAI_API_KEY="sk-..."
```

```bash
export HF_TOKEN="hf_..."
```

```bash
export HF_HOME="/mnt/01D8E3D9B5224500/Development/AI/hf-cache"
```

Windows: set `HF_HOME` in System Properties → Environment Variables, e.g. `HF_HOME=D:\Development\AI\hf-cache`.

---

### Running the Service

#### As a standard Python app

Suitable for local development. Ensure the env vars above are set first.

**1. Install dependencies.** From the `apps/ascend-audio-scribe/` directory:

Bash:

```bash
python -m venv .venv
```

```bash
source .venv/bin/activate
```

PyTorch, on Linux with an NVIDIA GPU only. Skip this step on macOS, where the local backend is unavailable:

```bash
pip install -r pytorch-requirements.txt
```

```bash
pip install -e "../../libs/ascend-python-common[fetch]"
```

```bash
pip install -e ".[dev]"
```

PowerShell:

```powershell
python -m venv .venv
```

```powershell
.\.venv\Scripts\activate.ps1
```

```powershell
pip install -r pytorch-requirements.txt
```

```powershell
pip install -e ../../libs/ascend-python-common[fetch]
```

```powershell
pip install -e .[dev]
```

The `-e` flag installs in editable mode so source edits show up without reinstall.

**2. Run the uvicorn server.**

```bash
uvicorn src.main:app --host 0.0.0.0 --port 7017 --reload
```

**3. Run the tests.** The suite enforces 100 percent branch coverage through `pyproject.toml` and fails below it. It
replaces `torch` with a stub, so it also runs on macOS without PyTorch. It calls the venv's interpreter by path, so it
works whether or not the venv is activated.

Bash:

```bash
.venv/bin/python -m pytest
```

PowerShell:

```powershell
.venv\Scripts\python.exe -m pytest
```

#### With Docker (recommended)

The service is wired into the main `compose.yaml` at the repo root as `ascend-audio-scribe`. Run every compose command
against the main file (no `-f` flag).

Start (or rebuild) just this service from the repo root:

```bash
docker compose up -d --build ascend-audio-scribe
```

Tail the logs:

```bash
docker logs --tail 80 -f ascend-audio-scribe
```

Force a clean recreate after a Dockerfile or env-var change:

```bash
docker compose up -d --build --force-recreate ascend-audio-scribe
```

**Standalone build, when iterating outside compose.**

```bash
docker build -t ascend-audio-scribe:latest .
```

**Tag and push (optional).**

Bash:

```bash
docker tag ascend-ai-ascend-audio-scribe:latest lukk17/ascend-ai-ascend-audio-scribe:v0.0.1
```

```bash
docker push lukk17/ascend-ai-ascend-audio-scribe:v0.0.1
```

PowerShell:

```powershell
docker tag ascend-ai-ascend-audio-scribe:latest lukk17/ascend-ai-ascend-audio-scribe:v0.0.1
```

```powershell
docker push lukk17/ascend-ai-ascend-audio-scribe:v0.0.1
```

**3. Run the container.** `--gpus all` is required for local transcription on the GPU. `-v ~/hf-cache:/hf-cache`
mounts a host directory so the model cache survives container restarts.

Bash:

```bash
docker run -d --name ascend-audio-scribe --gpus all -p 7017:7017 -e OPENAI_API_KEY="sk-..." -e HF_TOKEN="hf_..." -e HF_HOME=/hf-cache -v ~/hf-cache:/hf-cache ascend-audio-scribe:latest
```

PowerShell:

```powershell
docker run -d --name ascend-audio-scribe --gpus all -p 7017:7017 -e OPENAI_API_KEY="sk-..." -e HF_TOKEN="hf_..." -e HF_HOME=/hf-cache -v "D:/path/to/your/hf-cache:/hf-cache" ascend-audio-scribe:latest
```

---

### Making API Requests

#### REST client

For ad-hoc testing, the Bruno collection at [docs/api/request/AscendAI/transcribe/](../../docs/api/request/AscendAI/transcribe/) and [docs/api/request/AscendAI/mcp/audio-scribe/](../../docs/api/request/AscendAI/mcp/audio-scribe/) contains ready-to-use requests for both standard API calls and MCP protocol interactions.

Change to the Bruno collection root:

```bash
cd docs/api/request/AscendAI
```

Run a request:

```bash
bru run "transcribe/testing/transcribe-openai-canary.yml" --env ascend-local
```

#### Local transcription

Uses `faster-whisper` and requires a pre-converted model.

Form fields:

- `model`. e.g. `Systran/faster-whisper-large-v3`.
- `language`. Optional, e.g. `en`, `pl`.
- `with_timestamps`. Optional `true` or `false`. Defaults to `true`.

Bash:

```bash
curl -X POST "http://localhost:7017/api/v1/transcribe/local" -H "Content-Type: multipart/form-data" -F "file=@$HOME/Desktop/audio.wav" -F "model=Systran/faster-whisper-large-v3" -F "language=en" -F "with_timestamps=false"
```

PowerShell:

```powershell
curl.exe -X POST "http://localhost:7017/api/v1/transcribe/local" -H "Content-Type: multipart/form-data" -F "file=@$env:USERPROFILE\Desktop\audio.wav" -F "model=Systran/faster-whisper-large-v3" -F "language=en" -F "with_timestamps=false"
```

#### OpenAI transcription

Form fields:

- `model`. e.g. `whisper-1`.
- `language`. Optional, e.g. `en`, `pl`.

Bash:

```bash
curl -X POST "http://localhost:7017/api/v1/transcribe/openai" -H "Content-Type: multipart/form-data" -F "file=@$HOME/Desktop/audio.wav" -F "model=whisper-1" -F "language=en"
```

PowerShell:

```powershell
curl.exe -X POST "http://localhost:7017/api/v1/transcribe/openai" -H "Content-Type: multipart/form-data" -F "file=@$env:USERPROFILE\Desktop\audio.wav" -F "model=whisper-1" -F "language=en"
```

#### Hugging Face transcription

Form fields:

- `model`. e.g. `openai/whisper-large-v3`.
- `hf_provider`. Optional, defaults to `hf-inference`.

Bash:

```bash
curl -X POST "http://localhost:7017/api/v1/transcribe/hf" -H "Content-Type: multipart/form-data" -F "file=@$HOME/Desktop/audio.wav" -F "model=openai/whisper-large-v3"
```

PowerShell:

```powershell
curl.exe -X POST "http://localhost:7017/api/v1/transcribe/hf" -H "Content-Type: multipart/form-data" -F "file=@$env:USERPROFILE\Desktop\audio.wav" -F "model=openai/whisper-large-v3"
```

#### Speaker tracks transcription

`POST /api/v1/transcribe/tracks` transcribes one meeting that was recorded as several audio files, one file per speaker, all starting at the same moment. Examples are a Zoom recording made with "Record a separate audio file for each participant" and a Craig per-person download. Put all the files into one `.zip` and upload it as the `file` field. The service transcribes every track and merges all lines in time order, one line per segment, in the same layout as `/api/v1/transcribe/audacity`:

```text
[00:00:01] [Anna] Good morning, everyone.
[00:00:04] [Piotr] Morning. Shall we start with the budget?
```

The zip layout:

- Every file with the extension `.m4a`, `.aac`, `.opus`, `.mp3`, `.wav`, `.flac`, `.ogg` or `.au` is one track. The files may sit in folders inside the zip. `.aac` and `.opus` are accepted here only, not in an Audacity project for `/audacity`.
- Zip only the files of the single participants. The recording folder of Zoom also holds one mixed audio file of everyone, and that file would become one more speaker.
- Other files are ignored and never unpacked, for example the info text file Craig adds. Folders are ignored, and so are the macOS helper entries under `__MACOSX/` and names that start with `._`.
- A zip with no audio track is refused with `400` and code `validation`.
- A zip with more than `MAX_ZIP_ENTRIES` entries (default `1000`) or more than `MAX_SPEAKER_TRACKS` audio files (default `50`) is refused with `400` and code `validation` before anything is unpacked.
- A file that is not a zip, or a damaged zip, is refused with `400`, code `validation` and the detail `The file is not a valid zip.`, on `/tracks` and `/audacity` alike.

The speaker name is the file name without its extension, used as is. Nothing is replaced, removed or trimmed. So name the files after the people before you zip them. `Anna.m4a` gives the speaker `Anna`. A Zoom file keeps its full name: `audioLukkSarna21138848889.m4a` gives the speaker `audioLukkSarna21138848889`, so rename it to `LukkSarna.m4a` first if you want the line tag `[LukkSarna]`. A Craig file `1-LukkSarna.flac` gives the speaker `1-LukkSarna`. When two files give the same speaker name, for example `LukkSarna.m4a` and `LukkSarna.flac`, or the same file name in two folders, the request is refused with `400` and code `validation`, and the detail names both files. A folder written with a backslash counts as a folder too, so `day1\Anna.m4a` and `day2\Anna.m4a` both give the speaker `Anna`. The speaker names are checked before anything is unpacked.

Each track is converted to 16 kHz mono wav with ffmpeg before transcription. The tracks are not shifted in time, because they all start together. The upload limit is `MAX_UPLOAD_BYTES` and the unpacked size limit is `MAX_ZIP_UNCOMPRESSED_BYTES`, counted over the audio files only, the same limits as `/audacity`, and both answer `413` with code `file_too_large`. Every temporary file and folder is removed after the request, on success, on failure and when the client goes away during the work. The route shares the `RATE_LIMIT_TRANSCRIBE` limit with the other transcription routes.

Form fields, with the same defaults as `/audacity`:

- `file`. The `.zip`.
- `provider`. `local`, `openai` or `huggingface`. Default: `local`.
- `model`. Default: `Systran/faster-whisper-large-v3`. Pass a model of the chosen provider, for example `whisper-1` with `openai`.
- `language`. Optional, e.g. `en`, `pl`.
- `hf_provider`. Optional, defaults to `hf-inference`. Read only with `provider=huggingface`.
- `stream`. Optional `true` or `false`. Defaults to `false`, which answers with the transcript file `transcript_tracks.md`. `true` answers with progress events and a `download_url` at the end.

Bash:

```bash
curl -X POST "http://localhost:7017/api/v1/transcribe/tracks" -H "Content-Type: multipart/form-data" -F "file=@$HOME/Desktop/meeting.zip" -F "provider=openai" -F "model=whisper-1" -F "language=en"
```

PowerShell:

```powershell
curl.exe -X POST "http://localhost:7017/api/v1/transcribe/tracks" -H "Content-Type: multipart/form-data" -F "file=@$env:USERPROFILE\Desktop\meeting.zip" -F "provider=openai" -F "model=whisper-1" -F "language=en"
```

#### Where the transcript is kept

- `stream=false` (the default). The transcript is the answer itself. The service builds it in memory and never writes it to disk.
- `stream=true`. The transcript is a temporary file behind the `download_url` of the final event. The link can be used more than once for `DOWNLOAD_FILE_TTL_SECONDS` (default `300`). After that it answers `404`, and a cleanup that runs every `DOWNLOAD_CLEANUP_INTERVAL_SECONDS` (default `75`) deletes the file.
- MCP tools. The transcript is in the tool result and is never written to disk.

---

### MCP Server Mode

The MCP server is integrated into the main application on the same port.

**Exposed MCP tools:**

- `health()`
- `transcribe_local(audio_uri, model, language, with_timestamps)`
- `transcribe_openai(audio_uri, model, language)`
- `transcribe_hf(audio_uri, model, hf_provider)`
- `transcribe_audacity(audio_uri, provider, model, language, hf_provider)`
- `transcribe_tracks(audio_uri, provider, model, language, hf_provider)`

#### How to use

Streamable HTTP (bidirectional over HTTP):

- Endpoint: `POST http://localhost:7017/mcp`
- Headers: `Content-Type: application/json` and `Accept: application/json, text/event-stream`

#### Example MCP client config

```json
{
  "mcpServers": {
    "ascend-audio-scribe": {
      "type": "streamable",
      "url": "http://localhost:7017/mcp"
    }
  }
}
```

#### Using audio URIs in MCP

The MCP tools accept an `audio_uri` argument supporting both local files and HTTP(S) URLs.

> [!NOTE]
> **Docker users (Bruno).** When testing with the provided Bruno collection against a Docker container, use the
> `{{audio_uri_docker}}` variable (resolves to `http://host.docker.internal:...`) instead of `{{audio_uri}}` in the
> request body. Using `localhost` from inside the container will fail.

**1. Local files (`file://`)**

Path to a file on the server's local filesystem.

- Windows: `file:///C:/Users/User/Desktop/audio.wav`
- Linux / macOS: `file:///home/user/audio.wav`
- Docker: `file:///audio/audio.wav` (ensure the file is mounted into the container)

**2. HTTP / HTTPS URLs**

The MCP server downloads HTTP / HTTPS URLs to a temporary file before processing. Useful when running in Docker or a
different environment from the audio source.

To expose a local directory to the MCP server, run `http-server` (requires Node.js):

Bash:

```bash
npm install -g http-server
```

```bash
http-server -p 9999
```

PowerShell:

```powershell
npm install -g http-server
```

```powershell
http-server -p 9999
```

If your file lives at `./audio/audio.wav` relative to where you ran the command, the URI is
`http://localhost:9999/audio/audio.wav` (or your LAN IP when accessing from a Docker container).

**3. Object storage (S3-compatible)**

The AscendAI platform runs an S3-compatible object store locally, on host port `4566`.
It answers unauthenticated on every verb, so there's no bucket policy to set and no client to install.

Create the bucket and upload a file with a plain `curl`, or use the web UI of the separate `floci-ui` container of the local development stack at `http://localhost:4500`.

Bash:

```bash
curl -X PUT http://localhost:4566/public-audio
```

```bash
curl -X PUT --data-binary "@audio.wav" http://localhost:4566/public-audio/audio.wav
```

PowerShell:

```powershell
curl.exe -X PUT http://localhost:4566/public-audio
```

```powershell
curl.exe -X PUT --data-binary "@audio.wav" http://localhost:4566/public-audio/audio.wav
```

Use the URI:

- Inside the Docker network: `http://host.docker.internal:4566/public-audio/audio.wav`
- From localhost: `http://localhost:4566/public-audio/audio.wav`

For a file in a subdirectory, extend the object key in the URI (e.g. `public-audio/test/audio.wav`).

#### Example prompts

Once connected to an LLM (e.g. via AnythingLLM), trigger the tools with natural language:

> "Transcribe the audio file at `http://localhost:9999/audio/audio.wav` using the local model."

> "Please use OpenAI to transcribe this file: `file:///C:/Users/Me/Desktop/audio.wav`."

> "Transcribe `https://example.com/audio.wav` using the Hugging Face provider."

#### Tool parameters

When using the tools (MCP or direct API), specify the following parameters. Defaults differ slightly between the
standard Python app and the MCP server.

`transcribe_local`:

- `audio_uri` (MCP) / `file_path` (REST). Path or URI to the audio file.
- `model`. Path to the faster-whisper model. Default: `Systran/faster-whisper-large-v3`.
- `language`. ISO 639-1 code (e.g. `en`, `pl`). Default: `en`.
- `with_timestamps`. Boolean. MCP default `True` (returns segments with start / end times). REST default `False`
  (full text only).

`transcribe_openai`:

- `audio_uri`. Path or URI.
- `model`. OpenAI model name. Default: `whisper-1`.
- `language`. ISO 639-1 code.

`transcribe_hf`:

- `audio_uri`. Path or URI.
- `model`. Hugging Face model ID. Default: `openai/whisper-large-v3`.
- `hf_provider`. Provider type. Default: `hf-inference`.

`transcribe_tracks`:

- `audio_uri`. Address of the `.zip` of one audio file per speaker, `http(s)://` or a jailed `file://`, the same rules as every other tool. The zip itself is never sent over MCP.
- `provider`, `model`, `language`, `hf_provider`. The same meaning and defaults as the `/api/v1/transcribe/tracks` form fields. A `provider` other than `local`, `openai` or `huggingface` is refused with `validation: Unknown provider. Use one of: local, openai, huggingface.` before anything is downloaded, and `transcribe_audacity` refuses it the same way.
- The zip layout, the speaker names, the refusals and the limits are those of [Speaker tracks transcription](#speaker-tracks-transcription). The download limit is `MAX_DOWNLOAD_BYTES`.

---

### Observability

Four diagnostic surfaces follow the platform's standard observability stack:

- `GET /health` - liveness probe. Always returns `200 {"status": "ok", "service": "ascend-audio-scribe", "version": ...}` once uvicorn has bound, regardless of upstream state. Targeted by the Docker
  `HEALTHCHECK` and the `docker-compose` healthcheck. Kubernetes liveness probes should hit this.
- `GET /ready` - readiness probe. Checks `ffmpeg` and `ffprobe` are on PATH and the system temp dir is writable. Probes run at once with a 3 s budget through the `ascend-python-common` readiness aggregator.
  Returns `200 {"status": "ready", "service": "ascend-audio-scribe", "version": ..., "checks": {...}}` when every probe is ok or skipped, otherwise `503 {"status": "not-ready", ...}` with the same shape.
- `GET /metrics` - Prometheus payload. Counters labelled `provider={local,openai,huggingface}` and `outcome` for
  request totals + bytes processed, plus per-operation duration histograms. Audacity track count and ffmpeg
  invocation counters are also exposed.
- `X-Request-ID` middleware - every request echoes (or generates) a correlation ID, injected into every log line for that
  request, so requests can be reassembled from log aggregation without bespoke tracing plumbing. Log lines start with
  `[ascend-audio-scribe]` and honour `LOG_LEVEL`; `LOG_FORMAT` selects `json` (containers) or `color` (local runs). Logging comes from `ascend-python-common`.

### Error contract

All errors use [RFC 7807](https://www.rfc-editor.org/rfc/rfc7807) problem documents with `Content-Type:
application/problem+json`.

- `400` - validation failure (`ValueError` raised in the request lifecycle, e.g. unsafe URI, unsupported provider,
  missing API key, a file that is not a valid zip, or a request the router cannot validate). Body includes `code: "validation"`, `detail` with the service-authored failure reason, and an `errors` array sorted by `field` (each entry has `field` and `message`) when the router rejects the request.
- `404` - unknown path (`code: "not_found"`). `405` - wrong method (`code: "method_not_allowed"`, with an `Allow` header).
- `413` - upload, download, or unpacked zip (Audacity project or speaker tracks) exceeds the configured size cap (`MAX_UPLOAD_BYTES`,
  `MAX_DOWNLOAD_BYTES`, `MAX_ZIP_UNCOMPRESSED_BYTES`; all default 5 GiB) with code `file_too_large`.
- `502` - upstream transcription provider failure with code `upstream_provider` and the service-authored detail.
- `503` - the graphics card ran out of memory in the local decoder, also on the one retry with `LOCAL_OOM_RETRY_BEAM_SIZE`
  and `LOCAL_OOM_RETRY_BEST_OF`, with code `gpu_out_of_memory` and a fixed detail that tells the operator to free
  graphics card memory or use a smaller model. The progress stream shows the same detail.
- `500` - unhandled exception with code `internal` and a fixed generic detail. Body intentionally omits the exception message so upstream stack traces or DSNs never reach the
  caller. Full diagnostics live in the service logs, correlated by `X-Request-ID` and `traceId`.

Every body also carries `type`, `title`, `status`, `instance`, and `traceId` (32 lower case hex characters).

MCP refusals are tool errors instead of HTTP status codes (MCP tool results are JSON). The error text starts with
the registry code: `validation: ...` for refused input, `file_too_large: ...` for over-cap downloads, `upstream_provider: ...` for provider failures, `gpu_out_of_memory: ...` when the graphics card runs out of memory, `internal: ...` for unexpected failures.

On success, the five `transcribe_*` tools return a flat envelope, single-encoded, with no nested JSON string to
parse: `{"status": "success", "source": "...", "model": "...", "language": "...", "transcription": "..."}`. `source`
is the provider that produced the result (`local`, `openai`, `huggingface`, or the `provider` argument for
`transcribe_audacity` and `transcribe_tracks`). `language` is only present for `transcribe_local`, `transcribe_openai`,
`transcribe_audacity` and `transcribe_tracks`. `transcribe_hf` reports `provider` (the Hugging Face inference provider) in its place instead.
`transcription` is a string, except for `transcribe_local` with `with_timestamps=true`, where it is a list of
`{"text": "...", "timestamp": [start, end]}` objects.

### Startup readiness banner

On startup, [src/config/startup_banner.py](src/config/startup_banner.py) passes the art text, content lines, and probe results into the `ascend-python-common` banner frame, which emits a single multi-line INFO log entry with an
ANSI Shadow `AUDIO SCRIBE` banner, access URLs, API-key state for OpenAI and Hugging Face, live HTTP probe results,
and the list of observability and REST endpoints. Shared convention with every other long-running service in the
repo. See [.agents/skills/coding-standards/SKILL.md](../../.agents/skills/coding-standards/SKILL.md).

---

### Dependencies

The project uses a two-file approach to keep GPU builds reproducible.

- [pytorch-requirements.txt](pytorch-requirements.txt). PyTorch and related libraries pinned to CUDA 12.6 builds.
  Install this first.
- [pyproject.toml](pyproject.toml). All other dependencies with frozen versions.

To update non-PyTorch dependencies, edit [pyproject.toml](pyproject.toml).

---

### Troubleshooting

#### Checking library versions

Nvidia drivers:

```bash
nvidia-smi
```

Torch CUDA availability:

```python
import torch
print(torch.cuda.is_available())
```

cuDNN version through torch:

```python
import torch
print(torch.backends.cudnn.version())
```

#### Hugging Face symlinks warning on Windows

You may see a `UserWarning` about symlinks not being supported. The `huggingface_hub` library uses symbolic links by
default to manage its cache efficiently. Standard Windows user accounts can't create symlinks without special
permissions. It's a warning, not an error; the cache still works but uses more disk space.

Option 1 (recommended): disable the warning with an env var.

```text
HF_HUB_DISABLE_SYMLINKS_WARNING=1
```

Option 2: enable Developer Mode in Windows. Settings → System → Advanced → For developers → toggle Developer Mode on.
Restart your terminal or IDE for the change to take effect.

#### Reinstalling Python dependencies

Terminal in your activated virtual environment.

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

PyTorch, on Linux with an NVIDIA GPU only. Skip this step on macOS:

```bash
python -m pip install --no-cache-dir -r pytorch-requirements.txt
```

```bash
python -m pip install --no-cache-dir .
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
python -m pip install --no-cache-dir -r pytorch-requirements.txt
```

```powershell
python -m pip install --no-cache-dir .
```

---

### Docs map

| File                                                                       | What's in it                                                |
| :------------------------------------------------------------------------- | :---------------------------------------------------------- |
| [AGENTS.md](AGENTS.md)                                                     | Module-level instructions for AI coding agents.             |
| [pyproject.toml](pyproject.toml)                                           | Non-PyTorch deps, project version.                          |
| [pytorch-requirements.txt](pytorch-requirements.txt)                       | PyTorch pinned to CUDA 12.6 builds.                         |
| [src/main.py](src/main.py)                                                 | FastAPI app, lifespan, uvicorn entry.                       |
| [src/config/config.py](src/config/config.py)                               | Settings (OpenAI / HF / cache paths / model defaults).      |
| [src/config/startup_banner.py](src/config/startup_banner.py)               | Startup readiness banner.                                   |
| [src/transcription/](src/transcription/)                                   | Local / OpenAI / HF backends, the Audacity and speaker tracks parsers, the merger. |
| [src/api/rest/rest_endpoints.py](src/api/rest/rest_endpoints.py)           | REST endpoints under `/api/v1/transcribe/*`.                |
| [src/api/mcp/mcp_server.py](src/api/mcp/mcp_server.py)                     | FastMCP tool definitions.                                   |
| [docs/api/request/AscendAI/transcribe/](../../docs/api/request/AscendAI/transcribe/) and [docs/api/request/AscendAI/mcp/audio-scribe/](../../docs/api/request/AscendAI/mcp/audio-scribe/) | Example REST + MCP requests in the Bruno collection.         |
| [skills/ascend-audio-scribe/SKILL.md](skills/ascend-audio-scribe/SKILL.md)               | Drop-in agent skill for downstream agents.                  |
| [../../README.md](../../README.md)                                               | Monorepo overview, architecture, ports.                     |
| [../../docs/architecture/README.md](../../docs/architecture/README.md)           | Monorepo architecture, ADRs.                                |
