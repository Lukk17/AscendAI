# ascend-audio-scribe: end-to-end capability tests

Manual / AI-runnable e2e suite for the ascend-audio-scribe speech-to-text microservice. Each test exercises **one capability**
end-to-end against a live ascend-audio-scribe container on port 7017. Assertions are observable behaviour only - HTTP status
codes, response `.md` body content (canary phrase substring match), JSON-RPC tool-result shape. ascend-audio-scribe holds no
persisted database, no Redis, no Qdrant, no object store; the only state it keeps is a TTL-bounded `/tmp` transcript-download
cache. Where a test could be polluted by leftover `.md` files, the reset step is to delete `/tmp/transcript_*.md`
inside the container.

Before running this suite, or any other e2e suite, pick a run scenario or a service suite from [docs/E2E_RUN_SCENARIOS.md](../../../docs/E2E_RUN_SCENARIOS.md). To run only this suite, use its entry under [Service suites](../../../docs/E2E_RUN_SCENARIOS.md#ascend-audio-scribe-service-suite).

## What's here

```text
apps/ascend-audio-scribe/e2e/
├── README.md                            # this file
├── fixtures/                            # canary audio files the upload tests submit
│   └── README.md
└── testing/                             # numbered specs + templates/ + runs/
    ├── README.md
    ├── 1-invalid-input-test.md          # immutable spec (lowest cost - no external API egress)
    ├── 2-transcribe-openai-test.md
    ├── 3-transcribe-hf-test.md
    ├── 4-mcp-tools-list-test.md
    ├── 5-mcp-transcribe-test.md
    ├── 6-platform-contract-test.md
    ├── 7-transcribe-tracks-test.md
    ├── templates/                       # run-record templates (immutable), one per spec
    │   ├── README.md
    │   ├── 1-invalid-input-tasks.template.md
    │   ├── 2-transcribe-openai-tasks.template.md
    │   ├── 3-transcribe-hf-tasks.template.md
    │   ├── 4-mcp-tools-list-tasks.template.md
    │   ├── 5-mcp-transcribe-tasks.template.md
    │   ├── 6-platform-contract-tasks.template.md
    │   └── 7-transcribe-tracks-tasks.template.md
    └── runs/
        ├── README.md
        └── <UTC-timestamp>_<N>-<feature>-tasks.md   # one per executed test (gitignored)
```

Tests are number-prefixed by setup cost. `1` runs offline (no external API egress). `2`-`3` need `OPENAI_API_KEY` /
`HF_TOKEN` on the ascend-audio-scribe container and outbound HTTPS to `api.openai.com` / `api-inference.huggingface.co`. `4`
is a pure MCP-protocol probe (`tools/list`). `5` exercises the MCP `transcribe_openai` tool against an object-store
URL: the fixture is uploaded to the object store's `e2e-fixtures` bucket during the spec's Reset state, not
volume-mounted into the container, so it requires the same `OPENAI_API_KEY` as test 2 plus the object store reachable
on `:4566`. `7` uploads a zip of two speaker tracks to `/api/v1/transcribe/tracks` and needs the same
`OPENAI_API_KEY` as test 2.

The Bruno collection isn't here. It lives at the **repo root** under
`docs/api/request/AscendAI/transcribe/testing/` so it stays a portable API client artifact. Each spec references the
matching Bruno request file under that path.

## Out of scope

- **`/api/v1/transcribe/local`** (faster-whisper backend) and the MCP `transcribe_local` tool. The local backend
  requires NVIDIA CUDA 12.6 + cuDNN on the host plus the multi-GB faster-whisper model weights. Hardware-dependent
  tests cannot run on a generic e2e runner and would produce noisy verdicts on machines without a CUDA-capable GPU.
  Add a `6-transcribe-local-test.md` only when the suite is run on a dedicated GPU host with a known-good local stack.
- **`/api/v1/transcribe/audacity`** (multi-track Audacity project transcription). The fixture-construction cost
  (zipped `.aup` + `_data` folder with multiple short tracks, conversation merger output to assert) is high relative
  to the marginal coverage over tests 2-3. Add it later if Audacity-flow regressions become a real failure mode.
- **SSE streaming mode** (`stream=true`). The `stream=false` happy path exercises the same orchestration layer (
  `src/scribe.py`) plus the same provider client; streaming adds SSE-framing assertions on top, not new capability
  coverage. Add a streaming-specific spec only when the SSE framing contract itself needs regression coverage.

## Flow

```mermaid
flowchart LR
    Runner[AI runner or human] -->|copy template| Record[(runs/&lt;ts&gt;_N-&lt;feature&gt;-tasks.md)]
    Runner -->|bru run| Req[(Bruno request<br/>docs/api/request/AscendAI/transcribe/testing/...)]
    Req -->|HTTP POST multipart or /mcp| Scribe[ascend-audio-scribe :7017]
    Scribe -->|HTTPS POST| Provider[(OpenAI / Hugging Face API)]
    Scribe -->|.md file or JSON-RPC result| Verify{Behaviour assertions}
    Verify -->|HTTP status<br/>canary phrase substring<br/>JSON-RPC result shape| Result[✅ / ❌]
    Result --> Record
```

Every spec follows the same template:

1. **What this verifies.** Bullet list of behaviours.
2. **Prerequisites.** Concrete check commands the runner executes before starting. Each command is its own code
   block; the prose around it states what success looks like.
3. **Reset state.** One command per code block, executed in order, to wipe state so the test is reproducible. Tests
   that write to the `/tmp` transcript cache delete those files before starting. Test 4 (`tools/list`) documents no
   reset, being a read-only protocol probe; test 5 creates the object store's `e2e-fixtures` bucket and uploads its
   fixture there in addition to clearing the `/tmp` cache.
4. **Run.** One or more numbered steps. Each step is a single Bruno CLI invocation (REST tests) or a `curl`
   `initialize` handshake followed by a `bru run` `tools/call` (MCP tests). Steps wait for HTTP 200 before continuing.
5. **Expected.** Observable behaviour only: HTTP status, `.md` body contains the canary phrase substring, JSON-RPC
   `result.content[0].text` parses as JSON and contains the canary substring in `transcription`. No log substrings.
6. **Fixtures.** Paths under `apps/ascend-audio-scribe/e2e/fixtures/` to the canary audio files the test uploads.

The paired `templates/<N>-<feature>-tasks.template.md` is the runner's checklist for one execution: prerequisites,
reset state, run steps, expected, verdict, plus **Result summary** (with **Input tokens**, **Output tokens**, **Start
(UTC)**, **End (UTC)**, **Duration** fields) and **Additional tasks I did** (anything done outside the spec). The
runner copies the template from [testing/templates/](testing/templates/) into [testing/runs/](testing/runs/) as
`<UTC-timestamp>_<N>-<feature>-tasks.md` and fills it in. The **Input tokens** / **Output tokens** fields recorded
there roll up into per-provider dollar cost in [docs/E2E_COST.md](../../../docs/E2E_COST.md).

## Parallelism and execution order

ascend-audio-scribe holds no per-user state - only TTL-bounded `.md` files in `/tmp` keyed by random UUIDs. The execution
constraints:

| Constraint | Tests | Why |
| :--- | :--- | :--- |
| **External API quota** | 2, 3, 5, 7 | Each call consumes paid OpenAI or Hugging Face quota. Run sequentially if the project is on a low rate-limit tier; otherwise parallel is fine. |
| **No cross-test interference** | 1-5, 7 | No test writes a transcript file: `stream=false` and the MCP tools answer with the transcript directly. Two tests cannot collide even running in parallel. |
| **Read-only platform contract** | 6 | Health, readiness, the problem bodies, the MCP `initialize`, the refused tool call and the two guard refusals are all reads or request-boundary refusals. No transcription, no provider call and no `/tmp` write. Safe in parallel with everything. |

Recommended layout: run test 1 first (offline, fail-fast on validator bugs without burning quota), then tests 2-3 in
parallel or sequential, then tests 4-5 (MCP). Test 7 runs any time after test 1, alone or beside tests 2-3. Test 4 must run before test 5 within an MCP sweep because test 5 reuses
the same `initialize` handshake pattern and a smoke `tools/list` confirms the handshake works before the heavier
transcribe call.

## Prerequisites before any test

1. Docker compose stack up: `docker compose up -d --build ascend-audio-scribe` (or include in the full `ascend-ai` stack).
2. `curl -fsS http://localhost:7017/health` returns HTTP 200 with `{"status":"ok","service":"ascend-audio-scribe"}`.
3. Bruno CLI installed: `bru --version` returns a version string. Install once with `npm install -g @usebruno/cli`.
4. For tests 2, 5 and 7: `docker exec ascend-audio-scribe sh -c '[ -s /run/secrets/openai_api_key ] && echo present || echo missing'` prints
   `present`. Never print the raw value. This check proves the secret file holds a key without printing it.
5. For test 3: `docker exec ascend-audio-scribe sh -c '[ -s /run/secrets/hf_token ] && echo present || echo missing'` prints `present`.
   Never print the raw value. This check proves the secret file holds a key without printing it.
6. For test 5: the object store is reachable at `http://localhost:4566` - its spec's Reset state uploads the fixture
   to the `e2e-fixtures` bucket over a plain `PUT`, no container mount required.

## Running tests

Install Bruno CLI once.

```powershell
npm install -g @usebruno/cli
```

Run one capability.

```powershell
cd docs/api/request/AscendAI
```

```powershell
bru run "transcribe/testing/transcribe-openai-canary.yml" --env ascend-local
```

Run the whole testing folder (Bruno's directory mode).

```powershell
cd docs/api/request/AscendAI
```

```powershell
bru run "transcribe/testing" --env ascend-local
```

## Capability tests

Numbered by setup cost. Easiest first.

| #  | Spec | What it proves |
| :- | :--- | :--- |
| 1  | [testing/1-invalid-input-test.md](testing/1-invalid-input-test.md) | `POST /api/v1/transcribe/openai` with the `file` form field missing returns HTTP 400 (`validation` problem body with an `errors` array that names `file` as the missing field). No external API egress required. |
| 2  | [testing/2-transcribe-openai-test.md](testing/2-transcribe-openai-test.md) | Upload `meeting-clip.wav` to `POST /api/v1/transcribe/openai` with `stream=false`; HTTP 200, `Content-Type: text/markdown`, body contains the canary phrase substring. Requires `OPENAI_API_KEY`. |
| 3  | [testing/3-transcribe-hf-test.md](testing/3-transcribe-hf-test.md) | Same as test 2 for `POST /api/v1/transcribe/hf` with `meeting-clip.wav`. Requires `HF_TOKEN`. |
| 4  | [testing/4-mcp-tools-list-test.md](testing/4-mcp-tools-list-test.md) | MCP `tools/list` over Streamable HTTP at `POST /mcp` advertises the five transcribe tools (`transcribe_local`, `transcribe_openai`, `transcribe_hf`, `transcribe_audacity`, `transcribe_tracks`) plus `health`, each with the documented argument schema. |
| 5  | [testing/5-mcp-transcribe-test.md](testing/5-mcp-transcribe-test.md) | MCP `tools/call` for `transcribe_openai` with `audio_uri="http://host.docker.internal:4566/e2e-fixtures/meeting-clip.wav"` returns a JSON-RPC `result.content[0].text` whose parsed JSON body has `source="openai"`, the canary phrase substring in `transcription`. Requires `OPENAI_API_KEY` and the object store's `e2e-fixtures` bucket seeded during Reset state. |
| 6  | [testing/6-platform-contract-test.md](testing/6-platform-contract-test.md) | The shared platform contract holds end to end: health and readiness bodies, the 404, 405 and 400 problem bodies, the `traceparent` and `x-request-id` echo, the security headers, the errors counter that grows by one, and the MCP runtime checks: a stateless `initialize` for 2025-06-18 and 2025-11-25 with no `mcp-session-id`, a `health` tool call in the session and sessionless forms, the foreign `Host` and `Origin` refusals, the 5 MiB body 413, one refused tool call, and the two guard refusals (a URI with user info and a public URI that redirects to a private address). Every request is refused or reads only, so no transcription and no provider call occur. |
| 7  | [testing/7-transcribe-tracks-test.md](testing/7-transcribe-tracks-test.md) | Upload `meeting-tracks.zip` (the tracks `Adam.m4a` and `Beata.m4a` plus `info.txt`) to `POST /api/v1/transcribe/tracks` with `provider=openai` and `stream=false`. HTTP 200, `Content-Type: text/markdown`, every line is `[HH:MM:SS] [Speaker] text` with the speakers `Adam` and `Beata` named after their files, `info.txt` adds no speaker, the lines are in time order and each speaker carries the canary phrase. Requires `OPENAI_API_KEY`. |

## What is not tested end to end

The platform contract is tested end to end by spec 6. A few library behaviours stay in the unit and integration
tests on purpose, because they are not observable from outside the service, or the e2e contract never passes or fails
on a log line. Each is covered by the test task named.

- The log level, the log format, the refusal log lines, the MCP session digest in log lines, the empty
  `mcp_session_id` of a sessionless call and the startup banner. Each is a log line, and the e2e contract never passes
  or fails on a log line. The library and service tests of tasks 1.4, 1.5 and 1.12, the library tests of tasks 6.2 and
  6.4 of `add-python-runtime-upgrades`, and the service banner tests cover them.
- One HTTP server span per request and no second exporter, no span sent anywhere with `OTEL_EXPORTER_OTLP_ENDPOINT`
  unset or `OTEL_SDK_DISABLED=true`, no OpenTelemetry log record carrying the exception text, and no MCP session id on
  any span. The trace export to Tempo is tested end to end by the trace specs of `add-observability`, and one HTTP
  server span per request and no second exporter are covered by the library test of task 6.3 of
  `add-python-runtime-upgrades`. The tracing tests of tasks 1.6 and 1.16 cover the rest, which is not observable from
  outside the service.
- The rate limit refusal and the one budget shared by REST, MCP and several containers of one service. The library
  tests of tasks 1.7 and 1.18 and the service tests of task 3.5 cover them, so the end-to-end rate limit specs were
  dropped by owner decision 91.3 of 2026-10-08.
- The invalid settings that stop start-up. The settings tests of task 1.3 cover them.
- The `file://` jail and the second lookup pinning. They need a file root and a resolver that answers differently on
  each lookup, which the live stack does not have. The guard tests of task 1.13 cover them.
- The 401 `unauthorized` body. Raised only once `add-keycloak-login` adds the token check, whose service token specs of
  tasks 10.9 to 10.13 then test it end to end in all four suites.
- The trace export to Tempo. Tested end to end by `add-observability`.

## Adding a new test

1. Add the Bruno request(s) under `docs/api/request/AscendAI/transcribe/testing/<request>.yml`.
2. Pick the next number prefix that matches the test's setup cost.
3. Write `testing/<N>-<capability>-test.md` using the template structure (**What this verifies / Prerequisites /
   Reset state / Run / Expected / Fixtures**). Assert behaviour, not logs.
4. Write `testing/templates/<N>-<capability>-tasks.template.md` mirroring the spec's checkboxes, with
   `## Result summary` containing the **Input tokens / Output tokens / Start (UTC) / End (UTC) / Duration** fields at
   the bottom.
5. Add a row to the capability table above.
