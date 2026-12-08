# ADR-001: URI-only MCP transport with SSRF + file:// jail

**Date**: 2026-06-01
**Status**: Accepted
**Deciders**: Łukasz Sarna

---

## Context

The MCP surface accepts `audio_uri` instead of multipart uploads (MCP clients are server-to-server and have no
multipart story). Without explicit guards the URI fetcher reaches arbitrary network targets and arbitrary local
files: an attacker can probe internal network topology via `http://169.254.169.254/...` (AWS IMDS), read internal
service URLs (`http://qdrant:6333/`, `http://redis:6379/`), or read host secrets via `file:///etc/passwd`,
`file:///proc/self/environ`. This is exactly the attack model ascend-ocr's ADR-001 fixed for its OCR fetcher.

---

## Decision

The MCP `audio_uri` parameter only accepts two schemes, each guarded:

1. `http(s)://` - the library `check_fetch_uri` resolves the hostname and rejects any IP that
    matches a loopback, private, link-local, multicast, reserved, or unspecified address. Hostnames listed in `MCP_ALLOWED_HOSTS` bypass the private-address check (for the host-published S3-compatible
    object store, reached via `host.docker.internal`). Unresolvable hostnames are rejected. The download path streams
    with `MAX_DOWNLOAD_BYTES` enforcement through `guarded_get` with `PinnedResolver`, so every redirect hop is re-checked against the same policy and a public URL that redirects to a private address is refused.
2. `file://` - disabled by default. Requires `MCP_FILE_URI_ROOT` to be set; URIs are resolved under the root via
    the library guard and rejected when they escape it (catches `..` traversal even with
    symlinks).

All other schemes (`ftp`, `data:`, bare paths, Windows drive letters) are rejected with a `ValueError` that maps to
a `validation: ` MCP tool error. (`src/adapters/download_service.py`, `ascend-python-common` `uri_guard.py`)

---

## Alternatives Considered

### Alternative 1: Accept any URI; trust upstream callers

- **Pros**: Simplest.
- **Cons**: Cloud metadata is reachable from any compromised caller. Internal services exposed.
- **Why not**: Single shared MCP gateway means any compromised tool exposes the whole platform.

### Alternative 2: Allow file:// freely; rely on filesystem permissions

- **Pros**: No env-var to set.
- **Cons**: The container's `appuser` can still read `/etc/passwd`, `/proc/self/environ`, mounted docker secrets.
- **Why not**: Permissions aren't a substitute for explicit path validation.

---

## Consequences

### Positive

- SSRF surface eliminated for the MCP path. Cloud metadata, internal services, and link-local addresses are blocked.
- `file://` requires an explicit opt-in via env var; production deployments without that var get a clean rejection.
- Same model as the sibling ascend-ocr service; ops staff only learn one pattern.

### Negative

- Adds two env vars (`MCP_FILE_URI_ROOT`, `MCP_ALLOWED_HOSTS`) operators must understand, defined in
  `src/config/config.py` via the library `McpFetchSettings` base.
- DNS resolution adds latency to every HTTP MCP call; with 1-2 ms cache hits this is acceptable.

### Risks

- **DNS rebinding**: a hostname that initially resolves to a public IP could re-resolve to a private one between the
  guard check and the connect. Mitigation: the download connects through `PinnedResolver`, so the connection goes only to the checked addresses.

---

## Amendment 2026-10-04: the setting is now `ALLOWED_PRIVATE_HOSTS` (add-ascend-python-common, owner answer 68.2)

The allow list setting this record names is `ALLOWED_PRIVATE_HOSTS`. It was renamed from `MCP_ALLOWED_HOSTS` on
2026-10-04; every other setting keeps its name. The status line above and the rest of this record are unchanged.

---

## Amendment 2026-12-08: `transcribe_tracks` follows the URI-only rule

The MCP tool `transcribe_tracks`, added beside the REST route `POST /api/v1/transcribe/tracks`, transcribes one meeting recorded as one audio file per speaker, sent as one `.zip`. Like `transcribe_audacity`, it takes the address of that zip in `audio_uri` and never its bytes. The address goes through the same `download_to_temp_async` as every other tool, so the `http(s)://` guard with `PinnedResolver`, the `file://` jail under `MCP_FILE_URI_ROOT` and the `MAX_DOWNLOAD_BYTES` cap apply unchanged. The rest of this record is unchanged.
