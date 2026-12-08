import asyncio
import hashlib
import socket
import time
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final
from unittest.mock import patch

import pytest
import pytest_asyncio
from ascend_python_common.uri_guard import UnsafeUriError
from botocore.exceptions import ClientError
from curl_cffi import CurlOpt
from curl_cffi.requests.headers import Headers
from redis.exceptions import ConnectionError as RedisConnectionError

from src.storage.object_store import ObjectStore

if TYPE_CHECKING:
    from src.download.download_store import DownloadStore
    from src.download.downloader import DownloadOutcome
    from src.download.models import DownloadRequest

FIXTURE_FILES: Final[Path] = Path(__file__).resolve().parents[2] / "e2e" / "fake-site" / "files"

PUBLIC_ADDRESSES: Final[dict[str, str]] = {
    "files.example.test": "93.184.216.34",
    "cdn.example.test": "93.184.216.35",
    "mirror.example.net": "93.184.216.36",
}
PRIVATE_ADDRESSES: Final[dict[str, str]] = {"internal.example.test": "10.0.0.5"}

FAST_CLOCK_FACTOR: Final[float] = 1000.0
BROWSER_AGENT_MARKERS: Final[tuple[str, ...]] = ("Mozilla", "Chrome")


@dataclass
class FakeAnswer:
    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    chunk_size: int = 16 * 1024
    chunk_delay_seconds: float = 0.0


@dataclass(frozen=True)
class SentRequest:
    url: str
    headers: dict[str, str]
    cookies: dict[str, str]
    resolve: list[str]
    impersonate: str | None = None


def cloudflare_challenge() -> FakeAnswer:
    return FakeAnswer(
        status=403,
        headers={"cf-mitigated": "challenge", "Content-Type": "text/html"},
        body=b"<!doctype html><html><head><title>Just a moment...</title></head><body></body></html>",
    )


def _claims_a_browser(impersonate: str | None, headers: dict[str, str]) -> bool:
    agent = headers.get("User-Agent", "")
    return impersonate is not None or any(marker in agent for marker in BROWSER_AGENT_MARKERS)


class FakeResponse:
    def __init__(self, answer: FakeAnswer) -> None:
        self._answer = answer
        self.status_code = answer.status
        self.headers = Headers(answer.headers)
        self.quit_now = asyncio.Event()
        self.closed = False
        self.chunks_sent = 0

    async def aclose(self) -> None:
        self.closed = True

    async def aiter_content(self) -> AsyncIterator[bytes]:
        body = self._answer.body
        for start in range(0, len(body), self._answer.chunk_size):
            if self.quit_now.is_set():
                return
            if self._answer.chunk_delay_seconds:
                await asyncio.sleep(self._answer.chunk_delay_seconds)
            self.chunks_sent += 1
            yield body[start : start + self._answer.chunk_size]


class _CookieJar(dict[str, str]):
    def __init__(self) -> None:
        super().__init__()
        self.cleared = 0

    def clear(self) -> None:
        self.cleared += 1
        super().clear()


class FakeCurlSession:
    def __init__(self, site: "FakeCurlSite", impersonate: str | None) -> None:
        self._site = site
        self._impersonate = impersonate
        self.curl_options: dict[Any, Any] = {}
        self.cookies = _CookieJar()

    async def __aenter__(self) -> "FakeCurlSession":
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    async def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        cookies: dict[str, str] | None = None,
        **_kwargs: Any,
    ) -> FakeResponse:
        resolve = [str(entry) for entry in self.curl_options.get(CurlOpt.RESOLVE, [])]
        sent_headers = dict(headers or {})
        self._site.sent.append(
            SentRequest(url, sent_headers, dict(cookies or {}), resolve, self._impersonate)
        )
        response = FakeResponse(self._site.answer(url, self._impersonate, sent_headers))
        self._site.responses.append(response)

        return response


class FakeCurlSite:
    """The curl_cffi form of httpx's MockTransport: one canned answer per URL."""

    def __init__(self) -> None:
        self.routes: dict[str, FakeAnswer] = {}
        self.browser_challenged: set[str] = set()
        self.sent: list[SentRequest] = []
        self.responses: list[FakeResponse] = []

    def serve(self, url: str, answer: FakeAnswer) -> None:
        self.routes[url] = answer

    def challenge_browsers(self, url: str) -> None:
        """Answer *url* with a Cloudflare challenge to every request that claims to be a browser."""
        self.browser_challenged.add(url)

    def answer(self, url: str, impersonate: str | None, headers: dict[str, str]) -> FakeAnswer:
        if url in self.browser_challenged and _claims_a_browser(impersonate, headers):
            return cloudflare_challenge()
        return self.routes.get(url, FakeAnswer(status=404, body=b"not found"))

    def serve_file(self, url: str, name: str, headers: dict[str, str] | None = None) -> bytes:
        body = (FIXTURE_FILES / name).read_bytes()
        self.routes[url] = FakeAnswer(headers=headers or {}, body=body)

        return body

    def redirect(self, url: str, location: str, status: int = 302) -> None:
        self.routes[url] = FakeAnswer(status=status, headers={"Location": location})

    def session(self, *_args: Any, impersonate: str | None = None, **_kwargs: Any) -> FakeCurlSession:
        return FakeCurlSession(self, impersonate)


def folder_is_empty(folder: Path) -> bool:
    return not any(folder.iterdir())


async def _fake_lookup(host: str, port: int) -> list[Any]:
    address = PUBLIC_ADDRESSES.get(host) or PRIVATE_ADDRESSES.get(host)
    if address is None:
        raise UnsafeUriError("host does not resolve")

    return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, port))]


@pytest.fixture
def fake_site() -> Iterator[FakeCurlSite]:
    site = FakeCurlSite()
    with (
        patch("src.fetch.byte_fetch.requests.AsyncSession", side_effect=site.session),
        patch("ascend_python_common.uri_guard._lookup", side_effect=_fake_lookup),
    ):
        yield site


@pytest_asyncio.fixture
async def fast_clock() -> AsyncIterator[None]:
    """Run the event loop clock and its waits FAST_CLOCK_FACTOR times faster than the wall clock."""
    loop: Any = asyncio.get_running_loop()
    started = time.monotonic()
    base = loop.time()
    real_select = loop._selector.select

    def scaled() -> float:
        return float(base + (time.monotonic() - started) * FAST_CLOCK_FACTOR)

    def select(timeout: float | None = None) -> Any:
        return real_select(None if timeout is None else timeout / FAST_CLOCK_FACTOR)

    with patch.object(loop, "time", scaled), patch.object(loop._selector, "select", select):
        yield


def _client_error(operation: str) -> ClientError:
    return ClientError({"Error": {"Code": "ServiceUnavailable", "Message": "down"}}, operation)


@dataclass
class StoredObject:
    body: bytes
    content_type: str | None
    written_at: int


def _read_file(path: str) -> bytes:
    return Path(path).read_bytes()


class MemoryObjectStore(ObjectStore):
    """An in-memory stand-in for the shared S3 client that records every call in order."""

    def __init__(self) -> None:
        unused: Any = object()
        super().__init__(client=unused, signing_client=unused)
        self.buckets: set[str] = set()
        self.objects: dict[tuple[str, str], StoredObject] = {}
        self.calls: list[tuple[str, str, str]] = []
        self.rules: dict[str, dict[str, tuple[str, int]]] = {}
        self.failing: set[str] = set()
        self._writes = 0

    def _enter(self, operation: str, bucket: str, key: str = "") -> None:
        if operation in self.failing:
            raise _client_error(operation)
        self.calls.append((operation, bucket, key))

    def _write(self, bucket: str, key: str, body: bytes, content_type: str | None) -> None:
        self._writes += 1
        self.objects[(bucket, key)] = StoredObject(body, content_type, self._writes)

    def seed(self, bucket: str, key: str, text: str) -> None:
        """Store *text* at *key* as state set up before a test, recording no call."""
        self._write(bucket, key, text.encode(), "application/json")

    async def ensure_bucket(self, bucket: str) -> None:
        self._enter("ensure_bucket", bucket)
        self.buckets.add(bucket)

    async def set_expiry(self, bucket: str, prefix: str, days: int, rule_id: str) -> None:
        self._enter("set_expiry", bucket, prefix)
        self.rules.setdefault(bucket, {})[rule_id] = (prefix, days)

    async def upload_file(self, path: str, bucket: str, key: str, content_type: str | None = None) -> None:
        self._enter("upload_file", bucket, key)
        self._write(bucket, key, _read_file(path), content_type)

    async def put_text(self, bucket: str, key: str, text: str) -> None:
        self._enter("put_text", bucket, key)
        self._write(bucket, key, text.encode(), "application/json")

    async def get_text(self, bucket: str, key: str) -> str | None:
        self._enter("get_text", bucket, key)
        stored = self.objects.get((bucket, key))
        return stored.body.decode() if stored is not None else None

    async def head(self, bucket: str, key: str) -> bool:
        self._enter("head", bucket, key)
        return (bucket, key) in self.objects

    async def delete(self, bucket: str, key: str) -> None:
        self._enter("delete", bucket, key)
        self.objects.pop((bucket, key), None)

    async def copy_onto_itself(self, bucket: str, key: str, content_type: str) -> None:
        self._enter("copy_onto_itself", bucket, key)
        stored = self.objects[(bucket, key)]
        self._write(bucket, key, stored.body, content_type)

    async def copy_between_buckets(
        self, source_bucket: str, source_key: str, dest_bucket: str, dest_key: str
    ) -> None:
        self._enter("copy_between_buckets", dest_bucket, dest_key)
        stored = self.objects[(source_bucket, source_key)]
        self._write(dest_bucket, dest_key, stored.body, stored.content_type)

    async def list_prefix(
        self, bucket: str, prefix: str, continuation: str | None = None
    ) -> tuple[list[str], str | None]:
        self._enter("list_prefix", bucket, prefix)
        keys = sorted(
            key for stored_bucket, key in self.objects if stored_bucket == bucket and key.startswith(prefix)
        )
        start = int(continuation or 0)
        page = keys[start : start + 2]
        token = str(start + 2) if start + 2 < len(keys) else None
        return page, token

    async def list_common_prefixes(self, bucket: str, prefix: str) -> list[str]:
        self._enter("list_common_prefixes", bucket, prefix)
        found = {
            prefix + key.removeprefix(prefix).partition("/")[0] + "/"
            for stored_bucket, key in self.objects
            if stored_bucket == bucket and key.startswith(prefix) and "/" in key.removeprefix(prefix)
        }
        return sorted(found)

    def presign_get(
        self,
        bucket: str,
        key: str,
        expires_seconds: int,
        *,
        content_disposition: str | None = None,
        content_type: str | None = None,
    ) -> str:
        return (
            f"http://public.test/{bucket}/{key}?expires={expires_seconds}&disposition={content_disposition}"
        )


class FakeClock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


class BrokenRedis:
    """A Redis client whose every command fails as an unreachable server does."""

    def __getattr__(self, _name: str) -> Any:
        async def refuse(*_args: Any, **_kwargs: Any) -> Any:
            raise RedisConnectionError("Redis is unreachable")

        return refuse


def _write_body(folder: Path, body: bytes) -> Path:
    path = folder / f"{hashlib.sha256(body).hexdigest()}.part"
    path.write_bytes(body)
    return path


class FakeDownloader:
    """Stores a small PDF made from the URL, so the same URL deduplicates and another URL is a new file."""

    def __init__(self, store: "DownloadStore", folder: Path) -> None:
        self.store = store
        self.folder = folder
        self.refusal: BaseException | None = None
        self.calls: list[tuple[str, DownloadRequest, str | None]] = []

    async def download(
        self, tenant_id: str, request: "DownloadRequest", request_id: str | None = None
    ) -> "DownloadOutcome":
        from src.download.downloader import DownloadOutcome
        from src.download.models import DownloadMeta, ScanRecord

        self.calls.append((tenant_id, request, request_id))
        if self.refusal is not None:
            raise self.refusal
        body = b"%PDF-1.7 " + str(request.url).encode()
        sha256 = hashlib.sha256(body).hexdigest()
        existing = await self.store.find(tenant_id, sha256)
        if existing is not None:
            return DownloadOutcome(await self.store.refresh(tenant_id, existing), deduplicated=True)
        now = self.store.clock()
        meta = DownloadMeta(
            download_id=sha256,
            file_name=request.file_name or "file.pdf",
            family="pdf",
            content_type="application/pdf",
            size_bytes=len(body),
            sha256=sha256,
            source_url=str(request.url),
            source_host="files.example.test",
            first_fetched_at=now,
            last_fetched_at=now,
            fetch_count=1,
            fetch_path="direct",
            scan=ScanRecord(status="skipped"),
        )
        await self.store.store_new(tenant_id, _write_body(self.folder, body), meta)
        return DownloadOutcome(meta, deduplicated=False)
