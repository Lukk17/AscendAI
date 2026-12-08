import socket
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Final
from unittest.mock import MagicMock

import pytest
import uvicorn
from limits.storage import MemoryStorage
from pact import Verifier

from src import main as main_module
from src.api.rest import download_endpoints
from src.config.config import settings
from src.download.download_store import DOWNLOADS, KEPT, META_NAME, DownloadStore
from src.download.models import DownloadMeta, KeptMeta, ScanRecord
from src.download.service import DownloadService
from src.main import create_app
from tests.download.conftest import FakeClock, MemoryObjectStore

pytestmark = [
    pytest.mark.contract,
    pytest.mark.filterwarnings(
        r"ignore:Exception ignored in. <socket\.socket .*laddr=\('127\.0\.0\.1':"
        "pytest.PytestUnraisableExceptionWarning"
    ),
]

PROVIDER: Final = "ascend-web-hunter"
CONSUMER: Final = "ascend-agent"
REPOSITORY_ROOT: Final = Path(__file__).resolve().parents[4]
PACT_FILE: Final = REPOSITORY_ROOT / "contracts" / "pacts" / f"{CONSUMER}-{PROVIDER}.json"

LOOPBACK: Final = "127.0.0.1"
STARTUP_TIMEOUT_SECONDS: Final = 10.0
STARTUP_POLL_SECONDS: Final = 0.05
SHUTDOWN_TIMEOUT_SECONDS: Final = 10.0

SETUP: Final = "setup"
PACT_DO_NOT_TRACK: Final = "PACT_DO_NOT_TRACK"
FETCHED_AT: Final = datetime(2026, 11, 11, 9, 12, 44, tzinfo=UTC)
KEPT_AT: Final = datetime(2026, 11, 11, 9, 15, 2, tzinfo=UTC)
FILE_SIZE_BYTES: Final = 1843200

StateParameters = dict[str, object] | None
StateHandler = Callable[[str, StateParameters], None]


def _parameter(parameters: StateParameters, name: str) -> str:
    value = (parameters or {}).get(name)
    if not isinstance(value, str):
        raise TypeError(f"Provider state parameter {name!r} is missing or not a string: {value!r}")

    return value


def _record(download_id: str) -> DownloadMeta:
    return DownloadMeta(
        download_id=download_id,
        file_name="lm317.pdf",
        family="pdf",
        content_type="application/pdf",
        size_bytes=FILE_SIZE_BYTES,
        sha256=download_id,
        source_url="https://www.ti.com/lit/ds/symlink/lm317.pdf",
        source_host="www.ti.com",
        first_fetched_at=FETCHED_AT,
        last_fetched_at=FETCHED_AT,
        fetch_count=1,
        fetch_path="direct",
        scan=ScanRecord(status="skipped"),
    )


class ProviderStates:
    """Puts the download store into the state an interaction names, over a fresh store every time."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._monkeypatch = monkeypatch
        self.objects = MemoryObjectStore()
        self.reset()

    def reset(self) -> None:
        self.objects = MemoryObjectStore()
        store = DownloadStore(self.objects, None, FakeClock(FETCHED_AT))
        self._monkeypatch.setattr(download_endpoints, "download_service", DownloadService(store))
        fresh = MemoryStorage()
        self._monkeypatch.setattr(download_endpoints.limiter, "_storage", fresh)
        self._monkeypatch.setattr(download_endpoints.limiter._limiter, "storage", fresh)

    def handlers(self) -> dict[str, StateHandler]:
        return {
            "": self._without_state,
            "download {downloadId} exists for tenant {tenantId}": self._state(self._seed_download),
            "kept file {downloadId} exists for tenant {tenantId}": self._state(self._seed_kept),
        }

    def _without_state(self, action: str, parameters: StateParameters) -> None:
        _ = parameters
        if action != SETUP:
            self.reset()

    def _state(self, seed: Callable[[StateParameters], None]) -> StateHandler:
        def handle(action: str, parameters: StateParameters) -> None:
            self.reset()
            if action == SETUP:
                seed(parameters)

        return handle

    def _seed_download(self, parameters: StateParameters) -> None:
        tenant_id = _parameter(parameters, "tenantId")
        record = _record(_parameter(parameters, "downloadId"))
        key = DOWNLOADS.key(tenant_id, record.download_id, META_NAME)
        self.objects.seed(DOWNLOADS.bucket(), key, record.model_dump_json())

    def _seed_kept(self, parameters: StateParameters) -> None:
        tenant_id = _parameter(parameters, "tenantId")
        record = KeptMeta(**_record(_parameter(parameters, "downloadId")).model_dump(), kept_at=KEPT_AT)
        key = KEPT.key(tenant_id, record.download_id, META_NAME)
        self.objects.seed(KEPT.bucket(), key, record.model_dump_json())


def _wait_until_started(server: uvicorn.Server, thread: threading.Thread) -> None:
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    while not server.started:
        if not thread.is_alive():
            pytest.fail("The provider server stopped before it started accepting connections")

        if time.monotonic() > deadline:
            pytest.fail(f"The provider server did not start within {STARTUP_TIMEOUT_SECONDS} seconds")

        time.sleep(STARTUP_POLL_SECONDS)


def _verification_failure(verifier: Verifier) -> str | None:
    try:
        verifier.verify()
    except RuntimeError:
        return verifier.output(strip_ansi=True)

    return None


@pytest.fixture
def provider_states(monkeypatch: pytest.MonkeyPatch) -> ProviderStates:
    monkeypatch.setattr(settings, "ASCEND_MODULES", ("web-download",))
    monkeypatch.setattr(main_module, "register_download_tools", MagicMock())
    return ProviderStates(monkeypatch)


@pytest.fixture
def provider_url(provider_states: ProviderStates) -> Iterator[str]:
    _ = provider_states
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind((LOOPBACK, 0))
    port = listener.getsockname()[1]

    config = uvicorn.Config(
        create_app(), host=LOOPBACK, port=port, lifespan="off", ws="none", log_config=None
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(
        target=server.run, kwargs={"sockets": [listener]}, name="pact-provider", daemon=True
    )
    thread.start()

    try:
        _wait_until_started(server, thread)

        yield f"http://{LOOPBACK}:{port}"
    finally:
        server.should_exit = True
        thread.join(SHUTDOWN_TIMEOUT_SECONDS)
        listener.close()


def test_provider_honours_every_interaction_the_agent_recorded(
    provider_url: str, provider_states: ProviderStates, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    if not PACT_FILE.is_file():
        pytest.fail(f"No pact file at {PACT_FILE}. The ascend-agent consumer contract tests write it.")

    monkeypatch.setenv(PACT_DO_NOT_TRACK, "true")

    verifier = (
        Verifier(PROVIDER, host=LOOPBACK)
        .add_transport(url=provider_url)
        .filter_consumers(CONSUMER)
        .add_source(PACT_FILE)
        .state_handler(provider_states.handlers(), teardown=True)
        .set_error_on_empty_pact(enabled=True)
    )

    # when
    failure = _verification_failure(verifier)

    # then
    assert failure is None, f"Provider verification failed:\n{failure}"
