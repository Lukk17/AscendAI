# ADR-004: Audacity zip-slip + ffmpeg argv guard

**Date**: 2026-06-01
**Status**: Accepted

---

## Context

Audacity projects arrive as user-supplied `.zip` files (`.aup` XML + `_data/` directory of tracks). Two attack
vectors were unguarded:

1. **Zip slip**: `zipfile.ZipFile.extractall()` writes each member to its declared path. A malicious zip with
   members like `../../../etc/cron.d/payload`, absolute Windows paths, or symlinks could overwrite arbitrary host
   files.
2. **ffmpeg argv injection**: track filenames extracted from the zip are passed positionally to `subprocess.run`. A
   filename starting with `-` is interpreted by ffmpeg as a flag - and ffmpeg supports `http://`, `concat:`, `lavfi`
   protocols that turn into SSRF / arbitrary-command vectors.

Plus `subprocess.run` calls had no `timeout=`, so a wedged ffmpeg (corrupt input, network mount stall) could block
the worker thread indefinitely.

---

## Decision

`audacity_parser._safe_zip_extract` replaces `extractall()`:

- Iterates `zip_ref.infolist()` and resolves each member's target via `(root / member.filename).resolve()`. Rejects
  any target whose `is_relative_to(root)` is False.
- Sums uncompressed sizes against `settings.MAX_ZIP_UNCOMPRESSED_BYTES` (5 GiB) while iterating; trips
  `FileSizeExceededError` early.
- Members whose basename starts with `-` are renamed to `_dash_<uuid>.<ext>` before write, so ffmpeg can never see a
  flag-shaped argv. Directory entries are validated the same way. Leading slashes and backslashes are stripped before
  the check. A symlink entry is not rejected: it is written as a plain file that holds the link text, never as a link.
  A drive letter gets no special handling: on Linux `C:/x` becomes the folder `C:` inside the extraction folder.

`_run_subprocess` wraps every ffmpeg / ffprobe call with `timeout=settings.FFMPEG_TIMEOUT_SECONDS` (default 180 s)
and records outcome in `FFMPEG_INVOCATIONS_TOTAL{binary, outcome=success|timeout|error}` Prometheus counter. Untrusted
XML is parsed with `defusedxml.ElementTree.parse` rather than the stdlib (billion-laughs / XXE defence).

(`src/transcription/audacity_parser.py`)

---

## Alternatives Considered

### Alternative 1: Continue using `extractall()` + trust input

- **Pros**: Less code.
- **Cons**: Zip slip is a published OWASP attack class. Any vetting we offload to "trust the upload" is misplaced.

### Alternative 2: Use a sandboxing tool (firejail, gVisor)

- **Pros**: Defence in depth.
- **Cons**: Not portable to the docker-compose deployment model used here.

---

## Consequences

### Positive

- Zip slip class eliminated.
- ffmpeg argv injection eliminated (filenames are renamed before subprocess call).
- Hung ffmpeg can't pin a worker thread forever.
- XXE / billion-laughs class eliminated by `defusedxml`.
- Observability: every ffmpeg invocation is counted with its outcome.

### Negative

- Slightly slower extraction (per-member validation vs single `extractall` call).
- The cap on uncompressed size means a legitimately huge multi-hour Audacity project might be rejected; the 5 GiB
  cap matches the user's stated preference and is configurable.

---

## Amendment 2026-12-08: the guards moved into shared modules

The zip extraction described above now lives in `src/transcription/safe_zip.py` as `safe_zip_extract`, and the ffmpeg and ffprobe wrapper with its timeout and counter lives in `src/transcription/audio_conversion.py` as `run_subprocess`, together with the 16 kHz mono conversion. The Audacity parser and the new speaker tracks parser (`src/transcription/tracks_parser.py`, behind `POST /api/v1/transcribe/tracks` and the MCP tool `transcribe_tracks`) both call them, so both kinds of zip get the same zip-slip guard, size cap, flag-shaped name rename and ffmpeg timeout. `safe_zip_extract` now also returns every extracted file keyed by its member name, so a parser reads a renamed file from its new path and still knows its original name. The size cap message no longer says Audacity. The rules of this record are unchanged.

The same day `safe_zip_extract` gained an optional list of member names. The speaker tracks parser reads the entry list of the zip first, checks the speaker names on it, and unpacks only the audio files, so the size cap counts only those. The Audacity parser still unpacks everything. The extractor never creates the extraction folder or a folder above a member, so it stops with `FileNotFoundError` once the folder was removed instead of creating it again. Each request keeps its folder and its zip in a `TempWorkspace` (`src/adapters/temp_workspace.py`), which runs the blocking work in worker threads and removes both when the request ends and again when the last worker thread ends, so a cancelled request leaves nothing behind. A failed or timed out ffmpeg or ffprobe call is logged once, as a warning that names the binary and the exit code or the timeout, and is raised as `MediaToolError` with no inner exception, which answers the fixed `internal` error. The error boundary then writes only its one-line refusal record, with no traceback and no path.
