import asyncio
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from src.config.config import settings


@pytest.mark.asyncio
async def test_lifespan_starts_one_task_per_worker_and_stops_them() -> None:
    # given
    from src import main as main_module
    from src.reader.novnc.flow_registry import novnc_flow_registry
    from src.runtime.browser_pool import browser_pool

    async def fake_shutdown() -> None:
        return None

    async def fake_stop() -> None:
        return None

    lifespan = main_module.service_lifespan()
    assert lifespan._crawl_tasks == []

    # when
    with (
        patch.object(novnc_flow_registry, "shutdown", fake_shutdown),
        patch.object(browser_pool, "stop", fake_stop),
    ):
        await lifespan.__aenter__()
        assert len(lifespan._crawl_tasks) == settings.CRAWL_WORKER_CONCURRENCY
        assert all(task is not None for task in lifespan._crawl_tasks)
        await lifespan.__aexit__(None, None, None)

    # then every worker task is cancelled
    assert lifespan._crawl_tasks == []


@pytest.mark.asyncio
async def test_lifespan_exit_tolerates_crawl_redis_close_failure(caplog: pytest.LogCaptureFixture) -> None:
    # given a crawl client whose close fails
    from typing import Any
    from unittest.mock import AsyncMock

    from src import main as main_module
    from src.reader.novnc.flow_registry import novnc_flow_registry
    from src.runtime.browser_pool import browser_pool

    async def fake_shutdown() -> None:
        return None

    async def fake_stop() -> None:
        return None

    lifespan = main_module.service_lifespan()

    # when
    with (
        patch.object(novnc_flow_registry, "shutdown", fake_shutdown),
        patch.object(browser_pool, "stop", fake_stop),
    ):
        await lifespan.__aenter__()
        failing: Any = AsyncMock()
        failing.aclose.side_effect = RuntimeError("close failed for redis://:hunter2@redis.internal:6379")
        lifespan._crawl_redis = failing
        with caplog.at_level("WARNING", logger="src.main"):
            await lifespan.__aexit__(None, None, None)

    # then the client is dropped anyway and the warning names only the failure type
    assert lifespan._crawl_redis is None
    assert lifespan._crawl_tasks == []
    assert "shutdown: failed to close crawl Redis: RuntimeError" in caplog.messages
    assert "hunter2" not in caplog.text


@pytest.mark.asyncio
async def test_lifespan_applies_the_result_expiry_rule_at_worker_startup(
    stub_crawl_result_expiry: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given the real startup step and a worker whose rule applies at once
    from src import main as main_module
    from src.crawl.worker import Worker

    monkeypatch.setattr(main_module._ServiceLifespan, "_start_result_expiry", stub_crawl_result_expiry)
    applied = AsyncMock()
    monkeypatch.setattr(Worker, "apply_result_expiry", applied)
    lifespan = main_module.service_lifespan()

    # when
    await lifespan.__aenter__()
    started = lifespan._result_expiry
    await lifespan.__aexit__(None, None, None)

    # then the rule was applied once before startup finished and the task is cleared on exit
    applied.assert_awaited_once_with()
    assert started is not None
    assert started.done()
    assert lifespan._result_expiry is None


@pytest.mark.asyncio
async def test_lifespan_startup_never_waits_past_the_probe_budget_for_the_expiry_rule(
    stub_crawl_result_expiry: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given a store that never answers and a tiny startup budget
    from src import main as main_module
    from src.crawl.worker import Worker

    monkeypatch.setattr(main_module._ServiceLifespan, "_start_result_expiry", stub_crawl_result_expiry)
    monkeypatch.setattr(settings, "STARTUP_PROBE_TIMEOUT_SECONDS", 0.01)
    never = asyncio.Event()

    async def hang(self: Worker) -> None:
        await never.wait()

    monkeypatch.setattr(Worker, "apply_result_expiry", hang)
    lifespan = main_module.service_lifespan()

    # when
    await asyncio.wait_for(lifespan.__aenter__(), timeout=5)
    pending = lifespan._result_expiry
    await lifespan.__aexit__(None, None, None)

    # then startup finished while the rule was still pending and exit cancelled it
    assert pending is not None
    assert pending.cancelled()
    assert lifespan._result_expiry is None


@pytest.mark.asyncio
async def test_lifespan_gives_the_purge_subscriber_its_own_client_that_pings_and_closes_it_on_exit() -> None:
    # given
    from typing import Any

    from src import main as main_module
    from src.reader.cache_purge import READ_CACHE_PURGE_HEALTH_CHECK_SECONDS
    from src.reader.cloudflare.cookie_manager import cookie_manager
    from src.reader.novnc.flow_registry import novnc_flow_registry
    from src.runtime.browser_pool import browser_pool

    async def fake_shutdown() -> None:
        return None

    async def fake_stop() -> None:
        return None

    subscribed: list[Any] = []

    async def subscriber(_reader: Any, get_client: Any, _stop: Any) -> None:
        subscribed.append(get_client())

    lifespan = main_module.service_lifespan()

    # when
    with (
        patch.object(novnc_flow_registry, "shutdown", fake_shutdown),
        patch.object(browser_pool, "stop", fake_stop),
        patch.object(main_module, "run_subscriber", new=subscriber),
    ):
        await lifespan.__aenter__()
        client = lifespan._purge_redis
        await asyncio.sleep(0)
        await lifespan.__aexit__(None, None, None)

    # then
    assert client is not None
    assert subscribed == [client]
    assert client is not cookie_manager.redis_client
    health_check = client.connection_pool.connection_kwargs["health_check_interval"]
    assert health_check == READ_CACHE_PURGE_HEALTH_CHECK_SECONDS
    assert lifespan._purge_redis is None


@pytest.mark.asyncio
async def test_lifespan_exit_tolerates_purge_redis_close_failure(caplog: pytest.LogCaptureFixture) -> None:
    # given
    from typing import Any
    from unittest.mock import AsyncMock

    from src import main as main_module
    from src.reader.novnc.flow_registry import novnc_flow_registry
    from src.runtime.browser_pool import browser_pool

    async def fake_shutdown() -> None:
        return None

    async def fake_stop() -> None:
        return None

    lifespan = main_module.service_lifespan()

    # when
    with (
        patch.object(novnc_flow_registry, "shutdown", fake_shutdown),
        patch.object(browser_pool, "stop", fake_stop),
    ):
        await lifespan.__aenter__()
        opened = lifespan._purge_redis
        assert opened is not None
        failing: Any = AsyncMock()
        failing.aclose.side_effect = RuntimeError("close failed for redis://:hunter2@redis.internal:6379")
        lifespan._purge_redis = failing
        with caplog.at_level("WARNING", logger="src.main"):
            await lifespan.__aexit__(None, None, None)
        await opened.aclose()

    # then
    assert lifespan._purge_redis is None
    assert "shutdown: failed to close read cache purge Redis: RuntimeError" in caplog.messages
    assert "hunter2" not in caplog.text
