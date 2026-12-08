"""The latest main-frame document response of one browser page."""

from playwright.async_api import Page, Response

from src.reader.strategies.base_strategy import FetchedHtml

DEFAULT_STATUS = 200

_SUCCESS_STATUSES = range(200, 300)
_CONTENT_TYPE_HEADER = "content-type"
_MEDIA_TYPE_PARAMETER_SEPARATOR = ";"
_HTML_MEDIA_TYPES = frozenset({"text/html", "application/xhtml+xml"})


def is_main_frame_document(response: Response) -> bool:
    """True when *response* answers a navigation of a page's main frame."""
    return response.request.is_navigation_request() and response.frame.parent_frame is None


def is_file_answer(status: int, content_type: str | None) -> bool:
    """True when an answer of *status* and *content_type* is a 2xx answer of a media type other than HTML."""
    if status not in _SUCCESS_STATUSES or not content_type:
        return False
    media_type = content_type.split(_MEDIA_TYPE_PARAMETER_SEPARATOR, 1)[0].strip().lower()

    return media_type not in _HTML_MEDIA_TYPES


class MainFrameResponses:
    """Records the latest main-frame document response of *page* from its first navigation on."""

    def __init__(self, page: Page) -> None:
        self._latest: Response | None = None
        page.on("response", self._record)

    def _record(self, response: Response) -> None:
        if is_main_frame_document(response):
            self._latest = response

    def seed(self, response: Response | None) -> None:
        """Take the navigation's own response when no response event recorded one first."""
        if self._latest is None:
            self._latest = response

    async def status_and_headers(self) -> tuple[int, dict[str, str]]:
        """Status and all headers of the latest main-frame response, 200 and none before any."""
        if self._latest is None:
            return DEFAULT_STATUS, {}

        return self._latest.status, await self.headers()

    async def headers(self) -> dict[str, str]:
        """All headers of the latest main-frame response, none before any."""
        if self._latest is None:
            return {}

        return await self._latest.all_headers()

    async def serves_file(self) -> bool:
        """True when the latest main-frame response is a 2xx answer of a media type other than HTML."""
        if self._latest is None:
            return False

        return is_file_answer(self._latest.status, (await self.headers()).get(_CONTENT_TYPE_HEADER))

    async def page_html(self, content: str) -> FetchedHtml:
        """*content* with the cache validators of the latest main-frame response."""
        return FetchedHtml(content, await self.headers())
