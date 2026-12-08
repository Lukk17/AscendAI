import random
import time
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

from ascend_python_common.uri_guard import UnsafeUriError, check_fetch_uri
from fastapi import APIRouter, HTTPException, Response
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    HttpUrl,
    JsonValue,
    ValidationInfo,
    field_validator,
    model_validator,
)

from src.api.exceptions import (
    FormatCombinationError,
    NoCookiesForDomainError,
)
from src.config.config import settings
from src.fetch.pinned_fetch import browser_url
from src.reader.browser_guard import web_hunter_fetch_policy
from src.reader.cache_purge import publish_purge
from src.reader.cloudflare.cookie_manager import (
    USER_AGENT_MAX_CHARS,
    cookie_manager,
    holds_login_state,
    is_browser_user_agent,
    is_waf_cookie,
)
from src.reader.novnc.flow_registry import flow_shape, novnc_flow_registry
from src.reader.web_reader import OutputFormat, TierName, WebReader, purge_domain_everywhere
from src.search.search_client import SearxngClient
from src.session.cookie_shape import (
    COOKIE_MAX_EXPIRES_SECONDS,
    COOKIE_MAX_NAME_AND_VALUE_BYTES,
    LOCAL_STORAGE_MAX_UNITS_PER_ORIGIN,
    canonical_cookie_domain,
    fits_cookie_prefix,
    fits_cookie_size,
    is_cookie_domain,
    is_cookie_expiry,
    is_cookie_name,
    is_cookie_path,
    is_cookie_value,
    local_storage_units,
    stored_cookie_host,
)
from src.session.indexed_db_shape import (
    INDEXED_DB_RECORD_MAX_DEPTH,
    MAX_INDEXED_DB_VERSION,
    encoded_key_identity,
    fits_record_depth,
    is_key_path,
    is_key_path_array,
    is_serialized_value,
    is_web_origin,
    plain_key_identity,
    unrestorable_records,
)
from src.session.profile import Profile, SessionHttpUrl, check_profile
from src.session.session_manager import session_manager
from src.session.site import registrable_site

rest_router = APIRouter(prefix="/api/v1/web", tags=["web_v1"])
rest_router_v2 = APIRouter(prefix="/api/v2/web", tags=["web_v2"])
rest_session_router = APIRouter(prefix="/api/v2/session", tags=["web_session"])

MAX_QUERY_LENGTH = 500

search_client = SearxngClient()
web_reader = WebReader()


class ReadRequest(BaseModel):
    url: HttpUrl
    include_links: bool = False
    link_filter: str | None = None
    heavy_mode: bool = False
    profile: Profile | None = None
    output_format: OutputFormat = Field(
        default="text",
        description=(
            "'text' returns the flat content field. 'structured' adds title, author, date and "
            "sitename alongside it. 'schema' returns JSON validated against extraction_schema. "
            "'tables' returns each HTML table as rows. 'screenshot' returns a base64 PNG. "
            "Every format but 'text' is refused together with include_links."
        ),
    )
    extraction_schema: dict[str, Any] | None = Field(
        default=None,
        description=(
            "JSON Schema the 'schema' output format extracts and validates against. "
            "Required with output_format='schema', ignored otherwise."
        ),
    )
    tier: TierName | None = Field(
        default=None,
        description=(
            "Start the extraction chain at this tier instead of where heavy_mode and the stored "
            "session would start it. Escalation continues through the tiers after it."
        ),
    )


class SessionEstablishRequest(BaseModel):
    url: SessionHttpUrl
    profile: Profile | None = None


class SessionStatusRequest(BaseModel):
    url: SessionHttpUrl
    profile: Profile | None = None


class SessionClearRequest(BaseModel):
    url: SessionHttpUrl
    profile: Profile | None = None


def _require_cookie_name(name: str) -> str:
    if not is_cookie_name(name):
        raise ValueError("must hold no control character, no ; and no =, and start and end with no space")

    return name


def _require_cookie_value(value: str) -> str:
    if not is_cookie_value(value):
        raise ValueError("must hold no control character and no ;, and start and end with no space")

    return value


def _require_cookie_domain(domain: str) -> str:
    if not is_cookie_domain(domain):
        raise ValueError(
            "must be a host or address Chromium and Camoufox both restore, "
            "with a port only when it has no leading dot"
        )

    return canonical_cookie_domain(domain)


def _require_cookie_path(path: str) -> str:
    if not is_cookie_path(path):
        raise ValueError("must start with /, hold no NUL, line break or ;, and end with no space or tab")

    return path


def _require_cookie_expiry(expires: float) -> float:
    if not is_cookie_expiry(expires):
        raise ValueError(f"must be -1 or seconds since 1970 from 0 to {COOKIE_MAX_EXPIRES_SECONDS:.0f}")

    return expires


class PlaywrightCookie(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)

    name: Annotated[str, AfterValidator(_require_cookie_name)]
    value: Annotated[str, AfterValidator(_require_cookie_value)]
    domain: Annotated[str, AfterValidator(_require_cookie_domain)]
    path: Annotated[str, AfterValidator(_require_cookie_path)] = "/"
    expires: Annotated[float, AfterValidator(_require_cookie_expiry)] = -1
    http_only: bool = Field(default=False, alias="httpOnly")
    secure: bool = False
    same_site: Literal["Strict", "Lax", "None"] = Field(default="Lax", alias="sameSite")

    @field_validator("value")
    @classmethod
    def _require_cookie_size(cls, value: str, info: ValidationInfo) -> str:
        name = info.data.get("name")
        if name is not None and not fits_cookie_size(name, value):
            raise ValueError(
                f"must take at most {COOKIE_MAX_NAME_AND_VALUE_BYTES} bytes of UTF-8 with the name"
            )

        return value

    @model_validator(mode="after")
    def _require_cookie_prefix(self) -> "PlaywrightCookie":
        if not fits_cookie_prefix(
            self.name,
            self.value,
            domain=self.domain,
            path=self.path,
            secure=self.secure,
            http_only=self.http_only,
        ):
            raise ValueError(
                "a cookie needs a name or a value, a nameless value must not start with a prefix, "
                "and a __Secure-, __Http- or __Host- name must have the attributes its prefix needs"
            )

        return self


class PlaywrightLocalStorageItem(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)

    name: str
    value: str


def _refuse_null(value: object) -> object:
    if value is None:
        raise ValueError("may be left out but not null")

    return value


def _require_key_path(path: str | None) -> str | None:
    if path is not None and not is_key_path(path):
        raise ValueError("must be empty or identifiers joined by dots")

    return path


def _require_key_path_array(paths: list[str] | None) -> list[str] | None:
    if paths is not None and not is_key_path_array(paths):
        raise ValueError("must be a non-empty list of key paths")

    return paths


def _require_record_depth(value: JsonValue) -> JsonValue:
    if not fits_record_depth(value):
        raise ValueError(f"must nest at most {INDEXED_DB_RECORD_MAX_DEPTH} levels of arrays and objects")

    return value


def _require_plain_key(key: JsonValue) -> JsonValue:
    if key is not None and plain_key_identity(key) is None:
        raise ValueError("must be a number, a string or an array of those")

    return key


def _require_encoded_key(encoded: JsonValue) -> JsonValue:
    if encoded is not None and encoded_key_identity(encoded) is None:
        raise ValueError("must be a serialized Playwright value that is a valid IndexedDB key")

    return encoded


def _require_serialized_value(encoded: JsonValue) -> JsonValue:
    if encoded is not None and not is_serialized_value(encoded):
        raise ValueError("must be a serialized Playwright value")

    return encoded


def _require_web_origin(origin: str) -> str:
    if not is_web_origin(origin):
        raise ValueError("must be exactly scheme://host or scheme://host:port, with scheme http or https")

    return origin


def _refuse_repeated_names[NamedT: BaseModel](items: list[NamedT], what: str) -> list[NamedT]:
    names = [getattr(item, "name", None) for item in items]
    if len(set(names)) != len(names):
        raise ValueError(f"must not hold two {what} of one name")

    return items


type _OmittableKeyPath = Annotated[
    str | None, BeforeValidator(_refuse_null), AfterValidator(_require_key_path)
]
type _OmittableKeyPathArray = Annotated[
    list[str] | None, BeforeValidator(_refuse_null), AfterValidator(_require_key_path_array)
]
type _OmittableEncodedKey = Annotated[
    JsonValue,
    BeforeValidator(_refuse_null),
    AfterValidator(_require_record_depth),
    AfterValidator(_require_encoded_key),
]
type _OmittableEncodedValue = Annotated[
    JsonValue,
    BeforeValidator(_refuse_null),
    AfterValidator(_require_record_depth),
    AfterValidator(_require_serialized_value),
]


class PlaywrightIndexedDbRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)

    key: Annotated[JsonValue, AfterValidator(_require_record_depth), AfterValidator(_require_plain_key)] = (
        None
    )
    key_encoded: _OmittableEncodedKey = Field(default=None, alias="keyEncoded")
    value: Annotated[JsonValue, AfterValidator(_require_record_depth)] = None
    value_encoded: _OmittableEncodedValue = Field(default=None, alias="valueEncoded")


class PlaywrightIndexedDbIndex(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)

    name: str
    key_path: _OmittableKeyPath = Field(default=None, alias="keyPath")
    key_path_array: _OmittableKeyPathArray = Field(default=None, alias="keyPathArray")
    multi_entry: bool = Field(alias="multiEntry")
    unique: bool

    @field_validator("multi_entry")
    @classmethod
    def _refuse_multi_entry_over_an_array(cls, multi_entry: bool, info: ValidationInfo) -> bool:
        if multi_entry and info.data.get("key_path_array") is not None:
            raise ValueError("a multiEntry index cannot have a keyPathArray")

        return multi_entry


class PlaywrightIndexedDbStore(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)

    name: str
    auto_increment: bool = Field(alias="autoIncrement")
    key_path: _OmittableKeyPath = Field(default=None, alias="keyPath")
    key_path_array: _OmittableKeyPathArray = Field(default=None, alias="keyPathArray")
    indexes: list[PlaywrightIndexedDbIndex]
    records: list[PlaywrightIndexedDbRecord]

    @field_validator("key_path")
    @classmethod
    def _refuse_auto_increment_over_an_empty_path(
        cls, key_path: str | None, info: ValidationInfo
    ) -> str | None:
        if key_path == "" and info.data.get("auto_increment"):
            raise ValueError("an autoIncrement store cannot have an empty keyPath")

        return key_path

    @field_validator("key_path_array")
    @classmethod
    def _refuse_auto_increment_over_an_array(
        cls, key_path_array: list[str] | None, info: ValidationInfo
    ) -> list[str] | None:
        if key_path_array is not None and info.data.get("auto_increment"):
            raise ValueError("an autoIncrement store cannot have a keyPathArray")

        return key_path_array

    @field_validator("records")
    @classmethod
    def _require_restorable_records(
        cls, records: list[PlaywrightIndexedDbRecord], info: ValidationInfo
    ) -> list[PlaywrightIndexedDbRecord]:
        if not {"auto_increment", "key_path", "key_path_array", "indexes"} <= info.data.keys():
            return records
        store = {
            "autoIncrement": info.data["auto_increment"],
            "keyPath": info.data["key_path"],
            "keyPathArray": info.data["key_path_array"],
            "indexes": [index.model_dump(by_alias=True) for index in info.data["indexes"]],
            "records": [record.model_dump(by_alias=True) for record in records],
        }
        refused = unrestorable_records(store)
        if refused:
            raise ValueError(refused[0].reason)

        return records

    @field_validator("indexes")
    @classmethod
    def _refuse_repeated_indexes(
        cls, indexes: list[PlaywrightIndexedDbIndex]
    ) -> list[PlaywrightIndexedDbIndex]:
        return _refuse_repeated_names(indexes, "indexes")


class PlaywrightIndexedDb(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    name: str
    version: int = Field(ge=1, le=MAX_INDEXED_DB_VERSION)
    stores: list[PlaywrightIndexedDbStore]

    @field_validator("stores")
    @classmethod
    def _refuse_repeated_stores(
        cls, stores: list[PlaywrightIndexedDbStore]
    ) -> list[PlaywrightIndexedDbStore]:
        return _refuse_repeated_names(stores, "stores")


class PlaywrightOrigin(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)

    origin: Annotated[str, AfterValidator(_require_web_origin)]
    local_storage: list[PlaywrightLocalStorageItem] = Field(default_factory=list, alias="localStorage")
    indexed_db: list[PlaywrightIndexedDb] | None = Field(default=None, alias="indexedDB")

    @field_validator("local_storage")
    @classmethod
    def _refuse_local_storage_over_the_quota(
        cls, items: list[PlaywrightLocalStorageItem]
    ) -> list[PlaywrightLocalStorageItem]:
        if (
            local_storage_units((item.name, item.value) for item in items)
            > LOCAL_STORAGE_MAX_UNITS_PER_ORIGIN
        ):
            raise ValueError(
                f"must hold at most {LOCAL_STORAGE_MAX_UNITS_PER_ORIGIN} UTF-16 code units of names "
                "and values together"
            )

        return items

    @field_validator("indexed_db")
    @classmethod
    def _refuse_repeated_databases(
        cls, databases: list[PlaywrightIndexedDb] | None
    ) -> list[PlaywrightIndexedDb] | None:
        return None if databases is None else _refuse_repeated_names(databases, "databases")

    def to_storage_state(self) -> dict[str, Any]:
        """The origin as Playwright restores it, each IndexedDB field only when the import carried it."""
        state = self.model_dump(by_alias=True, exclude={"indexed_db"})
        if self.indexed_db is not None:
            state["indexedDB"] = [
                database.model_dump(by_alias=True, exclude_unset=True) for database in self.indexed_db
            ]

        return state


class PlaywrightStorageState(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    cookies: list[PlaywrightCookie] = Field(default_factory=list)
    origins: list[PlaywrightOrigin] = Field(default_factory=list)


def _require_browser_agent(user_agent: str | None) -> str | None:
    if user_agent is not None and not is_browser_user_agent(user_agent):
        raise ValueError(
            f"must name Chrome/ or Firefox/ and be printable ASCII of at most {USER_AGENT_MAX_CHARS} "
            "characters with no space at either end"
        )

    return user_agent


class SessionImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    url: SessionHttpUrl
    profile: Profile | None = None
    storage_state: PlaywrightStorageState
    user_agent: Annotated[str | None, AfterValidator(_require_browser_agent)] = None


def _belongs_to_domain(host: str, domain: str) -> bool:
    """True when the host the browsers store for *host* is *domain* or one of its subdomains."""
    normalised = stored_cookie_host(host)

    return normalised == domain or normalised.endswith(f".{domain}")


@rest_router.get("/search")
async def search(query: str, limit: int = 5) -> list[dict[str, Any]]:
    """
    Search the web.
    """
    if not query or not query.strip():
        raise HTTPException(status_code=400, detail="query must not be empty")
    if len(query) > MAX_QUERY_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"query exceeds maximum length of {MAX_QUERY_LENGTH} characters",
        )

    return await search_client.search(query=query, limit=limit)


_SUCCESS_EXAMPLE = {
    "url": "https://example.com?complex=1&auth=2",
    "content": "Text...",
    "status": "success",
    "mode": "1-beautifulsoup",
}
_CAPTCHA_EXAMPLE = {
    "type": "https://ascend.ai/errors/human-intervention-required",
    "title": "Precondition Required",
    "status": 428,
    "detail": "Manual Captcha resolution required. Please visit: https://edge.example.com/novnc/host-1/vnc.html",
    "instance": "/api/v2/web/read",
    "code": "human_intervention_required",
    "traceId": "4bf92f3577b34da6a3ce929d0e0e4736",
    "intervention_type": "captcha",
    "vnc_url": "https://edge.example.com/novnc/host-1/vnc.html",
    "flow_id": "9f2c41ab77de",
    "joined": False,
    "window": {"slot": 0, "x": 0, "y": 0, "width": 1280, "height": 800},
}
_LOGIN_EXAMPLE = {
    "type": "https://ascend.ai/errors/human-intervention-required",
    "title": "Precondition Required",
    "status": 428,
    "detail": "Manual Login authentication required. Please visit: https://edge.example.com/novnc/host-1/vnc.html",
    "instance": "/api/v2/web/read",
    "code": "human_intervention_required",
    "traceId": "4bf92f3577b34da6a3ce929d0e0e4736",
    "intervention_type": "login",
    "vnc_url": "https://edge.example.com/novnc/host-1/vnc.html",
    "flow_id": "9f2c41ab77de",
    "joined": False,
    "window": {"slot": 0, "x": 0, "y": 0, "width": 1280, "height": 800},
}
_BUSY_EXAMPLE = {
    "type": "https://ascend.ai/errors/novnc-busy",
    "title": "Conflict",
    "status": 409,
    "detail": (
        "All 4 intervention windows are in use. "
        "The oldest is https://nowsecure.nl (profile=default). Try again shortly."
    ),
    "instance": "/api/v2/web/read",
    "code": "novnc_busy",
    "traceId": "4bf92f3577b34da6a3ce929d0e0e4736",
    "holder_url": "https://nowsecure.nl",
    "holder_profile": "default",
    "active_flows": 4,
    "max_concurrent_flows": 4,
    "flows": [
        {
            "flow_id": "9f2c41ab77de",
            "url": "https://nowsecure.nl",
            "domain": "nowsecure.nl",
            "profile": "default",
            "intervention_type": "captcha",
            "window": {"slot": 0, "x": 0, "y": 0, "width": 1280, "height": 800},
            "age_seconds": 207.3,
            "expires_in_seconds": 412.7,
            "vnc_url": "https://edge.example.com/novnc/host-1/vnc.html",
        }
    ],
}
_SESSION_EXPIRED_EXAMPLE = {
    "url": "https://example.com/feed",
    "content": "",
    "status": "session_expired",
    "profile": "work",
    "message": (
        "Stored session for example.com (profile=work) is no longer valid. "
        "Re-establish it with the session establish operation, then read again."
    ),
}


@rest_router_v2.post(
    "/read",
    responses={
        200: {
            "description": "Successful extraction, Captcha required, or an expired stored session",
            "content": {
                "application/json": {
                    "examples": {
                        "success": {"value": _SUCCESS_EXAMPLE},
                        "captcha": {"value": _CAPTCHA_EXAMPLE},
                        "login": {"value": _LOGIN_EXAMPLE},
                        "busy": {"value": _BUSY_EXAMPLE},
                        "session_expired": {"value": _SESSION_EXPIRED_EXAMPLE},
                    },
                },
            },
        },
    },
)
async def read_url_v2(request: ReadRequest) -> dict[str, Any]:
    """
    Extract content from a URL via POST JSON.

    Recommended endpoint: protects complex URL parameters (& or ?continue=) from
    being hijacked by the HTTP router.
    """
    url_str = browser_url(str(request.url))
    await check_fetch_uri(url_str, web_hunter_fetch_policy())
    if request.include_links and request.output_format != "text":
        raise FormatCombinationError(request.output_format)
    if request.output_format == "schema" and request.extraction_schema is None:
        raise ValueError("extraction_schema is required with output_format=schema")
    if request.include_links:
        result = await web_reader.read_with_links(
            url_str,
            request.link_filter,
            heavy_mode=request.heavy_mode,
            profile=request.profile,
            output_format=request.output_format,
            tier=request.tier,
        )
    else:
        result = await web_reader.read(
            url_str,
            heavy_mode=request.heavy_mode,
            profile=request.profile,
            output_format=request.output_format,
            tier=request.tier,
            extraction_schema=request.extraction_schema,
        )

    return {"url": url_str, **result}


@rest_router_v2.post("/session/establish")
async def establish_session(request: SessionEstablishRequest) -> dict[str, Any]:
    """
    Proactively open the NoVNC login flow for a URL.

    Returns a 200 with the VNC URL, the flow's `flow_id`, `window` and
    `intervention_type`, and `joined` true when an open flow for the same site
    and profile was joined, so the caller can direct the user to the window.
    Returns 409 with code `novnc_busy` when every window slot of this
    container is in use.
    """
    url_str = browser_url(str(request.url))
    await check_fetch_uri(url_str, web_hunter_fetch_policy())

    established = await session_manager.establish(url_str, request.profile)

    return {
        "status": "login_required",
        "target": url_str,
        "intervention_type": established.intervention_type,
        "vnc_url": established.vnc_url,
        "flow_id": established.flow_id,
        "joined": established.joined,
        "window": established.window,
    }


@rest_router_v2.post("/session/status")
async def session_status(request: SessionStatusRequest) -> dict[str, Any]:
    """
    Query the auth session status for a URL + profile.
    """
    url_str = browser_url(str(request.url))
    info = await session_manager.status(url_str, request.profile)
    return {"url": url_str, **info.to_dict()}


@rest_router_v2.post("/session/clear")
async def clear_session(request: SessionClearRequest) -> dict[str, Any]:
    """
    Delete the stored session for a URL + profile, including any cached read
    results for that domain.

    Idempotent: returns 200 whether or not a session existed. Returns 503
    with code `storage_unavailable` when the session store could not be
    reached, which deletes nothing and purges no cache.
    """
    url_str = browser_url(str(request.url))
    existed = await session_manager.clear(url_str, request.profile)
    domain = cookie_manager.registrable_domain(url_str)
    cleared_cache_entries = purge_domain_everywhere(domain)
    await publish_purge(domain)

    return {
        "status": "cleared",
        "url": url_str,
        "existed": existed,
        "cleared_cache_entries": cleared_cache_entries,
    }


@rest_router_v2.post("/session/import")
async def import_session(request: SessionImportRequest) -> dict[str, Any]:
    """
    Store a Playwright storage_state captured outside the service.

    Validates with no address lookup: the URL host must have a registrable
    domain, the profile must match the identifier pattern, and at least one
    cookie, or one localStorage entry or IndexedDB record the site set on its
    own origin, must belong to the domain. Drops other-domain cookies and
    origins, saves with the import provenance, and purges the domain read
    cache like a clear. Returns 503 with code `storage_unavailable` when the
    session store could not be reached, which stores nothing and purges no
    cache.
    """
    url_str = str(request.url)
    parsed_host = urlparse(url_str).hostname or ""
    domain = registrable_site(parsed_host.lower())
    if domain is None:
        raise UnsafeUriError(f"URL host has no registrable domain: {parsed_host}")

    effective_profile = check_profile(request.profile or settings.SESSION_DEFAULT_PROFILE)

    kept = [cookie for cookie in request.storage_state.cookies if _belongs_to_domain(cookie.domain, domain)]
    dropped_cookies = len(request.storage_state.cookies) - len(kept)
    filtered_state = {
        "cookies": [cookie.model_dump(by_alias=True) for cookie in kept],
        "origins": [
            origin.to_storage_state()
            for origin in request.storage_state.origins
            if _belongs_to_domain(urlparse(origin.origin).hostname or "", domain)
        ],
    }
    if not holds_login_state(filtered_state, domain):
        raise NoCookiesForDomainError(
            f"no cookie, no localStorage entry and no IndexedDB record of the site belongs to {domain}"
        )

    user_agent = request.user_agent or random.choice(web_reader.user_agents)
    await cookie_manager.import_login(url_str, filtered_state, user_agent, effective_profile)
    purge_domain_everywhere(domain)
    await publish_purge(domain)

    auth_cookies = sum(1 for cookie in kept if not is_waf_cookie(cookie.name))
    waf_cookies = sum(1 for cookie in kept if is_waf_cookie(cookie.name))

    return {
        "status": "imported",
        "domain": domain,
        "profile": effective_profile,
        "auth_cookies": auth_cookies,
        "waf_cookies": waf_cookies,
        "dropped_cookies": dropped_cookies,
    }


@rest_session_router.get("/interventions")
async def list_interventions() -> dict[str, Any]:
    """
    List the live human-intervention flows of every container.

    Read-only and unauthenticated, like the `vnc_url` in the 428 body. Each
    entry carries the window of its flow; no cookies, storage state or page
    content is returned.
    """
    flows = await novnc_flow_registry.active()
    now = time.time()

    return {
        "active_flows": len(flows),
        "max_concurrent_flows": settings.NOVNC_MAX_CONCURRENT_FLOWS,
        "flows": [flow_shape(flow, now) for flow in flows],
    }


@rest_session_router.delete("/interventions/{flow_id}", status_code=204)
async def cancel_intervention(flow_id: str) -> Response:
    """
    Close one open human-intervention window and free its slot.

    Nothing the window holds is saved. The flow ends with the outcome
    `cancelled`, which the session status shows as its `last_window`.
    Answers 204, or 404 with code `flow_not_found` when no open window has
    this `flow_id`, or 503 with code `storage_unavailable` when Redis fails
    while closing a window of another container.
    """
    await novnc_flow_registry.cancel(flow_id)

    return Response(status_code=204)
