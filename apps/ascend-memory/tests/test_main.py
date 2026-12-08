import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

import src.main as main_module
from src.main import app
from src.service.dependency_outage import DependencyUnavailableError
from tests.outage_errors import capture_every_logger, records_at_or_above, records_with_traceback


def test_liveness_health_always_returns_200(override_dependencies: MagicMock) -> None:
    # given
    with patch("src.main.warmup_client", new_callable=AsyncMock):
        main_module.is_ready = False
        with TestClient(app) as client:
            # when
            response = client.get("/health")

            # then
            assert response.status_code == 200
            assert response.json()["status"] == "ok"


def test_legacy_health_reports_503_until_warmup_done(override_dependencies: MagicMock) -> None:
    # given
    with patch("src.main.warmup_client", new_callable=AsyncMock):
        main_module.is_ready = False
        with TestClient(app) as client:
            # when
            response = client.get("/health/legacy")

            # then
            assert response.status_code == 503
            assert response.json()["status"] == "starting"


def test_legacy_health_returns_200_after_warmup(override_dependencies: MagicMock) -> None:
    # given
    main_module.is_ready = True
    with TestClient(app) as client:
        # when
        response = client.get("/health/legacy")

        # then
        assert response.status_code == 200
        assert response.json()["status"] == "ok"


def test_metrics_endpoint_exposes_prometheus_payload(override_dependencies: MagicMock) -> None:
    # given
    with patch("src.main.warmup_client", new_callable=AsyncMock):
        with TestClient(app) as client:
            # when
            response = client.get("/metrics")

            # then
            assert response.status_code == 200
            body = response.text
            assert "process_" in body or "python_" in body
            assert "memory_search_duration_seconds" in body


@pytest.mark.asyncio
async def test_warmup_client_succeeds_on_first_attempt() -> None:
    # given
    main_module.is_ready = False
    with patch("src.main.get_memory_client") as mock_get_client:
        mock_client = MagicMock()
        mock_get_client.return_value = mock_client

        # when
        await main_module.warmup_client()

        # then
        assert main_module.is_ready is True
        mock_client.search.assert_called_once()


@pytest.mark.asyncio
async def test_warmup_client_retries_until_max_attempts(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    main_module.is_ready = False
    monkeypatch.setattr(main_module, "WARMUP_MAX_ATTEMPTS", 2)
    monkeypatch.setattr(main_module, "WARMUP_RETRY_DELAY_SECONDS", 0)

    with patch("src.main.get_memory_client", side_effect=RuntimeError("not yet")):
        # when
        await main_module.warmup_client()

    # then
    assert main_module.is_ready is False


@pytest.mark.asyncio
async def test_warmup_client_logs_warning_on_transient_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    main_module.is_ready = False
    monkeypatch.setattr(main_module, "WARMUP_MAX_ATTEMPTS", 3)
    monkeypatch.setattr(main_module, "WARMUP_RETRY_DELAY_SECONDS", 0)

    mock_client = MagicMock()
    call_count = {"n": 0}

    def get_client_then_succeed(*_args: object, **_kwargs: object) -> MagicMock:
        call_count["n"] += 1
        if call_count["n"] < 2:
            raise RuntimeError("cold")
        return mock_client

    with patch("src.main.get_memory_client", side_effect=get_client_then_succeed):
        # when
        await main_module.warmup_client()

    # then
    assert main_module.is_ready is True
    assert call_count["n"] == 2


@pytest.mark.asyncio
async def test_warmup_client_with_zero_attempts_runs_no_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    main_module.is_ready = False
    monkeypatch.setattr(main_module, "WARMUP_MAX_ATTEMPTS", 0)

    with patch("src.main.get_memory_client") as mock_get_client:
        # when
        await main_module.warmup_client()

    # then
    assert main_module.is_ready is False
    mock_get_client.assert_not_called()


@pytest.mark.asyncio
async def test_warmup_client_logs_one_warning_per_attempt_and_no_traceback_while_a_dependency_is_down(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    main_module.is_ready = False
    monkeypatch.setattr(main_module, "WARMUP_MAX_ATTEMPTS", 3)
    monkeypatch.setattr(main_module, "WARMUP_RETRY_DELAY_SECONDS", 0)
    mock_client = MagicMock()
    mock_client.search.side_effect = DependencyUnavailableError(
        "embedding API of provider lmstudio", "ConnectError: [Errno 111] Connection refused"
    )
    capture_every_logger(caplog)

    with patch("src.main.get_memory_client", return_value=mock_client):
        # when
        await main_module.warmup_client()

    # then
    assert main_module.is_ready is False
    warnings = records_at_or_above(caplog, logging.WARNING)
    assert [record.levelno for record in warnings] == [logging.WARNING] * 3
    assert all(
        "embedding API of provider lmstudio is unavailable" in record.getMessage() for record in warnings
    )
    assert records_with_traceback(caplog) == []


@pytest.mark.asyncio
async def test_warmup_client_keeps_the_traceback_of_an_unexpected_final_failure(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    main_module.is_ready = False
    monkeypatch.setattr(main_module, "WARMUP_MAX_ATTEMPTS", 1)
    capture_every_logger(caplog)

    with patch("src.main.get_memory_client", side_effect=RuntimeError("bad config")):
        # when
        await main_module.warmup_client()

    # then
    tracebacks = records_with_traceback(caplog)
    assert len(tracebacks) == 1
    assert tracebacks[0].levelno == logging.ERROR
