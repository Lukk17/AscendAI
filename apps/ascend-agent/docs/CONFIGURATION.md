# ascend-ai-agent Configuration

*Spring Boot settings bind from [src/main/resources/application.yaml](../src/main/resources/application.yaml) and
the environment. The tables below document the runtime knobs that vary per deployment.*

---

### Providers and enabled flags

Per-request provider selection happens through the `provider` and `model` form fields on `/api/v1/ai/prompt`. The
defaults below come from [application.yaml](../src/main/resources/application.yaml) and can be overridden via the
environment.

| Provider             | Type              | Default model                 | API key env var               | Enabled env var (default `true`)  |
| :------------------- | :---------------- | :---------------------------- | :---------------------------- | :-------------------------------- |
| `lmstudio` (default) | OpenAI-compatible | `meta-llama-3.1-8b-instruct`  | Not needed                    | `LMSTUDIO_ENABLED`                |
| `openai`             | OpenAI            | `gpt-4o`                      | `OPENAI_API_KEY`              | `OPENAI_ENABLED`                  |
| `gemini`             | OpenAI-compatible | `gemini-flash-latest`         | `GEMINI_API_KEY`              | `GEMINI_ENABLED`                  |
| `anthropic`          | Anthropic native  | `claude-sonnet-4-5`           | `ASCEND_ANTHROPIC_API_KEY`    | `ANTHROPIC_ENABLED`               |
| `minimax`            | Anthropic-compat  | `MiniMax-M2.7`                | `MINIMAX_API_KEY`             | `MINIMAX_ENABLED`                 |

The Anthropic key is namespaced `ASCEND_ANTHROPIC_API_KEY` so the agent's credentials don't collide with Claude Code's
own auth (which claims `ANTHROPIC_API_KEY` on the host).

A run without Docker reads the four API keys from their environment variables. `compose.yaml` hands them to the container
as compose secret files and never as variables, and the `docker` profile reads every file under `/run/secrets/` through an
optional Spring Boot configuration tree import:

- Each file is named exactly like its variable, in upper case: `/run/secrets/OPENAI_API_KEY`,
  `/run/secrets/ASCEND_ANTHROPIC_API_KEY`, `/run/secrets/GEMINI_API_KEY` and `/run/secrets/MINIMAX_API_KEY`. One final
  line feed is dropped.
- A variable of the same name wins over the file, also when the variable is set to an empty value.
- A key that is unset or empty in `.env` mounts an empty file, which gives an empty key. The default `not-set` applies only
  when neither the variable nor the file exists.

---

### Per-purpose model defaults wired in YAML

These are the model IDs referenced in [application.yaml](../src/main/resources/application.yaml) for chat,
asynchronous memory extraction, and chat-history compaction. Any other model the provider accepts works at request
time via the `model` form field; these are the shipped defaults.

| Provider    | Chat default                  | Memory extraction               | History compaction default      |
| :---------- | :---------------------------- | :------------------------------ | :------------------------------ |
| OpenAI      | `gpt-4o`                      | `gpt-4o-mini`                   | `gpt-4o-mini`                   |
| Anthropic   | `claude-sonnet-4-5`           | `claude-3-5-haiku-20241022`     | `claude-haiku-4-5`              |
| Gemini      | `gemini-flash-latest`         | `gemini-flash-lite-latest`      | `gemini-flash-lite-latest`      |
| MiniMax     | `MiniMax-M2.7`                | `MiniMax-M2.7`                  | `MiniMax-M2.7`                  |
| LM Studio   | `meta-llama-3.1-8b-instruct`  | `meta-llama-3.1-8b-instruct`    | `meta-llama-3.1-8b-instruct`    |

---

### Environment variables

| Variable                     | Required           | Description                                                                                  |
| :--------------------------- | :----------------- | :------------------------------------------------------------------------------------------- |
| `LMSTUDIO_ENABLED`           | No                 | Enable LM Studio provider (default `true`).                                                  |
| `OPENAI_ENABLED`             | No                 | Enable OpenAI provider (default `true`).                                                     |
| `OPENAI_API_KEY`             | If OpenAI enabled  | OpenAI API key from [platform.openai.com](https://platform.openai.com).                      |
| `GEMINI_ENABLED`             | No                 | Enable Gemini provider (default `true`).                                                     |
| `GEMINI_API_KEY`             | If Gemini enabled  | Gemini key from [aistudio.google.com](https://aistudio.google.com).                          |
| `ANTHROPIC_ENABLED`          | No                 | Enable Anthropic provider (default `true`).                                                  |
| `ASCEND_ANTHROPIC_API_KEY`   | If Anthropic enabled | Anthropic key from [platform.claude.com](https://platform.claude.com/settings/keys).       |
| `MINIMAX_ENABLED`            | No                 | Enable MiniMax provider (default `true`).                                                    |
| `MINIMAX_API_KEY`            | If MiniMax enabled | MiniMax API key.                                                                             |
| `OPENAI_MODEL`               | No                 | Override default OpenAI model (default `gpt-4o`).                                            |
| `OPENAI_EXTRACTION_MODEL`    | No                 | Memory extraction model for OpenAI (default `gpt-4o-mini`).                                  |
| `GEMINI_MODEL`               | No                 | Override default Gemini model (default `gemini-flash-latest`).                               |
| `GEMINI_EXTRACTION_MODEL`    | No                 | Memory extraction model for Gemini (default `gemini-flash-lite-latest`).                     |
| `ANTHROPIC_MODEL`            | No                 | Override default Anthropic model (default `claude-sonnet-4-5`).                              |
| `ANTHROPIC_EXTRACTION_MODEL` | No                 | Memory extraction model for Anthropic (default `claude-3-5-haiku-20241022`).                 |
| `MINIMAX_MODEL`              | No                 | Override default MiniMax model (default `MiniMax-M2.7`).                                     |
| `MINIMAX_EXTRACTION_MODEL`   | No                 | Memory extraction model for MiniMax (default `MiniMax-M2.7`).                                |
| `MODEL_PROVIDER`             | No                 | Default chat provider (default `lmstudio`).                                                  |
| `LMSTUDIO_MODEL`             | No                 | Override default LM Studio model (default `meta-llama-3.1-8b-instruct`).                     |
| `EMBEDDING_PROVIDER`         | No                 | Embedding provider: `lmstudio` (default), `openai`, or `gemini`.                             |
| `SECURITY_ENABLED`           | No                 | Basic-auth toggle (default `false`, so local runs need no auth headers).                     |
| `SECURITY_USERNAME`          | No                 | Basic-auth username (default `admin`).                                                       |
| `SECURITY_PASSWORD`          | No                 | Basic-auth password (default `admin`).                                                       |
| `MANAGEMENT_OTLP_TRACING_ENDPOINT` | No           | OTLP trace export endpoint (default `http://otel-collector:4318/v1/traces`). Added by `add-observability`. |
| `MANAGEMENT_TRACING_SAMPLING_PROBABILITY` | No   | Trace sampling probability (default `1.0`). Added by `add-observability`.                    |
| `AGENT_HOST_PORT`            | No                 | Published host port (default `9917`). Added by `add-observability`.                          |
| `SPRING_PROFILES_ACTIVE`     | No                 | Spring profile that activates the container-mode overrides. Compose sets `docker`.           |
| `APP_MEMORY_CHATHISTORY_REDIS_ENABLED` | No       | Chat-history Redis backend toggle (default `true`).                                          |
| `APP_MEMORY_CHATHISTORY_POSTGRES_ENABLED` | No    | Chat-history Postgres backend toggle (default `true`).                                       |
| `APP_MEMORY_CHATHISTORY_COMPACTION_ENABLED` | No | Async summarisation of older chat turns (default `true`).                                    |
| `APP_MCP_RECONNECT_INTERVAL` | No                 | How often an MCP server recorded `FAILED` is tried again, bound to `app.mcp.reconnect.interval` (default `60s`). |
| `OTEL_SERVICE_NAME`          | No                 | Service name carried on every exported span. Fixed in `compose.yaml` as `ascend-agent`.      |
| `OTEL_RESOURCE_ATTRIBUTES`   | No                 | Resource attributes carried on every exported span. Fixed in `compose.yaml` as `service.version=0.1.3`. |
| `OBJECT_STORE_S3_ENDPOINT`   | No                 | Object-store address the container reaches, bound to `app.s3.endpoint` by the `docker` profile (default `http://host.docker.internal:4566`). Shared with ascend-ocr and ascend-web-hunter in `compose.yaml`. |
| `OBJECT_STORE_S3_PUBLIC_ENDPOINT` | No            | Object-store address a caller on the host reaches, bound to `app.s3.public-endpoint` by the `docker` profile and to `app.s3.endpoint` on a host run (default `http://localhost:4566`). Shared with ascend-ocr in `compose.yaml`. |

---

### Embedding provider routing

The embedding provider controls which service generates RAG vectors and which Qdrant collection is used. Set per
request via the `embeddingProvider` form field, falling back to the `EMBEDDING_PROVIDER` env var (default
`lmstudio`).

| Embedding provider     | Model                                       | Dimensions | Requires                          |
| :--------------------- | :------------------------------------------ | :--------- | :-------------------------------- |
| `lmstudio` (default)   | `text-embedding-nomic-embed-text-v2-moe`    | 768        | LM Studio running locally         |
| `openai`               | `text-embedding-3-small`                    | 1536       | `OPENAI_API_KEY`                  |
| `gemini`               | `gemini-embedding-001`                      | 768        | `GEMINI_API_KEY`                  |

---

### Chat-provider to embedding-provider compatibility matrix

Incompatible combinations return HTTP 400. Switching between dimension groups (768 to 1536, or back) requires
re-ingesting documents into the target Qdrant collection.

| Embedding ->      | `lmstudio` (768) | `gemini` (768) | `openai` (1536) |
| :---------------- | :--------------- | :------------- | :-------------- |
| Chat: `lmstudio`  | Yes              | Yes            | No              |
| Chat: `gemini`    | Yes              | Yes            | Yes             |
| Chat: `anthropic` | Yes              | Yes            | Yes             |
| Chat: `minimax`   | Yes              | Yes            | Yes             |
| Chat: `openai`    | No               | No             | Yes             |

---

### Per-request usage examples

```text
POST /api/v1/ai/prompt
  prompt=...
  provider=anthropic           # chat provider
  embeddingProvider=lmstudio   # embedding provider (optional)
```

```text
POST /api/v1/ingestion/run
  embeddingProvider=openai     # ingest into the 1536-dim Qdrant collection
```

---

### Docling client

Retries a single-page conversion call up to `app.docling.retry-attempts` times (default two) on a
transport-level failure (connection reset, read timeout) before propagating. HTTP 4xx/5xx responses are
never retried (see ADR-009).

| Key                           | Default                   | Description                                                                            |
| :----------------------------- | :------------------------- | :--------------------------------------------------------------------------------------- |
| `app.docling.base-url`        | `http://localhost:5001`   | Base URL of the Docling Serve instance used for document and per-page PDF conversion.    |
| `app.docling.api-path`        | `/v1/convert/file`        | Path appended to the base URL for the conversion endpoint.                               |
| `app.docling.retry-attempts`  | `2`                       | Retries after a transport-level failure on a single conversion call.                     |
| `app.docling.retry-delay`     | `500ms`                   | Fixed delay between a failed attempt and its retry.                                      |

---

### ascend-ocr client

Every document reaches ascend-ocr as a job. The client posts the file and its optional language to
`app.ascend-ocr.api-path`, expects `202 Accepted` with a job identifier, polls that job's status resource on the
`poll_after_seconds` hint each answer carries, fetches the finished Markdown from object storage with the bucket and
key the record names, and then deletes the job. The fetch reuses the ingestion `S3Client`
(`app.s3.endpoint`, `app.s3.access-key`, `app.s3.secret-key`), against the bucket the record names rather than
`app.s3.bucket`. Polling sleeps the calling `pdf-parallel-pages` worker thread, so the client creates no thread of
its own.

A submission is retried only on a definitive `503 QUEUE_FULL`, honouring `Retry-After` up to
`app.ascend-ocr.submit-retry-max-delay` with jitter. A timeout or a connection error is never retried, because a lost
response may be hiding a job the service already accepted. A job that ends as `failed` with `SERVICE_RESTARTED` or
`RESULT_STORE_UNAVAILABLE` is resubmitted once, since neither reason says anything about the document. `OCR_FAILED`
is never resubmitted.

| Key                                   | Default   | Description                                                                                  |
| :-------------------------------------- | :---------- | :--------------------------------------------------------------------------------------------- |
| `app.ascend-ocr.base-url`             | `http://localhost:7022` | Base URL of the ascend-ocr instance. Overridden to `http://ascend-ocr:7022` in the docker profile. |
| `app.ascend-ocr.api-path`             | `/v1/ocr/jobs` | Path of the job collection. Status and delete address `{api-path}/{job_id}`.                |
| `app.ascend-ocr.poll-min-interval`    | `1s`      | Floor applied to the service's own poll hint.                                                |
| `app.ascend-ocr.poll-max-interval`    | `30s`     | Cap applied to the service's own poll hint.                                                  |
| `app.ascend-ocr.poll-timeout`         | `15m`     | Longest one document may take from submission to a terminal state. On expiry the client deletes the job and fails the page. |
| `app.ascend-ocr.submit-retry-attempts`| `3`       | Retries after a `QUEUE_FULL` refusal. Total attempts are this plus one.                      |
| `app.ascend-ocr.submit-retry-max-delay`| `30s`    | Upper bound on the wait between those retries, whatever `Retry-After` asks for.              |

Two settings elsewhere changed meaning when the job contract arrived:

- **`app.ingestion.read-timeout`** (`300000` ms) no longer bounds an OCR operation. Every call to ascend-ocr is short
  now, being a submission, a status read or a delete, so this is a per-call timeout on short calls. What bounds one
  document is `app.ascend-ocr.poll-timeout`.
- **`app.document-router.pdf-parallel-pages`** (`4`) must stay at or under ascend-ocr's `OCR_JOB_QUEUE_MAX_DOCUMENTS`
  (`8`). Above that, the fan-out fills the service's queue with its own pages and refuses itself with `QUEUE_FULL`.

---

### Core Spring Boot settings

Beyond providers, these YAML keys cover the rest of the agent's deployment surface. Override via the standard Spring
Boot env-var binding (uppercase, dots and dashes to underscores).

- **`server.port`** (`9917`). Public REST port.
- **`app.embedding.default-provider`**. Active embedding backend (mirrors `EMBEDDING_PROVIDER`).
- **`app.s3.endpoint`** (`http://localhost:4566`). Object-store endpoint for ingestion. Read from `OBJECT_STORE_S3_PUBLIC_ENDPOINT` on a host
  run and from `OBJECT_STORE_S3_ENDPOINT` under the `docker` profile.
- **`app.s3.public-endpoint`**. Host-reachable object-store URL used in presigned `sources[].downloadUrl` payloads. In
  Docker it is read from `OBJECT_STORE_S3_PUBLIC_ENDPOINT` (default `http://localhost:4566`).
- **`app.s3.bucket`** (`knowledge-base`). Ingestion bucket. Auto-created at startup if missing.
- **`spring.datasource.url`**. Postgres connection for the metadata store.
- **`app.rag.enabled`**. Toggle the retrieval-gated soft-RAG path.
- **`app.rag.similarity-threshold`**. Lower bound for injecting retrieved context.
- **`app.ingestion.auto.enabled`** (`false`). Auto-poll the object-store bucket on a schedule. Off by default to avoid
  embedding-cost surprises.
- **`spring.ai.mcp.client.*`**. MCP server URLs for Weather, ascend-audio-scribe, ascend-web-hunter.
- **`app.mcp.tool-cache.ttl`** (`60s`). How long the MCP tool listing is reused while the set of connected servers is
  unchanged. `0s` lists tools on every prompt. See ADR-010.
- **`app.mcp.reconnect.interval`** (`60s`). How often an MCP server recorded `FAILED` is tried again in the
  background, so a server that starts after the agent is connected without a restart. See ADR-008.
- **`spring.task.scheduling.pool.size`** (`2`). Threads of Spring Boot's task scheduler, shared by the MCP retry and
  the S3 inbound poller. See ADR-008.

The Qdrant collections (`ascendai-768` and `ascendai-1536`) are auto-created at startup; the active collection comes
from the chosen embedding provider's vector dimensions.
