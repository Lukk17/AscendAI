# ascend-agent-containerization Specification

## Purpose

ascend-agent ships as a reproducible container image and runs as a service in the monorepo compose stack, so a single compose bring-up starts the whole platform including the gateway rather than leaving the gateway to be started by hand on the host. The capability covers the multi-stage build and its JRE-only non-root runtime, the container healthcheck, the compose service entry, container-mode parity through the `docker` Spring profile, provider API keys arriving as runtime environment from a developer-local `.env` instead of being baked into the image, reaching host-only prerequisites over `host.docker.internal`, and the pruned build context.

## Requirements

### Requirement: ascend-agent ships a multi-stage Dockerfile

`apps/ascend-agent/Dockerfile` SHALL define a two-stage build. The `builder` stage SHALL use `eclipse-temurin:21-jdk-alpine` and produce a Spring Boot fat jar via `./gradlew --no-daemon bootJar -x test`. The runtime stage SHALL use `eclipse-temurin:21-jre-alpine`, copy the bootJar from the builder, run as a non-root user, expose port `9917`, and use `ENTRYPOINT ["java","-jar","/app/app.jar"]` in exec form so Linux signals propagate to the JVM.

#### Scenario: Image builds successfully

- **WHEN** a developer runs `docker build -t ascend-agent:dev ./apps/ascend-agent` against a clean checkout
- **THEN** the build completes without errors
- **AND** the resulting image base layer is `eclipse-temurin:21-jre-alpine` (verified via `docker image inspect`)
- **AND** the image total size is under 300 MB

#### Scenario: Container runs as non-root

- **WHEN** the image is started with `docker run --rm ascend-agent:dev id`
- **THEN** the reported uid is not `0` (the process runs as the application user, not root)

#### Scenario: Dependency layer is reused on code-only changes

- **WHEN** a developer edits a Java source file under `apps/ascend-agent/src/main/java/` and rebuilds the image
- **AND** `build.gradle.kts` and `settings.gradle.kts` are unchanged
- **THEN** the `RUN ./gradlew --no-daemon dependencies` layer is served from the Docker build cache
- **AND** only the `COPY src/` layer and the `bootJar` layer are rebuilt

### Requirement: Container exposes a healthcheck

The Dockerfile SHALL declare a `HEALTHCHECK` that probes `http://localhost:9917/actuator/health` so that Docker can mark the container `healthy` once the application is ready to serve requests. The matching `compose.yaml` `ascend-agent` service SHALL declare an equivalent healthcheck with the same URL and a 30-second interval.

#### Scenario: Container reaches healthy state

- **WHEN** the container is started with all required environment variables
- **AND** the application has finished Spring context initialization
- **THEN** within 90 seconds `docker inspect --format '{{.State.Health.Status}}' ascend-agent` returns `healthy`

#### Scenario: Container is marked unhealthy on JVM crash

- **WHEN** the JVM process exits or stops responding to HTTP
- **THEN** Docker reports the container as `unhealthy` after 3 failed probes (≤ 90 seconds)

### Requirement: No actuator endpoint other than health is exposed

Spring Boot Actuator is already on the ascend-agent classpath and exposure is already scoped to `management.endpoints.web.exposure.include: health` in `application.yaml`; no other actuator endpoints SHALL be exposed by this change.

#### Scenario: Only the health endpoint is exposed

- **WHEN** a reviewer requests `GET http://localhost:9917/actuator/info` against the running container
- **THEN** the response is HTTP 404
- **AND** `GET http://localhost:9917/actuator/health` returns HTTP 200

### Requirement: ascend-agent runs as a Compose service by default

`compose.yaml` SHALL define an `ascend-agent` service that builds from `./apps/ascend-agent/Dockerfile`, maps host port `9917` to container port `9917`, sets `extra_hosts: ["host.docker.internal:host-gateway"]`, declares `depends_on: [ascend-memory, docling-serve, unstructured-api]`, and has NO `profiles:` gating so that `docker compose up` starts it together with every other service. A developer SHALL also be able to fall back to the host-mode workflow (`docker compose stop ascend-agent` followed by `./gradlew bootRun` on the host) without a port conflict and without modifying the compose file.

#### Scenario: Default compose up starts ascend-agent

- **WHEN** a developer runs `docker compose up -d --build`
- **THEN** `ascend-agent` is built and started alongside every other compose service
- **AND** port `9917` on the host responds to `GET /actuator/health` with HTTP 200 once the container reports `healthy`

#### Scenario: Host-mode workflow remains available

- **WHEN** the developer runs `docker compose stop ascend-agent` and then `cd apps/ascend-agent && ./gradlew bootRun` on the host
- **THEN** the host process binds port `9917` and serves prompts identically to the container
- **AND** there is no port conflict because the `ascend-agent` container has been stopped

### Requirement: Container-mode parity is delivered via the `docker` Spring profile

The `ascend-agent` compose entry SHALL set `SPRING_PROFILES_ACTIVE=docker` to activate `apps/ascend-agent/src/main/resources/application-docker.yaml`. That profile SHALL override every URL and host that defaults to `localhost` in `application.yaml` so ascend-agent works correctly from inside the container without any further env-var configuration by the operator. The profile SHALL cover at minimum:

- `app.unstructured.base-url` → the in-network `unstructured-api` service URL.
- `app.docling.base-url` → the in-network `docling-serve` service URL.
- `app.ascend-ocr.base-url` → the in-network `ascend-ocr` service URL.
- `app.memory.semantic.base-url` → the in-network `ascend-memory` service URL.
- `app.s3.endpoint`, `spring.datasource.url`, `spring.data.redis.host`, `spring.ai.vectorstore.qdrant.host` → `host.docker.internal` (since the S3-compatible object store, Postgres, Redis, and Qdrant are external host prerequisites).
- `spring.ai.openai.base-url`, `app.ai.providers.lmstudio.base-url`, `app.embedding.providers.lmstudio.base-url` → `http://host.docker.internal:1234` for LM Studio reachability.
- `spring.ai.mcp.client.streamable-http.connections.{ascend-audio-scribe,weather,ascend-web-hunter}.url` → the in-network MCP service URLs.

The object store is Floci (`floci/floci:2.4.0`), reached on host port `4566`, the emulator's own AWS edge port. It runs in a compose project owned by a different repository and SHALL NOT be defined as a service in any compose file in this repository. The agent therefore reaches it through `host.docker.internal:4566` from inside the container and `localhost:4566` from the host, and there is no in-network service name for it.

The compose `environment:` block SHALL NOT duplicate these URLs as `${KEY}` overrides. The profile is the single source of truth for in-container topology.

#### Scenario: Container resolves in-network services via the docker profile

- **WHEN** `ascend-agent` starts with `SPRING_PROFILES_ACTIVE=docker`
- **THEN** boot logs show no `ConnectException` / `UnknownHostException` when contacting `ascend-memory`, `docling-serve`, `unstructured-api`, `ascend-audio-scribe`, `ascend-weather-mcp`, or `ascend-web-hunter`
- **AND** an MCP tool call routed via streamable-http succeeds without the operator setting any URL env vars

#### Scenario: Container reaches host PostgreSQL and Redis via the docker profile

- **WHEN** the host runs PostgreSQL on port 5432 with database `ascend_ai` and Redis on port 6379
- **AND** the container starts with `SPRING_PROFILES_ACTIVE=docker` and no `SPRING_DATASOURCE_URL` / `SPRING_DATA_REDIS_HOST` override
- **THEN** Liquibase migrations run successfully against the host database

#### Scenario: No compose file defines the object store

- **WHEN** a reviewer greps `compose.yaml` and `compose.ascend-web-hunter.yaml` for a service definition of the object store
- **THEN** neither file defines a `minio` service nor a `floci` service
- **AND** `AGENTS.md` lists the object store under external prerequisites on port `4566`

#### Scenario: `.env` is gitignored

- **WHEN** a developer creates a local `.env` and runs `git status`
- **THEN** `.env` does NOT appear in the list of tracked or untracked files (it is ignored by `.gitignore`)

### Requirement: Provider API keys flow as runtime env from `.env`, never baked into the image

Provider API keys are runtime-only. `compose.yaml` SHALL hand `OPENAI_API_KEY`, `ASCEND_ANTHROPIC_API_KEY`, `GEMINI_API_KEY` and `MINIMAX_API_KEY` to `ascend-agent` as compose secret files under `/run/secrets/`, never through `environment:`, sourced from the `.env` file at the repository root. No API key SHALL appear as an `ARG` or `ENV` in the Dockerfile, and no API key SHALL appear as a hardcoded value in `compose.yaml`.

#### Scenario: Compose reads provider keys from `.env`

- **WHEN** the developer copies `.env.example` to `.env`, fills in `OPENAI_API_KEY`, and runs `docker compose up`
- **THEN** `/run/secrets/OPENAI_API_KEY` in the `ascend-agent` container holds the value the developer set in `.env`
- **AND** `docker inspect ascend-agent` shows no provider API key

#### Scenario: Built image carries no secrets

- **WHEN** a reviewer runs `docker history ascend-agent:latest` and `docker run --rm ascend-agent:latest env`
- **THEN** no API key appears in any image layer or default env entry
- **AND** secrets are present only in the secret files of the running container, supplied at `docker compose up` time

### Requirement: A `.env.example` documents the secrets compose consumes

The repository SHALL ship a committed `.env.example` file at the monorepo root, next to `compose.yaml`. The file SHALL list every secret that `compose.yaml` and `compose.ascend-web-hunter.yaml` reference, with an empty value, and every other variable they reference that has no default. A variable that has a default SHALL get no new line in `.env.example` and SHALL have its row in the configuration reference instead (`docs/CONFIGURATION.md` or the service's own reference, owner rule 98 of 2026-10-08), except a new variable of the scrapper stack, which also follows that stack's sync rule. Lines that `.env.example` already holds stay. The file SHALL include a one-line comment above each variable explaining its purpose and which service consumes it. The actual `.env` file SHALL be excluded by `.gitignore` so it is never committed. The old name `MCP_ALLOWED_HOSTS` SHALL NOT appear in `.env.example` or in either compose file, because it was renamed to `ALLOWED_PRIVATE_HOSTS` (owner answer 68.2 of 2026-10-04) and every Python service refuses to start while it is set (owner answer 72.3 of 2026-10-06).

#### Scenario: `.env.example` is committed and complete

- **WHEN** a reviewer opens `.env.example`
- **THEN** every `${KEY}` reference present in `compose.yaml` or `compose.ascend-web-hunter.yaml` appears in `.env.example` on its own line or has its row in the configuration reference
- **AND** every secret appears in `.env.example` with an empty value (no leaked secret)
- **AND** a one-line comment above each variable identifies the consuming service

#### Scenario: `.env` is gitignored

- **WHEN** a developer creates a local `.env` and runs `git status`
- **THEN** `.env` does NOT appear in the list of tracked or untracked files (it is ignored by `.gitignore`)

#### Scenario: The old allow list name is gone

- **WHEN** a reviewer searches `.env.example`, `compose.yaml` and `compose.ascend-web-hunter.yaml` for `MCP_ALLOWED_HOSTS`
- **THEN** none of them is found
- **AND** the `ascend-ocr` and `ascend-audio-scribe` services set `ALLOWED_PRIVATE_HOSTS` instead

### Requirement: Container reaches host-only services via `host.docker.internal`

The `ascend-agent` Compose service SHALL declare `extra_hosts: ["host.docker.internal:host-gateway"]` so the container can resolve and reach services running on the Docker host (PostgreSQL :5432, Redis :6379, Qdrant :6333, the Floci object store :4566, optionally LM Studio :1234). The `docker` Spring profile already points these dependencies at `host.docker.internal`, so no further env-var configuration is required for the default flow.

#### Scenario: Container reaches host PostgreSQL

- **WHEN** the host runs PostgreSQL on port 5432 with database `ascend_ai`
- **AND** ascend-agent starts via `docker compose up` with `SPRING_PROFILES_ACTIVE=docker`
- **THEN** boot logs show no `ConnectException` against PostgreSQL
- **AND** Liquibase migrations run successfully against the host database

#### Scenario: Container reaches the host object store

- **WHEN** the host runs Floci with its AWS edge published on port 4566
- **AND** ascend-agent starts via `docker compose up` with `SPRING_PROFILES_ACTIVE=docker`
- **THEN** the startup banner reports the S3 check as reachable
- **AND** the `knowledge-base` bucket exists after startup

#### Scenario: Container reaches host LM Studio

- **WHEN** the host runs LM Studio on port 1234
- **AND** the developer sends a prompt with `provider=lmstudio`
- **THEN** ascend-agent forwards the request to the host LM Studio successfully and returns a 200 response

### Requirement: Build context is pruned via `.dockerignore`

`apps/ascend-agent/.dockerignore` SHALL exclude build artifacts (`build/`, `.gradle/`), IDE files (`.idea/`, `.vscode/`, `*.iml`), logs, OS metadata, documentation (`docs/`, `e2e/`, `README.md`, `AGENTS.md`), and any local secret files (`.env`, `.env.local`, `.env.*.local`) from the Docker build context, so the image is small, builds are fast, and host-only artifacts cannot leak into image layers.

#### Scenario: Build context excludes host artifacts

- **WHEN** the Docker daemon prepares the build context for `docker build ./apps/ascend-agent`
- **THEN** the context tarball does NOT contain `apps/ascend-agent/build/`, `apps/ascend-agent/.gradle/`, any `.iml` file, any `.idea/` directory, or any `.env*` file
- **AND** the build context size is under 50 MB on a clean checkout

### Requirement: Every container that reaches the Docker host declares the host gateway mapping

Host access is host.docker.internal with the mapping (20.10+). Compose naming it SHALL declare extra_hosts, list/map. Documented docker run SHALL carry --add-host=host.docker.internal:host-gateway. Naming IDE configs SHALL carry it. Container calls SHALL use service names. Host calls SHALL use 127.0.0.1 and a port. localhost SHALL mean only that container. Handed addresses SHALL never be localhost for the host. CI jobs SHALL start host services. IDE secrets SHALL use --env-file from .env only.

#### Scenario: ascend-audio-scribe declares the mapping

- **WHEN** a reviewer runs `docker compose config` from the repository root
- **THEN** the `ascend-audio-scribe` service shows `host.docker.internal:host-gateway` under `extra_hosts`

#### Scenario: Documented docker run lines carry the option

- **WHEN** a reviewer lists the lines of the developer documents that hold both `docker run` and `host.docker.internal`
- **THEN** each of them also holds `--add-host=host.docker.internal:host-gateway`

#### Scenario: IDE run configurations carry the option

- **WHEN** a reviewer lists the `*.run.xml` files that name `host.docker.internal`
- **THEN** the `commandLineOptions` value of each holds `--add-host=host.docker.internal:host-gateway`

#### Scenario: A host service reached through a loopback-only port is not documented as reachable

- **WHEN** a document or an IDE run configuration tells a container to call a host port that is published on `127.0.0.1` only
- **THEN** it instead joins the container to the stack network and calls the service by its name

#### Scenario: The ascend-audio-scribe Bruno folder hands the container a reachable address

- **WHEN** a reviewer reads `docs/api/request/AscendAI/mcp/audio-scribe/folder.yml`
- **THEN** `audio_uri_docker` is `http://host.docker.internal:4566/e2e-fixtures/meeting-clip.wav`
- **AND** the folder holds no variable `audio_uri`

#### Scenario: The ascend-ocr e2e job starts the object store its specs read

- **WHEN** a reviewer reads the `ascend-ocr` job of `.github/workflows/e2e.yaml`
- **THEN** the job starts an object store published on port 4566 of the runner and seeds the spec 6 fixture before ascend-ocr starts
- **AND** the object store image is pinned by tag and digest

#### Scenario: The ascend-ocr IDE run configuration reads its keys from .env

- **WHEN** a reviewer reads `apps/ascend-ocr/.run/ascend-ocr Run.run.xml`
- **THEN** it sets `OCR_RESULT_S3_ENDPOINT` to `http://host.docker.internal:4566` and `OCR_RESULT_S3_PUBLIC_ENDPOINT` to `http://localhost:4566`
- **AND** its `commandLineOptions` hold `--env-file` with the repository `.env`
- **AND** it holds no value for `OCR_RESULT_S3_ACCESS_KEY` or `OCR_RESULT_S3_SECRET_KEY`

### Requirement: The development stack starts on Docker Engine for Linux

Compose files SHALL name no Windows path. Volumes of ascend-audio-scribe SHALL be ${HF_CACHE_ROOT:-hf-cache}:/hf-cache and ${ASCEND_AUDIO_SCRIBE_MEDIA_ROOT:-ascend-audio-scribe-media}:/audio (unset is named volume). Socket readers SHALL use group_add ${DOCKER_SOCKET_GID:-0}. .env.example SHALL NOT list the three. Each SHALL have its default row in docs/CONFIGURATION.md. docs/DEPLOYMENT.md and AGENTS.md SHALL state host rules and Linux needs: 20.10+, bridge/all-address, firewall, NVIDIA, GID.

#### Scenario: No Windows path is left

- **WHEN** a reviewer reads the `volumes` of every service in `compose.yaml`, `compose.ascend-web-hunter.yaml` and `apps/ascend-web-hunter/deploy-standalone/compose.yaml`
- **THEN** no source starts with a drive letter such as `C:` or `D:`
- **AND** `grep -nE 'Desktop|D:/Development' compose.yaml` prints nothing

#### Scenario: Unset media variables give named volumes

- **WHEN** `HF_CACHE_ROOT` and `ASCEND_AUDIO_SCRIBE_MEDIA_ROOT` are unset and a reviewer runs `docker compose config`
- **THEN** the `ascend-audio-scribe` service mounts the named volumes `hf-cache` and `ascend-audio-scribe-media`

#### Scenario: The socket group defaults to Docker Desktop's group

- **WHEN** `DOCKER_SOCKET_GID` is unset and a reviewer runs `docker compose config`
- **THEN** `container-metrics-exporter` shows group `0` under `group_add`

#### Scenario: The Linux prerequisites are documented

- **WHEN** a developer reads the part "Reaching the host from a container" of `docs/DEPLOYMENT.md`
- **THEN** it names Docker Engine 20.10 or newer, the listening address of each host prerequisite, the NVIDIA Container Toolkit and how to read `DOCKER_SOCKET_GID` with `stat -c %g /var/run/docker.sock`

#### Scenario: The three settings have rows and no .env.example line

- **WHEN** a reviewer reads `.env.example` and `docs/CONFIGURATION.md`
- **THEN** `.env.example` names none of `HF_CACHE_ROOT`, `ASCEND_AUDIO_SCRIBE_MEDIA_ROOT` and `DOCKER_SOCKET_GID`
- **AND** `docs/CONFIGURATION.md` holds one row for each, with the default of its compose line and `fix-linux-docker-host-access` in Added by

### Requirement: Every setting of every service has one row in one configuration reference

docs/CONFIGURATION.md SHALL list every setting of both compose files plus Compose variables in tables. Each of the four services SHALL have one linked section with no repeated rows, each own file SHALL list every variable it reads or sets. Each setting SHALL have one row in one file. Old SHALL show existing, new their change. Defaults SHALL come from source, secrets SHALL show none. The file SHALL require same-commit updates and SHALL link from docs/DEPLOYMENT.md and root README.md.

#### Scenario: A service without its own reference has its rows in the root file

- **WHEN** a reviewer compares the variables that `docker compose config` shows for `ascend-audio-scribe` with `docs/CONFIGURATION.md`
- **THEN** each variable has exactly one row in the `ascend-audio-scribe` section, with five cells

#### Scenario: A service with its own reference is linked, not repeated

- **WHEN** a reviewer reads the ascend-ocr section of `docs/CONFIGURATION.md`
- **THEN** it holds a link to `apps/ascend-ocr/docs/CONFIGURATION.md` and no table
- **AND** every variable that ascend-ocr reads or its compose service sets has a row in `apps/ascend-ocr/docs/CONFIGURATION.md`

#### Scenario: The reference is reachable from the documentation map

- **WHEN** a developer reads the "Documentation" table of the root `README.md` or the "See also" section of `docs/DEPLOYMENT.md`
- **THEN** each links `docs/CONFIGURATION.md`
