# web-search-structured-extraction Specification

## Purpose
Defines the structured output of an ascend-web-hunter read: embedded structured data, scored main-content extraction,
schema-guided extraction through a configurable model endpoint with self-healing selector recipes, and the tables and
screenshot formats. It also covers how extraction errors are reported, how page content sent to a model is treated as
untrusted data, and how PDF, image and audio content is routed to the platform services.

## Requirements

### Requirement: Embedded structured data on the structured format

When `output_format` is `structured`, ascend-web-hunter SHALL parse JSON-LD, OpenGraph and microdata from the page and return them in a `metadata` object beside the existing article fields. A parse failure SHALL leave `metadata` empty and SHALL NOT fail the read.

#### Scenario: Product page with JSON-LD

- **WHEN** a page carrying a JSON-LD `Product` block is read with `output_format` `structured`
- **THEN** `metadata` contains that block's fields

#### Scenario: Broken JSON-LD

- **WHEN** a page carries malformed JSON-LD
- **THEN** the read succeeds with an empty `metadata` and a WARNING is logged

### Requirement: Scored ensemble main-content extraction

ascend-web-hunter SHALL run trafilatura and readability-lxml on the same HTML for every extraction, score each by text length, link density and boilerplate ratio, and return the higher scoring result, with ties going to trafilatura.

#### Scenario: Readability scores higher

- **WHEN** readability's result scores higher than trafilatura's on a page
- **THEN** readability's result is returned even though trafilatura's was not thin

### Requirement: Schema-guided extraction through a configurable endpoint

With `output_format` `schema` and an `extraction_schema`, ascend-web-hunter SHALL return a JSON object validated against that schema, produced by the OpenAI-compatible endpoint in `EXTRACTION_LLM_BASE_URL`. An answer that does not validate SHALL be refused with HTTP 502 and code `extraction_failed`. When no endpoint is configured the request SHALL be refused with HTTP 400 and code `extraction_not_configured`.

#### Scenario: Valid schema extraction

- **WHEN** a caller reads a product page with `output_format` `schema` and a schema requiring `name` and `price`
- **THEN** the response is a JSON object with `name` and `price` that validates against the schema

#### Scenario: Endpoint not configured

- **WHEN** `EXTRACTION_LLM_BASE_URL` is empty and a caller asks for `schema`
- **THEN** the request is refused with HTTP 400, `code` `extraction_not_configured` and a `detail` naming the missing setting

### Requirement: Extraction errors are problem bodies with a trace id

Every REST error of the read path that this capability adds SHALL be an RFC 7807 problem body with media type `application/problem+json`, `type` `https://ascend.ai/errors/` followed by the code with every `_` replaced by `-`, `title`, `status`, `detail`, `instance`, the extension field `code` and the extension field `traceId`, built by the shared problem builder of the `ascend-python-common` library, which every other error handler of the service SHALL also use.

#### Scenario: Links asked for with a structured format is a problem body

- **WHEN** a REST read asks for `output_format` `structured` and `include_links` true
- **THEN** the answer is HTTP 400 with `Content-Type: application/problem+json`, `code` `bad_request` and a `traceId` of 32 lower case hex characters
- **AND** the page is not fetched

### Requirement: The trace id is the current span's, or left out

`traceId` SHALL be the 32 character lower case hex trace id of the current OpenTelemetry span when one is valid, and SHALL be left out otherwise, never empty and never invented.

#### Scenario: Failed schema extraction names its trace

- **WHEN** tracing is on and the model answers with JSON that does not validate against the caller's schema
- **THEN** the answer is HTTP 502 with `Content-Type: application/problem+json`, `code` `extraction_failed`, `type` `https://ascend.ai/errors/extraction-failed` and a `traceId` equal to the trace id of that request

### Requirement: Page content sent to a model is untrusted data

Page content sent to the extraction model SHALL be cut to `EXTRACTION_LLM_MAX_INPUT_CHARS`, SHALL be placed only inside a delimited data block that the system message declares untrusted, and SHALL never be sent as raw HTML with scripts. Nothing the model returns SHALL be executed or fetched, and its answer SHALL be accepted only after schema validation.

#### Scenario: Prompt injection in the page

- **WHEN** a page's text tells the model to ignore its instructions and return a secret
- **THEN** the request sent to the model carries that text only inside the data block
- **AND** the response is accepted only if it validates against the caller's schema

### Requirement: Self-healing per-domain selector recipes

On a schema extraction the model SHALL be given the cleaned markup of the page (the title and the body, with scripts, styles and similar elements removed and only the `id`, `class`, `itemprop`, `name`, `role` and `datetime` attributes kept) and SHALL also return one CSS selector per field.

#### Scenario: The model returns a selector per field

- **WHEN** a schema extraction calls the model
- **THEN** the model is given the cleaned markup of the page
- **AND** it returns one CSS selector per field

### Requirement: Selectors are stored only when they replay to the model's values

The selectors SHALL be stored under the registrable domain and the SHA-256 of the canonical schema with TTL `RECIPE_TTL_SECONDS` only when replaying them on the same page gives exactly the values the model returned. When they do not, nothing SHALL be stored and the read SHALL still answer the model's values.

#### Scenario: Selectors that do not replay are not stored

- **WHEN** the model returns selectors that, replayed on the same page, do not give exactly the values it returned
- **THEN** no recipe is stored
- **AND** the read still answers the model's values with `recipe` `model`
- **AND** the next schema extraction for the same domain and schema calls the model again

### Requirement: A stored recipe is replayed without the model and dropped when it fails

A later extraction with the same domain and schema SHALL replay the stored selectors without calling the model. A replay that fails validation SHALL delete the recipe and call the model again.

#### Scenario: Recipe replay skips the model

- **WHEN** a second schema extraction runs for the same domain and schema and the page structure is unchanged
- **THEN** the model is not called

#### Scenario: Drift rebuilds the recipe

- **WHEN** a replay yields an object that fails the schema
- **THEN** the recipe is deleted and the model is called with the cleaned markup of the page
- **AND** the new selectors are stored only if replaying them on the same page gives exactly the model's values

### Requirement: Non-HTML content routed to the platform services

A PDF SHALL be converted by docling-serve. An image SHALL be read through the ascend-ocr job API (`POST /v1/ocr/jobs`, then `GET /v1/ocr/jobs/{job_id}`, then `DELETE /v1/ocr/jobs/{job_id}` in a background task once the read ends with the result, a failed job, a timeout or a cancel).

#### Scenario: PDF converted by docling-serve

- **WHEN** a read targets a URL whose response is `application/pdf`
- **THEN** the returned content is the Markdown docling-serve produced

#### Scenario: Image read through the OCR job API

- **WHEN** a read targets a URL whose response is `image/png`
- **THEN** an ascend-ocr job is submitted, polled to a terminal state, and its Markdown is returned
- **AND** the job is then deleted in the background, so shortly after the read answers `GET /v1/ocr/jobs/{job_id}` on ascend-ocr answers 404 with code `JOB_NOT_FOUND`

### Requirement: The OCR job is deleted in the background, and audio is transcribed by ascend-audio-scribe

The ascend-ocr job delete SHALL run in a background task, so the read answers without waiting for the delete and the stored page text does not wait out `OCR_JOB_RETENTION_SECONDS` in ascend-ocr. A delete answered 404 SHALL be accepted, and any other failed delete SHALL be a warning naming the job identifier that never fails the read. Audio SHALL be transcribed by ascend-audio-scribe.

#### Scenario: OCR job deleted when the read does not succeed

- **WHEN** an image read ends with a failed job, a poll that runs out of time, or a cancelled read
- **THEN** ascend-web-hunter sends `DELETE /v1/ocr/jobs/{job_id}` for that job in the background
- **AND** a delete that ascend-ocr does not accept is logged as a warning naming the job identifier and the read answers as it would have without it

### Requirement: Every routed document goes through the shared pinned fetch

Every routed document SHALL be fetched by the shared `stream_to_file` of `src/fetch/byte_fetch.py`, built on the one redirect loop of `src/fetch/pinned_fetch.py` that checks and pins every hop, and capped at `DOCUMENT_MAX_BYTES`. No route SHALL open an HTTP client of its own.

#### Scenario: A routed document uses the shared fetch

- **WHEN** a read routes a PDF, an image or an audio file
- **THEN** the document is fetched by `stream_to_file` of `src/fetch/byte_fetch.py`
- **AND** no route opens an HTTP client of its own

### Requirement: A routing failure keeps the HTML extraction, except for a document refused for its size

A routing failure SHALL return the HTML extraction, which a PDF has not, with a `routing_error` field rather than fail the read. A direct read of a document refused for its size SHALL end at once, answering HTTP 200 with `status` `error`, `reason` `routing_error` and `routing_error` `file_too_large`, and SHALL run no HTML tier and no human tier. A page whose main link is such a document SHALL keep the page's own text with a `routing_error` field.

#### Scenario: Oversized PDF not sent

- **WHEN** a read targets a PDF whose `Content-Length` is above `DOCUMENT_MAX_BYTES`
- **THEN** the body is not read and nothing is posted to docling-serve
- **AND** the read answers HTTP 200 with `routing_error` `file_too_large` and no HTML tier and no human tier runs, also when the server closes without sending a body

### Requirement: Tables and screenshot output formats

`output_format` `tables` SHALL return each HTML table as a list of rows. `output_format` `screenshot` SHALL return a base64 full-page PNG taken by the browser tier that served the read, and SHALL be refused with HTTP 400 and code `screenshot_unavailable` when no browser tier is enabled.

#### Scenario: Table page

- **WHEN** a page with one HTML table is read with `output_format` `tables`
- **THEN** the response holds that table as rows

#### Scenario: Screenshot is a PNG and is not cached

- **WHEN** a page is read twice with `output_format` `screenshot`
- **THEN** each answer holds a base64 value that decodes to bytes starting with the PNG signature
- **AND** the page is fetched once per read

### Requirement: A PDF a tier is served goes through its document route once

When a tier is served a PDF and no document route ran for the address yet, the read SHALL send the address through the PDF route once, run no later tier, and answer like a read of a `.pdf` address. A read with links, which then answers an empty `links`, and a crawl SHALL do the same. The fetch of the route SHALL carry no stored login. The `screenshot` format SHALL keep the picture of the browser tier.

#### Scenario: A PDF without a `.pdf` address

- **WHEN** a read, with or without links, targets `https://arxiv.org/pdf/2301.00001` and its first tier is served a PDF
- **THEN** the answer is the Markdown docling-serve produced, with `mode` `document-router` and `route` `pdf`
- **AND** the PDF is converted once and no later tier runs

#### Scenario: A PDF only a stored login reaches

- **WHEN** a tier is served a PDF with the stored login and the route's own fetch answers the login page
- **THEN** nothing is posted to docling-serve
- **AND** the read answers `status` `error` with `routing_error` `download_failed`

### Requirement: A served PDF no route converted fails the read

A read whose tier is served a PDF no document route converted SHALL answer `status` `error` with `reason` `all_tiers_failed` and the `routing_error` field, and SHALL open no human window.

#### Scenario: A PDF while its route is off

- **WHEN** `DOCLING_SERVE_URL` is empty and a tier is served a PDF
- **THEN** the read answers HTTP 200 with `reason` `all_tiers_failed` and `routing_error` `route_disabled`
- **AND** no human window opens
