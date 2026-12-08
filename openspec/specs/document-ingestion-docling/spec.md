# document-ingestion-docling Specification

## Purpose

ascend-ai-agent converts uploaded documents through `docling-serve`, and this capability pins how it addresses that service. The client posts multipart files to the real conversion endpoint, the shipped defaults work against the `docling-serve` instance in the monorepo compose file with no overrides, the earlier wrong path is normalised with a warning instead of silently returning 404, and the fully resolved upload URL is logged at startup so a misconfiguration surfaces at boot rather than at the first user request.

## Requirements
### Requirement: Docling client targets the correct upload endpoint

The Docling client SHALL POST multipart files to the `/v1/convert/file` endpoint of `docling-serve`. The default configuration SHALL work out of the box against the `docling-serve` instance defined in the monorepo `compose.yaml` (port 5001).

#### Scenario: Default configuration round-trips

- **WHEN** ascend-ai-agent boots with no overrides for `app.docling.base-url` or `app.docling.api-path` and `docling-serve` is running on `http://localhost:5001`
- **THEN** the resolved Docling URL is `http://localhost:5001/v1/convert/file`, with no query string
- **AND** a multipart POST to that URL succeeds (HTTP 200) for a valid PDF

#### Scenario: Conversion options travel as multipart form fields

- **WHEN** the client posts a document to the Docling URL
- **THEN** the multipart body carries the file in the field `files`, `to_formats=md` and `image_export_mode=placeholder` as form fields
- **AND** the URL carries no query string, because `docling-serve` reads its options only from form fields
- **AND** the ingested text is the `document.md_content` field of the answer, with every picture as a placeholder and no base64 image data

#### Scenario: Answer without Markdown

- **WHEN** the `docling-serve` answer has no text in `document.md_content`
- **THEN** the client returns no document text and reads no other field of the answer

#### Scenario: PDF summarization end-to-end

- **WHEN** a user calls `POST /api/v1/ai/prompt` with a `document=@test.pdf` part
- **THEN** the agent does NOT return HTTP 502 with the message `Failed to process document with Docling`
- **AND** the response includes a summarization of the PDF content

#### Scenario: Defensive normalization of legacy path

- **WHEN** `app.docling.api-path` is configured as exactly `/v1/convert` (the previous incorrect default)
- **THEN** the client logs a WARN at startup explaining the value will be normalized to `/v1/convert/file`
- **AND** subsequent requests target `/v1/convert/file`

### Requirement: Docling endpoint visibility at startup

The Docling client SHALL log the fully-resolved upload URL at startup so misconfiguration is detectable without waiting for the first user request.

#### Scenario: Boot-time log

- **WHEN** ascend-ai-agent finishes startup
- **THEN** the logs contain a single INFO line of the form `[DoclingClient] Configured upload endpoint: <fully-resolved-url>`

