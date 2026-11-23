import argparse
import base64
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from types import ModuleType, SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from conftest import FAKE_SITE, HARNESS_DIR, load_module
from playwright.async_api import Error as PlaywrightError
from starlette.testclient import TestClient

DRIVER: ModuleType = load_module("novnc_driver_under_test", HARNESS_DIR / "novnc_driver.py")
WHITE = (255, 255, 255)
FRAME_WIDTH = 200
FRAME_HEIGHT = 120
VNC_ADDRESS = "http://127.0.0.1:7021/novnc/host/vnc.html"
TEST_VNC_VALUE = "test-vnc-value"
FAKE_SITE_ADDRESS = "http://e2e-fake-site"
Rectangle = tuple[int, int, int, int, tuple[int, int, int]]


def _frame(
    squares: list[tuple[int, int, int, tuple[int, int, int]]],
    *,
    width: int = FRAME_WIDTH,
    height: int = FRAME_HEIGHT,
    rectangles: list[Rectangle] | None = None,
) -> object:
    pixels = bytearray(bytes((*WHITE, 255)) * width * height)
    shapes = [(left, top, size, size, color) for left, top, size, color in squares] + (rectangles or [])
    for left, top, shape_width, shape_height, color in shapes:
        for y in range(top, top + shape_height):
            for x in range(left, left + shape_width):
                index = (y * width + x) * 4
                pixels[index : index + 3] = bytes(color)
    return DRIVER.Frame(width, height, bytes(pixels))


@dataclass
class FakePage:
    canvas_sizes: deque[dict[str, object] | None] = field(default_factory=deque)
    calls: list[tuple[object, ...]] = field(default_factory=list)
    timeouts: list[float] = field(default_factory=list)

    async def goto(self, url: str, **options: float) -> None:
        self.timeouts.append(options["timeout"])
        self.calls.append(("goto", url))

    async def wait_for_selector(self, selector: str, *, state: str, **options: float) -> None:
        self.timeouts.append(options["timeout"])
        self.calls.append(("wait", selector, state))

    async def fill(self, selector: str, value: str, **options: float) -> None:
        self.timeouts.append(options["timeout"])
        self.calls.append(("fill", selector, value))

    async def click(self, selector: str, **options: float) -> None:
        self.timeouts.append(options["timeout"])
        self.calls.append(("click", selector))

    async def evaluate(self, _script: str, _argument: str) -> dict[str, object] | None:
        return self.canvas_sizes.popleft()

    async def set_viewport_size(self, size: dict[str, int]) -> None:
        self.calls.append(("viewport", size["width"], size["height"]))


MarkerRead = tuple[list[object], object, object]


@dataclass
class ScriptedViewer:
    reads: deque[MarkerRead]
    frames: deque[object] = field(default_factory=deque)
    asked: list[list[object]] = field(default_factory=list)
    clicks: list[object] = field(default_factory=list)
    events: list[tuple[str, object]] = field(default_factory=list)

    async def wait_for_markers(self, colors: list[object]) -> MarkerRead:
        self.asked.append(list(colors))
        return self.reads.popleft()

    async def wait_for_frame(self, ready: Callable[[object], bool], failure: str) -> tuple[object, object]:
        while self.frames:
            frame = self.frames.popleft()
            self.events.append(("frame", frame))
            if ready(frame):
                return frame, DRIVER.CanvasBox(0, 0, FRAME_WIDTH, FRAME_HEIGHT)
        raise DRIVER.DriverError(failure)

    async def click(self, point: object, _frame: object, _box: object) -> None:
        self.clicks.append(point)
        self.events.append(("click", point))


class FailingChromium:
    async def launch(self, **_options: object) -> None:
        raise PlaywrightError("Executable doesn't exist at /ms-playwright/chromium")


class FailingPlaywright:
    chromium = FailingChromium()

    async def __aenter__(self) -> "FailingPlaywright":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None


def _parse(argv: list[str]) -> argparse.Namespace:
    return DRIVER.build_parser(DRIVER.load_layout()).parse_args(argv)


def _magenta() -> object:
    return DRIVER.Rgb(255, 0, 255)


def test_layout_file_is_the_one_the_fake_site_reads() -> None:
    # when
    layout = DRIVER.load_layout()

    # then
    assert layout.marker_size_px == FAKE_SITE.MARKER_SIZE_PX
    assert layout.primary == DRIVER.Rgb(*FAKE_SITE.PRIMARY_COLOR)
    assert sorted(layout.widget_click) == sorted(FAKE_SITE.VENDOR_CAPTCHAS)


@pytest.mark.parametrize(("left", "top"), [(40, 30), (41, 33), (183, 103)])
def test_marker_centre_is_found_wherever_the_square_sits(left: int, top: int) -> None:
    # given
    frame = _frame([(left, top, 16, (255, 0, 255))])

    # when
    centre = DRIVER.find_marker(frame, _magenta())

    # then
    assert centre == DRIVER.Point(left + 8, top + 8)


def test_marker_with_lossy_colours_is_found_inside_the_tolerance() -> None:
    # given
    frame = _frame([(60, 20, 16, (236, 22, 241))])

    # when
    centre = DRIVER.find_marker(frame, _magenta())

    # then
    assert centre == DRIVER.Point(68, 28)


def test_small_speck_of_the_colour_is_no_marker() -> None:
    # given
    frame = _frame([(10, 10, 4, (255, 0, 255))])

    # when / then
    assert DRIVER.find_marker(frame, _magenta()) is None


def test_other_colours_are_no_marker() -> None:
    # given
    frame = _frame([(50, 50, 16, (0, 255, 255))])

    # when / then
    assert DRIVER.find_marker(frame, _magenta()) is None


def test_largest_patch_wins_over_a_smaller_one() -> None:
    # given
    frame = _frame([(10, 10, 12, (255, 0, 255)), (100, 60, 16, (255, 0, 255))])

    # when
    centre = DRIVER.find_marker(frame, _magenta())

    # then
    assert centre == DRIVER.Point(108, 68)


def test_marker_search_inside_a_window_ignores_a_larger_patch_outside_it() -> None:
    # given
    frame = _frame([(10, 10, 20, (255, 0, 255)), (120, 70, 16, (255, 0, 255))])
    window = DRIVER.Region(100, 50, 100, 70)

    # when
    centre = DRIVER.find_marker(frame, _magenta(), region=window)

    # then
    assert centre == DRIVER.Point(128, 78)


def test_marker_outside_the_window_is_no_marker() -> None:
    # given
    frame = _frame([(10, 10, 16, (255, 0, 255))])

    # when / then
    assert DRIVER.find_marker(frame, _magenta(), region=DRIVER.Region(100, 50, 100, 70)) is None


def test_window_reaching_past_the_screen_is_cut_to_the_screen() -> None:
    # given
    frame = _frame([(183, 103, 16, (255, 0, 255))])

    # when
    centre = DRIVER.find_marker(frame, _magenta(), region=DRIVER.Region(150, 80, 1280, 800))

    # then
    assert centre == DRIVER.Point(191, 111)


def test_marker_area_is_a_box_around_the_centre_cut_to_the_window() -> None:
    # when
    area = DRIVER.marker_area(DRIVER.Point(60, 90), DRIVER.Region(48, 48, 1280, 800))

    # then
    half = DRIVER.SAME_PLACE_HALF_SIZE_PX
    assert area == DRIVER.Region(48, 90 - half, 60 + half - 48, 2 * half)


def test_marker_area_without_a_window_is_the_whole_box() -> None:
    # when
    area = DRIVER.marker_area(DRIVER.Point(100, 90), None)

    # then
    half = DRIVER.SAME_PLACE_HALF_SIZE_PX
    assert area == DRIVER.Region(100 - half, 90 - half, 2 * half, 2 * half)


def test_element_origin_undoes_the_marker_offset() -> None:
    # given
    marker_centre = DRIVER.Point(132, 208)

    # when
    origin = DRIVER.element_origin(marker_centre, DRIVER.Offset(-24, 0), 16)

    # then
    assert origin == DRIVER.Point(148, 200)


def test_widget_click_point_is_the_origin_plus_the_layout_offset() -> None:
    # given
    layout = DRIVER.load_layout()
    origin = DRIVER.Point(148, 200)

    # when
    point = DRIVER.shifted(origin, layout.widget_click["hcaptcha"])

    # then
    assert point == DRIVER.Point(148 + 31, 200 + 37)


def test_centre_of_a_button() -> None:
    # when
    centre = DRIVER.center_of(DRIVER.Point(100, 50), DRIVER.Size(200, 40))

    # then
    assert centre == DRIVER.Point(200, 70)


def test_frame_point_maps_through_the_canvas_scale_and_position() -> None:
    # given
    frame = DRIVER.Frame(1920, 1080, b"")
    box = DRIVER.CanvasBox(left=10, top=20, width=960, height=540)

    # when
    point = DRIVER.frame_to_page(DRIVER.Point(400, 300), frame, box)

    # then
    assert point == DRIVER.Point(210, 170)


def test_slider_drop_point_puts_the_piece_left_edge_on_the_gap() -> None:
    # given
    track = DRIVER.Point(300, 400)
    piece = DRIVER.Point(300, 400)
    piece_centre = DRIVER.Point(320, 420)

    # when
    drop = DRIVER.slider_drop_point(piece_centre, piece, track, 137)

    # then
    assert drop == DRIVER.Point(457, 420)


def test_viewer_url_keeps_the_address_and_adds_the_viewer_options() -> None:
    # when
    url = DRIVER.viewer_url("http://127.0.0.1:7021/novnc/abc123def456/vnc.html?path=websockify")

    # then
    parts = urlsplit(url)
    assert parts.path == "/novnc/abc123def456/vnc.html"
    assert parse_qs(parts.query) == {
        "path": ["websockify"],
        "autoconnect": ["true"],
        "resize": ["off"],
        "quality": ["9"],
    }


def test_viewer_url_never_carries_a_password() -> None:
    # when
    url = DRIVER.viewer_url(f"{VNC_ADDRESS}?password={TEST_VNC_VALUE}")

    # then
    assert "password" not in parse_qs(urlsplit(url).query)
    assert TEST_VNC_VALUE not in url


async def test_connect_types_the_vnc_password_into_the_novnc_dialog() -> None:
    # given
    page = FakePage()
    viewer = DRIVER.Viewer(page, DRIVER.Deadline(30))
    url = DRIVER.viewer_url(VNC_ADDRESS)

    # when
    await viewer.connect(url, TEST_VNC_VALUE)

    # then
    assert page.calls == [
        ("goto", url),
        ("wait", "#noVNC_password_input", "visible"),
        ("fill", "#noVNC_password_input", TEST_VNC_VALUE),
        ("click", "#noVNC_credentials_button"),
        ("wait", "html.noVNC_connected", "attached"),
    ]
    assert all(timeout > 0 for timeout in page.timeouts)


async def test_connect_without_a_vnc_password_opens_no_dialog() -> None:
    # given
    page = FakePage()
    viewer = DRIVER.Viewer(page, DRIVER.Deadline(30))

    # when
    await viewer.connect(VNC_ADDRESS, None)

    # then
    assert page.calls == [("goto", VNC_ADDRESS), ("wait", "html.noVNC_connected", "attached")]


async def test_connect_with_no_time_left_fails_before_any_browser_wait() -> None:
    # given
    page = FakePage()
    viewer = DRIVER.Viewer(page, DRIVER.Deadline(0))

    # when / then
    with pytest.raises(DRIVER.DriverError, match="timeout passed"):
        await viewer.connect(VNC_ADDRESS, None)
    assert page.calls == []


async def test_viewport_takes_the_size_of_the_novnc_canvas() -> None:
    # given
    page = FakePage(canvas_sizes=deque([None, {"width": 2560, "height": 1440}]))
    viewer = DRIVER.Viewer(page, DRIVER.Deadline(30))

    # when
    await viewer.fit_to_canvas()

    # then
    assert page.calls == [("viewport", 2560, 1440)]


WIDGET_ORIGIN = (40, 20)
WIDGET_BORDER_GREY = (120, 120, 120)
VENDOR_CHECK_GREENS = [(0, 158, 85), (34, 139, 73), (64, 160, 64)]
HCAPTCHA_LOGO_TEAL = (0, 131, 143)


def _widget_frame(*, drawn: bool, check: tuple[int, int, int] | None = None) -> object:
    left, top = WIDGET_ORIGIN
    rectangles: list[Rectangle] = []
    if drawn:
        rectangles.append((left + 10, top + 10, 120, 20, WIDGET_BORDER_GREY))
    if check is not None:
        rectangles.append((left + 14, top + 40, 10, 6, check))
    return _frame([], rectangles=rectangles)


def _widget_origin() -> object:
    return DRIVER.Point(*WIDGET_ORIGIN)


def _widget_marker(layout: object) -> object:
    left, top = WIDGET_ORIGIN
    half = layout.marker_size_px / 2
    return DRIVER.Point(left + layout.side_marker_offset.x + half, top + layout.side_marker_offset.y + half)


def test_bare_widget_area_is_not_drawn() -> None:
    # given
    layout = DRIVER.load_layout()

    # when / then
    assert not DRIVER.widget_drawn(_widget_frame(drawn=False), _widget_origin(), layout.widget_size)


def test_widget_area_with_the_vendor_drawing_is_drawn() -> None:
    # given
    layout = DRIVER.load_layout()

    # when / then
    assert DRIVER.widget_drawn(_widget_frame(drawn=True), _widget_origin(), layout.widget_size)


def test_a_few_stray_pixels_do_not_count_as_a_drawn_widget() -> None:
    # given
    layout = DRIVER.load_layout()
    left, top = WIDGET_ORIGIN
    frame = _frame([], rectangles=[(left, top, 20, 20, WIDGET_BORDER_GREY)])

    # when / then
    assert not DRIVER.widget_drawn(frame, _widget_origin(), layout.widget_size)


@pytest.mark.parametrize("check", VENDOR_CHECK_GREENS, ids=["recaptcha", "turnstile", "hcaptcha"])
def test_widget_with_the_vendor_check_mark_is_solved(check: tuple[int, int, int]) -> None:
    # given
    layout = DRIVER.load_layout()

    # when / then
    assert DRIVER.widget_solved(_widget_frame(drawn=True, check=check), _widget_origin(), layout.widget_size)


@pytest.mark.parametrize("colour", [None, HCAPTCHA_LOGO_TEAL], ids=["no-mark", "teal-logo"])
def test_widget_without_a_green_check_mark_is_not_solved(colour: tuple[int, int, int] | None) -> None:
    # given
    layout = DRIVER.load_layout()

    # when / then
    assert not DRIVER.widget_solved(
        _widget_frame(drawn=True, check=colour), _widget_origin(), layout.widget_size
    )


async def test_widget_is_clicked_only_after_the_vendor_drew_it() -> None:
    # given
    layout = DRIVER.load_layout()
    blank = _widget_frame(drawn=False)
    drawn = _widget_frame(drawn=True)
    solved = _widget_frame(drawn=True, check=VENDOR_CHECK_GREENS[0])
    button = DRIVER.Point(100, 260)
    viewer = ScriptedViewer(
        reads=deque([([_widget_marker(layout), DRIVER.Point(1, 1)], blank, None), ([button], solved, None)]),
        frames=deque([blank, blank, drawn, solved]),
    )

    # when
    await DRIVER.solve_vendor_captcha(viewer, layout, "recaptcha")

    # then
    checkbox = DRIVER.shifted(_widget_origin(), layout.widget_click["recaptcha"])
    assert viewer.events == [
        ("frame", blank),
        ("frame", blank),
        ("frame", drawn),
        ("click", checkbox),
        ("frame", solved),
        (
            "click",
            DRIVER.center_of(
                DRIVER.element_origin(button, layout.side_marker_offset, layout.marker_size_px),
                layout.button_size,
            ),
        ),
    ]


async def test_widget_that_passed_on_its_own_is_not_clicked() -> None:
    # given
    layout = DRIVER.load_layout()
    solved = _widget_frame(drawn=True, check=VENDOR_CHECK_GREENS[1])
    button = DRIVER.Point(100, 260)
    viewer = ScriptedViewer(
        reads=deque([([_widget_marker(layout), DRIVER.Point(1, 1)], solved, None), ([button], solved, None)]),
        frames=deque([solved]),
    )

    # when
    await DRIVER.solve_vendor_captcha(viewer, layout, "turnstile")

    # then
    assert viewer.asked[1] == [layout.secondary]
    assert viewer.clicks == [
        DRIVER.center_of(
            DRIVER.element_origin(button, layout.side_marker_offset, layout.marker_size_px),
            layout.button_size,
        )
    ]


async def test_widget_that_never_shows_its_check_mark_fails_before_continue() -> None:
    # given
    layout = DRIVER.load_layout()
    drawn = _widget_frame(drawn=True)
    viewer = ScriptedViewer(
        reads=deque([([_widget_marker(layout), DRIVER.Point(1, 1)], drawn, None)]),
        frames=deque([drawn, drawn, drawn]),
    )

    # when / then
    with pytest.raises(DRIVER.DriverError, match="hcaptcha widget never showed its check mark"):
        await DRIVER.solve_vendor_captcha(viewer, layout, "hcaptcha")
    assert len(viewer.clicks) == 1


def _canvas_read(frame: object) -> dict[str, object]:
    return {
        "width": frame.width,
        "height": frame.height,
        "pixels": base64.b64encode(frame.pixels).decode(),
        "left": 0,
        "top": 0,
        "boxWidth": frame.width,
        "boxHeight": frame.height,
    }


async def test_viewer_waits_for_the_first_frame_that_is_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(DRIVER, "POLL_INTERVAL_SECONDS", 0)
    layout = DRIVER.load_layout()
    blank = _widget_frame(drawn=False)
    drawn = _widget_frame(drawn=True)
    page = FakePage(canvas_sizes=deque([None, _canvas_read(blank), _canvas_read(drawn)]))
    viewer = DRIVER.Viewer(page, DRIVER.Deadline(30))

    # when
    frame, _ = await viewer.wait_for_frame(
        lambda shown: DRIVER.widget_drawn(shown, _widget_origin(), layout.widget_size), "never drawn"
    )

    # then
    assert frame == drawn
    assert not page.canvas_sizes


async def test_viewer_wait_for_frame_fails_with_its_reason_when_the_time_runs_out() -> None:
    # given
    viewer = DRIVER.Viewer(FakePage(), DRIVER.Deadline(0))

    # when / then
    with pytest.raises(DRIVER.DriverError, match="never drawn"):
        await viewer.wait_for_frame(lambda _shown: True, "never drawn")


async def test_viewer_with_a_window_finds_the_markers_of_that_window_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    monkeypatch.setattr(DRIVER, "POLL_INTERVAL_SECONDS", 0)
    shown = _frame([(10, 10, 20, (255, 0, 255)), (120, 70, 16, (255, 0, 255))])
    page = FakePage(canvas_sizes=deque([_canvas_read(shown)]))
    viewer = DRIVER.Viewer(page, DRIVER.Deadline(30), DRIVER.Region(100, 50, 100, 70))

    # when
    (marker,), _, _ = await viewer.wait_for_markers([_magenta()])

    # then
    assert marker == DRIVER.Point(128, 78)


async def test_wall_still_shown_at_its_place_is_not_cleared(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(DRIVER, "POLL_INTERVAL_SECONDS", 0.01)
    wall = _frame([(120, 70, 16, (255, 0, 255))])
    viewer = DRIVER.Viewer(FakePage(canvas_sizes=deque([_canvas_read(wall)] * 100)), DRIVER.Deadline(0.1))

    # when / then
    with pytest.raises(DRIVER.DriverError, match="still shown"):
        await viewer.wait_until_cleared([DRIVER.Marker(_magenta(), DRIVER.Point(128, 78))])


async def test_wall_of_the_older_window_showing_below_counts_as_cleared(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    monkeypatch.setattr(DRIVER, "POLL_INTERVAL_SECONDS", 0)
    newer = _frame([(200, 150, 16, (255, 0, 255))], width=400, height=300)
    older = _frame([(152, 102, 16, (255, 0, 255))], width=400, height=300)
    page = FakePage(canvas_sizes=deque([_canvas_read(newer)] + [_canvas_read(older)] * DRIVER.CLEARED_POLLS))
    viewer = DRIVER.Viewer(page, DRIVER.Deadline(30), DRIVER.Region(100, 100, 300, 200))

    # when
    await viewer.wait_until_cleared([DRIVER.Marker(_magenta(), DRIVER.Point(208, 158))])

    # then
    assert not page.canvas_sizes


async def test_gate_action_waits_for_its_button_marker_to_go() -> None:
    # given
    layout = DRIVER.load_layout()
    button = DRIVER.Point(100, 260)
    viewer = ScriptedViewer(reads=deque([([button], None, None)]))

    # when
    markers = await DRIVER.press_gate_button(viewer, layout)

    # then
    assert markers == [DRIVER.Marker(layout.secondary, button)]


async def test_vendor_action_waits_for_the_widget_and_button_markers_to_go() -> None:
    # given
    layout = DRIVER.load_layout()
    solved = _widget_frame(drawn=True, check=VENDOR_CHECK_GREENS[1])
    widget_marker = _widget_marker(layout)
    button = DRIVER.Point(100, 260)
    viewer = ScriptedViewer(
        reads=deque([([widget_marker, DRIVER.Point(1, 1)], solved, None), ([button], solved, None)]),
        frames=deque([solved]),
    )

    # when
    markers = await DRIVER.solve_vendor_captcha(viewer, layout, "turnstile")

    # then
    assert markers == [DRIVER.Marker(layout.primary, widget_marker), DRIVER.Marker(layout.secondary, button)]


def test_slider_gap_is_found_by_its_colour_on_the_track() -> None:
    # given
    layout = DRIVER.load_layout()
    slider = layout.slider
    track = DRIVER.Point(40, 20)
    gap_color = (slider.gap_color.red + 12, slider.gap_color.green - 9, slider.gap_color.blue)
    frame = _frame(
        [],
        width=480,
        height=80,
        rectangles=[
            (40, 20, slider.track_width_px, slider.piece_size_px, (221, 221, 221)),
            (40 + 137, 20, slider.piece_size_px, slider.piece_size_px, gap_color),
        ],
    )

    # when
    gap = DRIVER.find_slider_gap(frame, track, slider)

    # then
    assert gap == 137


def test_slider_track_without_a_gap_has_no_gap() -> None:
    # given
    slider = DRIVER.load_layout().slider
    frame = _frame([], width=480, height=80, rectangles=[(40, 20, 400, 40, (221, 221, 221))])

    # when / then
    assert DRIVER.find_slider_gap(frame, DRIVER.Point(40, 20), slider) is None


def test_slider_layout_colours_are_the_ones_the_fake_site_paints() -> None:
    # when
    slider = DRIVER.load_layout().slider

    # then
    assert slider.gap_color == DRIVER.Rgb(*FAKE_SITE.SLIDER_GAP_COLOR)
    assert slider.track_width_px == FAKE_SITE.SLIDER_TRACK_WIDTH_PX
    assert slider.piece_size_px == FAKE_SITE.SLIDER_PIECE_PX


@pytest.mark.parametrize(
    ("argv", "submit", "content"),
    [
        (["click-captcha", "--kind", "slider"], "/captcha/slider/verify", "/captcha/slider/"),
        (["click-captcha", "--kind", "turnstile"], "/captcha/turnstile/verify", "/captcha/turnstile/"),
        (["click-gate"], "/gate/open", "/gate/canary.pdf"),
        (["login", "--fixture", "login.json"], "/app/login", "/app/feed"),
    ],
)
def test_expected_requests_are_the_fake_site_paths_of_each_action(
    argv: list[str], submit: str, content: str
) -> None:
    # when
    expected = DRIVER.expected_requests(_parse([VNC_ADDRESS, *argv]))

    # then
    assert expected == DRIVER.ExpectedRequests(submit_path=submit, content_path=content)
    assert {submit, content} <= {
        FAKE_SITE.GATE_OPEN_PATH,
        FAKE_SITE.GATE_PATH,
        FAKE_SITE.APP_LOGIN_PATH,
        FAKE_SITE.APP_FEED_PATH,
        *(FAKE_SITE.captcha_path(kind) for kind in FAKE_SITE.CAPTCHA_KINDS),
        *(f"{FAKE_SITE.captcha_path(kind)}verify" for kind in FAKE_SITE.CAPTCHA_KINDS),
    }


@pytest.mark.parametrize(
    ("entries", "reached"),
    [
        ([("POST", "/gate/open"), ("GET", "/gate/canary.pdf")], True),
        ([("POST", "/gate/open"), ("GET", "/article"), ("GET", "/gate/canary.pdf")], True),
        ([("GET", "/gate/canary.pdf"), ("POST", "/gate/open")], False),
        ([("POST", "/gate/open")], False),
        ([("GET", "/gate/canary.pdf")], False),
        ([], False),
    ],
    ids=[
        "submit-then-content",
        "other-request-between",
        "content-before-submit",
        "no-content",
        "no-submit",
        "empty",
    ],
)
def test_content_is_reached_only_by_a_content_get_after_the_submit(
    entries: list[tuple[str, str]], reached: bool
) -> None:
    # given
    expected = DRIVER.ExpectedRequests(submit_path="/gate/open", content_path="/gate/canary.pdf")
    logged = [DRIVER.LoggedRequest(method, path) for method, path in entries]

    # when / then
    assert DRIVER.content_reached(logged, expected) is reached


async def test_request_log_is_read_from_the_fake_site(client: TestClient) -> None:
    # given
    client.get("/article")
    transport = httpx.ASGITransport(app=FAKE_SITE.app)

    # when
    entries = await DRIVER.fetch_request_log(FAKE_SITE_ADDRESS, DRIVER.Deadline(30), transport=transport)

    # then
    assert entries == [DRIVER.LoggedRequest("GET", "/article")]


@pytest.mark.parametrize(
    "answer",
    [httpx.Response(500), httpx.Response(200, text="not json"), httpx.Response(200, json={"requests": [1]})],
    ids=["server-error", "not-json", "bad-entry"],
)
async def test_unreadable_request_log_is_a_driver_error(answer: httpx.Response) -> None:
    # given
    transport = httpx.MockTransport(lambda _request: answer)

    # when / then
    with pytest.raises(DRIVER.DriverError, match="request log"):
        await DRIVER.fetch_request_log(FAKE_SITE_ADDRESS, DRIVER.Deadline(30), transport=transport)


async def test_captcha_action_with_credentials_still_solves_the_captcha(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    chosen: list[str] = []

    async def vendor(*_args: object) -> list[object]:
        chosen.append("captcha")
        return []

    async def login(*_args: object) -> list[object]:
        chosen.append("login")
        return []

    monkeypatch.setattr(DRIVER, "solve_vendor_captcha", vendor)
    monkeypatch.setattr(DRIVER, "sign_in", login)
    credentials = DRIVER.Credentials("e2e-user", "unused")
    args = _parse([VNC_ADDRESS, "click-captcha", "--kind", "hcaptcha"])

    # when
    await DRIVER.perform_action(SimpleNamespace(), DRIVER.load_layout(), args, credentials)

    # then
    assert chosen == ["captcha"]


def test_credentials_never_show_the_password_in_their_text() -> None:
    # when
    credentials = DRIVER.load_credentials(FAKE_SITE.FIXTURES_DIR / "login.json")

    # then
    assert credentials.password == FAKE_SITE.LOGIN_ACCOUNT["password"]
    assert FAKE_SITE.LOGIN_ACCOUNT["password"] not in repr(credentials)


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (
            ["http://x/vnc.html", "click-captcha", "--kind", "slider"],
            {"action": "click-captcha", "kind": "slider", "timeout": 120.0},
        ),
        (["http://x/vnc.html", "--timeout", "30", "click-gate"], {"action": "click-gate", "timeout": 30.0}),
        (
            ["http://x/vnc.html", "login", "--fixture", "login.json"],
            {"action": "login", "fixture": DRIVER.Path("login.json")},
        ),
    ],
)
def test_parser_accepts_every_action(argv: list[str], expected: dict[str, object]) -> None:
    # when
    args = _parse(argv)

    # then
    assert args.vnc_url == "http://x/vnc.html"
    assert {name: getattr(args, name) for name in expected} == expected


@pytest.mark.parametrize("timeout", ["0", "-5", "nan", "soon"])
def test_parser_refuses_a_timeout_that_is_not_more_than_zero(timeout: str) -> None:
    # given
    parser = DRIVER.build_parser(DRIVER.load_layout())

    # when / then
    with pytest.raises(SystemExit) as refused:
        parser.parse_args(["http://x/vnc.html", "--timeout", timeout, "click-gate"])
    assert refused.value.code == 2


def test_parser_reads_the_window_rectangle_before_the_action() -> None:
    # when
    args = _parse(["http://x/vnc.html", "--window", "48,48,1280,800", "click-captcha", "--kind", "turnstile"])

    # then
    assert args.window == DRIVER.Region(48, 48, 1280, 800)


def test_parser_without_a_window_searches_the_whole_screen() -> None:
    # when
    args = _parse(["http://x/vnc.html", "click-gate"])

    # then
    assert args.window is None


@pytest.mark.parametrize(
    "window", ["48,48,1280", "48,48,1280,800,1", "a,b,c,d", "0,0,0,800", "0,0,1280,-1", "-1,0,10,10"]
)
def test_parser_refuses_a_window_that_is_not_a_rectangle_on_the_screen(window: str) -> None:
    # given
    parser = DRIVER.build_parser(DRIVER.load_layout())

    # when / then
    with pytest.raises(SystemExit) as refused:
        parser.parse_args(["http://x/vnc.html", "--window", window, "click-gate"])
    assert refused.value.code == 2


def test_parser_refuses_an_unknown_captcha_kind() -> None:
    # given
    parser = DRIVER.build_parser(DRIVER.load_layout())

    # when / then
    with pytest.raises(SystemExit) as refused:
        parser.parse_args(["http://x/vnc.html", "click-captcha", "--kind", "geetest"])
    assert refused.value.code == 2


def test_missing_login_fixture_exits_1_without_starting_a_browser(capsys: pytest.CaptureFixture[str]) -> None:
    # when
    code = DRIVER.main(["http://x/vnc.html", "login", "--fixture", "/nonexistent/login.json"])

    # then
    assert code == DRIVER.EXIT_FAILURE
    assert capsys.readouterr().err == "novnc_driver: could not read the login fixture (FileNotFoundError)\n"


def test_chromium_that_does_not_start_exits_1_with_one_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # given
    monkeypatch.setattr(DRIVER, "async_playwright", FailingPlaywright)

    # when
    code = DRIVER.main(["http://x/vnc.html", "click-gate"])

    # then
    assert code == DRIVER.EXIT_FAILURE
    assert capsys.readouterr().err == (
        "novnc_driver: Chromium did not start, install it with python -m playwright install chromium\n"
    )
