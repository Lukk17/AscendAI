# ascend-ai-agent: end-to-end test suite

The manual / AI-runnable e2e suite for ascend-ai-agent. Each test exercises one capability end-to-end against a live
stack and asserts only **observable behaviour**. HTTP status codes, response-body content, persisted state in the
object store, Qdrant, and Postgres. Logs are diagnostic, not pass criteria.

Before running this suite, or any other e2e suite, pick a run scenario or a service suite from [docs/E2E_RUN_SCENARIOS.md](../../../docs/E2E_RUN_SCENARIOS.md). To run only this suite, use its entry under [Service suites](../../../docs/E2E_RUN_SCENARIOS.md#ascend-agent-service-suite).

---

### What's here

```text
apps/ascend-agent/e2e/
├── README.md                            # this file
├── fixtures/                            # canary inputs (.md, .pdf, .docx, .png, .wav)
└── testing/                             # numbered specs + templates/ + runs/
    ├── README.md
    ├── 1-weather-mcp-test.md            # spec (immutable)
    ├── 2-image-description-test.md
    ├── 3-summarization-test.md
    ├── 4-semantic-memory-test.md
    ├── 5-rag-test.md
    ├── 6-attach-sources-test.md
    ├── 7-rag-dedup-test.md
    ├── 8-prompt-cache-openai-test.md
    ├── 9-prompt-cache-anthropic-test.md
    ├── 10-compaction-fires-test.md
    ├── 11-compaction-idempotency-test.md
    ├── templates/                       # run-record templates (immutable), one per spec
    │   ├── README.md
    │   ├── 1-weather-mcp-tasks.template.md
    │   ├── 2-image-description-tasks.template.md
    │   ├── 3-summarization-tasks.template.md
    │   ├── 4-semantic-memory-tasks.template.md
    │   ├── 5-rag-tasks.template.md
    │   ├── 6-attach-sources-tasks.template.md
    │   ├── 7-rag-dedup-tasks.template.md
    │   ├── 8-prompt-cache-openai-tasks.template.md
    │   ├── 9-prompt-cache-anthropic-tasks.template.md
    │   ├── 10-compaction-fires-tasks.template.md
    │   └── 11-compaction-idempotency-tasks.template.md
    └── runs/
        ├── README.md
        └── <UTC-timestamp>_<N>-<feature>-tasks.md   # one per executed test (gitignored)
```

Tests are number-prefixed by setup cost. `1` needs the least, `11` the most. Each spec under `testing/` has a paired
tasks-template in `testing/templates/` that the runner copies into [testing/runs/](testing/runs/) with a sweep
timestamp, ticks off checkbox by checkbox as it executes, and fills with results, token usage, and wall-clock time.

The Bruno collection isn't here. It lives at the **repo root** under `docs/api/request/AscendAI/` (collection root)
so it stays a portable API client artifact. Each spec references the matching Bruno request file under
`docs/api/request/AscendAI/ascend-agent/testing/`.

---

### How a test runs (flow)

```mermaid
flowchart LR
    Runner[AI runner or human] -->|copy template| Record[(runs/&lt;ts&gt;_N-&lt;feature&gt;-tasks.md)]
    Runner -->|bru run| Req[(Bruno request<br/>docs/api/request/AscendAI/...)]
    Req -->|HTTP| Agent[ascend-ai-agent :9917]
    Fixture[(fixtures/canary.*)] -.uploaded as multipart.-> Agent

    subgraph Backends
        AM[AscendMemory :7020]
        QD[(Qdrant :6333)]
        S3[(Object store :4566)]
        MCP[MCP servers<br/>Audio · Web · Weather · OCR]
    end

    Agent --> AM
    Agent --> QD
    Agent --> S3
    Agent --> MCP

    Agent -->|response JSON| Verify{Behavior assertions}
    Verify -->|HTTP status<br/>response content<br/>Qdrant scroll<br/>object listing<br/>Postgres rows| Result[✅ / ❌]
    Result --> Record
```

Every spec follows the same template:

1. **What this verifies.** Bullet list of behaviours.
2. **Prerequisites.** Concrete check commands (`curl`, `docker exec redis redis-cli ping`, etc.), each in its own
   code block with prose stating the success criterion.
3. **Reset state.** One command per code block, in order, to wipe state so the run is reproducible. Every spec in
   this directory has this section: a run that crashed before reaching `Post-run cleanup` leaves stale
   `chat_history` rows, Redis keys, or Qdrant / object-store state behind, and that leftover changes what the next
   run sees. **Hermetic contract: a spec's Reset only touches state owned by that spec** (its own fixtures, its own
   user-id). Reaching into another test's territory trips the runner's auto-mode classifier and surfaces as "outside
   reset scope" denials.
4. **Run.** One or more numbered Bruno CLI invocations. Multi-step tests tell the runner to wait for HTTP 200 before
   continuing.
5. **Post-run cleanup.** Every spec in this directory has this section, symmetric to Reset state: each spec drops
   every row, key, object and vector point the run created, including any semantic-memory points AscendMemory's
   background extractor wrote for that user (the extractor runs after every prompt, whether or not the prompt
   concerns memory). Run regardless of Run-step verdict (idempotent). Group A (`5-rag`, `6-attach-sources`,
   `7-rag-dedup`) additionally relies on this for their serial chain - spec 6 must not have to clean up spec 5's
   leftovers, spec 7 must not have to clean up spec 6's leftovers.
6. **Expected.** Observable behaviour only: HTTP status, response content, object listings, Qdrant scrolls, Postgres
   rows. No log substrings.
7. **Fixtures.** Paths to local files the test reads.

The paired `templates/<N>-<feature>-tasks.template.md` is the runner's checklist for one execution: prerequisites,
reset state, run steps, expected, verdict, plus **Result summary** (with **Input tokens**, **Output tokens**,
**Time** fields) and **Additional tasks I did** (anything done outside the spec). The runner copies the template
from [testing/templates/](testing/templates/) into [testing/runs/](testing/runs/) as
`<UTC-timestamp>_<N>-<feature>-tasks.md` and fills it in. The **Input tokens** / **Output tokens** fields recorded
there roll up into per-provider dollar cost in [docs/E2E_COST.md](../../../docs/E2E_COST.md).

---

### Parallelism and execution order

Each test pins its own per-test `X-User-Id` (`frosty<TestName>Test`), so per-user state in Redis, Postgres
`chat_history`, and Qdrant memory points is naturally isolated. The only state still shared across tests is the
RAG layer: object-store bucket `knowledge-base` and Qdrant collection `ascendai-1536`. That gives three execution
groups.

| Group | Tests | Why this grouping | Parallelism within group |
| :---- | :---- | :---------------- | :----------------------- |
| **A - RAG suite** | 5, 6, 7 | Share the object-store bucket and the `ascendai-1536` Qdrant collection. `POST /api/v1/ingestion/run` scans the whole bucket and writes to `int_metadata_store` with idempotency-by-ETag; two concurrent runs race on the unique constraint. Each spec is **symmetrically hermetic**: `Reset state` (pre) drops its own artifacts before running, `Post-run cleanup` (post) drops them again after. No spec reaches into another spec's state. | **Strict serial: 5 → 6 → 7.** |
| **B - fast tests** | 1, 2, 3, 4 | Unique user-ids; no RAG / object-store writes. Single-prompt or two-prompt flows. | Sequential within one agent, or parallel across multiple agents - either works. |
| **C - cache + compaction** | 8, 9, 10, 11 | Unique user-ids; isolated chat-history slots. Tests 10 / 11 apply their own seed scripts before running. | Sequential within one agent, or parallel - either works. |
| Docling-bound: run alone, no runner of any suite active | 3, 5, 6, 7 | Cross-cutting constraint on top of the groups. Spec 3 converts a PDF inline through docling-serve and specs 5, 6 and 7 ingest PDF and DOCX through it. docling's worker is single-threaded per page, so any other runner on the host, from this suite or from any other module's sweep, competes for the core it runs on: the OCR suite measured the same single-threaded effect on 2026-09-10, 59.2 seconds on a quiet host against 160.9 seconds on a loaded one for one fixture. docling also peaks close to its own compose memory limit (defect register A3 and A38), so a second runner costs memory headroom as well as time. | Each of the four runs alone. Start one only when nothing else is running anywhere, and start nothing else until it has returned. |

The three groups themselves are fully independent: no user-id overlap, no object-store / Qdrant collision (groups B and C
don't touch the RAG layer at all). The docling-bound rule is what stops them all running at once, so the suggested
execution layout is two agents in parallel first, then the docling-bound specs one at a time:

- Agent B: tests 1, 2, 4 (sequential within agent, can be reordered), in parallel with Agent C.
- Agent C: tests 8, 9, 10, 11 (sequential within agent, can be reordered), in parallel with Agent B.
- Then, alone, one at a time, with no other runner of any suite active: test 3, then tests 5 → 6 → 7 in that
  order (Group A's strict serial chain is unchanged).

Total wall-clock is the B / C phase plus the sum of the four docling-bound specs. In recent sweeps the RAG chain alone
came in around ~13 minutes on a quiet host, and groups B and C finish in 3-5 minutes. Do not start another module's sweep
while a docling-bound spec is in flight, and do not start a docling-bound spec while one is running elsewhere.

A single-process sequential run is also valid for debugging - just run tests 1 through 11 in numeric order. The
parallel layout only matters when you care about wall-clock.

#### Do not, under any circumstances

- Share `X-User-Id: frosty` (or any other id) across two specs. The old "all default to frosty" convention is
  removed; cross-test pollution will surface as flaky memory / chat-history assertions.
- Run two ingestion-runs concurrently. Group A's strict sequential ordering exists to avoid this.
- Run a docling-bound spec (3, 5, 6, 7) while any other runner, of this suite or any other, is active on the host.

---

### Prerequisites before any test

1. External infra running: PostgreSQL `:5432`, Redis `:6379`, Qdrant `:6333`, S3-compatible object storage `:4566`.
2. Compose stack up: `docker compose up -d --build` (brings up ascend-ai-agent itself, AscendMemory, ascend-web-hunter,
   ascend-audio-scribe, ascend-ocr, ascend-weather-mcp, support services).
3. ascend-ai-agent reachable on `:9917`. Step 2 already runs it as a container, so check first rather than starting
   a second instance: `docker compose ps ascend-agent` or `curl -fsS http://localhost:9917/actuator/health`. Only
   if you deliberately stopped that container for local Java debugging (`docker compose stop ascend-agent`), run
   it on the host instead: `cd apps/ascend-agent && ./gradlew bootRun`. Running both at once fails: they fight
   over port 9917.

If the ascend-ai-agent startup banner shows any `[FAILED]` rows under `External dependencies`, fix that first. Each
individual spec also has explicit prereq checks the runner executes before starting.

---

### Claude Code permission allowlist (local-only setup)

If you drive the suite via Claude Code's `e2e-runner` subagent, the sandbox classifier will block the spec-prescribed
reset commands (`curl -fsS -X DELETE http://localhost:4566/knowledge-base/...`, `docker exec postgres psql -c
"DELETE ..."`, `curl -X POST http://localhost:6333/.../points/delete`) unless you allowlist them in your per-project
local settings. Without the allowlist, the runner finishes but the test verdicts are environmental noise: leaked state
from the previous wave contaminates the result, not the product behaviour.

The allowlist lives in [.claude/settings.local.json](../../../.claude/settings.local.json), which is gitignored, so the
list is *not* shared via the repo. Each developer adds the same shapes to their own local copy. The shapes the e2e
specs need:

```json
{
  "permissions": {
    "allow": [
      "Bash(docker exec postgres psql *)",
      "Bash(docker exec -i postgres psql *)",
      "Bash(docker exec redis redis-cli *)",
      "Bash(docker exec -i redis redis-cli *)",
      "Bash(docker exec redis sh -c *)",
      "Bash(docker exec redis rm /tmp/*)",
      "Bash(docker exec redis ls *)",
      "Bash(docker exec ascend-agent sh -c *)",
      "Bash(docker exec ascend-agent printenv *)",
      "Bash(docker exec ascend-agent ls *)",
      "Bash(docker exec ascend-audio-scribe sh -c *)",
      "Bash(docker exec ascend-audio-scribe printenv *)",
      "Bash(docker exec ascend-audio-scribe curl *)",
      "Bash(docker exec ascend-ocr sh -c *)",
      "Bash(docker exec ascend-ocr printenv *)",
      "Bash(docker exec ascend-ocr curl *)",
      "Bash(docker compose exec -T -e PYTHONPATH=/app -w /app ascend-web-hunter python *)",
      "Bash(docker compose exec ascend-web-hunter printenv *)",
      "Bash(docker compose exec ascend-web-hunter sh -c *)",
      "Bash(docker compose exec -T --index 1 ascend-web-hunter curl *)",
      "Bash(docker compose exec -T --index 2 ascend-web-hunter curl *)",
      "Bash(docker compose exec -T --index 1 ascend-web-hunter hostname)",
      "Bash(docker compose exec -T --index 2 ascend-web-hunter hostname)",
      "Bash(docker compose ps ascend-web-hunter)",
      "Bash(docker compose ps -q ascend-web-hunter-edge)",
      "Bash(docker inspect -f \"{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}\" *)",
      "Bash(curl -sS -o /dev/null -w \"%{http_code}\\n\" -H \"X-Forwarded-For: 203.0.113.7\" http://127.0.0.1:7021/api/v2/session/interventions)",
      "Bash(curl.exe -sS -o NUL -w \"%{http_code}\\n\" -H \"X-Forwarded-For: 203.0.113.7\" http://127.0.0.1:7021/api/v2/session/interventions)",
      "Bash(docker cp apps/ascend-agent/e2e/fixtures/compaction-seeds/* redis:/tmp/*)",
      "Bash(curl -fsS http://localhost:6333/*)",
      "Bash(curl -X POST http://localhost:6333/*)",
      "Bash(curl -fsS http://localhost:4566/*)",
      "Bash(curl -fsS -X DELETE http://localhost:4566/*)",
      "Bash(curl.exe -sS -o NUL -w \"%{http_code}\\n\" -X PUT \"http://localhost:4566/*\")",
      "Bash(curl.exe -sS -o NUL -w \"%{http_code}\\n\" -X PUT -H \"Content-Type:*\" --data-binary \"@*\" \"http://localhost:4566/*\")",
      "Bash(curl -fsS http://localhost:9917/*)",
      "Bash(curl -X POST http://localhost:9917/*)",
      "Bash(curl -s -X POST http://localhost:9917/*)",
      "Bash(curl -fsS http://localhost:9998/*)",
      "Bash(curl -fsS http://localhost:7020/*)",
      "Bash(bru --version)",
      "Bash(bru run *)",
      "Bash(cd docs/api/request/AscendAI && bru run *)",
      "Bash(WEB_HUNTER_ALLOWED_PRIVATE_HOSTS=e2e-fake-site docker compose up -d ascend-web-hunter)",
      "Bash(docker compose up -d ascend-web-hunter)",
      "Bash(WEB_HUNTER_REPLICAS=2 NOVNC_PUBLIC_URL=http://127.0.0.1:7021 WEB_HUNTER_ALLOWED_PRIVATE_HOSTS=e2e-fake-site DOWNLOAD_RETENTION_SWEEP_SECONDS=10 docker compose up -d ascend-web-hunter ascend-web-hunter-edge)",
      "Bash(WEB_HUNTER_ALLOWED_PRIVATE_HOSTS=e2e-fake-site docker compose up -d ascend-web-hunter ascend-web-hunter-edge)"
    ]
  }
}
```

Every entry names a specific container (`postgres`, `redis`, `ascend-agent`, `ascend-audio-scribe`, `ascend-ocr`,
`ascend-web-hunter`) or a specific localhost port (`:6333` Qdrant, `:4566` object store, `:9917` ascend-agent, `:9998`
ascend-weather-mcp, `:7020` AscendMemory). No blanket `docker exec *`, `docker cp *` or `curl *`, and no entry for a container
no spec touches: `searxng`, `ngrok-ascend-web-hunter`, `ascend-weather-mcp`, `ascend-memory`, `docling-serve`,
`unstructured-api` and the observability containers get nothing. Because the container name is pinned as the first
token after `docker exec`, no entry can be used to smuggle in a different container or a flag such as `-u 0`.
ascend-web-hunter has no fixed container name: it runs as `WEB_HUNTER_REPLICAS` copies of one compose service, so its
entries use the compose form with the service name pinned the same way (`docker compose exec ... ascend-web-hunter`),
and the `--index` entries reach the first and the second copy for Part B of
`20-concurrent-interventions-test.md`, only to run `curl` or `hostname` there. Step B8 of that Part B, the search
sent from inside the first copy to the edge proxy's tunnel listener, is one of those `--index 1 ... curl` calls. The
`printenv` and `sh -c` entries are the read-only setting checks of the web-search e2e README and of specs 15 and 22.
The two `docker compose ps` entries and the one `docker inspect` entry only read: the copies' health, the edge
proxy's container id and its address. The two `X-Forwarded-For` entries are the one forged header call of step B2,
written out in full in its Unix shell and its PowerShell form, so they allow nothing else.
The two recreate entries with `ascend-web-hunter-edge` are the start and the cleanup of that Part B. The
object store needs no `docker exec` entry at all: it is published on the host by a compose project this repository
does not own, so every step against it is a plain HTTP call. If you only run a subset of tests, you can prune.

This list covers every e2e suite in the repository, not only ascend-ai-agent's own eleven specs, because this is the one
place the allowlist shapes are documented. Two entries are read-only against `:4566` (`curl -fsS ...`, the `GET`
listing calls), one is a delete (`curl -fsS -X DELETE ...`), and two are writes used to seed fixtures directly into
the object store: ascend-audio-scribe's test 5 and ascend-ocr's test 6 both `PUT` a bucket and then `PUT` a fixture file into
it via `curl.exe` (PowerShell aliases plain `curl` to `Invoke-WebRequest`, so these specs call the real `curl.exe`
binary).

The one `docker cp` entry is the only copy the suite needs, and it goes one way, from a fixed fixture directory
in the repository into `/tmp` of one named container. ascend-ai-agent's tests 10 and 11 copy a Redis seed file in before
loading it with `docker exec redis sh -c "redis-cli < /tmp/..."`.
The web-search suite's test 7 copies nothing: it feeds `seed_authenticated_session.py` on standard input to
`docker compose exec -T -e PYTHONPATH=/app -w /app ascend-web-hunter python -`, which leaves no file in the container.
Nothing in the suite copies anything out of a container, so no entry permits that direction.

The `sh -c` entries exist because several specs need a shell inside the container: key-presence checks that print
`present` or `missing` rather than the secret itself (ascend-ai-agent tests 8 and 9, ascend-audio-scribe tests 2, 3 and 5),
transcript cleanup (`rm -f /tmp/transcript_*.md`), and the Redis seed load. On Windows the `sh -c` wrapper is also
what stops Git Bash rewriting a leading-slash container path such as `/tmp/...` into a Windows path before `docker`
sees it.

If you skip this setup, the suite still runs but environmental failures (leaked fixtures re-indexed as extra
sources, partially-completed resets etc.) will look like product regressions in the runner reports. Always check the
runner's `notes:` block for classifier-blocked commands before treating a FAIL as a real bug.

---

### Running tests

Install the Bruno CLI once.

Bash:

```bash
npm install -g @usebruno/cli
```

PowerShell:

```powershell
npm install -g @usebruno/cli
```

Run one capability.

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

Run the whole suite (Bruno's directory mode).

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

Or follow a spec end-to-end manually: read `testing/<N>-<feature>-test.md`, copy
`testing/templates/<N>-<feature>-tasks.template.md` to `testing/runs/<UTC-timestamp>_<N>-<feature>-tasks.md`, work
through the checkboxes.

---

### Fixtures

[fixtures/](fixtures/) holds small canary files used by the upload-style tests. Each fixture holds distinctive
content (no overlap with model training) so a passing test proves the answer came from retrieval or the attached
document rather than memorised knowledge.

| File                                                       | Used by                                | Distinctive content                                                       |
| :--------------------------------------------------------- | :------------------------------------- | :------------------------------------------------------------------------ |
| `markdown-canary.md`                                       | RAG (test 5)                           | One-line canary phrase the model can't possibly know.                     |
| `banana-price-poland.pdf`                                  | RAG (test 5)                           | Specific recent retail price.                                             |
| `pierogi-recipe.docx`                                      | RAG (test 5), attach-sources (test 6)  | Recipe with a distinctive rest time.                                      |
| `dedup-pierogi-helena.md`                                  | RAG dedup (test 7)                     | Babcia Helena's pierogi recipe (HELENA-DEDUP-CANARY).                     |
| `dedup-pierogi-grandma.md`                                 | RAG dedup (test 7)                     | Grandma Maria's pierogi recipe (GRANDMA-DEDUP-CANARY).                    |
| `argent-saga-chronicle.pdf`                                | Summarization (test 3)                 | Fictional saga with unique proper nouns.                                  |
| `image.png`                                                | Image description (test 2)             | Recognisable subject the model can describe.                              |
| `meeting-clip.wav`                                         | (future audio test)                    | Short meeting recording. Despite the `.wav` extension this is a LAME-encoded MP3 elementary stream (MPEG sync word `0xfff3`, no RIFF header): mono, 24 kHz, 9.48 seconds, 56880 bytes. Byte-identical to `apps/ascend-audio-scribe/e2e/fixtures/meeting-clip.wav`. See [../../ascend-audio-scribe/e2e/fixtures/README.md](../../ascend-audio-scribe/e2e/fixtures/README.md) for the full `ffprobe` breakdown. |
| `compaction-seeds/seed-compaction-fires.{sql,redis}`       | Compaction fires (test 10)             | 21-row deterministic chat history with sprinkled facts.                   |
| `compaction-seeds/seed-compaction-idempotency.{sql,redis}` | Compaction idempotency (test 11)       | 1 summary row + 8 raw turns, mimicking post-compaction state.             |

---

### Capability tests

Numbered by setup cost. Easiest first.

| #  | Spec                                                                                            | Template                                                                                                              | What it proves                                                                                                          |
| :- | :---------------------------------------------------------------------------------------------- | :-------------------------------------------------------------------------------------------------------------------- | :---------------------------------------------------------------------------------------------------------------------- |
| 1  | [testing/1-weather-mcp-test.md](testing/1-weather-mcp-test.md)                                  | [testing/templates/1-weather-mcp-tasks.template.md](testing/templates/1-weather-mcp-tasks.template.md)                                    | The agent discovers and invokes the ascend-weather-mcp tool.                                                                    |
| 2  | [testing/2-image-description-test.md](testing/2-image-description-test.md)                      | [testing/templates/2-image-description-tasks.template.md](testing/templates/2-image-description-tasks.template.md)                        | An attached image reaches a vision-capable model and is described accurately.                                           |
| 3  | [testing/3-summarization-test.md](testing/3-summarization-test.md)                              | [testing/templates/3-summarization-tasks.template.md](testing/templates/3-summarization-tasks.template.md)                                | A PDF attached inline is parsed page by page through Docling and summarised from real content.                          |
| 4  | [testing/4-semantic-memory-test.md](testing/4-semantic-memory-test.md)                          | [testing/templates/4-semantic-memory-tasks.template.md](testing/templates/4-semantic-memory-tasks.template.md)                            | A fact stated in turn 1 is recalled in turn 2 from Qdrant via AscendMemory, after chat history is wiped.                |
| 5  | [testing/5-rag-test.md](testing/5-rag-test.md)                                                  | [testing/templates/5-rag-tasks.template.md](testing/templates/5-rag-tasks.template.md)                                                    | Uploaded `.md`, `.pdf`, `.docx` ingest into Qdrant and surface in a later prompt with grounded citations.               |
| 6  | [testing/6-attach-sources-test.md](testing/6-attach-sources-test.md)                            | [testing/templates/6-attach-sources-tasks.template.md](testing/templates/6-attach-sources-tasks.template.md)                              | `attachSources=true` returns a presigned object-store URL that resolves with HTTP 200 and uses `localhost:4566`.               |
| 7  | [testing/7-rag-dedup-test.md](testing/7-rag-dedup-test.md)                                      | [testing/templates/7-rag-dedup-tasks.template.md](testing/templates/7-rag-dedup-tasks.template.md)                                        | Multiple chunks across 2 source files collapse into exactly 2 unique entries in `sources[]` (dedup by `(bucket, key)`). |
| 8  | [testing/8-prompt-cache-openai-test.md](testing/8-prompt-cache-openai-test.md)                  | [testing/templates/8-prompt-cache-openai-tasks.template.md](testing/templates/8-prompt-cache-openai-tasks.template.md)                    | Two consecutive identical prompts on `provider=openai` produce a cache hit on call 2 (`nativeUsage.prompt_tokens_details.cached_tokens > 0`). |
| 9  | [testing/9-prompt-cache-anthropic-test.md](testing/9-prompt-cache-anthropic-test.md)            | [testing/templates/9-prompt-cache-anthropic-tasks.template.md](testing/templates/9-prompt-cache-anthropic-tasks.template.md)              | Two consecutive identical prompts on `provider=anthropic` produce native `cache_control` cache write on call 1 and cache read on call 2. |
| 10 | [testing/10-compaction-fires-test.md](testing/10-compaction-fires-test.md)                      | [testing/templates/10-compaction-fires-tasks.template.md](testing/templates/10-compaction-fires-tasks.template.md)                        | After SQL + Redis seed of 21 rows + 1 prompt, async compaction replaces the prefix with exactly 9 rows: 1 `[Conversation summary]` + 8 raw. |
| 11 | [testing/11-compaction-idempotency-test.md](testing/11-compaction-idempotency-test.md)          | [testing/templates/11-compaction-idempotency-tasks.template.md](testing/templates/11-compaction-idempotency-tasks.template.md)            | After seed of 1 summary + 8 raw rows, sending 1 more prompt does NOT re-fire compaction (row count goes 9 to 11, no new summary). |

---

### Adding a new capability test

1. Add the Bruno request(s) under `docs/api/request/AscendAI/ascend-agent/testing/<capability>.yml` with sensible
   default-enabled rows.
2. If the test needs a fixture, drop the canary file in [fixtures/](fixtures/) (keep it small and uniquely
   identifiable).
3. Pick the next number prefix that matches the test's setup cost.
4. Write `testing/<N>-<capability>-test.md` using the template structure (**What this verifies / Prerequisites /
   Reset state / Run / Post-run cleanup / Expected / Fixtures**), including a semantic-memory wipe in `Post-run
   cleanup` for the spec's own user id. Assert behaviour, not logs.
5. Write `testing/templates/<N>-<capability>-tasks.template.md` mirroring the spec's checkboxes, with `## Result summary`
   containing the **Input tokens / Output tokens / Time** fields at the bottom.
6. Add a row to the capability table above.
