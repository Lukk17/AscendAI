import importlib.util
import re
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.cookies import Morsel, SimpleCookie
from pathlib import Path
from types import ModuleType

import httpx
import pytest
from starlette.testclient import TestClient

FAKE_SITE_DIR = Path(__file__).resolve().parents[1]
HARNESS_DIR = FAKE_SITE_DIR.parent / "harness"


def load_module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


FAKE_SITE = load_module("fake_site_app_under_test", FAKE_SITE_DIR / "app.py")
SLIDER_GAP_PATTERN = re.compile(r'id="slider-gap" style="position:absolute;left:(\d+)px;')
SLIDER_RENDER_PATTERN = re.compile(r'name="captcha_render" value="([^"]+)"')


@dataclass(frozen=True)
class SliderRender:
    render_id: str
    gap: int


def render_slider(client: TestClient) -> SliderRender:
    html = client.get("/captcha/slider/").text
    gap = SLIDER_GAP_PATTERN.search(html)
    render_id = SLIDER_RENDER_PATTERN.search(html)
    assert gap is not None
    assert render_id is not None
    return SliderRender(render_id.group(1), int(gap.group(1)))


def slider_fields(render: SliderRender, dropped: int) -> dict[str, str]:
    return {FAKE_SITE.SLIDER_RENDER_FIELD: render.render_id, FAKE_SITE.SLIDER_OFFSET_FIELD: str(dropped)}


def issued_cookie(response: httpx.Response, name: str) -> Morsel[str]:
    jar: SimpleCookie = SimpleCookie()
    jar.load(response.headers["set-cookie"])
    return jar[name]


@dataclass
class SiteverifyStub:
    status_code: int = 200
    answer: dict[str, object] = field(default_factory=lambda: {"success": True})
    failure: Exception | None = None
    requests: list[httpx.Request] = field(default_factory=list)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.failure is not None:
            raise self.failure
        return httpx.Response(self.status_code, json=self.answer)


@dataclass
class FakeClock:
    now: float = 1_000_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def siteverify() -> SiteverifyStub:
    return SiteverifyStub()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def fake_site(siteverify: SiteverifyStub, clock: FakeClock) -> Iterator[ModuleType]:
    FAKE_SITE.reset_state()
    FAKE_SITE.app.state.siteverify_transport = httpx.MockTransport(siteverify.handle)
    FAKE_SITE.app.state.clock = clock
    yield FAKE_SITE
    FAKE_SITE.reset_state()
    FAKE_SITE.app.state.siteverify_transport = None
    FAKE_SITE.app.state.clock = time.time


@pytest.fixture
def client(fake_site: ModuleType) -> Iterator[TestClient]:
    with TestClient(fake_site.app, follow_redirects=False) as test_client:
        yield test_client
