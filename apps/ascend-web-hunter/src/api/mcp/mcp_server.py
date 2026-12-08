import logging
import time
from importlib.metadata import version as package_version
from typing import Any, NoReturn

from ascend_python_common.errors import INTERNAL, INTERNAL_FIXED_DETAIL, resolve_detail
from ascend_python_common.uri_guard import check_fetch_uri
from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError

from src.api.exception_handlers import error_registry
from src.api.exceptions import (
    FormatCombinationError,
    HumanInterventionRequiredException,
    NoVNCFlowBusyException,
)
from src.config.config import settings
from src.crawl.job_service import job_service
from src.crawl.models import (
    CrawlJobList,
    CrawlJobView,
    CrawlRequest,
    CrawlSubmission,
    JobNotFoundError,
)
from src.download.errors import DownloadSessionExpiredError
from src.download.families import FileFamily
from src.download.models import DownloadRequest
from src.download.service import download_service
from src.fetch.pinned_fetch import browser_url
from src.observability.metrics import HUMAN_INTERVENTION_TOTAL, NOVNC_FLOW_BUSY_TOTAL
from src.reader.browser_guard import web_hunter_fetch_policy
from src.reader.cache_purge import publish_purge
from src.reader.cloudflare.cookie_manager import cookie_manager
from src.reader.novnc.flow_registry import flow_shape, novnc_flow_registry
from src.reader.web_reader import (
    SESSION_EXPIRED_STATUS,
    OutputFormat,
    TierName,
    WebReader,
    purge_domain_everywhere,
)
from src.search.search_client import SearxngClient
from src.session.profile import Profile, ReadUrl, SessionUrl
from src.session.session_manager import session_manager
from src.tenant import mcp_request_id, mcp_tenant

mcp = FastMCP("ascend-web-hunter", version=package_version("ascend-web-hunter"))
search_client = SearxngClient()
web_reader = WebReader()

logger = logging.getLogger(__name__)

MAX_QUERY_LENGTH = 500


def _reached_url(operation: str, url: str) -> str:
    try:
        return browser_url(url)
    except Exception as exc:
        _raise_mapped_error(operation, exc)


async def _checked_url(operation: str, url: str) -> str:
    reached = _reached_url(operation, url)
    try:
        await check_fetch_uri(reached, web_hunter_fetch_policy())
    except Exception as exc:
        _raise_mapped_error(operation, exc)

    return reached


def _raise_mapped_error(operation: str, exc: Exception) -> NoReturn:
    entry = error_registry.lookup(exc)
    if entry is not None:
        raise ToolError(f"{entry.code.code}: {resolve_detail(entry, exc)}") from exc

    logger.exception(f"MCP {operation} failed")

    raise ToolError(f"{INTERNAL.code}: {INTERNAL_FIXED_DETAIL}") from exc


def _human_intervention_status(exc: HumanInterventionRequiredException) -> dict[str, Any]:
    HUMAN_INTERVENTION_TOTAL.labels(
        intervention_type=exc.intervention_type, joined=str(exc.joined).lower()
    ).inc()

    return {
        "status": "human_intervention_required",
        "intervention_type": exc.intervention_type,
        "vnc_url": exc.vnc_url,
        "flow_id": exc.flow_id,
        "joined": exc.joined,
        "window": exc.window,
        "message": exc.message,
    }


def _novnc_busy_status(exc: NoVNCFlowBusyException) -> dict[str, Any]:
    NOVNC_FLOW_BUSY_TOTAL.inc()

    return {
        "status": "novnc_busy",
        "message": exc.message,
        "holder_url": exc.holder_url,
        "holder_profile": exc.holder_profile,
        "active_flows": exc.active_flows,
        "max_concurrent_flows": exc.max_concurrent_flows,
        "flows": exc.flows,
    }


@mcp.tool()
async def web_search(query: str, limit: int = 5) -> list[dict[str, Any]]:
    """
    Search the web for a query using SearXNG.
    Args:
        query: The search query.
        limit: Max results (default 5).
    """
    if not query or not query.strip():
        _raise_mapped_error("web_search", ValueError("query must not be empty"))
    if len(query) > MAX_QUERY_LENGTH:
        _raise_mapped_error(
            "web_search", ValueError(f"query exceeds maximum length of {MAX_QUERY_LENGTH} characters")
        )

    try:
        return await search_client.search(query=query, limit=limit)
    except Exception as exc:
        _raise_mapped_error("web_search", exc)


@mcp.tool()
async def web_read(
    url: ReadUrl,
    include_links: bool = False,
    link_filter: str | None = None,
    heavy_mode: bool = False,
    profile: Profile | None = None,
    output_format: OutputFormat = "text",
    tier: TierName | None = None,
    extraction_schema: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Read (scrape) the content of a web page.
    IMPORTANT: If the status returned is `human_intervention_required`, display the `vnc_url` to the user
    and ask them to open it in their browser to manually solve the Captcha or log into the required account.
    Several windows may be open at once: surface the window's `slot` alongside the `vnc_url` so the user
    opens the window that belongs to this read.
    If the status returned is `session_expired`, the stored login for that site has lapsed: call
    `session_establish` for the same url and profile, then read again.
    Args:
        url: The URL to read.
        include_links: When True, returns annotated content with inline [N] link markers
                       and a numbered link map {1: url, 2: url, ...}.
        link_filter: Optional URL substring - when set, only links whose href contains
                     this string are included in the link map (e.g. '/job-offer/').
        heavy_mode: If True, skips lightweight strategies and jumps straight to advanced browser strategies.
        profile: Optional session profile label (e.g. 'work', 'personal') for multi-account sites.
        output_format: 'text' for the flat content field, 'structured' to also get title, author,
                       date and sitename, 'schema' for JSON validated against extraction_schema,
                       'tables' for HTML tables as rows, 'screenshot' for a base64 PNG.
                       Every format but 'text' is refused together with include_links.
        tier: Start the extraction chain at this tier ('1-beautifulsoup', '2-trafilatura',
              '4-playwright_stealth', '4a-patchright', '4b-camoufox',
              '5-crawlee_adaptive', '6-novnc') instead of
              where heavy_mode and the stored session would start it. Escalation continues after it.
        extraction_schema: JSON Schema the 'schema' output format extracts and validates
                        against. Required with output_format='schema', ignored otherwise.
    """
    url = await _checked_url("web_read", url)

    if include_links and output_format != "text":
        _raise_mapped_error("web_read", FormatCombinationError(output_format))

    if output_format == "schema" and extraction_schema is None:
        _raise_mapped_error("web_read", ValueError("extraction_schema is required with output_format=schema"))

    try:
        if include_links:
            return await web_reader.read_with_links(
                url,
                link_filter,
                heavy_mode=heavy_mode,
                profile=profile,
                output_format=output_format,
                tier=tier,
            )

        return await web_reader.read(
            url,
            heavy_mode=heavy_mode,
            profile=profile,
            output_format=output_format,
            tier=tier,
            extraction_schema=extraction_schema,
        )
    except HumanInterventionRequiredException as exc:
        return _human_intervention_status(exc)
    except NoVNCFlowBusyException as exc:
        return _novnc_busy_status(exc)
    except Exception as exc:
        _raise_mapped_error("web_read", exc)


@mcp.tool()
async def session_establish(url: SessionUrl, profile: Profile | None = None) -> dict[str, Any]:
    """
    Proactively open the NoVNC login flow for a site, or join the one already open for it.
    IMPORTANT: When this returns status='human_intervention_required', display the vnc_url to the user
    and ask them to complete the login in their browser. Several windows may be open at once: surface
    the window's `slot` alongside the `vnc_url` so the user opens the right one. The session will be
    captured automatically once the login succeeds.
    The result carries `intervention_type` ('login', or 'captcha' when an open captcha flow for the
    site was joined), `vnc_url`, `flow_id`, `joined` (true when an open flow for the same site and
    profile was joined), `window` (slot, x, y, width, height) and `message`.
    When every window is in use it returns status='novnc_busy' with `holder_url`, `holder_profile`,
    `active_flows`, `max_concurrent_flows` and `flows`; try again shortly.
    Args:
        url: The site URL to establish a session for.
        profile: Optional profile label to use (e.g. 'work', 'personal').
    """
    url = await _checked_url("session_establish", url)

    try:
        established = await session_manager.establish(url, profile)
    except NoVNCFlowBusyException as exc:
        return _novnc_busy_status(exc)
    except Exception as exc:
        _raise_mapped_error("session_establish", exc)

    return {
        "status": "human_intervention_required",
        "intervention_type": established.intervention_type,
        "vnc_url": established.vnc_url,
        "message": f"Login required. Please visit: {established.vnc_url}",
        "flow_id": established.flow_id,
        "joined": established.joined,
        "window": established.window,
    }


@mcp.tool()
async def session_interventions() -> dict[str, Any]:
    """
    List the live human-intervention windows of every container.

    Read-only: each entry carries the window's slot alongside the vnc_url so a
    human or an agent can tell the windows apart, with the remaining lease.
    Returns no cookies, storage state or page content.
    """
    flows = await novnc_flow_registry.active()
    now = time.time()

    return {
        "active_flows": len(flows),
        "max_concurrent_flows": settings.NOVNC_MAX_CONCURRENT_FLOWS,
        "flows": [flow_shape(flow, now) for flow in flows],
    }


@mcp.tool()
async def session_cancel_intervention(flow_id: str) -> dict[str, Any]:
    """
    Close one open human-intervention window and free its slot at once.

    Nothing the window holds is saved, and the flow ends with the outcome
    'cancelled', which session_status shows as its `last_window`. Fails with
    'flow_not_found' when no open window has this flow_id, and with
    `storage_unavailable: ` when the window belongs to another container and
    Redis could not be reached. Try again shortly.
    Args:
        flow_id: The flow_id of the window, as session_interventions lists it.
    """
    try:
        await novnc_flow_registry.cancel(flow_id)
    except Exception as exc:
        _raise_mapped_error("session_cancel_intervention", exc)

    return {"status": "cancelled", "flow_id": flow_id}


@mcp.tool()
async def session_status(url: SessionUrl, profile: Profile | None = None) -> dict[str, Any]:
    """
    Query the authentication session status for a URL.
    Args:
        url: The site URL to check the session for.
        profile: Optional profile label (e.g. 'work', 'personal').
    Returns status ('active', 'expired', 'none'), remaining auth TTL in seconds,
    the timestamp of the last validated session, and `last_window`: how the last
    intervention window for the site and profile ended (flow_id, intervention_type,
    outcome, finished_at), or null when none ended within the session lifetime.
    """
    url = _reached_url("session_status", url)

    try:
        info = await session_manager.status(url, profile)
    except Exception as exc:
        _raise_mapped_error("session_status", exc)
    return {"url": url, **info.to_dict()}


@mcp.tool()
async def session_clear(url: SessionUrl, profile: Profile | None = None) -> dict[str, Any]:
    """
    Delete the stored session for a site, including any cached read results
    for that domain. Idempotent: succeeds whether or not a session existed.
    Fails with `storage_unavailable: ` when the session store could not be
    reached, which deletes nothing and purges no cache.
    Args:
        url: The site URL whose session should be cleared.
        profile: Optional profile label (e.g. 'work', 'personal').
    """
    url = _reached_url("session_clear", url)

    try:
        existed = await session_manager.clear(url, profile)
    except Exception as exc:
        _raise_mapped_error("session_clear", exc)
    domain = cookie_manager.registrable_domain(url)
    cleared_cache_entries = purge_domain_everywhere(domain)
    await publish_purge(domain)

    return {
        "status": "cleared",
        "url": url,
        "existed": existed,
        "cleared_cache_entries": cleared_cache_entries,
    }


@mcp.tool()
async def crawl_submit(
    seeds: list[str],
    include_patterns: list[str] | None = None,
    exclude_patterns: list[str] | None = None,
    max_depth: int | None = None,
    page_budget: int | None = None,
    same_domain_only: bool = True,
    respect_robots: bool = False,
    output_format: OutputFormat = "text",
    extraction_schema: dict[str, Any] | None = None,
    profile: Profile | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """
    Crawl a site as one job and poll it: submit seeds, then read the job back
    with crawl_job_status until it reaches a terminal state. Results land in
    the object store and are listed by crawl_job_status.
    Args:
        seeds: Absolute http or https URLs the crawl starts from.
        include_patterns: Glob patterns against the URL path; when set, only
                          matching links are followed.
        exclude_patterns: Glob patterns against the URL path that are never followed.
        max_depth: Link depth below the seeds. Defaults to the service setting.
        page_budget: Most pages the job reads. Defaults to the service setting.
        same_domain_only: When True, links outside the seeds' domains are dropped.
        respect_robots: Defaults to False, which ignores robots.txt rules and crawl-delay. When
                        True, both apply to queued addresses, and a redirect target is not checked
                        against the rules. Sitemaps named by robots.txt are used either way.
        output_format: 'text' for the flat content field, 'structured' to also get title, author,
                       date and sitename, 'schema' for JSON validated against extraction_schema,
                       'tables' for HTML tables as rows, 'screenshot' for a base64 PNG.
        extraction_schema: JSON Schema the 'schema' output format extracts and validates
                        against. Required with output_format='schema', ignored otherwise.
        profile: Optional session profile label (e.g. 'work', 'personal').
    """
    fields: dict[str, Any] = {
        "seeds": seeds,
        "include_patterns": include_patterns or [],
        "exclude_patterns": exclude_patterns or [],
        "same_domain_only": same_domain_only,
        "respect_robots": respect_robots,
        "output_format": output_format,
        "extraction_schema": extraction_schema,
        "profile": profile,
    }
    if max_depth is not None:
        fields["max_depth"] = max_depth
    if page_budget is not None:
        fields["page_budget"] = page_budget
    try:
        record = await job_service.submit_job(mcp_tenant(ctx), CrawlRequest(**fields))
    except Exception as exc:
        _raise_mapped_error("crawl_submit", exc)
    return CrawlSubmission(
        job_id=record.job_id,
        state=record.state,
        poll_after_seconds=settings.CRAWL_POLL_AFTER_SECONDS,
    ).model_dump(mode="json")


@mcp.tool()
async def crawl_job_status(job_id: str, ctx: Context | None = None) -> dict[str, Any]:
    """
    Read the state, counts and result keys of one crawl job.
    Args:
        job_id: The job identifier a crawl_submit answered.
    """
    try:
        record = await job_service.get_job(mcp_tenant(ctx), job_id)
    except Exception as exc:
        _raise_mapped_error("crawl_job_status", exc)
    if record is None:
        _raise_mapped_error("crawl_job_status", JobNotFoundError(job_id))
    return CrawlJobView.from_record(record).model_dump(mode="json")


@mcp.tool()
async def crawl_list_jobs(ctx: Context | None = None) -> dict[str, Any]:
    """
    List the retained crawl jobs of the caller's tenant.
    """
    try:
        records = await job_service.list_jobs(mcp_tenant(ctx))
    except Exception as exc:
        _raise_mapped_error("crawl_list_jobs", exc)
    return CrawlJobList(jobs=[CrawlJobView.from_record(record) for record in records]).model_dump(mode="json")


@mcp.tool()
async def crawl_cancel_job(job_id: str, ctx: Context | None = None) -> dict[str, Any]:
    """
    Cancel one crawl job. A waiting or running job moves to cancelled; a job
    in a terminal state is answered unchanged.
    Args:
        job_id: The job identifier a crawl_submit answered.
    """
    try:
        record = await job_service.cancel_job(mcp_tenant(ctx), job_id)
    except Exception as exc:
        _raise_mapped_error("crawl_cancel_job", exc)
    if record is None:
        _raise_mapped_error("crawl_cancel_job", JobNotFoundError(job_id))
    return CrawlJobView.from_record(record).model_dump(mode="json")


def _session_expired_status(exc: DownloadSessionExpiredError) -> dict[str, Any]:
    return {"content": "", "status": SESSION_EXPIRED_STATUS, "profile": exc.profile, "message": exc.message}


async def web_download_file(
    url: ReadUrl,
    expected_type: FileFamily | None = None,
    file_name: str | None = None,
    profile: Profile | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """
    Download one file (a PDF datasheet, an image, an archive, a text or CAD file, an office document)
    and answer its record with `download_url`, a link that saves the file. Show the user `download_url`.
    How to find the file first: search with web_search, read the result page with web_read and
    include_links (a link_filter such as '.pdf' helps), then call this tool with the file link.
    A download is deleted 24 hours after its last download, and downloading the same file again starts
    the 24 hours again. The link lasts at most 24 hours: get a fresh one with web_download_get.
    When the user or you need the file for longer, call web_download_keep. A tenant may store at most
    the monthly download budget, and a call over it is refused with download_budget_exceeded.
    IMPORTANT: If the status returned is `human_intervention_required`, display the `vnc_url` to the user,
    ask them to solve the captcha or log in there, then call this tool again. If the status returned is
    `session_expired`, call `session_establish` for the same url and profile, then download again.
    Args:
        url: The address of the file, http or https.
        expected_type: The family the file must be: 'pdf', 'image', 'archive', 'text' or 'office'.
        file_name: The name to store the file under. The server's name is used when it is left out.
        profile: Optional session profile label (e.g. 'work', 'personal'), as on web_read.
    """
    try:
        request = DownloadRequest(url=url, expected_type=expected_type, file_name=file_name, profile=profile)
        view = await download_service.download(mcp_tenant(ctx), request, mcp_request_id(ctx))
    except HumanInterventionRequiredException as exc:
        return _human_intervention_status(exc)
    except NoVNCFlowBusyException as exc:
        return _novnc_busy_status(exc)
    except DownloadSessionExpiredError as exc:
        return _session_expired_status(exc)
    except Exception as exc:
        _raise_mapped_error("web_download_file", exc)
    return view.model_dump(mode="json")


async def web_download_get(download_id: str, ctx: Context | None = None) -> dict[str, Any]:
    """
    Read one download record with a fresh `download_url`, valid at most 24 hours.
    Args:
        download_id: The download_id web_download_file answered.
    """
    try:
        view = await download_service.get(mcp_tenant(ctx), download_id)
    except Exception as exc:
        _raise_mapped_error("web_download_get", exc)
    return view.model_dump(mode="json")


async def web_download_list(
    limit: int | None = None, cursor: str | None = None, ctx: Context | None = None
) -> dict[str, Any]:
    """
    List the downloads of the caller, newest first, each with a fresh `download_url`.
    Args:
        limit: Records per page. Defaults to the service setting.
        cursor: The next_cursor of the previous page.
    """
    try:
        page = await download_service.page(mcp_tenant(ctx), limit, cursor)
    except Exception as exc:
        _raise_mapped_error("web_download_list", exc)
    return page.model_dump(mode="json")


async def web_download_delete(download_id: str, ctx: Context | None = None) -> dict[str, Any]:
    """
    Delete one download now. A kept copy of it stays. Deleting a missing download answers the same.
    Args:
        download_id: The download_id web_download_file answered.
    """
    try:
        await download_service.delete(mcp_tenant(ctx), download_id)
    except Exception as exc:
        _raise_mapped_error("web_download_delete", exc)
    return {"status": "deleted", "download_id": download_id}


async def web_download_keep(
    download_id: str, file_name: str | None = None, ctx: Context | None = None
) -> dict[str, Any]:
    """
    Keep a download beyond its 24 hours: it is copied to the kept files, which stay until deleted.
    Keeping a file again answers the kept file, renamed when a new file_name is given.
    One tenant keeps at most DOWNLOAD_KEPT_MAX_BYTES bytes. A keep above it is refused with
    download_budget_exceeded, and waiting does not help: delete kept files with
    web_download_kept_delete first.
    Args:
        download_id: The download_id web_download_file answered.
        file_name: The name to keep the file under. The download's name is used when it is left out.
    """
    try:
        view, _created = await download_service.keep(mcp_tenant(ctx), download_id, file_name)
    except Exception as exc:
        _raise_mapped_error("web_download_keep", exc)
    return view.model_dump(mode="json")


async def web_download_kept_get(download_id: str, ctx: Context | None = None) -> dict[str, Any]:
    """
    Read one kept file record with a fresh `download_url`, valid at most 24 hours.
    Args:
        download_id: The download_id of the kept file.
    """
    try:
        view = await download_service.kept_get(mcp_tenant(ctx), download_id)
    except Exception as exc:
        _raise_mapped_error("web_download_kept_get", exc)
    return view.model_dump(mode="json")


async def web_download_kept_list(
    limit: int | None = None, cursor: str | None = None, ctx: Context | None = None
) -> dict[str, Any]:
    """
    List the kept files of the caller, newest kept first, each with a fresh `download_url`.
    Args:
        limit: Records per page. Defaults to the service setting.
        cursor: The next_cursor of the previous page.
    """
    try:
        page = await download_service.kept_page(mcp_tenant(ctx), limit, cursor)
    except Exception as exc:
        _raise_mapped_error("web_download_kept_list", exc)
    return page.model_dump(mode="json")


async def web_download_kept_delete(download_id: str, ctx: Context | None = None) -> dict[str, Any]:
    """
    Delete one kept file. Deleting a missing kept file answers the same.
    Args:
        download_id: The download_id of the kept file.
    """
    try:
        await download_service.kept_delete(mcp_tenant(ctx), download_id)
    except Exception as exc:
        _raise_mapped_error("web_download_kept_delete", exc)
    return {"status": "deleted", "download_id": download_id}


DOWNLOAD_TOOLS = (
    web_download_file,
    web_download_get,
    web_download_list,
    web_download_delete,
    web_download_keep,
    web_download_kept_get,
    web_download_kept_list,
    web_download_kept_delete,
)


def register_download_tools(server: FastMCP) -> None:
    """Register the eight download tools, called only while ``ASCEND_MODULES`` holds ``web-download``."""
    for tool in DOWNLOAD_TOOLS:
        server.tool()(tool)
