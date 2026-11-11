# Document Ingestion (RAG)

AscendAI ingests Markdown, PDF, and DOCX into Qdrant via the object store. Markdown takes a fast path; other formats route
through Unstructured and Docling before embedding.

---

### Two-step lifecycle

Ingestion is split into two stages on purpose.

1. **Upload.** Writes the file to the object store under `obsidian/` (`.md`) or `documents/` (everything else). Nothing is
   embedded yet.
2. **Run.** Scans the bucket, embeds new or changed files into the matching Qdrant collection, and records state in
   `public.int_metadata_store` (PostgreSQL) so re-uploads are idempotent.

You trigger Run manually by default. An auto-poller exists but is off out of the box
(`app.ingestion.auto.enabled=false`) so the agent doesn't spend embedding tokens on every restart and you're never
surprised by background ingestion costs. Set `app.ingestion.auto.enabled=true` in
[application.yaml](../apps/ascend-agent/src/main/resources/application.yaml) (or via env) to opt in.

---

### Option 1: Upload with curl

The object store answers the S3 REST API on `http://localhost:4566` without authentication, so a plain `curl` uploads a
file into the `knowledge-base` bucket. ascend-ai-agent creates the bucket on startup when it does not exist. A web UI
for the store runs in the separate `floci-ui` container of the local development stack, on [http://localhost:4500](http://localhost:4500).

- **Markdown.** `.md` files (best if exported from Obsidian).
- **Documents.** PDFs, DOCX, etc. (processed via the Unstructured API).

Bash:

```bash
curl -X PUT --data-binary "@pierogi-recipe.docx" http://localhost:4566/knowledge-base/documents/pierogi-recipe.docx
```

PowerShell:

```powershell
curl.exe -X PUT --data-binary "@pierogi-recipe.docx" http://localhost:4566/knowledge-base/documents/pierogi-recipe.docx
```

Then trigger Run.

Bash:

```bash
curl -X POST "http://localhost:9917/api/v1/ingestion/run?embeddingProvider=lmstudio"
```

PowerShell:

```powershell
curl.exe -X POST "http://localhost:9917/api/v1/ingestion/run?embeddingProvider=lmstudio"
```

---

### Option 2: CLI via ascend-ai-agent

Upload files through the ascend-ai-agent's API. The agent routes them to the correct folder (`obsidian/` or `documents/`).

Bash:

```bash
curl -X POST -F "file=@notes.md" http://localhost:9917/api/v1/ingestion/upload
```

PowerShell:

```powershell
curl.exe -X POST -F "file=@notes.md" http://localhost:9917/api/v1/ingestion/upload
```

Then trigger Run.

Bash:

```bash
curl -X POST "http://localhost:9917/api/v1/ingestion/run?embeddingProvider=lmstudio"
```

PowerShell:

```powershell
curl.exe -X POST "http://localhost:9917/api/v1/ingestion/run?embeddingProvider=lmstudio"
```

---

### What happens during Run

1. ascend-ai-agent scans `knowledge-base` (optionally narrowed by `prefix=obsidian/` or `documents/`).
2. Markdown files are parsed in-process; other formats are sent to Unstructured / Docling for conversion.
3. Chunks are embedded with the requested provider (`lmstudio` and `gemini` go to 768 dims, `openai` goes to 1536
   dims) and stored in the matching Qdrant collection (`ascendai-768` or `ascendai-1536`).
4. State is recorded in `public.int_metadata_store` so an unchanged file is skipped on the next Run.

---

### Narrowing a Run with `prefix`

`POST /api/v1/ingestion/run` takes an optional `prefix` query parameter that limits the bucket scan to keys starting
with that prefix.

- Omit it. Scans the whole `knowledge-base` bucket (both `obsidian/` and `documents/`).
- `prefix=obsidian/`. Only Markdown files (`.md` lands in this folder via upload routing).
- `prefix=documents/`. Only PDFs, DOCX, and the rest.
- Any deeper prefix, e.g. `prefix=obsidian/notes/2026/`. Matches that S3 path exactly. Handy for re-indexing one slice
  without touching the rest.

Folder names come from `app.ingestion.folders.obsidian` and `app.ingestion.folders.documents` in
[application.yaml](../apps/ascend-agent/src/main/resources/application.yaml). The upload endpoint routes `.md` to
`obsidian/` and everything else to `documents/`.

---

### Auto-poller (opt-in)

If you'd rather not call Run by hand, enable the scheduler.

```yaml
app:
  ingestion:
    auto:
      enabled: true
```

It scans the bucket on a fixed interval (configurable in
[application.yaml](../apps/ascend-agent/src/main/resources/application.yaml)) and ingests anything new. Off by default to
keep startup fast and embedding spend predictable.

---

### Reset / re-ingest

To force re-processing of files, see
[TROUBLESHOOTING.md, Resetting ingestion history](TROUBLESHOOTING.md#3-resetting-ingestion-history-postgresql).

---

### See also

- [../README.md](../README.md). Monorepo overview, Quick Start, ports.
- [../apps/ascend-agent/README.md](../apps/ascend-agent/README.md). RAG pipeline + agent endpoints.
- [DEPLOYMENT.md](DEPLOYMENT.md). Compose recipes.
- [TROUBLESHOOTING.md](TROUBLESHOOTING.md). Reset recipes when state gets stuck.
