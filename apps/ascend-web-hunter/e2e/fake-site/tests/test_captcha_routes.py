from types import ModuleType
from urllib.parse import parse_qs

import httpx
import pytest
from conftest import FAKE_SITE, SiteverifyStub, issued_cookie, render_slider, slider_fields
from starlette.testclient import TestClient

VENDOR_KINDS = sorted(FAKE_SITE.VENDOR_CAPTCHAS)
ALL_KINDS = sorted(FAKE_SITE.CAPTCHA_KINDS)
WIDGET_RESPONSE = "issued-by-the-widget"


def _rgb(color: list[int]) -> str:
    red, green, blue = color
    return f"rgb({red},{green},{blue})"


def _verify(client: TestClient, kind: str, fields: dict[str, str]) -> httpx.Response:
    return client.post(f"/captcha/{kind}/verify", data=fields)


def _pass_vendor(client: TestClient, kind: str) -> httpx.Response:
    field_name = FAKE_SITE.VENDOR_CAPTCHAS[kind].response_field
    return _verify(client, kind, {field_name: WIDGET_RESPONSE})


@pytest.mark.parametrize("kind", ALL_KINDS)
def test_wall_answers_403_without_a_pass(client: TestClient, kind: str) -> None:
    # when
    response = client.get(f"/captcha/{kind}/")

    # then
    assert response.status_code == 403
    assert f'action="/captcha/{kind}/verify"' in response.text


@pytest.mark.parametrize("kind", VENDOR_KINDS)
def test_vendor_wall_loads_the_vendor_widget_with_the_test_site_key(client: TestClient, kind: str) -> None:
    # given
    vendor = FAKE_SITE.VENDOR_CAPTCHAS[kind]

    # when
    html = client.get(f"/captcha/{kind}/").text

    # then
    assert f'<script src="{vendor.script_url}"' in html
    assert f'<div class="{vendor.widget_class}" data-sitekey="{vendor.site_key}"' in html
    assert '<button type="submit"' in html


@pytest.mark.parametrize("kind", VENDOR_KINDS)
def test_vendor_widget_container_has_the_fixed_layout_size(client: TestClient, kind: str) -> None:
    # given
    vendor = FAKE_SITE.VENDOR_CAPTCHAS[kind]
    width = FAKE_SITE.LAYOUT["widget_size_px"]["width"]
    height = FAKE_SITE.LAYOUT["widget_size_px"]["height"]

    # when
    html = client.get(f"/captcha/{kind}/").text

    # then
    assert (
        f'<div class="{vendor.widget_class}" data-sitekey="{vendor.site_key}" '
        f'style="display:block;box-sizing:border-box;width:{width}px;height:{height}px;margin:0;padding:0">'
    ) in html


@pytest.mark.parametrize("kind", VENDOR_KINDS)
def test_vendor_wall_draws_one_marker_at_the_widget_and_one_at_the_button(
    client: TestClient, kind: str
) -> None:
    # when
    html = client.get(f"/captcha/{kind}/").text

    # then
    assert html.count(_rgb(FAKE_SITE.PRIMARY_COLOR)) == 1
    assert html.count(_rgb(FAKE_SITE.SECONDARY_COLOR)) == 1
    assert f"width:{FAKE_SITE.MARKER_SIZE_PX}px;height:{FAKE_SITE.MARKER_SIZE_PX}px" in html


def test_slider_wall_draws_a_marker_at_the_piece_and_one_at_the_track(client: TestClient) -> None:
    # when
    html = client.get("/captcha/slider/").text

    # then
    assert html.count(_rgb(FAKE_SITE.PRIMARY_COLOR)) == 1
    assert html.count(_rgb(FAKE_SITE.SECONDARY_COLOR)) == 1
    assert 'id="slider-piece"' in html
    assert f'name="{FAKE_SITE.SLIDER_OFFSET_FIELD}"' in html


def test_slider_wall_paints_the_track_gap_and_piece_in_the_layout_colours(client: TestClient) -> None:
    # given
    slider = FAKE_SITE.LAYOUT["slider"]

    # when
    html = client.get("/captcha/slider/").text

    # then
    assert f'height:{FAKE_SITE.SLIDER_PIECE_PX}px;background:{_rgb(slider["track_color"])}"' in html
    assert f'background:{_rgb(slider["gap_color"])}"></div>' in html
    assert f"background:{_rgb(slider['piece_color'])};cursor:grab" in html


@pytest.mark.parametrize("kind", VENDOR_KINDS)
def test_accepted_token_issues_the_pass_cookie_and_redirects_to_the_page(
    client: TestClient, kind: str
) -> None:
    # when
    response = _pass_vendor(client, kind)

    # then
    assert response.status_code == 303
    assert response.headers["location"] == f"/captcha/{kind}/"
    cookie = issued_cookie(response, f"e2e_captcha_{kind}")
    assert cookie.value
    assert cookie["path"] == f"/captcha/{kind}/"
    assert cookie["httponly"] is True


@pytest.mark.parametrize("kind", VENDOR_KINDS)
def test_verify_posts_the_test_secret_and_the_token_to_the_vendor(
    client: TestClient, siteverify: SiteverifyStub, kind: str
) -> None:
    # given
    vendor = FAKE_SITE.VENDOR_CAPTCHAS[kind]

    # when
    _pass_vendor(client, kind)

    # then
    assert len(siteverify.requests) == 1
    sent = siteverify.requests[0]
    assert sent.method == "POST"
    assert str(sent.url) == vendor.siteverify_url
    expected = {"secret": [vendor.siteverify_key], "response": [WIDGET_RESPONSE]}
    assert parse_qs(sent.content.decode()) == expected


@pytest.mark.parametrize("kind", ALL_KINDS)
def test_page_with_a_valid_pass_is_the_content_page(client: TestClient, kind: str) -> None:
    # given
    if kind == FAKE_SITE.SLIDER_KIND:
        render = render_slider(client)
        _verify(client, kind, slider_fields(render, render.gap))
    else:
        _pass_vendor(client, kind)

    # when
    response = client.get(f"/captcha/{kind}/")

    # then
    assert response.status_code == 200
    assert FAKE_SITE.CAPTCHA_CANARIES[kind] in response.text
    assert "captcha" not in response.text.casefold()
    assert "<script" not in response.text
    assert "<form" not in response.text


@pytest.mark.parametrize("kind", VENDOR_KINDS)
def test_missing_token_redirects_to_the_wall_without_a_cookie_or_a_vendor_call(
    client: TestClient, siteverify: SiteverifyStub, kind: str
) -> None:
    # when
    response = _verify(client, kind, {})

    # then
    assert response.status_code == 303
    assert response.headers["location"] == f"/captcha/{kind}/"
    assert "set-cookie" not in response.headers
    assert siteverify.requests == []


@pytest.mark.parametrize(
    "stub",
    [
        SiteverifyStub(answer={"success": False}),
        SiteverifyStub(answer={"success": "true"}),
        SiteverifyStub(status_code=500),
        SiteverifyStub(failure=httpx.ConnectError("vendor unreachable")),
        SiteverifyStub(failure=httpx.ReadTimeout("vendor too slow")),
    ],
    ids=["rejected", "not-a-boolean", "server-error", "unreachable", "read-timeout"],
)
def test_token_the_vendor_does_not_accept_issues_no_cookie(
    client: TestClient, fake_site: ModuleType, stub: SiteverifyStub
) -> None:
    # given
    fake_site.app.state.siteverify_transport = httpx.MockTransport(stub.handle)

    # when
    response = _pass_vendor(client, "hcaptcha")

    # then
    assert response.status_code == 303
    assert "set-cookie" not in response.headers
    assert client.get("/captcha/hcaptcha/").status_code == 403


def test_vendor_answer_that_is_not_json_issues_no_cookie(client: TestClient, fake_site: ModuleType) -> None:
    # given
    fake_site.app.state.siteverify_transport = httpx.MockTransport(
        lambda _request: httpx.Response(200, text="ok")
    )

    # when
    response = _pass_vendor(client, "recaptcha")

    # then
    assert "set-cookie" not in response.headers


def test_forged_pass_cookie_still_meets_the_wall(client: TestClient) -> None:
    # given
    client.cookies.set("e2e_captcha_hcaptcha", "never-issued", path="/captcha/hcaptcha/")

    # when
    response = client.get("/captcha/hcaptcha/")

    # then
    assert response.status_code == 403


def test_pass_of_one_kind_does_not_open_another_kind(client: TestClient) -> None:
    # given
    token = _pass_vendor(client, "hcaptcha").cookies["e2e_captcha_hcaptcha"]
    client.cookies.set("e2e_captcha_turnstile", token, path="/captcha/turnstile/")

    # when
    response = client.get("/captcha/turnstile/")

    # then
    assert response.status_code == 403


def test_unknown_kind_answers_404(client: TestClient) -> None:
    # when
    page = client.get("/captcha/geetest/")
    verify = client.post("/captcha/geetest/verify", data={"x": "1"})

    # then
    assert page.status_code == 404
    assert verify.status_code == 404


@pytest.mark.parametrize(
    "shift",
    [-FAKE_SITE.SLIDER_TOLERANCE_PX, 0, FAKE_SITE.SLIDER_TOLERANCE_PX],
    ids=["left", "exact", "right"],
)
def test_slider_drop_inside_the_tolerance_passes(client: TestClient, shift: int) -> None:
    # given
    render = render_slider(client)

    # when
    response = _verify(client, "slider", slider_fields(render, render.gap + shift))

    # then
    assert response.status_code == 303
    cookie = issued_cookie(response, "e2e_captcha_slider")
    assert cookie["path"] == "/captcha/slider/"


@pytest.mark.parametrize(
    "shift",
    [-FAKE_SITE.SLIDER_TOLERANCE_PX - 1, FAKE_SITE.SLIDER_TOLERANCE_PX + 1],
    ids=["left", "right"],
)
def test_slider_drop_one_pixel_past_the_tolerance_issues_no_cookie(client: TestClient, shift: int) -> None:
    # given
    render = render_slider(client)

    # when
    response = _verify(client, "slider", slider_fields(render, render.gap + shift))

    # then
    assert response.status_code == 303
    assert response.headers["location"] == "/captcha/slider/"
    assert "set-cookie" not in response.headers


@pytest.mark.parametrize("dropped", ["not-a-number", "missing"])
def test_slider_drop_that_is_no_offset_issues_no_cookie(client: TestClient, dropped: str) -> None:
    # given
    render = render_slider(client)
    fields = {FAKE_SITE.SLIDER_RENDER_FIELD: render.render_id}
    if dropped == "not-a-number":
        fields[FAKE_SITE.SLIDER_OFFSET_FIELD] = "left"

    # when
    response = _verify(client, "slider", fields)

    # then
    assert response.status_code == 303
    assert "set-cookie" not in response.headers


@pytest.mark.parametrize("render_id", ["never-rendered", ""], ids=["unknown", "empty"])
def test_slider_verify_with_a_render_id_the_site_never_issued_issues_no_cookie(
    client: TestClient, render_id: str
) -> None:
    # given
    gap = render_slider(client).gap

    # when
    response = _verify(
        client,
        "slider",
        {FAKE_SITE.SLIDER_RENDER_FIELD: render_id, FAKE_SITE.SLIDER_OFFSET_FIELD: str(gap)},
    )

    # then
    assert "set-cookie" not in response.headers


def test_slider_verify_before_any_render_issues_no_cookie(client: TestClient) -> None:
    # when
    response = _verify(client, "slider", {FAKE_SITE.SLIDER_OFFSET_FIELD: "100"})

    # then
    assert "set-cookie" not in response.headers


def test_slider_render_is_spent_by_one_verify(client: TestClient) -> None:
    # given
    render = render_slider(client)
    _verify(client, "slider", slider_fields(render, 0))

    # when
    replay = _verify(client, "slider", slider_fields(render, render.gap))

    # then
    assert "set-cookie" not in replay.headers


def test_each_slider_render_keeps_its_own_gap(client: TestClient) -> None:
    # given
    first = render_slider(client)
    render_slider(client)
    client.head("/captcha/slider/")

    # when
    response = _verify(client, "slider", slider_fields(first, first.gap))

    # then
    assert issued_cookie(response, "e2e_captcha_slider").value


def test_oldest_slider_render_is_forgotten_past_the_kept_count(client: TestClient) -> None:
    # given
    oldest = render_slider(client)
    for _ in range(FAKE_SITE.SLIDER_RENDERS_MAX):
        render_slider(client)

    # when
    response = _verify(client, "slider", slider_fields(oldest, oldest.gap))

    # then
    assert "set-cookie" not in response.headers


def test_slider_gap_lies_inside_the_track(client: TestClient) -> None:
    # when
    gap = render_slider(client).gap

    # then
    assert FAKE_SITE.SLIDER_GAP_MIN_PX <= gap <= FAKE_SITE.SLIDER_GAP_MAX_PX


def test_slider_gap_is_no_control_path(client: TestClient) -> None:
    # given
    render_slider(client)

    # when
    response = client.get("/__slider")

    # then
    assert response.status_code == 404
    assert response.text == "not found"


def test_reset_clears_captcha_passes_and_the_slider_renders(client: TestClient) -> None:
    # given
    _pass_vendor(client, "turnstile")
    render = render_slider(client)

    # when
    reset = client.post("/__reset")

    # then
    assert reset.json() == {"reset": True}
    assert "set-cookie" not in _verify(client, "slider", slider_fields(render, render.gap)).headers
    assert client.get("/captcha/turnstile/").status_code == 403


def test_captcha_requests_are_logged_and_control_paths_are_not(client: TestClient) -> None:
    # given
    client.get("/captcha/slider/")
    client.post("/__revoke")

    # when
    paths = [entry["path"] for entry in client.get("/__requests").json()["requests"]]

    # then
    assert paths == ["/captcha/slider/"]
