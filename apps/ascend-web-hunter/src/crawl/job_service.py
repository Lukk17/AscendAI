import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Final

import redis.asyncio as redis
from ascend_python_common.uri_guard import check_fetch_uri
from redis.exceptions import RedisError

from src.config.config import settings
from src.crawl.frontier import Frontier
from src.crawl.keys import (
    RUNNABLE_KEY,
    claims_key,
    job_key,
    job_key_pattern,
    pages_key,
    runnable_member,
    seen_key,
)
from src.crawl.models import (
    UNREADABLE_RECORD_ERRORS,
    CrawlRequest,
    JobCounts,
    JobRecord,
)
from src.download.errors import StorageUnavailableError
from src.fetch.pinned_fetch import browser_url
from src.reader.browser_guard import web_hunter_fetch_policy
from src.reader.cloudflare.cookie_manager import cookie_manager
from src.reader.schema_extraction import check_schema_size
from src.storage.redis_url import redis_from_url

logger = logging.getLogger(__name__)

CRAWL_JOB_STORE: Final[str] = "crawl job store"


async def _stored[T](call: Callable[[], Awaitable[T]]) -> T:
    """The answer of *call*, a Redis call of the crawl job store.

    Raises:
        StorageUnavailableError: when Redis fails, with no cause or context, logging only the failure type.
    """
    failure_type = ""
    try:
        return await call()
    except (RedisError, OSError) as failure:
        failure_type = type(failure).__name__
    logger.warning("crawl jobs: the %s failed: %s", CRAWL_JOB_STORE, failure_type)
    raise StorageUnavailableError(CRAWL_JOB_STORE)


class CrawlJobService:
    def __init__(self) -> None:
        self._client: redis.Redis | None = None

    @property
    def client(self) -> redis.Redis:
        if self._client is None:
            self._client = redis_from_url(settings.REDIS_URL)
        return self._client

    @property
    def frontier(self) -> Frontier:
        return Frontier(self.client)

    async def submit_job(self, tenant_id: str, request: CrawlRequest) -> JobRecord:
        if request.extraction_schema is not None:
            check_schema_size(request.extraction_schema)
        seeds = list(dict.fromkeys(browser_url(str(seed)) for seed in request.seeds))
        for seed in seeds:
            await check_fetch_uri(seed, web_hunter_fetch_policy())
        record = JobRecord(
            job_id=uuid.uuid4().hex,
            tenant_id=tenant_id,
            request=request,
            domains=sorted({cookie_manager.registrable_domain(seed) for seed in seeds}),
            pending=len(seeds),
            counts=JobCounts(
                queued=len(seeds),
                fetched=0,
                unchanged=0,
                failed=0,
                skipped_unsafe=0,
            ),
        )
        groups: dict[str, list[dict[str, object]]] = {}
        for seed_str in seeds:
            domain = cookie_manager.registrable_domain(seed_str)
            groups.setdefault(domain, []).append({"u": seed_str, "d": 0})
        groups_json = json.dumps(
            [{"domain": domain, "urls": urls} for domain, urls in sorted(groups.items())]
        )
        await _stored(
            lambda: self.frontier.submit(
                job_key=job_key(tenant_id, record.job_id),
                seen_key=seen_key(tenant_id, record.job_id),
                runnable_key=RUNNABLE_KEY,
                job_json=record.model_dump_json(),
                retention=settings.CRAWL_JOB_RETENTION_SECONDS,
                submitted_ms=int(time.time() * 1000),
                member=runnable_member(tenant_id, record.job_id),
                tenant_id=tenant_id,
                job_id=record.job_id,
                groups_json=groups_json,
            )
        )
        return record

    async def get_job(self, tenant_id: str, job_id: str) -> JobRecord | None:
        raw = await _stored(lambda: self.client.get(job_key(tenant_id, job_id)))
        if raw is None:
            return None
        try:
            return JobRecord.model_validate_json(raw)
        except UNREADABLE_RECORD_ERRORS:
            return None

    async def list_jobs(self, tenant_id: str) -> list[JobRecord]:
        records: list[JobRecord] = []
        for raw in await _stored(lambda: self._raw_jobs(tenant_id)):
            try:
                records.append(JobRecord.model_validate_json(raw))
            except UNREADABLE_RECORD_ERRORS:
                continue
        return records

    async def _raw_jobs(self, tenant_id: str) -> list[str | bytes]:
        raws: list[str | bytes] = []
        async for key in self.client.scan_iter(match=job_key_pattern(tenant_id)):
            raw = await self.client.get(key)
            if raw is not None:
                raws.append(raw)
        return raws

    async def cancel_job(self, tenant_id: str, job_id: str) -> JobRecord | None:
        record = await self.get_job(tenant_id, job_id)
        if record is None:
            return None
        await _stored(
            lambda: self.frontier.cancel(
                job_key=job_key(tenant_id, job_id),
                seen_key=seen_key(tenant_id, job_id),
                claims_key=claims_key(tenant_id, job_id),
                pages_key=pages_key(tenant_id, job_id),
                runnable_key=RUNNABLE_KEY,
                updated_at=datetime.now(UTC).isoformat(),
                retention=settings.CRAWL_JOB_RETENTION_SECONDS,
                tenant_id=tenant_id,
                job_id=job_id,
                member=runnable_member(tenant_id, job_id),
            )
        )
        updated = await self.get_job(tenant_id, job_id)
        return updated if updated is not None else record


job_service = CrawlJobService()
