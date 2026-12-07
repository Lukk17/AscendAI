import logging
from unittest.mock import MagicMock

import pytest
from _pytest.logging import LogCaptureFixture
from pydantic import SecretStr

import src.service.memory_client as client_module
from src.config import config as cfg
from src.service.dependency_outage import DependencyUnavailableError
from src.service.memory_client import WipeIncompleteError, wipe_user_all_collections
from tests.outage_errors import capture_every_logger, records_at_or_above, records_with_traceback

SHARED_768 = "ascend_memory_768"
OPENAI_1536 = "ascend_memory_1536"
QDRANT_DOWN = DependencyUnavailableError("Qdrant", "ConnectError: [Errno 111] Connection refused")


@pytest.fixture
def every_provider_has_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cfg.settings, "OPENAI_API_KEY", SecretStr("sk-test"), raising=False)
    monkeypatch.setattr(cfg.settings, "GEMINI_API_KEY", SecretStr("gm-test"), raising=False)


def _clients_by_provider(
    monkeypatch: pytest.MonkeyPatch, failures: dict[str, Exception]
) -> dict[str, MagicMock]:
    clients = {provider: MagicMock(name=provider) for provider in ("gemini", "lmstudio", "openai")}
    for provider, failure in failures.items():
        clients[provider].wipe_user.side_effect = failure
    monkeypatch.setattr(client_module, "get_memory_client", clients.__getitem__)
    return clients


@pytest.mark.usefixtures("every_provider_has_a_key")
def test_wipe_reaches_each_collection_once_and_answers_without_error(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    clients = _clients_by_provider(monkeypatch, {})

    # when
    wipe_user_all_collections(user_id="u1")

    # then
    clients["gemini"].wipe_user.assert_called_once_with("u1")
    clients["lmstudio"].wipe_user.assert_not_called()
    clients["openai"].wipe_user.assert_called_once_with("u1")


@pytest.mark.usefixtures("every_provider_has_a_key")
def test_wipe_tries_the_next_provider_of_a_collection_when_one_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    clients = _clients_by_provider(monkeypatch, {"gemini": QDRANT_DOWN})

    # when
    wipe_user_all_collections(user_id="u1")

    # then
    clients["lmstudio"].wipe_user.assert_called_once_with("u1")
    clients["openai"].wipe_user.assert_called_once_with("u1")


@pytest.mark.usefixtures("every_provider_has_a_key")
def test_wipe_names_the_unreachable_collection_and_still_wipes_the_others(
    monkeypatch: pytest.MonkeyPatch, caplog: LogCaptureFixture
) -> None:
    # given
    clients = _clients_by_provider(monkeypatch, {"openai": QDRANT_DOWN})
    capture_every_logger(caplog)

    # when
    with pytest.raises(DependencyUnavailableError) as raised:
        wipe_user_all_collections(user_id="u1")

    # then
    assert str(raised.value) == (
        f"Qdrant is unavailable: collection {OPENAI_1536} not wiped (ConnectError: [Errno 111] Connection refused)"
    )
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    clients["gemini"].wipe_user.assert_called_once_with("u1")
    assert records_at_or_above(caplog, logging.WARNING) == []


@pytest.mark.usefixtures("every_provider_has_a_key")
def test_wipe_names_every_unreachable_collection(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    _clients_by_provider(monkeypatch, {"gemini": QDRANT_DOWN, "lmstudio": QDRANT_DOWN, "openai": QDRANT_DOWN})

    # when
    with pytest.raises(DependencyUnavailableError) as raised:
        wipe_user_all_collections(user_id="u1")

    # then
    assert raised.value.dependency == "Qdrant"
    assert f"collection {OPENAI_1536} not wiped" in raised.value.reason
    assert f"collection {SHARED_768} not wiped" in raised.value.reason


@pytest.mark.usefixtures("every_provider_has_a_key")
def test_wipe_raises_wipe_incomplete_when_a_collection_fails_unexpectedly(
    monkeypatch: pytest.MonkeyPatch, caplog: LogCaptureFixture
) -> None:
    # given
    clients = _clients_by_provider(
        monkeypatch, {"gemini": QDRANT_DOWN, "lmstudio": RuntimeError("boom"), "openai": QDRANT_DOWN}
    )
    capture_every_logger(caplog)

    # when
    with pytest.raises(WipeIncompleteError) as raised:
        wipe_user_all_collections(user_id="u1")

    # then
    assert raised.value.collections == [OPENAI_1536, SHARED_768]
    assert raised.value.__context__ is None
    assert clients["lmstudio"].wipe_user.called
    tracebacks = records_with_traceback(caplog)
    assert len(tracebacks) == 1
    assert tracebacks[0].levelno == logging.ERROR


def test_wipe_skips_a_collection_no_provider_with_an_api_key_reaches(
    monkeypatch: pytest.MonkeyPatch, caplog: LogCaptureFixture
) -> None:
    # given
    clients = _clients_by_provider(monkeypatch, {})
    capture_every_logger(caplog)

    # when
    wipe_user_all_collections(user_id="u1")

    # then
    clients["lmstudio"].wipe_user.assert_called_once_with("u1")
    clients["gemini"].wipe_user.assert_not_called()
    clients["openai"].wipe_user.assert_not_called()
    assert any(
        record.levelno == logging.INFO and OPENAI_1536 in record.getMessage() for record in caplog.records
    )
    assert records_at_or_above(caplog, logging.WARNING) == []
