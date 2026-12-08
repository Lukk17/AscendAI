"""The monthly download budgets of one tenant and of all tenants together.

The bytes a tenant stored through downloads this month are the Redis counter
``download_budget:{tenantId}:{yyyy-MM}``, and the bytes of all tenants together the counter
``download_budget_total:{yyyy-MM}``, the month taken in ``DOWNLOAD_BUDGET_TIME_ZONE``. Both
counters grow and get their expiry in one atomic step. A missing counter is rebuilt from the
``first_fetched_at`` of the stored records, which can be lower than the real count, because
expired downloads are gone. A deduplicated download and a keep add nothing.
"""

import logging
import math
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from redis.exceptions import RedisError

from src.config.config import settings
from src.download.download_store import DownloadStore, utc_now
from src.download.errors import DownloadBudgetExceededError, StorageUnavailableError
from src.download.models import DownloadMeta

logger = logging.getLogger(__name__)

BUDGET_COUNTER: Final[str] = "download budget counter"
_LONGEST_MONTH_DAYS: Final[int] = 31
_RECORD_SCRIPT: Final[str] = """
for _, key in ipairs(KEYS) do
    redis.call('INCRBY', key, ARGV[1])
    redis.call('EXPIREAT', key, ARGV[2])
end
return 1
"""


def budget_key(tenant_id: str, month: str) -> str:
    return f"download_budget:{tenant_id}:{month}"


def total_budget_key(month: str) -> str:
    return f"download_budget_total:{month}"


@dataclass(frozen=True)
class Month:
    label: str
    start: datetime
    end: datetime


@dataclass(frozen=True)
class Allowance:
    """The byte limit of one download: the smaller of ``DOWNLOAD_MAX_BYTES`` and the budget left.

    *budget_bytes* and *used_bytes* are those of the budget with less left, and *total* says
    whether that is the budget of all tenants together.
    """

    max_bytes: int
    budget_bound: bool
    budget_bytes: int
    used_bytes: int
    total: bool
    retry_after_seconds: int

    def exceeded(self) -> DownloadBudgetExceededError:
        refusal = (
            DownloadBudgetExceededError.monthly_total if self.total else DownloadBudgetExceededError.monthly
        )
        return refusal(self.budget_bytes, self.used_bytes, self.retry_after_seconds)


def _counter_unavailable(failure_type: str) -> StorageUnavailableError:
    logger.warning("download budget: the %s failed: %s", BUDGET_COUNTER, failure_type)

    return StorageUnavailableError(BUDGET_COUNTER)


def month_of(moment: datetime) -> Month:
    """The calendar month of *moment* in ``DOWNLOAD_BUDGET_TIME_ZONE``."""
    local = moment.astimezone(ZoneInfo(settings.DOWNLOAD_BUDGET_TIME_ZONE))
    start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = (start + timedelta(days=_LONGEST_MONTH_DAYS + 1)).replace(day=1)

    return Month(start.strftime("%Y-%m"), start, end)


class DownloadBudget:
    def __init__(self, store: DownloadStore, clock: Callable[[], datetime] = utc_now) -> None:
        self._store = store
        self._clock = clock

    async def allowance(self, tenant_id: str) -> Allowance:
        """The byte limit of a download for *tenant_id*, checked before any fetch.

        Raises:
            DownloadBudgetExceededError: when this month's count of the tenant or of all tenants
                together has reached its budget.
            StorageUnavailableError: when Redis or the object store cannot be reached.
        """
        now = self._clock()
        month = month_of(now)
        tenant_budget = settings.DOWNLOAD_MONTHLY_BUDGET_BYTES
        tenant_used = await self._used(
            budget_key(tenant_id, month.label), month, self._store.records(tenant_id)
        )
        total_budget = settings.DOWNLOAD_MONTHLY_TOTAL_BUDGET_BYTES
        total_used = await self._used(total_budget_key(month.label), month, self._every_record())
        total = total_budget - total_used < tenant_budget - tenant_used
        budget, used = (total_budget, total_used) if total else (tenant_budget, tenant_used)
        allowance = Allowance(
            max_bytes=min(settings.DOWNLOAD_MAX_BYTES, max(budget - used, 0)),
            budget_bound=budget - used < settings.DOWNLOAD_MAX_BYTES,
            budget_bytes=budget,
            used_bytes=used,
            total=total,
            retry_after_seconds=max(1, math.ceil((month.end - now).total_seconds())),
        )
        if used >= budget:
            raise allowance.exceeded()

        return allowance

    async def record(self, tenant_id: str, size_bytes: int) -> None:
        """Count a newly stored file against this month's budgets of the tenant and of all tenants."""
        month = month_of(self._clock())
        keys = (budget_key(tenant_id, month.label), total_budget_key(month.label))
        failure_type: str | None = None
        try:
            await self._store.client.eval(
                _RECORD_SCRIPT, len(keys), *keys, size_bytes, self._expires_at(month)
            )
        except (RedisError, OSError) as failure:
            failure_type = type(failure).__name__
        if failure_type is not None:
            raise _counter_unavailable(failure_type)

    async def _every_record(self) -> AsyncIterator[DownloadMeta]:
        for tenant_id in await self._store.tenants():
            async for meta in self._store.records(tenant_id):
                yield meta

    async def _used(self, key: str, month: Month, records: AsyncIterator[DownloadMeta]) -> int:
        failure_type: str | None = None
        stored: bytes | str | None = None
        try:
            stored = await self._store.client.get(key)
        except (RedisError, OSError) as failure:
            failure_type = type(failure).__name__
        if failure_type is not None:
            raise _counter_unavailable(failure_type)
        if stored is not None:
            return int(stored)
        rebuilt = 0
        async for meta in records:
            if month.start <= meta.first_fetched_at < month.end:
                rebuilt += meta.size_bytes
        logger.warning(
            "download budget: counter %s was missing and is rebuilt as %d bytes from the stored records, "
            "which can be lower than the real count because expired downloads are gone",
            key,
            rebuilt,
        )
        current: bytes | str | None = None
        try:
            await self._store.client.set(key, rebuilt, nx=True, exat=self._expires_at(month))
            current = await self._store.client.get(key)
        except (RedisError, OSError) as failure:
            failure_type = type(failure).__name__
        if failure_type is not None:
            raise _counter_unavailable(failure_type)

        return int(current or rebuilt)

    @staticmethod
    def _expires_at(month: Month) -> int:
        return int((month.start + timedelta(days=settings.DOWNLOAD_BUDGET_COUNTER_EXPIRY_DAYS)).timestamp())
