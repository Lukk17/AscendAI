from typing import Annotated

from ascend_python_common.rate_limit import build_limiter
from ascend_python_common.request_context import get_correlation_id
from fastapi import APIRouter, Header, Query, Request, Response
from fastapi.responses import JSONResponse

from src.config.config import settings
from src.download.models import DownloadPage, DownloadRequest, DownloadView, KeepRequest, KeptPage, KeptView
from src.download.service import download_service
from src.tenant import TENANT_HEADER, resolve_tenant

DOWNLOADS_PATH = "/api/v2/web/downloads"
DOWNLOAD_RATE_LIMIT_SCOPE = "web_download_file"

limiter = build_limiter(
    settings.RATE_LIMIT_DEFAULT, settings.REDIS_URL.get_secret_value(), "ascend-web-hunter"
)

download_router = APIRouter(prefix=DOWNLOADS_PATH, tags=["downloads"])

TenantHeader = Annotated[str | None, Header(alias=TENANT_HEADER)]
ListLimit = Annotated[int | None, Query(ge=1)]


def _created(location: str, body: DownloadView | KeptView) -> JSONResponse:
    return JSONResponse(
        status_code=201,
        content=body.model_dump(mode="json"),
        headers={"Location": location},
    )


@download_router.post("", response_model=DownloadView)
@limiter.shared_limit(lambda: settings.RATE_LIMIT_DOWNLOAD, scope=DOWNLOAD_RATE_LIMIT_SCOPE)
async def download_file(
    request: Request,
    response: Response,
    body: DownloadRequest,
    x_ascend_tenant: TenantHeader = None,
) -> DownloadView | JSONResponse:
    _ = request
    _ = response
    view = await download_service.download(resolve_tenant(x_ascend_tenant), body, get_correlation_id())
    if view.deduplicated:
        return view
    return _created(f"{DOWNLOADS_PATH}/{view.download_id}", view)


@download_router.get("/kept", response_model=KeptPage)
async def list_kept_files(
    limit: ListLimit = None,
    cursor: str | None = None,
    x_ascend_tenant: TenantHeader = None,
) -> KeptPage:
    return await download_service.kept_page(resolve_tenant(x_ascend_tenant), limit, cursor)


@download_router.get("/kept/{download_id}", response_model=KeptView)
async def get_kept_file(download_id: str, x_ascend_tenant: TenantHeader = None) -> KeptView:
    return await download_service.kept_get(resolve_tenant(x_ascend_tenant), download_id)


@download_router.delete("/kept/{download_id}", status_code=204)
async def delete_kept_file(download_id: str, x_ascend_tenant: TenantHeader = None) -> Response:
    await download_service.kept_delete(resolve_tenant(x_ascend_tenant), download_id)
    return Response(status_code=204)


@download_router.get("", response_model=DownloadPage)
async def list_downloads(
    limit: ListLimit = None,
    cursor: str | None = None,
    x_ascend_tenant: TenantHeader = None,
) -> DownloadPage:
    return await download_service.page(resolve_tenant(x_ascend_tenant), limit, cursor)


@download_router.get("/{download_id}", response_model=DownloadView)
async def get_download(download_id: str, x_ascend_tenant: TenantHeader = None) -> DownloadView:
    return await download_service.get(resolve_tenant(x_ascend_tenant), download_id)


@download_router.delete("/{download_id}", status_code=204)
async def delete_download(download_id: str, x_ascend_tenant: TenantHeader = None) -> Response:
    await download_service.delete(resolve_tenant(x_ascend_tenant), download_id)
    return Response(status_code=204)


@download_router.post("/{download_id}/keep", response_model=KeptView)
async def keep_download(
    download_id: str,
    body: KeepRequest | None = None,
    x_ascend_tenant: TenantHeader = None,
) -> KeptView | JSONResponse:
    file_name = body.file_name if body is not None else None
    view, created = await download_service.keep(resolve_tenant(x_ascend_tenant), download_id, file_name)
    if not created:
        return view
    return _created(f"{DOWNLOADS_PATH}/kept/{view.download_id}", view)
