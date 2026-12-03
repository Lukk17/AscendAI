# AscendMemory Configuration

*Settings bind from the environment (or a local `.env` file) into the typed `Settings` class at
[../src/config/config.py](../src/config/config.py). Missing API keys only fail when the matching provider is actually
invoked, so a single deployment can serve `provider=lmstudio`, `provider=openai`, and `provider=gemini` side by side.*

---

### Service

| Variable                 | Default                                                            | Purpose                                                                  |
| :----------------------- | :----------------------------------------------------------------- | :----------------------------------------------------------------------- |
| `API_HOST`               | `0.0.0.0`                                                          | Bind address.                                                            |
| `API_PORT`               | `7020`                                                             | Service port. Compose reads it as `MEMORY_API_PORT`.                     |
| `MEMORY_HOST_PORT`       | `7020`                                                             | Host port of the service. Added by `add-ascend-python-common`.           |
| `LOG_LEVEL`              | `INFO`                                                             | Log level.                                                               |
| `LOG_FORMAT`             | `json`                                                             | `json` for log sinks, `color` for local terminal output.                 |
| `OTEL_SERVICE_NAME`      | `ascend-memory`                                                    | Service name carried on every exported span. Fixed in `compose.yaml`.    |
| `OTEL_RESOURCE_ATTRIBUTES` | unset                                                            | Not set in compose. The library puts the installed package version on every exported span as `service.version`, and a `service.version` given here is ignored. |
| `RATE_LIMIT_DEFAULT`     | `6000/minute`                                                      | Flood-protection rate limit for REST routes and MCP tools. Compose reads it as `MEMORY_RATE_LIMIT_DEFAULT`. Added by `add-ascend-python-common`. |
| `REDIS_URL`              | `redis://127.0.0.1:6379/0`                                         | Shared storage for the rate limit windows, one budget per caller under the key prefix `ascend-memory`. A secret value. It must be a `redis://` or `rediss://` URL redis-py reads whole, with the rules of `ascend-web-hunter`, or the service refuses to start. `compose.yaml` hands it over as a compose secret file and never as a variable, with the default `redis://host.docker.internal:6379/0` when it is unset. Added by `add-ascend-python-common`. |
| `REDIS_URL_FILE`         | unset                                                              | Path of a file holding `REDIS_URL`, read once when the settings load. One final line feed is dropped. Setting both is refused, and so is a file that is no regular file of at most 65536 bytes of UTF-8 text, naming the setting and never the value or the path. `compose.yaml` sets it to `/run/secrets/redis_url`. |
| `READINESS_PROBE_TIMEOUT_SECONDS` | `3`                                                     | Budget of each readiness probe. Added by `add-ascend-python-common`.     |
| `STARTUP_PROBE_TIMEOUT_SECONDS` | `2`                                                       | Time each startup banner check may take. Added by `add-ascend-python-common`. |
| `SECURITY_HSTS_MAX_AGE_SECONDS` | `63072000`                                                | `max-age` of the `strict-transport-security` response header. Added by `add-ascend-python-common`. |
| `OTEL_SDK_DISABLED`      | `false`                                                            | OpenTelemetry's standard switch, `true` turns the SDK off. Added by `add-ascend-python-common`. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | unset                                                           | OTLP trace export endpoint, export whenever it is set. Added by `add-observability`. |
| `MCP_ALLOWED_HOST_HEADERS` | `ascend-memory,localhost,127.0.0.1`                              | Host names the `/mcp` endpoint accepts in the `Host` header (inbound). Compose reads it as `MEMORY_MCP_ALLOWED_HOST_HEADERS`. This service has no `ALLOWED_PRIVATE_HOSTS` (it fetches no caller URI). Added by `add-python-runtime-upgrades`. |

---

### Embedding providers

Each provider has its own base URL and API key, so the deployment can route requests by `provider` to the matching
backend. Embeddings drive both insertion and search, so the provider must stay consistent within a user's memory
scope.

| Variable                 | Default                                                            | Purpose                                                                  |
| :----------------------- | :----------------------------------------------------------------- | :----------------------------------------------------------------------- |
| `LMSTUDIO_BASE_URL`      | `http://localhost:1234/v1`                                         | LM Studio OpenAI-compatible URL.                                         |
| `LMSTUDIO_API_KEY`       | `sk_local`                                                         | Placeholder. LM Studio does not validate.                                |
| `LMSTUDIO_API_KEY_FILE`  | unset                                                              | Path of a file holding `LMSTUDIO_API_KEY`, with the rules of `REDIS_URL_FILE`. `compose.yaml` sets it to `/run/secrets/lmstudio_api_key`, which holds `sk_local` while `LMSTUDIO_API_KEY` is unset in `.env`. |
| `OPENAI_BASE_URL`        | `https://api.openai.com/v1`                                        | Real OpenAI URL.                                                         |
| `OPENAI_API_KEY`         | (empty)                                                            | Required when `provider=openai` is invoked.                              |
| `OPENAI_API_KEY_FILE`    | unset                                                              | Path of a file holding `OPENAI_API_KEY`, with the rules of `REDIS_URL_FILE`. `compose.yaml` sets it to `/run/secrets/openai_api_key`, which holds nothing while `OPENAI_API_KEY` is unset in `.env`. |
| `GEMINI_BASE_URL`        | `https://generativelanguage.googleapis.com/v1beta/openai/`         | Gemini OpenAI-compatible URL.                                            |
| `GEMINI_API_KEY`         | (empty)                                                            | Required when `provider=gemini` is invoked.                              |
| `GEMINI_API_KEY_FILE`    | unset                                                              | Path of a file holding `GEMINI_API_KEY`, with the rules of `REDIS_URL_FILE`. `compose.yaml` sets it to `/run/secrets/gemini_api_key`, which holds nothing while `GEMINI_API_KEY` is unset in `.env`. |
| `MEM0_LLM_MODEL`         | `meta-llama-3.1-8b-instruct`                                       | Model used by mem0 for fact extraction.                                  |
| `MEM0_DEFAULT_PROVIDER`  | `lmstudio`                                                         | Provider used when the request omits `provider`.                         |
| `MEM0_INFER_MEMORY`      | `false`                                                            | When `true`, mem0 infers memories instead of storing raw text.           |

---

### Qdrant

| Variable                 | Default                                                            | Purpose                                                                  |
| :----------------------- | :----------------------------------------------------------------- | :----------------------------------------------------------------------- |
| `QDRANT_HOST`            | `localhost`                                                        | Use `host.docker.internal` from inside Docker only together with the host gateway mapping (`extra_hosts` in compose, `--add-host=host.docker.internal:host-gateway` on `docker run`), see [Reaching the host from a container](../../../docs/DEPLOYMENT.md#reaching-the-host-from-a-container), or a managed Qdrant host. |
| `QDRANT_PORT`            | `6333`                                                             | Qdrant port.                                                             |

---

### Embedding provider to Qdrant collection mapping

The service routes each request to the correct Qdrant collection based on the `provider` parameter. Providers that
share vector dimensions share the same collection.

| Provider               | Embedding model                              | Dimensions | Qdrant collection      |
| :--------------------- | :------------------------------------------- | :--------- | :--------------------- |
| `lmstudio` (default)   | `text-embedding-nomic-embed-text-v2-moe`     | 768        | `ascend_memory_768`    |
| `openai`               | `text-embedding-3-small`                     | 1536       | `ascend_memory_1536`   |
| `gemini`               | `gemini-embedding-001`                       | 768        | `ascend_memory_768`    |

---

### Input limits

| Variable                 | Default                                                            | Purpose                                                                  |
| :----------------------- | :----------------------------------------------------------------- | :----------------------------------------------------------------------- |
| `DEFAULT_USER_ID`        | `default_user`                                                     | Fallback `user_id` when a REST or MCP caller omits it.                  |
| `MAX_USER_ID_LENGTH`     | `128`                                                              | Input cap on `user_id` length.                                          |
| `MAX_QUERY_LENGTH`       | `2048`                                                             | Input cap on search query length.                                       |
| `MAX_MEMORY_TEXT_LENGTH` | `32768`                                                            | Input cap on stored memory text length.                                 |
| `MAX_SEARCH_LIMIT`       | `100`                                                              | Upper bound on the `limit` search parameter.                            |

None of the five vars above is set in the root `compose.yaml`, so the running container uses these code defaults
as-is.
