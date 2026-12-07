import logging
from unittest.mock import MagicMock, patch

import pytest
from httpx import AsyncClient

from src.observability.metrics import (
    MEMORY_DELETE_DURATION_SECONDS,
    MEMORY_OPERATIONS_TOTAL,
    MEMORY_WIPE_DURATION_SECONDS,
)
from src.service.dependency_outage import DependencyUnavailableError, dependency_outage
from src.service.memory_client import WipeIncompleteError
from tests.outage_errors import (
    capture_every_logger,
    embedding_api_connection_error,
    records_at_or_above,
    records_with_traceback,
)


@pytest.mark.asyncio
async def test_insert_memory_success(client: AsyncClient, override_dependencies: MagicMock) -> None:
    # given
    mock_service = override_dependencies
    mock_service.add.return_value = [{"id": "m1"}]

    # when
    response = await client.post(
        "/api/v1/memory/insert",
        json={"user_id": "u1", "text": "test memory"},
    )

    # then
    assert response.status_code == 200
    assert response.json() == [{"id": "m1"}]
    mock_service.add.assert_called_once()


@pytest.mark.asyncio
async def test_insert_memory_with_provider(client: AsyncClient, override_dependencies: MagicMock) -> None:
    # given
    mock_service = override_dependencies
    mock_service.add.return_value = []

    # when
    response = await client.post(
        "/api/v1/memory/insert",
        json={"user_id": "u1", "text": "x", "provider": "openai"},
    )

    # then
    assert response.status_code == 200
    mock_service.add.assert_called_once()


@pytest.mark.asyncio
async def test_insert_memory_rejects_missing_user_id(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    # when
    response = await client.post("/api/v1/memory/insert", json={"text": "x"})

    # then
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "validation"
    assert any(entry["field"] == "user_id" for entry in body.get("errors", []))


@pytest.mark.asyncio
async def test_insert_memory_rejects_missing_text_and_messages(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    # when
    response = await client.post(
        "/api/v1/memory/insert",
        json={"user_id": "u1"},
    )

    # then
    assert response.status_code == 400
    body = response.json()
    assert body["status"] == 400
    assert "messages" in body["detail"] or "text" in body["detail"]


@pytest.mark.asyncio
async def test_search_memory_success(client: AsyncClient, override_dependencies: MagicMock) -> None:
    # given
    mock_service = override_dependencies
    mock_service.search.return_value = [{"id": "m1", "memory": "fact one", "score": 0.8}]

    # when
    response = await client.get(
        "/api/v1/memory/search",
        params={"user_id": "u1", "query": "test"},
    )

    # then
    assert response.status_code == 200
    assert response.json()[0]["id"] == "m1"
    mock_service.search.assert_called_once()


@pytest.mark.asyncio
async def test_search_memory_response_includes_user_id(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    # given
    mock_service = override_dependencies
    mock_service.search.return_value = [{"id": "m1", "memory": "fact one", "score": 0.9, "user_id": "u1"}]

    # when
    response = await client.get(
        "/api/v1/memory/search",
        params={"user_id": "u1", "query": "test"},
    )

    # then
    assert response.status_code == 200
    item = response.json()[0]
    assert item["user_id"] == "u1"


@pytest.mark.asyncio
async def test_search_memory_rejects_too_long_query(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    # given
    long_q = "x" * 5000

    # when
    response = await client.get(
        "/api/v1/memory/search",
        params={"user_id": "u1", "query": long_q},
    )

    # then
    assert response.status_code == 400
    assert response.json()["code"] == "validation"


@pytest.mark.asyncio
async def test_search_memory_rejects_user_id_with_unsafe_chars(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    # when
    response = await client.get(
        "/api/v1/memory/search",
        params={"user_id": "../etc/passwd", "query": "q"},
    )

    # then
    assert response.status_code == 400
    assert response.json()["code"] == "validation"


@pytest.mark.asyncio
async def test_search_memory_upstream_failure_maps_to_500_and_records_error_outcome(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    """When the memory client's search call fails (e.g. Qdrant is down or
    the embedder times out), the caller must see a 500 rather than a
    silently empty result, and the search outcome metric must record
    "error" so the failure is visible in Grafana instead of being lumped
    in with successful searches."""

    # given
    mock_service = override_dependencies
    mock_service.search.side_effect = RuntimeError("qdrant connection refused")

    before = MEMORY_OPERATIONS_TOTAL.labels(operation="search", outcome="error")._value.get()

    # when
    response = await client.get(
        "/api/v1/memory/search",
        params={"user_id": "u1", "query": "test"},
    )

    # then
    assert response.status_code == 500
    body = response.json()
    assert body["status"] == 500
    assert body["type"].endswith("/internal")

    after = MEMORY_OPERATIONS_TOTAL.labels(operation="search", outcome="error")._value.get()
    assert after == before + 1


@pytest.mark.asyncio
async def test_delete_memory_success(client: AsyncClient, override_dependencies: MagicMock) -> None:
    # given
    mock_service = override_dependencies

    # when
    response = await client.delete("/api/v1/memory", params={"memory_id": "m1"})

    # then
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    mock_service.delete.assert_called_once_with(memory_id="m1")


@pytest.mark.asyncio
async def test_wipe_memory_success(client: AsyncClient, override_dependencies: MagicMock) -> None:
    # given
    with patch("src.api.rest.rest_endpoints.wipe_user_all_collections") as mock_wipe_all:
        # when
        response = await client.post("/api/v1/memory/wipe", params={"user_id": "u1"})

    # then
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    mock_wipe_all.assert_called_once_with(user_id="u1")


@pytest.mark.asyncio
async def test_wipe_memory_with_explicit_provider_wipes_only_that_provider(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    """A caller who names a provider (e.g. resetting a single user's
    LM Studio-embedded memories without touching their OpenAI-embedded
    ones) must only wipe that provider's collection, not every provider
    collection the user has data in."""

    # given
    mock_service = override_dependencies

    with patch("src.api.rest.rest_endpoints.wipe_user_all_collections") as mock_wipe_all:
        # when
        response = await client.post(
            "/api/v1/memory/wipe",
            params={"user_id": "u1", "provider": "openai"},
        )

    # then
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    mock_service.wipe_user.assert_called_once_with(user_id="u1")
    mock_wipe_all.assert_not_called()


@pytest.mark.asyncio
async def test_value_error_maps_to_rfc7807_400(client: AsyncClient, override_dependencies: MagicMock) -> None:
    # given
    mock_service = override_dependencies
    mock_service.add.side_effect = ValueError("nope")

    # when
    response = await client.post(
        "/api/v1/memory/insert",
        json={"user_id": "u1", "text": "x"},
    )

    # then
    assert response.status_code == 400
    body = response.json()
    assert body["type"].endswith("/validation")
    assert body["detail"] == "nope"
    assert body["status"] == 400


@pytest.mark.asyncio
async def test_unexpected_exception_maps_to_rfc7807_500(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    # given
    mock_service = override_dependencies
    sentinel_leak = "UPSTREAM_LEAK_MARKER_99"
    mock_service.add.side_effect = RuntimeError(f"upstream BLEW UP with {sentinel_leak}")

    # when
    response = await client.post(
        "/api/v1/memory/insert",
        json={"user_id": "u1", "text": "x"},
    )

    # then
    assert response.status_code == 500
    body = response.json()
    assert body["status"] == 500
    # Internal error must not leak the upstream exception message.
    assert sentinel_leak not in str(body)
    assert body["type"].endswith("/internal")


@pytest.mark.asyncio
async def test_request_id_header_echoed_back(client: AsyncClient, override_dependencies: MagicMock) -> None:
    # when
    response = await client.get("/health", headers={"X-Request-ID": "trace-123"})

    # then
    assert response.headers["X-Request-ID"] == "trace-123"


@pytest.mark.asyncio
async def test_request_id_malformed_replaced_with_uuid(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    # when
    response = await client.get(
        "/health",
        headers={"X-Request-ID": "bad\r\nheader-injection"},
    )

    # then
    rid = response.headers["X-Request-ID"]
    assert "\r" not in rid
    assert "\n" not in rid
    assert len(rid) >= 16  # UUID4


@pytest.mark.asyncio
async def test_delete_memory_success_records_delete_ok(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    # given
    before_counter = MEMORY_OPERATIONS_TOTAL.labels(operation="delete", outcome="ok")._value.get()
    before_duration = MEMORY_DELETE_DURATION_SECONDS.labels(provider="openai")._sum.get()

    # when
    response = await client.delete("/api/v1/memory", params={"memory_id": "m1", "provider": "openai"})

    # then
    assert response.status_code == 200
    assert MEMORY_OPERATIONS_TOTAL.labels(operation="delete", outcome="ok")._value.get() == before_counter + 1
    assert MEMORY_DELETE_DURATION_SECONDS.labels(provider="openai")._sum.get() > before_duration


@pytest.mark.asyncio
async def test_delete_memory_failure_records_delete_error(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    # given
    mock_service = override_dependencies
    mock_service.delete.side_effect = RuntimeError("qdrant connection refused")
    before = MEMORY_OPERATIONS_TOTAL.labels(operation="delete", outcome="error")._value.get()

    # when
    response = await client.delete("/api/v1/memory", params={"memory_id": "m1"})

    # then
    assert response.status_code == 500
    assert MEMORY_OPERATIONS_TOTAL.labels(operation="delete", outcome="error")._value.get() == before + 1


@pytest.mark.asyncio
async def test_delete_memory_timeout_records_delete_timeout(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    # given
    mock_service = override_dependencies
    mock_service.delete.side_effect = TimeoutError("qdrant timed out")
    before = MEMORY_OPERATIONS_TOTAL.labels(operation="delete", outcome="timeout")._value.get()

    # when
    response = await client.delete("/api/v1/memory", params={"memory_id": "m1"})

    # then
    assert response.status_code == 500
    assert MEMORY_OPERATIONS_TOTAL.labels(operation="delete", outcome="timeout")._value.get() == before + 1


@pytest.mark.asyncio
async def test_delete_memory_missing_records_delete_not_found(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    # given
    mock_service = override_dependencies
    mock_service.delete.side_effect = KeyError("m1")
    before = MEMORY_OPERATIONS_TOTAL.labels(operation="delete", outcome="not_found")._value.get()

    # when
    response = await client.delete("/api/v1/memory", params={"memory_id": "m1"})

    # then
    assert response.status_code == 500
    assert MEMORY_OPERATIONS_TOTAL.labels(operation="delete", outcome="not_found")._value.get() == before + 1


@pytest.mark.asyncio
async def test_wipe_memory_success_records_wipe_ok(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    # given
    before_counter = MEMORY_OPERATIONS_TOTAL.labels(operation="wipe", outcome="ok")._value.get()
    before_duration = MEMORY_WIPE_DURATION_SECONDS.labels(provider="all")._sum.get()

    # when
    with patch("src.api.rest.rest_endpoints.wipe_user_all_collections") as mock_wipe_all:
        response = await client.post("/api/v1/memory/wipe", params={"user_id": "u1"})

    # then
    assert response.status_code == 200
    mock_wipe_all.assert_called_once_with(user_id="u1")
    assert MEMORY_OPERATIONS_TOTAL.labels(operation="wipe", outcome="ok")._value.get() == before_counter + 1
    assert MEMORY_WIPE_DURATION_SECONDS.labels(provider="all")._sum.get() > before_duration


@pytest.mark.asyncio
async def test_wipe_memory_with_explicit_provider_success_records_provider_label(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    # given
    before_duration = MEMORY_WIPE_DURATION_SECONDS.labels(provider="openai")._sum.get()

    # when
    response = await client.post(
        "/api/v1/memory/wipe",
        params={"user_id": "u1", "provider": "openai"},
    )

    # then
    assert response.status_code == 200
    assert MEMORY_WIPE_DURATION_SECONDS.labels(provider="openai")._sum.get() > before_duration


@pytest.mark.asyncio
async def test_wipe_memory_failure_records_wipe_error(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    # given
    mock_service = override_dependencies
    mock_service.wipe_user.side_effect = RuntimeError("qdrant connection refused")
    before = MEMORY_OPERATIONS_TOTAL.labels(operation="wipe", outcome="error")._value.get()

    # when
    response = await client.post(
        "/api/v1/memory/wipe",
        params={"user_id": "u1", "provider": "openai"},
    )

    # then
    assert response.status_code == 500
    assert MEMORY_OPERATIONS_TOTAL.labels(operation="wipe", outcome="error")._value.get() == before + 1


@pytest.mark.asyncio
async def test_wipe_memory_rate_limited_records_wipe_rate_limited(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    # given
    mock_service = override_dependencies
    mock_service.wipe_user.side_effect = Exception("upstream answered 429")
    before = MEMORY_OPERATIONS_TOTAL.labels(operation="wipe", outcome="rate_limited")._value.get()

    # when
    response = await client.post(
        "/api/v1/memory/wipe",
        params={"user_id": "u1", "provider": "openai"},
    )

    # then
    assert response.status_code == 500
    assert MEMORY_OPERATIONS_TOTAL.labels(operation="wipe", outcome="rate_limited")._value.get() == before + 1


@pytest.mark.asyncio
async def test_unreachable_dependency_maps_to_503_with_one_warning_and_no_traceback(
    client: AsyncClient, override_dependencies: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    mock_service = override_dependencies
    error = embedding_api_connection_error()
    outage = dependency_outage(error, "lmstudio")
    assert outage is not None
    mock_service.search.side_effect = outage
    capture_every_logger(caplog)

    # when
    response = await client.get("/api/v1/memory/search", params={"user_id": "u1", "query": "test"})

    # then
    assert response.status_code == 503
    body = response.json()
    assert body["type"].endswith("/dependency-unavailable")
    assert body["code"] == "dependency_unavailable"
    assert body["detail"] == str(outage)
    warnings = records_at_or_above(caplog, logging.WARNING)
    assert [record.levelno for record in warnings] == [logging.WARNING]
    assert "embedding API of provider lmstudio is unavailable" in warnings[0].getMessage()
    assert "Connection refused" in warnings[0].getMessage()
    assert records_with_traceback(caplog) == []


@pytest.mark.asyncio
async def test_wipe_of_every_collection_answers_503_naming_the_collection_it_could_not_reach(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    # given
    outage = DependencyUnavailableError("Qdrant", "collection ascend_memory_1536 not wiped (ConnectError)")
    with patch("src.api.rest.rest_endpoints.wipe_user_all_collections", side_effect=outage):
        # when
        response = await client.post("/api/v1/memory/wipe", params={"user_id": "u1"})

    # then
    assert response.status_code == 503
    body = response.json()
    assert body["code"] == "dependency_unavailable"
    assert "ascend_memory_1536 not wiped" in body["detail"]


@pytest.mark.asyncio
async def test_wipe_of_every_collection_answers_500_when_a_collection_failed_unexpectedly(
    client: AsyncClient, override_dependencies: MagicMock
) -> None:
    # given
    failure = WipeIncompleteError(["ascend_memory_768"])
    with patch("src.api.rest.rest_endpoints.wipe_user_all_collections", side_effect=failure):
        # when
        response = await client.post("/api/v1/memory/wipe", params={"user_id": "u1"})

    # then
    assert response.status_code == 500
    assert response.json()["code"] == "internal"
