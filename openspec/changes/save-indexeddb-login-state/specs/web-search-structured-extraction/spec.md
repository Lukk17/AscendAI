## ADDED Requirements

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

## MODIFIED Requirements

### Requirement: A routing failure keeps the HTML extraction, except for a document refused for its size

A routing failure SHALL return the HTML extraction, which a PDF has not, with a `routing_error` field rather than fail the read. A direct read of a document refused for its size SHALL end at once, answering HTTP 200 with `status` `error`, `reason` `routing_error` and `routing_error` `file_too_large`, and SHALL run no HTML tier and no human tier. A page whose main link is such a document SHALL keep the page's own text with a `routing_error` field.

#### Scenario: Oversized PDF not sent

- **WHEN** a read targets a PDF whose `Content-Length` is above `DOCUMENT_MAX_BYTES`
- **THEN** the body is not read and nothing is posted to docling-serve
- **AND** the read answers HTTP 200 with `routing_error` `file_too_large` and no HTML tier and no human tier runs, also when the server closes without sending a body
