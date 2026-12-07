import logging
from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import MagicMock

import httpx2
import mem0
import openai
import pytest
from _pytest.logging import LogCaptureFixture

import src.service.memory_client as client_module
from src.service.dependency_outage import DependencyUnavailableError, dependency_outage
from src.service.memory_client import AscendMemoryClient, get_memory_client
from tests.outage_errors import (
    capture_every_logger,
    embedding_api_connection_error,
    embedding_api_timeout_error,
    qdrant_connection_error,
    records_at_or_above,
    records_with_traceback,
)

EMBEDDING_API_REFUSED = (
    "embedding API of provider lmstudio is unavailable: ConnectError: [Errno 111] Connection refused"
)
QDRANT_REFUSED = "Qdrant is unavailable: ConnectError: [Errno 111] Connection refused"

ClientCall = Callable[[AscendMemoryClient], object]

OPERATIONS: list[tuple[str, ClientCall]] = [
    ("add", lambda client: client.add(user_id="u1", text="x")),
    ("search", lambda client: client.search(query="q", user_id="u1")),
    ("delete", lambda client: client.delete(memory_id="m1")),
    ("delete_all", lambda client: client.wipe_user(user_id="u1")),
]


@pytest.fixture(autouse=True)
def reset_singleton() -> Iterator[None]:
    client_module._client_instances.clear()
    yield
    client_module._client_instances.clear()


def test_dependency_outage_names_the_embedding_api_and_the_refused_connection() -> None:
    # given
    error = embedding_api_connection_error()

    # when
    outage = dependency_outage(error, "lmstudio")

    # then
    assert outage is not None
    assert str(outage) == EMBEDDING_API_REFUSED
    assert outage.dependency == "embedding API of provider lmstudio"
    assert outage.reason == "ConnectError: [Errno 111] Connection refused"


def test_dependency_outage_names_a_timeout_by_its_type_when_it_has_no_text() -> None:
    # when
    outage = dependency_outage(embedding_api_timeout_error(), "openai")

    # then
    assert outage is not None
    assert str(outage) == "embedding API of provider openai is unavailable: ReadTimeout"


def test_dependency_outage_names_qdrant_for_a_failed_qdrant_request() -> None:
    # when
    outage = dependency_outage(qdrant_connection_error(), "lmstudio")

    # then
    assert outage is not None
    assert str(outage) == QDRANT_REFUSED


def test_dependency_outage_ignores_an_unexpected_error() -> None:
    # when / then
    assert dependency_outage(RuntimeError("boom"), "lmstudio") is None


def test_dependency_outage_stops_at_a_cycle_in_the_exception_chain() -> None:
    # given
    error = embedding_api_connection_error()
    assert error.__cause__ is not None
    error.__cause__.__cause__ = error

    # when
    outage = dependency_outage(error, "lmstudio")

    # then
    assert outage is not None
    assert outage.reason == "ConnectError: [Errno 111] Connection refused"


@pytest.mark.parametrize(("mem0_method", "call"), OPERATIONS)
def test_an_unreachable_embedding_api_raises_dependency_unavailable_and_logs_nothing(
    mem0_method: str, call: ClientCall, mock_memory_service: Any, caplog: LogCaptureFixture
) -> None:
    # given
    error = embedding_api_connection_error()
    getattr(mock_memory_service, mem0_method).side_effect = error
    client = get_memory_client("lmstudio")
    capture_every_logger(caplog)

    # when
    with pytest.raises(DependencyUnavailableError) as raised:
        call(client)

    # then
    assert str(raised.value) == EMBEDDING_API_REFUSED
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    assert records_with_traceback(caplog) == []
    assert records_at_or_above(caplog, logging.WARNING) == []


@pytest.mark.parametrize(("mem0_method", "call"), OPERATIONS)
def test_an_unreachable_qdrant_raises_dependency_unavailable(
    mem0_method: str, call: ClientCall, mock_memory_service: Any, caplog: LogCaptureFixture
) -> None:
    # given
    getattr(mock_memory_service, mem0_method).side_effect = qdrant_connection_error()
    client = get_memory_client("lmstudio")
    capture_every_logger(caplog)

    # when
    with pytest.raises(DependencyUnavailableError, match=r"^Qdrant is unavailable: ") as raised:
        call(client)

    # then
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    assert records_with_traceback(caplog) == []


@pytest.mark.parametrize(("mem0_method", "call"), OPERATIONS)
def test_an_unexpected_failure_keeps_its_traceback(
    mem0_method: str, call: ClientCall, mock_memory_service: Any, caplog: LogCaptureFixture
) -> None:
    # given
    getattr(mock_memory_service, mem0_method).side_effect = RuntimeError("boom")
    client = get_memory_client("lmstudio")
    capture_every_logger(caplog)

    # when
    with pytest.raises(RuntimeError, match="boom"):
        call(client)

    # then
    tracebacks = records_with_traceback(caplog)
    assert len(tracebacks) == 1
    assert tracebacks[0].levelno == logging.ERROR


def test_an_unreachable_qdrant_while_the_client_is_built_raises_dependency_unavailable(
    monkeypatch: pytest.MonkeyPatch, caplog: LogCaptureFixture
) -> None:
    # given
    error = qdrant_connection_error()
    monkeypatch.setattr(mem0.Memory, "from_config", MagicMock(side_effect=error))
    capture_every_logger(caplog)

    # when
    with pytest.raises(DependencyUnavailableError) as raised:
        AscendMemoryClient("lmstudio")

    # then
    assert str(raised.value) == QDRANT_REFUSED
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    assert records_with_traceback(caplog) == []


def test_an_unexpected_failure_while_the_client_is_built_is_raised_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    monkeypatch.setattr(mem0.Memory, "from_config", MagicMock(side_effect=RuntimeError("bad config")))

    # when / then
    with pytest.raises(RuntimeError, match="bad config"):
        AscendMemoryClient("lmstudio")


def test_dependency_outage_masks_the_credentials_of_a_url_in_the_reason() -> None:
    # given
    request = httpx2.Request("POST", "http://lmstudio.invalid:1234/v1/embeddings")
    error = openai.APIConnectionError(request=request)
    error.__cause__ = httpx2.UnsupportedProtocol(
        "Request URL has an unsupported protocol 'x://user:hunter22@host/'"
    )

    # when
    outage = dependency_outage(error, "lmstudio")

    # then
    assert outage is not None
    assert "hunter22" not in str(outage)
    assert "user" not in outage.reason
