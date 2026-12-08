"""Click and type inside a NoVNC window so the e2e fake site's walls clear with no human.

Opens the noVNC page of an intervention window in its own Chromium, finds the colour markers the fake
site's wall pages draw (fake-site/fixtures/novnc-layout.json) by reading the noVNC canvas pixels, and
acts at fixed offsets from them. Searches the whole NoVNC display, or only the window rectangle --window
names in display pixels, which is the window of the newest flow when several are open. Exits 0 once the
markers are gone from where they were and the fake site's request log shows the content GET after the
submit, 1 on a failed or timed out action with a one-line reason, 2 on bad arguments. No password is
printed or put in an address.

--area picks which fake site login or wall the action drives, and so which submit and content paths the
request log must show. The screenshot action opens a view-only viewer, saves the whole noVNC screen as a
PNG, and with --compare-to exits 1 when a pixel outside every --ignore box differs from the other PNG by
more than --threshold in a colour channel. It reads no request log.

Usage, OPTIONS being [--timeout SECONDS] [--fake-site-url URL] [--window X,Y,WIDTH,HEIGHT]:
  novnc_driver.py VNC_URL OPTIONS click-captcha --kind KIND
  novnc_driver.py VNC_URL OPTIONS click-gate [--area gate|ua-pass|short-pass]
  novnc_driver.py VNC_URL OPTIONS login --fixture PATH [--area AREA]
  novnc_driver.py VNC_URL OPTIONS screenshot --out PNG [--settle SECONDS] [--compare-to PNG]
      [--ignore X,Y,WIDTH,HEIGHT ...] [--threshold LEVELS]
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import math
import os
import struct
import sys
import time
import zlib
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from playwright.async_api import Browser, Page, Playwright, async_playwright
from playwright.async_api import Error as PlaywrightError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

LAYOUT_PATH = Path(__file__).resolve().parents[1] / "fake-site" / "fixtures" / "novnc-layout.json"
DEFAULT_TIMEOUT_SECONDS = 120.0
DEFAULT_FAKE_SITE_URL = "http://127.0.0.1:7031"
FAKE_SITE_TIMEOUT_SECONDS = 10.0
REQUEST_LOG_PATH = "/__requests"
CAPTCHA_ROOT = "/captcha"
GATE_OPEN_PATH = "/gate/open"
GATE_PATH = "/gate/canary.pdf"
CLICK_CAPTCHA_ACTION = "click-captcha"
CLICK_GATE_ACTION = "click-gate"
LOGIN_ACTION = "login"
SCREENSHOT_ACTION = "screenshot"
DEFAULT_GATE_AREA = "gate"
DEFAULT_LOGIN_AREA = "cookie"
DEFAULT_SETTLE_SECONDS = 4.0
DEFAULT_CHANNEL_THRESHOLD = 24
MAX_CHANNEL_LEVEL = 255
POLL_INTERVAL_SECONDS = 0.5
CLEARED_POLLS = 4
STEP_PAUSE_SECONDS = 0.5
COLOR_TOLERANCE = 40
PAGE_BACKGROUND_RGB = (255, 255, 255)
WIDGET_DRAWN_MIN_PIXELS = 1000
WIDGET_SOLVED_MIN_PIXELS = 40
SOLVED_GREEN_LEAD_OVER_RED = 60
SOLVED_GREEN_LEAD_OVER_BLUE = 30
SAMPLE_STRIDE_PX = 4
MIN_MARKER_SAMPLES = 9
SAME_PLACE_HALF_SIZE_PX = 24
WINDOW_FIELDS = 4
GAP_MIN_RUN_SHARE = 0.5
DRAG_STEPS = 25
KEY_DELAY_MS = 40
MILLISECONDS_PER_SECOND = 1000
VIEWER_QUALITY = 9
VNC_CREDENTIAL_ENV = "VNC_PASSWORD"
CREDENTIAL_QUERY_KEY = "password"
CANVAS_SELECTOR = "#noVNC_container canvas"
CONNECTED_SELECTOR = "html.noVNC_connected"
CREDENTIAL_INPUT_SELECTOR = "#noVNC_password_input"
CREDENTIALS_BUTTON_SELECTOR = "#noVNC_credentials_button"
RGBA_CHANNELS = 4
RGB_CHANNELS = 3
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_BIT_DEPTH = 8
PNG_RGB = 2
PNG_RGBA = 6
PNG_CHANNELS = {PNG_RGB: RGB_CHANNELS, PNG_RGBA: RGBA_CHANNELS}
PNG_HEADER = struct.Struct(">IIBBBBB")
PNG_CHUNK_HEAD = struct.Struct(">I4s")
PNG_CRC = struct.Struct(">I")
SLIDER_KIND = "slider"
EXIT_SUCCESS = 0
EXIT_FAILURE = 1

CANVAS_SIZE_SCRIPT = """(selector) => {
  const canvas = document.querySelector(selector);
  if (!canvas || canvas.width === 0 || canvas.height === 0) { return null; }
  return { width: canvas.width, height: canvas.height };
}"""

READ_CANVAS_SCRIPT = """(selector) => {
  const canvas = document.querySelector(selector);
  if (!canvas || canvas.width === 0 || canvas.height === 0) { return null; }
  const data = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
  const chunk = 0x8000;
  let binary = "";
  for (let index = 0; index < data.length; index += chunk) {
    binary += String.fromCharCode.apply(null, data.subarray(index, index + chunk));
  }
  const box = canvas.getBoundingClientRect();
  return {
    width: canvas.width,
    height: canvas.height,
    pixels: btoa(binary),
    left: box.left,
    top: box.top,
    boxWidth: box.width,
    boxHeight: box.height,
  };
}"""


class DriverError(Exception):
    """A step of the driver failed. The message is the one-line reason printed on exit."""


@dataclass(frozen=True)
class Point:
    x: float
    y: float


@dataclass(frozen=True)
class Offset:
    x: int
    y: int


@dataclass(frozen=True)
class Size:
    width: int
    height: int


@dataclass(frozen=True)
class Rgb:
    red: int
    green: int
    blue: int


@dataclass(frozen=True)
class SliderLayout:
    track_width_px: int
    piece_size_px: int
    gap_color: Rgb


@dataclass(frozen=True)
class Layout:
    marker_size_px: int
    primary: Rgb
    secondary: Rgb
    tertiary: Rgb
    side_marker_offset: Offset
    piece_marker_offset: Offset
    button_size: Size
    input_size: Size
    widget_size: Size
    widget_click: dict[str, Offset]
    slider: SliderLayout


@dataclass(frozen=True)
class Region:
    x: int
    y: int
    width: int
    height: int

    def clipped_to(self, other: Region) -> Region:
        left, top = max(self.x, other.x), max(self.y, other.y)
        right = min(self.x + self.width, other.x + other.width)
        bottom = min(self.y + self.height, other.y + other.height)
        return Region(left, top, max(right - left, 0), max(bottom - top, 0))


@dataclass(frozen=True)
class Marker:
    color: Rgb
    center: Point


@dataclass(frozen=True)
class Frame:
    width: int
    height: int
    pixels: bytes


@dataclass(frozen=True)
class CanvasBox:
    left: float
    top: float
    width: float
    height: float


@dataclass(frozen=True)
class Credentials:
    username: str
    password: str = field(repr=False)


@dataclass(frozen=True)
class LoggedRequest:
    method: str
    path: str


@dataclass(frozen=True)
class ExpectedRequests:
    submit_path: str
    content_path: str


@dataclass(frozen=True)
class FrameDifference:
    changed_pixels: int
    box: Region | None
    size_differs: bool = False


GATE_AREAS: dict[str, ExpectedRequests] = {
    DEFAULT_GATE_AREA: ExpectedRequests(submit_path=GATE_OPEN_PATH, content_path=GATE_PATH),
    "ua-pass": ExpectedRequests(submit_path="/ua-pass/verify", content_path="/ua-pass/"),
    "short-pass": ExpectedRequests(submit_path="/short-pass/verify", content_path="/short-pass/"),
}
LOGIN_AREAS: dict[str, ExpectedRequests] = {
    DEFAULT_LOGIN_AREA: ExpectedRequests(submit_path="/app/login", content_path="/app/feed"),
    "js-cookie": ExpectedRequests(submit_path="/app-js/api/login", content_path="/app-js/feed"),
    "local-storage": ExpectedRequests(submit_path="/app-ls/api/login", content_path="/app-ls/api/feed"),
    "indexeddb": ExpectedRequests(submit_path="/app-idb/api/login", content_path="/app-idb/api/feed"),
    "sub-domain": ExpectedRequests(submit_path="/sso/login", content_path="/sso/feed"),
    "short-login": ExpectedRequests(submit_path="/short/login", content_path="/short/feed"),
}


def _rgb(values: Sequence[int]) -> Rgb:
    red, green, blue = values
    return Rgb(red, green, blue)


def _offset(values: dict[str, int]) -> Offset:
    return Offset(values["x"], values["y"])


def _size(values: dict[str, int]) -> Size:
    return Size(values["width"], values["height"])


def load_layout(path: Path = LAYOUT_PATH) -> Layout:
    raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return Layout(
        marker_size_px=raw["marker_size_px"],
        primary=_rgb(raw["primary_color"]),
        secondary=_rgb(raw["secondary_color"]),
        tertiary=_rgb(raw["tertiary_color"]),
        side_marker_offset=_offset(raw["side_marker_offset_px"]),
        piece_marker_offset=_offset(raw["piece_marker_offset_px"]),
        button_size=_size(raw["button_size_px"]),
        input_size=_size(raw["input_size_px"]),
        widget_size=_size(raw["widget_size_px"]),
        widget_click={kind: _offset(point) for kind, point in raw["widget_click_px"].items()},
        slider=SliderLayout(
            track_width_px=raw["slider"]["track_width_px"],
            piece_size_px=raw["slider"]["piece_size_px"],
            gap_color=_rgb(raw["slider"]["gap_color"]),
        ),
    )


def load_credentials(path: Path) -> Credentials:
    raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return Credentials(username=raw["username"], password=raw["password"])


def viewer_url(vnc_url: str, *, view_only: bool = False) -> str:
    parts = urlsplit(vnc_url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.pop(CREDENTIAL_QUERY_KEY, None)
    query.update({"autoconnect": "true", "resize": "off", "quality": str(VIEWER_QUALITY)})
    if view_only:
        query["view_only"] = "true"
    return urlunsplit(parts._replace(query=urlencode(query)))


def _pixel_at(frame: Frame, x: int, y: int) -> tuple[int, int, int]:
    index = (y * frame.width + x) * RGBA_CHANNELS
    return frame.pixels[index], frame.pixels[index + 1], frame.pixels[index + 2]


def _pixel_matches(frame: Frame, x: int, y: int, color: Rgb, tolerance: int) -> bool:
    red, green, blue = _pixel_at(frame, x, y)
    return (
        abs(red - color.red) <= tolerance
        and abs(green - color.green) <= tolerance
        and abs(blue - color.blue) <= tolerance
    )


def _search_area(frame: Frame, region: Region | None) -> Region:
    screen = Region(0, 0, frame.width, frame.height)
    return screen if region is None else region.clipped_to(screen)


def _sampled_hits(
    frame: Frame, color: Rgb, stride: int, tolerance: int, area: Region
) -> set[tuple[int, int]]:
    return {
        (column, row)
        for row in range(-(-area.y // stride), -(-(area.y + area.height) // stride))
        for column in range(-(-area.x // stride), -(-(area.x + area.width) // stride))
        if _pixel_matches(frame, column * stride, row * stride, color, tolerance)
    }


def _largest_group(hits: set[tuple[int, int]]) -> set[tuple[int, int]]:
    remaining = set(hits)
    largest: set[tuple[int, int]] = set()
    while remaining:
        seed = remaining.pop()
        group = {seed}
        queue = deque([seed])
        while queue:
            column, row = queue.popleft()
            for step_column in (-1, 0, 1):
                for step_row in (-1, 0, 1):
                    neighbour = (column + step_column, row + step_row)
                    if neighbour in remaining:
                        remaining.remove(neighbour)
                        group.add(neighbour)
                        queue.append(neighbour)
        if len(group) > len(largest):
            largest = group
    return largest


def find_marker(
    frame: Frame,
    color: Rgb,
    *,
    stride: int = SAMPLE_STRIDE_PX,
    tolerance: int = COLOR_TOLERANCE,
    min_samples: int = MIN_MARKER_SAMPLES,
    region: Region | None = None,
) -> Point | None:
    """Centre, in frame pixels, of the largest patch of color in region, or None when none is marker sized."""
    area = _search_area(frame, region)
    group = _largest_group(_sampled_hits(frame, color, stride, tolerance, area))
    if len(group) < min_samples:
        return None
    left = max(min(column for column, _ in group) * stride - stride, area.x)
    right = min(max(column for column, _ in group) * stride + stride, area.x + area.width - 1)
    top = max(min(row for _, row in group) * stride - stride, area.y)
    bottom = min(max(row for _, row in group) * stride + stride, area.y + area.height - 1)
    matched = [
        (x, y)
        for y in range(top, bottom + 1)
        for x in range(left, right + 1)
        if _pixel_matches(frame, x, y, color, tolerance)
    ]
    xs = [x for x, _ in matched]
    ys = [y for _, y in matched]
    return Point((min(xs) + max(xs) + 1) / 2, (min(ys) + max(ys) + 1) / 2)


def marker_area(center: Point, region: Region | None) -> Region:
    """The box around a found marker centre where the same marker still counts as shown, cut to region."""
    half = SAME_PLACE_HALF_SIZE_PX
    area = Region(round(center.x) - half, round(center.y) - half, 2 * half, 2 * half)
    return area if region is None else area.clipped_to(region)


def find_slider_gap(frame: Frame, track_origin: Point, slider: SliderLayout) -> int | None:
    """Offset in pixels of the gap's left edge from the track's left edge, or None when no gap shows."""
    row = round(track_origin.y + slider.piece_size_px / 2)
    left = round(track_origin.x)
    if not (0 <= row < frame.height and 0 <= left < frame.width):
        return None
    min_run = math.ceil(slider.piece_size_px * GAP_MIN_RUN_SHARE)
    run_start: int | None = None
    for offset in range(min(slider.track_width_px, frame.width - left)):
        if not _pixel_matches(frame, left + offset, row, slider.gap_color, COLOR_TOLERANCE):
            run_start = None
            continue
        run_start = offset if run_start is None else run_start
        if offset - run_start + 1 >= min_run:
            return run_start
    return None


def _area_points(frame: Frame, origin: Point, size: Size) -> Iterator[tuple[int, int]]:
    left, top = max(round(origin.x), 0), max(round(origin.y), 0)
    right = min(round(origin.x) + size.width, frame.width)
    bottom = min(round(origin.y) + size.height, frame.height)
    for y in range(top, bottom):
        for x in range(left, right):
            yield x, y


def widget_drawn(frame: Frame, origin: Point, size: Size) -> bool:
    """True once the vendor script has drawn its widget, so the area is no longer the bare page background."""
    background = _rgb(PAGE_BACKGROUND_RGB)
    drawn = sum(
        1
        for x, y in _area_points(frame, origin, size)
        if not _pixel_matches(frame, x, y, background, COLOR_TOLERANCE)
    )
    return drawn >= WIDGET_DRAWN_MIN_PIXELS


def widget_solved(frame: Frame, origin: Point, size: Size) -> bool:
    """True once the widget shows the green check mark every vendor draws on a passed check."""
    solved = sum(
        1
        for red, green, blue in (_pixel_at(frame, x, y) for x, y in _area_points(frame, origin, size))
        if green - red >= SOLVED_GREEN_LEAD_OVER_RED and green - blue >= SOLVED_GREEN_LEAD_OVER_BLUE
    )
    return solved >= WIDGET_SOLVED_MIN_PIXELS


def element_origin(marker_center: Point, marker_offset: Offset, marker_size_px: int) -> Point:
    """Top left corner of the element a marker sits beside, from the marker centre and its offset."""
    half = marker_size_px / 2
    return Point(marker_center.x - half - marker_offset.x, marker_center.y - half - marker_offset.y)


def shifted(point: Point, offset: Offset) -> Point:
    return Point(point.x + offset.x, point.y + offset.y)


def center_of(origin: Point, size: Size) -> Point:
    return Point(origin.x + size.width / 2, origin.y + size.height / 2)


def frame_to_page(point: Point, frame: Frame, box: CanvasBox) -> Point:
    """Page coordinates of a frame pixel, through the scale the noVNC canvas is drawn at."""
    return Point(box.left + point.x * box.width / frame.width, box.top + point.y * box.height / frame.height)


def slider_drop_point(piece_center: Point, piece_origin: Point, track_origin: Point, gap_px: int) -> Point:
    """Where to release the piece so its left edge lands on the gap."""
    return Point(piece_center.x + track_origin.x + gap_px - piece_origin.x, piece_center.y)


def expected_requests(args: argparse.Namespace) -> ExpectedRequests:
    if args.action == CLICK_GATE_ACTION:
        return GATE_AREAS[args.area]
    if args.action == LOGIN_ACTION:
        return LOGIN_AREAS[args.area]
    wall_path = f"{CAPTCHA_ROOT}/{args.kind}/"
    return ExpectedRequests(submit_path=f"{wall_path}verify", content_path=wall_path)


def content_reached(entries: Sequence[LoggedRequest], expected: ExpectedRequests) -> bool:
    """True when the log holds the submit POST and, after it, the GET of the content path."""
    submitted = False
    for entry in entries:
        if entry == LoggedRequest("POST", expected.submit_path):
            submitted = True
        elif submitted and entry == LoggedRequest("GET", expected.content_path):
            return True
    return False


def png_chunk(kind: bytes, data: bytes) -> bytes:
    return PNG_CHUNK_HEAD.pack(len(data), kind) + data + PNG_CRC.pack(zlib.crc32(kind + data))


def encode_png(frame: Frame) -> bytes:
    """An 8-bit RGBA PNG of the frame, every row stored with filter 0, so no image library is needed."""
    row_bytes = frame.width * RGBA_CHANNELS
    rows = b"".join(
        b"\x00" + frame.pixels[top : top + row_bytes] for top in range(0, frame.height * row_bytes, row_bytes)
    )
    header = PNG_HEADER.pack(frame.width, frame.height, PNG_BIT_DEPTH, PNG_RGBA, 0, 0, 0)
    return (
        PNG_SIGNATURE
        + png_chunk(b"IHDR", header)
        + png_chunk(b"IDAT", zlib.compress(rows))
        + png_chunk(b"IEND", b"")
    )


def _png_chunks(data: bytes) -> Iterator[tuple[bytes, bytes]]:
    position = len(PNG_SIGNATURE)
    while position < len(data):
        start = position + PNG_CHUNK_HEAD.size
        if start > len(data):
            raise DriverError("the PNG ends inside a chunk")
        length, kind = PNG_CHUNK_HEAD.unpack_from(data, position)
        if start + length + PNG_CRC.size > len(data):
            raise DriverError("the PNG ends inside a chunk")
        yield kind, data[start : start + length]
        position = start + length + PNG_CRC.size


def paeth_predictor(left: int, up: int, up_left: int) -> int:
    estimate = left + up - up_left
    distances = (abs(estimate - left), abs(estimate - up), abs(estimate - up_left))
    if distances[0] <= distances[1] and distances[0] <= distances[2]:
        return left
    return up if distances[1] <= distances[2] else up_left


def _unfiltered(kind: int, line: bytes, previous: bytes, channels: int) -> bytearray:
    row = bytearray(line)
    if kind == 0:
        return row
    for index, value in enumerate(row):
        left = row[index - channels] if index >= channels else 0
        up = previous[index]
        up_left = previous[index - channels] if index >= channels else 0
        if kind == 1:
            row[index] = (value + left) & 0xFF
        elif kind == 2:
            row[index] = (value + up) & 0xFF
        elif kind == 3:
            row[index] = (value + (left + up) // 2) & 0xFF
        elif kind == 4:
            row[index] = (value + paeth_predictor(left, up, up_left)) & 0xFF
        else:
            raise DriverError(f"the PNG uses the unknown row filter {kind}")
    return row


def decode_png(data: bytes) -> Frame:
    """The RGBA frame of an 8-bit RGB or RGBA PNG that is not interlaced, the kind encode_png and noVNC write.

    Raises:
        DriverError: for any other PNG or for bytes that are no PNG.
    """
    if not data.startswith(PNG_SIGNATURE):
        raise DriverError("the file is not a PNG")
    chunks = list(_png_chunks(data))
    if not chunks or chunks[0][0] != b"IHDR" or len(chunks[0][1]) != PNG_HEADER.size:
        raise DriverError("the PNG has no header chunk")
    width, height, depth, color_type, _, _, interlace = PNG_HEADER.unpack(chunks[0][1])
    if depth != PNG_BIT_DEPTH or color_type not in PNG_CHANNELS or interlace:
        raise DriverError("only 8-bit RGB or RGBA PNG files that are not interlaced can be compared")
    channels = PNG_CHANNELS[color_type]
    stride = width * channels
    try:
        raw = zlib.decompress(b"".join(body for kind, body in chunks if kind == b"IDAT"))
    except zlib.error:
        raise DriverError("the PNG image data does not inflate") from None
    if len(raw) != height * (stride + 1):
        raise DriverError("the PNG image data does not match its size")
    pixels = bytearray()
    previous = bytes(stride)
    for top in range(0, len(raw), stride + 1):
        row = _unfiltered(raw[top], raw[top + 1 : top + 1 + stride], previous, channels)
        previous = bytes(row)
        if channels == RGB_CHANNELS:
            row = bytearray(
                b"".join(bytes(row[x : x + RGB_CHANNELS]) + b"\xff" for x in range(0, stride, RGB_CHANNELS))
            )
        pixels += row
    return Frame(width, height, bytes(pixels))


def _inside(x: int, y: int, boxes: Sequence[Region]) -> bool:
    return any(box.x <= x < box.x + box.width and box.y <= y < box.y + box.height for box in boxes)


def frame_difference(
    first: Frame, second: Frame, ignored: Sequence[Region], threshold: int
) -> FrameDifference:
    """Pixels outside the ignored boxes where a colour channel moved more than threshold, and their box."""
    if (first.width, first.height) != (second.width, second.height):
        return FrameDifference(changed_pixels=0, box=None, size_differs=True)
    changed = 0
    left, top, right, bottom = first.width, first.height, -1, -1
    row_bytes = first.width * RGBA_CHANNELS
    for y in range(first.height):
        start = y * row_bytes
        if first.pixels[start : start + row_bytes] == second.pixels[start : start + row_bytes]:
            continue
        for x in range(first.width):
            a, b = _pixel_at(first, x, y), _pixel_at(second, x, y)
            if max(abs(a[k] - b[k]) for k in range(RGB_CHANNELS)) <= threshold or _inside(x, y, ignored):
                continue
            changed += 1
            left, top, right, bottom = min(left, x), min(top, y), max(right, x), max(bottom, y)
    box = Region(left, top, right - left + 1, bottom - top + 1) if changed else None
    return FrameDifference(changed_pixels=changed, box=box)


def difference_report(difference: FrameDifference, reference: Path, threshold: int) -> str:
    if difference.size_differs:
        return f"the screen and {reference} differ in size"
    if difference.box is None:
        return f"the screen matches {reference} outside the ignored boxes"
    box = difference.box
    return (
        f"{difference.changed_pixels} pixels outside the ignored boxes differ from {reference} by more than "
        f"{threshold} in the box {box.x},{box.y},{box.width},{box.height}"
    )


class Deadline:
    def __init__(self, seconds: float) -> None:
        self._end = time.monotonic() + seconds

    def expired(self) -> bool:
        return time.monotonic() >= self._end

    def seconds_left(self, step: str) -> float:
        """Seconds left for the next wait, so no wait is ever handed a timeout of 0, which means forever.

        Raises:
            DriverError: when no time is left before the step starts.
        """
        left = self._end - time.monotonic()
        if left <= 0:
            raise DriverError(f"the timeout passed before {step}")
        return left

    def milliseconds_left(self, step: str) -> float:
        return self.seconds_left(step) * MILLISECONDS_PER_SECOND


def _logged_requests(payload: object) -> list[LoggedRequest]:
    entries = payload.get("requests") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        raise DriverError("the fake site request log has no list of requests")
    logged: list[LoggedRequest] = []
    for entry in entries:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("method"), str)
            or not isinstance(entry.get("path"), str)
        ):
            raise DriverError("the fake site request log holds an entry without a method and a path")
        logged.append(LoggedRequest(entry["method"], entry["path"]))
    return logged


async def fetch_request_log(
    fake_site_url: str, deadline: Deadline, *, transport: httpx.AsyncBaseTransport | None = None
) -> list[LoggedRequest]:
    timeout = min(FAKE_SITE_TIMEOUT_SECONDS, deadline.seconds_left("the fake site request log was read"))
    async with httpx.AsyncClient(base_url=fake_site_url, timeout=timeout, transport=transport) as client:
        try:
            response = await client.get(REQUEST_LOG_PATH)
            response.raise_for_status()
            payload: object = response.json()
        except (httpx.HTTPError, ValueError):
            raise DriverError(f"the fake site request log at {fake_site_url} could not be read") from None
    return _logged_requests(payload)


class Viewer:
    def __init__(self, page: Page, deadline: Deadline, region: Region | None = None) -> None:
        self._page = page
        self._deadline = deadline
        self._region = region

    async def connect(self, url: str, password: str | None) -> None:
        try:
            await self._page.goto(url, timeout=self._deadline.milliseconds_left("the noVNC page loaded"))
            if password:
                await self._enter_password(password)
            await self._page.wait_for_selector(
                CONNECTED_SELECTOR,
                state="attached",
                timeout=self._deadline.milliseconds_left("noVNC connected"),
            )
        except PlaywrightError:
            raise DriverError("noVNC did not report connected before the timeout") from None

    async def _enter_password(self, password: str) -> None:
        step = "the noVNC password was entered"
        await self._page.wait_for_selector(
            CREDENTIAL_INPUT_SELECTOR, state="visible", timeout=self._deadline.milliseconds_left(step)
        )
        await self._page.fill(
            CREDENTIAL_INPUT_SELECTOR, password, timeout=self._deadline.milliseconds_left(step)
        )
        await self._page.click(CREDENTIALS_BUTTON_SELECTOR, timeout=self._deadline.milliseconds_left(step))

    async def fit_to_canvas(self) -> None:
        while not self._deadline.expired():
            size = await self._page.evaluate(CANVAS_SIZE_SCRIPT, CANVAS_SELECTOR)
            if size is not None:
                await self._page.set_viewport_size(
                    {"width": int(size["width"]), "height": int(size["height"])}
                )
                return
            await asyncio.sleep(POLL_INTERVAL_SECONDS)
        raise DriverError("the noVNC screen never showed")

    async def frame(self) -> tuple[Frame, CanvasBox] | None:
        raw = await self._page.evaluate(READ_CANVAS_SCRIPT, CANVAS_SELECTOR)
        if raw is None:
            return None
        frame = Frame(raw["width"], raw["height"], base64.b64decode(raw["pixels"]))
        return frame, CanvasBox(raw["left"], raw["top"], raw["boxWidth"], raw["boxHeight"])

    async def wait_for_markers(self, colors: Sequence[Rgb]) -> tuple[list[Point], Frame, CanvasBox]:
        while not self._deadline.expired():
            captured = await self.frame()
            if captured is not None:
                frame, box = captured
                found = [find_marker(frame, color, region=self._region) for color in colors]
                if all(point is not None for point in found):
                    return [point for point in found if point is not None], frame, box
            await asyncio.sleep(POLL_INTERVAL_SECONDS)
        raise DriverError("the wall markers never appeared in the noVNC window")

    async def wait_for_frame(self, ready: Callable[[Frame], bool], failure: str) -> tuple[Frame, CanvasBox]:
        while not self._deadline.expired():
            captured = await self.frame()
            if captured is not None and ready(captured[0]):
                return captured
            await asyncio.sleep(POLL_INTERVAL_SECONDS)
        raise DriverError(failure)

    async def wait_until_cleared(self, markers: Sequence[Marker]) -> None:
        cleared_polls = 0
        while not self._deadline.expired():
            captured = await self.frame()
            if captured is not None:
                frame, _ = captured
                visible = any(
                    find_marker(frame, marker.color, region=marker_area(marker.center, self._region))
                    is not None
                    for marker in markers
                )
                cleared_polls = 0 if visible else cleared_polls + 1
                if cleared_polls >= CLEARED_POLLS:
                    return
            await asyncio.sleep(POLL_INTERVAL_SECONDS)
        raise DriverError("the wall was still shown when the timeout passed")

    async def click(self, point: Point, frame: Frame, box: CanvasBox) -> None:
        target = frame_to_page(point, frame, box)
        await self._page.mouse.click(target.x, target.y)

    async def drag(self, start: Point, end: Point, frame: Frame, box: CanvasBox) -> None:
        start_page = frame_to_page(start, frame, box)
        end_page = frame_to_page(end, frame, box)
        await self._page.mouse.move(start_page.x, start_page.y)
        await self._page.mouse.down()
        await self._page.mouse.move(end_page.x, end_page.y, steps=DRAG_STEPS)
        await self._page.mouse.up()

    async def type_text(self, text: str) -> None:
        await self._page.keyboard.type(text, delay=KEY_DELAY_MS)


async def solve_vendor_captcha(viewer: Viewer, layout: Layout, kind: str) -> list[Marker]:
    (widget_marker, _), _, _ = await viewer.wait_for_markers([layout.primary, layout.secondary])
    widget = element_origin(widget_marker, layout.side_marker_offset, layout.marker_size_px)
    frame, box = await viewer.wait_for_frame(
        lambda shown: widget_drawn(shown, widget, layout.widget_size),
        f"the {kind} widget was never drawn in the noVNC window",
    )
    if not widget_solved(frame, widget, layout.widget_size):
        await viewer.click(shifted(widget, layout.widget_click[kind]), frame, box)
        await viewer.wait_for_frame(
            lambda shown: widget_solved(shown, widget, layout.widget_size),
            f"the {kind} widget never showed its check mark after the click",
        )

    (button_marker,), frame, box = await viewer.wait_for_markers([layout.secondary])
    button = element_origin(button_marker, layout.side_marker_offset, layout.marker_size_px)
    await viewer.click(center_of(button, layout.button_size), frame, box)

    return [Marker(layout.primary, widget_marker), Marker(layout.secondary, button_marker)]


async def solve_slider_captcha(viewer: Viewer, layout: Layout) -> list[Marker]:
    (piece_marker, track_marker), frame, box = await viewer.wait_for_markers(
        [layout.primary, layout.secondary]
    )
    piece = element_origin(piece_marker, layout.piece_marker_offset, layout.marker_size_px)
    track = element_origin(track_marker, layout.side_marker_offset, layout.marker_size_px)
    gap_px = find_slider_gap(frame, track, layout.slider)
    if gap_px is None:
        raise DriverError("the slider gap did not show on the track")
    piece_size = Size(layout.slider.piece_size_px, layout.slider.piece_size_px)
    piece_center = center_of(piece, piece_size)

    await viewer.drag(piece_center, slider_drop_point(piece_center, piece, track, gap_px), frame, box)

    return [Marker(layout.secondary, track_marker)]


async def press_gate_button(viewer: Viewer, layout: Layout) -> list[Marker]:
    (button_marker,), frame, box = await viewer.wait_for_markers([layout.secondary])
    button = element_origin(button_marker, layout.side_marker_offset, layout.marker_size_px)

    await viewer.click(center_of(button, layout.button_size), frame, box)

    return [Marker(layout.secondary, button_marker)]


async def sign_in(viewer: Viewer, layout: Layout, credentials: Credentials) -> list[Marker]:
    colors = [layout.primary, layout.tertiary, layout.secondary]
    (username_marker, password_marker, button_marker), frame, box = await viewer.wait_for_markers(colors)
    for marker, text in ((username_marker, credentials.username), (password_marker, credentials.password)):
        field_origin = element_origin(marker, layout.side_marker_offset, layout.marker_size_px)
        await viewer.click(center_of(field_origin, layout.input_size), frame, box)
        await viewer.type_text(text)
        await asyncio.sleep(STEP_PAUSE_SECONDS)
    button = element_origin(button_marker, layout.side_marker_offset, layout.marker_size_px)

    await viewer.click(center_of(button, layout.button_size), frame, box)

    return [
        Marker(color, point)
        for color, point in zip(colors, (username_marker, password_marker, button_marker), strict=True)
    ]


async def perform_action(
    viewer: Viewer, layout: Layout, args: argparse.Namespace, credentials: Credentials | None
) -> list[Marker]:
    if args.action == CLICK_GATE_ACTION:
        return await press_gate_button(viewer, layout)
    if args.action == LOGIN_ACTION:
        if credentials is None:
            raise DriverError("the login action needs the fixture credentials")
        return await sign_in(viewer, layout, credentials)
    if args.kind == SLIDER_KIND:
        return await solve_slider_captcha(viewer, layout)
    return await solve_vendor_captcha(viewer, layout, args.kind)


async def _launch(playwright: Playwright) -> Browser:
    try:
        return await playwright.chromium.launch(headless=True)
    except PlaywrightError:
        raise DriverError(
            "Chromium did not start, install it with python -m playwright install chromium"
        ) from None


async def _drive(
    browser: Browser,
    args: argparse.Namespace,
    layout: Layout,
    credentials: Credentials | None,
    deadline: Deadline,
) -> str:
    viewer = Viewer(await browser.new_page(), deadline, args.window)
    await viewer.connect(viewer_url(args.vnc_url), os.environ.get(VNC_CREDENTIAL_ENV))
    await viewer.fit_to_canvas()
    expected = expected_requests(args)
    log_start = len(await fetch_request_log(args.fake_site_url, deadline))
    markers = await perform_action(viewer, layout, args, credentials)
    await viewer.wait_until_cleared(markers)
    entries = await fetch_request_log(args.fake_site_url, deadline)
    if not content_reached(entries[log_start:], expected):
        raise DriverError(
            f"the markers are gone but the fake site log shows no GET {expected.content_path} "
            f"after POST {expected.submit_path}"
        )
    return "the wall is gone"


async def capture_screen(viewer: Viewer, args: argparse.Namespace, deadline: Deadline) -> str:
    """Save the settled noVNC screen as args.out and compare it with args.compare_to when one is named.

    Raises:
        DriverError: when the screen never shows, cannot be saved, or differs from the other PNG.
    """
    reference = decode_png(args.compare_to.read_bytes()) if args.compare_to is not None else None
    await viewer.fit_to_canvas()
    await asyncio.sleep(min(args.settle, deadline.seconds_left("the screen settled")))
    captured = await viewer.frame()
    if captured is None:
        raise DriverError("the noVNC screen never showed")
    frame, _ = captured
    args.out.write_bytes(encode_png(frame))
    saved = f"saved the {frame.width}x{frame.height} screen to {args.out}"
    if reference is None:
        return saved
    difference = frame_difference(frame, reference, args.ignore, args.threshold)
    report = difference_report(difference, args.compare_to, args.threshold)
    if difference.size_differs or difference.box is not None:
        raise DriverError(f"{saved}, but {report}")
    return f"{saved}, {report}"


async def _screenshot(browser: Browser, args: argparse.Namespace, deadline: Deadline) -> str:
    viewer = Viewer(await browser.new_page(), deadline, args.window)
    await viewer.connect(viewer_url(args.vnc_url, view_only=True), os.environ.get(VNC_CREDENTIAL_ENV))
    return await capture_screen(viewer, args, deadline)


async def run(args: argparse.Namespace, layout: Layout, credentials: Credentials | None) -> str:
    deadline = Deadline(args.timeout)
    async with async_playwright() as playwright:
        browser = await _launch(playwright)
        try:
            if args.action == SCREENSHOT_ACTION:
                return await _screenshot(browser, args, deadline)
            return await _drive(browser, args, layout, credentials, deadline)
        except PlaywrightError:
            raise DriverError("the browser failed while driving the noVNC page") from None
        finally:
            await browser.close()


def positive_seconds(text: str) -> float:
    try:
        seconds = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of seconds") from None
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("the timeout must be more than 0 seconds")
    return seconds


def _rectangle(text: str, name: str) -> Region:
    fields = text.split(",")
    try:
        x, y, width, height = (int(value) for value in fields)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{text!r} is not {WINDOW_FIELDS} whole numbers x,y,width,height"
        ) from None
    if x < 0 or y < 0 or width <= 0 or height <= 0:
        raise argparse.ArgumentTypeError(
            f"the {name} needs x and y of 0 or more and a width and height above 0"
        )
    return Region(x, y, width, height)


def window_region(text: str) -> Region:
    return _rectangle(text, "window")


def ignored_box(text: str) -> Region:
    return _rectangle(text, "ignored box")


def channel_threshold(text: str) -> int:
    try:
        level = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number of colour levels") from None
    if not 0 <= level <= MAX_CHANNEL_LEVEL:
        raise argparse.ArgumentTypeError(f"the threshold must be from 0 to {MAX_CHANNEL_LEVEL}")
    return level


def build_parser(layout: Layout) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Drive an e2e fake site wall inside a NoVNC window.")
    parser.add_argument(
        "vnc_url", help="noVNC page address, for example http://127.0.0.1:7021/novnc/<host>/vnc.html"
    )
    parser.add_argument(
        "--timeout", type=positive_seconds, default=DEFAULT_TIMEOUT_SECONDS, help="seconds for the whole run"
    )
    parser.add_argument(
        "--fake-site-url",
        default=DEFAULT_FAKE_SITE_URL,
        help=f"where the fake site's {REQUEST_LOG_PATH} answers",
    )
    parser.add_argument(
        "--window",
        type=window_region,
        default=None,
        help="search only this x,y,width,height rectangle of the NoVNC display, the window of a 428 answer",
    )
    actions = parser.add_subparsers(dest="action", required=True)
    captcha = actions.add_parser(CLICK_CAPTCHA_ACTION, help="solve one of the fake site's captcha walls")
    captcha.add_argument("--kind", required=True, choices=[*layout.widget_click, SLIDER_KIND])
    gate = actions.add_parser(CLICK_GATE_ACTION, help="press the button of a fake site button wall")
    gate.add_argument(
        "--area", choices=list(GATE_AREAS), default=DEFAULT_GATE_AREA, help=f"{GATE_PATH} wall or a pass wall"
    )
    login = actions.add_parser(LOGIN_ACTION, help="sign in on one of the fake site login areas")
    login.add_argument("--fixture", required=True, type=Path, help="path of fake-site/fixtures/login.json")
    login.add_argument(
        "--area", choices=list(LOGIN_AREAS), default=DEFAULT_LOGIN_AREA, help="where the site keeps the login"
    )
    screenshot = actions.add_parser(SCREENSHOT_ACTION, help="save the noVNC screen as a PNG, view only")
    screenshot.add_argument("--out", required=True, type=Path, help="path of the PNG to write")
    screenshot.add_argument(
        "--settle",
        type=positive_seconds,
        default=DEFAULT_SETTLE_SECONDS,
        help="seconds to wait after noVNC connected before the screen is read",
    )
    screenshot.add_argument("--compare-to", type=Path, default=None, help="PNG the screen must match")
    screenshot.add_argument(
        "--ignore",
        type=ignored_box,
        action="append",
        default=[],
        help="x,y,width,height box left out of the comparison, such as the toolbar clock, repeatable",
    )
    screenshot.add_argument(
        "--threshold",
        type=channel_threshold,
        default=DEFAULT_CHANNEL_THRESHOLD,
        help="largest colour channel difference that still counts as the same pixel",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    layout = load_layout()
    args = build_parser(layout).parse_args(argv)
    try:
        credentials = load_credentials(args.fixture) if args.action == LOGIN_ACTION else None
    except (OSError, KeyError, ValueError) as error:
        sys.stderr.write(f"novnc_driver: could not read the login fixture ({type(error).__name__})\n")
        return EXIT_FAILURE
    try:
        outcome = asyncio.run(run(args, layout, credentials))
    except (DriverError, OSError) as error:
        sys.stderr.write(f"novnc_driver: {error}\n")
        return EXIT_FAILURE
    sys.stdout.write(f"novnc_driver: {outcome}\n")
    return EXIT_SUCCESS


if __name__ == "__main__":
    raise SystemExit(main())
