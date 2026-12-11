# ai-driven-e2e-runner Specification

## Purpose

Defines the contract that lets an AI agent (or a human) execute the ascend-ai-agent's capability-level e2e suite end-to-end against a live stack, capture per-run evidence, and emit reviewable PASS/FAIL verdicts as committed markdown artifacts. Pass criteria are observable behavior - HTTP status, response-body content, persisted state in Floci / Qdrant / Postgres - never log substrings.

## Requirements

### Requirement: Numbered immutable specs under `apps/ascend-agent/e2e/testing/`

The system SHALL ship one capability spec per testable behavior under `apps/ascend-agent/e2e/testing/`, named `<N>-<feature>-test.md`. The number prefix orders specs by setup cost (smallest first). Each spec is immutable across runs - the runner never edits it. Every spec follows the fixed template: **What this verifies / Prerequisites / Reset state / Run / Expected / Fixtures**.

#### Scenario: Specs are number-prefixed and immutable

- **WHEN** a contributor adds a new capability test
- **THEN** they create `<N>-<feature>-test.md` with the next unused number matching its setup cost
- **AND** they do NOT modify the file once specs and templates for prior tests have been published

#### Scenario: Every spec follows the fixed template

- **WHEN** a runner reads any `<N>-<feature>-test.md`
- **THEN** it finds the six sections in order: What this verifies, Prerequisites, Reset state, Run, Expected, Fixtures
- **AND** each Prerequisites and Reset-state command is in its own fenced code block with prose around it stating the success criterion

### Requirement: Sidecar tasks-template per spec

For every spec the system SHALL ship a paired `<N>-<feature>-tasks.template.md` file that lists each prerequisite check, reset command, run step, expected check, and verdict as a markdown checkbox. The template is immutable - runners never edit it in place.

#### Scenario: Template mirrors its spec one-to-one

- **WHEN** a contributor adds `<N>-<feature>-test.md`
- **THEN** they also add `<N>-<feature>-tasks.template.md` with checkboxes covering every prerequisite, reset command, run step, and expected check in the spec
- **AND** the template includes the Result summary block with Input tokens / Output tokens / Start (UTC) / End (UTC) / Duration / Verdict / Additional tasks I did

### Requirement: The tasks-template ends with a result summary

At the bottom the template SHALL carry a **Result summary** section ending with `Input tokens:`, `Output tokens:`, `Start (UTC):`, `End (UTC):`, `Duration:` fields the runner fills in, plus an **Additional tasks I did** section for out-of-spec work.

#### Scenario: The template ends with the result summary

- **WHEN** a contributor opens any `<N>-<feature>-tasks.template.md`
- **THEN** its bottom holds a **Result summary** section ending with the `Input tokens:`, `Output tokens:`, `Start (UTC):`, `End (UTC):` and `Duration:` fields
- **AND** it also holds an **Additional tasks I did** section

### Requirement: Per-run records under `runs/` with timestamped filenames

For each execution the runner SHALL copy the matching template to `apps/ascend-agent/e2e/testing/runs/<UTC-timestamp>_<N>-<feature>-tasks.md` (ISO 8601 with colons replaced by hyphens, e.g. `2026-05-12T17-23-36`). All five tests of one sweep SHALL share the same timestamp so a sweep groups by filename. Run records are gitignored by default; operators MAY force-add specific runs as audit artifacts.

#### Scenario: Sweep groups by shared timestamp

- **WHEN** a runner starts a full-suite sweep at UTC `2026-05-12T17:23:36`
- **THEN** each of the five test run records is named `2026-05-12T17-23-36_<N>-<feature>-tasks.md`
- **AND** every record uses the same timestamp prefix

#### Scenario: Runs are ignored by default

- **WHEN** a runner produces a new run record
- **THEN** `git status` does not list it as untracked because `apps/ascend-agent/e2e/testing/runs/*` is gitignored (with `!.../runs/README.md` exception)
- **AND** the operator MAY `git add -f` a specific run record to ship it as an audit example

### Requirement: Behavior-only pass criteria - no log assertions

Every spec's **Expected** section SHALL assert only observable behavior, meaning HTTP status codes, response-body content matches, and persisted state in the S3-compatible object store / Qdrant / Postgres / Redis. The spec SHALL NOT include assertions of the form "ascend-ai-agent log shows ..." or any log-substring check. Log lines are diagnostic for triage, not pass criteria.

#### Scenario: Expected section names no log substrings

- **WHEN** a contributor opens any `<N>-<feature>-test.md`
- **THEN** the Expected section's assertions reference only HTTP status, response body fields, object-store / Qdrant / Postgres state, or fixture content
- **AND** no assertion uses the form "log contains" or names an exact log-format string

### Requirement: Bruno CLI is the canonical invocation

The runner SHALL execute each test's HTTP request via the Bruno CLI (`bru run "ascend-agent/testing/<request>.yml" --env ascend-local`) against the collection root at `docs/api/request/AscendAI/`. The Bruno request file is the single source of truth for default provider, model, embedding provider, prompt text, and file attachments. Specs SHALL NOT duplicate these defaults - they refer to "the request's Bruno defaults".

#### Scenario: Spec does not override Bruno defaults

- **WHEN** a runner reads a Run step
- **THEN** the step is a single `bru run "..." --env ascend-local` invocation with no inline provider / model / prompt overrides
- **AND** changing the default in the Bruno file does NOT require any spec edit

### Requirement: Reset commands use the host-published endpoint, or `docker exec` when a host CLI is unavailable

When a reset step needs a CLI not guaranteed on the host (`redis-cli`, `psql`), the spec SHALL invoke it via `docker exec <container> <cmd>` so the runner can execute the step on any host that has Docker installed without installing additional client tooling. Credentials needed inside containers SHALL be sourced from container env vars via `docker exec <container> sh -c '...'` rather than hardcoded in the spec.

#### Scenario: Redis and Postgres resets run inside their containers

- **WHEN** a spec wipes Redis chat history or Postgres tables for a user
- **THEN** the commands are `docker exec redis redis-cli ...` and `docker exec postgres psql -U postgres -d ascend_ai -c '...'`
- **AND** the spec does NOT require the host shell to have `redis-cli` or `psql` installed

### Requirement: Object-store reset steps do not use `docker exec`

Object-store reset steps SHALL NOT use `docker exec`, and SHALL NOT assume any client binary.

#### Scenario: An object-store reset uses no container

- **WHEN** a spec resets the object store
- **THEN** no step of it runs `docker exec`

### Requirement: Object-store steps are plain HTTP requests with `curl`

The object store is an S3-compatible endpoint published on the host at `http://localhost:4566` by a compose project this repository does not own, so neither its container name nor any client installed inside it is a stable contract. Reset, seed, and cleanup steps against it SHALL be plain HTTP requests to that endpoint using `curl`, which every runner host already has because the suite depends on it for health probes.

#### Scenario: Object-store cleanup deletes one object over HTTP

- **WHEN** a spec needs to remove a single ingested document before a run
- **THEN** the command is a single `curl` issuing `DELETE http://localhost:4566/knowledge-base/documents/<key>`
- **AND** the spec does NOT require `mc`, the AWS CLI, or any container name

### Requirement: Object-store health is probed at the Floci health endpoint

Object-store health SHALL be probed at `GET http://localhost:4566/_floci/health`, whose JSON body reports per-service status including `"s3":"running"`.

#### Scenario: Object-store precondition check targets the Floci health endpoint

- **WHEN** a spec's precondition step verifies the object store is up
- **THEN** the command is `curl -fsS http://localhost:4566/_floci/health`
- **AND** the spec does NOT reference `/minio/health/live`

### Requirement: Destructive object-store steps name a bucket this repository owns

Every destructive object-store step SHALL name the bucket it acts on literally. Deleting an object, emptying a prefix, and deleting a whole bucket are all permitted, provided the bucket named in the command is one this repository owns, meaning `knowledge-base` or `e2e-fixtures`.

#### Scenario: Reset never destroys a foreign bucket

- **WHEN** a contributor reads every reset and cleanup step across the e2e suite
- **THEN** every destructive step names its bucket literally, and that name is `knowledge-base` or `e2e-fixtures`
- **AND** no step lists the endpoint's buckets and deletes what it finds, and no step uses a wildcard in place of a bucket name

### Requirement: No object-store step acts on a bucket it does not name

A step SHALL NOT issue any destructive operation that is not scoped to such a literal bucket name, which rules out wildcards, "delete every bucket", and any reset that lists the endpoint's buckets and removes what it finds. The reason is scope rather than destructiveness: the endpoint is shared with another repository's local development stack, so an unscoped command reaches buckets this repository never created.

#### Scenario: A reset never sweeps the endpoint's buckets

- **WHEN** a reset or cleanup step removes data from the object store
- **THEN** it acts only on the bucket it names literally
- **AND** it does not list the endpoint's buckets and remove what it finds

### Requirement: Async-write tolerance where applicable

Where the system writes asynchronously after an HTTP response returns (e.g. Mem0 writes to Qdrant async after `/api/v1/memory/insert`), the spec SHALL include an explicit short wait (`sleep 5` or equivalent) between the trigger and the verification step that reads the persisted state. The wait SHALL be commented in prose so a runner understands why.

#### Scenario: Semantic-memory spec waits before scrolling Qdrant

- **WHEN** the save turn returns HTTP 200
- **THEN** the spec instructs the runner to `sleep 5` before issuing the Qdrant scroll to verify the persisted points
- **AND** the prose explains the wait by naming the async write path

### Requirement: Run record captures token usage and total wall-clock duration

Each run record SHALL include, under **Result summary**, fields for `Input tokens` (prompt tokens consumed by the AI runner across the full test), `Output tokens` (completion tokens generated), `Start (UTC)` (ISO 8601 instant before the first prerequisite check), `End (UTC)` (instant after the last verification step), and `Duration` (HH:MM:SS = End − Start). Duration SHALL reflect total per-test wall-clock - prerequisites + reset + run + verify - not just the Bruno request duration.

#### Scenario: Duration captures the full test, not the Bruno call

- **WHEN** a Bruno call takes 5 seconds but the full test (prereqs + reset + Bruno + verification) takes 3 minutes
- **THEN** the run record's Duration field reads `00:03:00` or thereabouts, NOT `00:00:05`
- **AND** the runner records Start before any prerequisite check and End after the last verification

### Requirement: Sweep runs against a live stack the runner does not manage

The runner SHALL execute against a stack that is already running (`docker compose up -d` for backing services, `./gradlew bootRun` for the ascend-ai-agent on host, or both fully containerized). The runner SHALL NOT start, stop, or recreate any container. Prerequisite check commands verify reachability; if any check fails the test halts and the run record's Verdict is FAIL with the failure recorded under Result summary.

#### Scenario: Pre-flight unreachable halts the run

- **WHEN** a prerequisite check (e.g. `curl http://localhost:9917/actuator/health`) fails
- **THEN** the runner stops the test and writes the failure into Result summary
- **AND** the runner does NOT attempt to start or restart any service

### Requirement: Standardized capability matrix

There SHALL be five canonical capability tests. The first canonical capability test SHALL be `1-weather-mcp-test.md` (MCP tool invocation). The second canonical capability test SHALL be `2-image-description-test.md` (vision-capable model accepts an attached image). The third canonical capability test SHALL be `3-summarization-test.md` (PDF parsed page-by-page through Docling and summarized from real content).

#### Scenario: Capability matrix is documented in the e2e README

- **WHEN** a contributor opens `apps/ascend-agent/e2e/README.md`
- **THEN** the capability table lists exactly these five entries with links to spec and template files
- **AND** "what it proves" describes the observable behavior each test exercises

### Requirement: The semantic memory and RAG capability tests

The fourth canonical capability test SHALL be `4-semantic-memory-test.md` (a fact stated in turn 1 is recalled in turn 2 from Qdrant via AscendMemory after chat history wipe). The fifth canonical capability test SHALL be `5-rag-test.md` (Markdown / PDF / DOCX uploaded to the object store, ingested into Qdrant, and surfaced in a later prompt with grounded citations).

#### Scenario: The last two canonical tests are named

- **WHEN** a contributor lists the canonical capability tests
- **THEN** the fourth is `4-semantic-memory-test.md` and the fifth is `5-rag-test.md`

### Requirement: A command inside a service with several copies names the compose service

A spec, template, README step or permission allowlist entry that runs a command inside ascend-web-hunter, or reads its
logs, SHALL use the compose form (`docker compose exec`, `cp`, `logs` or `ps`) with the service name `ascend-web-hunter`,
and `--index <n>` for one copy, never a container name. It SHALL name no `-f` flag, except a `-f` that names
`compose.ascend-web-hunter.yaml` by its path from the current folder while the scraping file runs alone.

#### Scenario: A reviewer searches the suites

- **WHEN** a reviewer searches the e2e suites, their templates and the allowlist section for a `docker exec`, `docker cp`,
  `docker logs` or `docker inspect` that names `ascend-web-hunter`
- **THEN** none is found outside `e2e/testing/runs/`

#### Scenario: A step aimed at one copy

- **WHEN** a step must act on the second of two copies
- **THEN** it uses `docker compose exec --index 2 ascend-web-hunter <command>`

#### Scenario: The scraping file runs alone

- **WHEN** a step runs a command inside ascend-web-hunter while only the project `ascend-scrapper` is up
- **THEN** from the repository root it uses `docker compose -f compose.ascend-web-hunter.yaml exec ascend-web-hunter <command>`
- **AND** from another folder the `-f` names the same file by its path from that folder, such as
  `-f ../../../../compose.ascend-web-hunter.yaml` inside the Bruno collection root
