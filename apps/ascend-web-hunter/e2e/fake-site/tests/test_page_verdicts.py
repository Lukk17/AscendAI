import httpx
import pytest
from conftest import FAKE_SITE, render_slider, slider_fields
from starlette.testclient import TestClient

from src.reader.cloudflare.challenge_detector import ChallengeDetector, has_password_input
from src.reader.cloudflare.challenge_signals import ChallengeVerdict, assess

SITE = "http://testserver"
VENDOR_KINDS = sorted(FAKE_SITE.VENDOR_CAPTCHAS)
ALL_KINDS = sorted(FAKE_SITE.CAPTCHA_KINDS)


def _verdict(response: httpx.Response) -> ChallengeVerdict:
    return assess(response.status_code, response.text, dict(response.headers), record_metrics=False)


def _open_with_a_pass(client: TestClient, kind: str) -> None:
    if kind == FAKE_SITE.SLIDER_KIND:
        render = render_slider(client)
        client.post(f"/captcha/{kind}/verify", data=slider_fields(render, render.gap))
        return
    field_name = FAKE_SITE.VENDOR_CAPTCHAS[kind].response_field
    client.post(f"/captcha/{kind}/verify", data={field_name: "issued-by-the-widget"})


@pytest.mark.parametrize("kind", ALL_KINDS)
def test_captcha_wall_scores_a_captcha_wall(client: TestClient, kind: str) -> None:
    # when
    verdict = _verdict(client.get(f"/captcha/{kind}/"))

    # then
    assert verdict.wall, f"{kind} wall scored {verdict.score}"
    assert verdict.intervention_type == "captcha"
    assert not verdict.accepted


@pytest.mark.parametrize("kind", VENDOR_KINDS)
def test_vendor_wall_names_its_vendor(client: TestClient, kind: str) -> None:
    # when
    verdict = _verdict(client.get(f"/captcha/{kind}/"))

    # then
    assert verdict.vendor == {"turnstile": "cloudflare"}.get(kind, kind)


@pytest.mark.parametrize("kind", ALL_KINDS)
def test_captcha_content_page_is_accepted(client: TestClient, kind: str) -> None:
    # given
    _open_with_a_pass(client, kind)

    # when
    verdict = _verdict(client.get(f"/captcha/{kind}/"))

    # then
    assert verdict.accepted, f"{kind} content scored {verdict.score}"
    assert verdict.vendor is None


def test_login_page_read_directly_is_a_login_wall(client: TestClient) -> None:
    # given
    response = client.get("/app/login")
    address = f"{SITE}/app/login"

    # when
    login = ChallengeDetector.login_wall_verdict(
        _verdict(response), response.text, requested_url=address, final_url=address
    )

    # then
    assert login is not None
    assert login.intervention_type == "login"
    assert has_password_input(response.text)


def test_feed_read_that_lands_on_the_login_page_is_a_login_landing(client: TestClient) -> None:
    # given
    location = client.get("/app/feed").headers["location"]
    response = client.get(location)

    # when
    login = ChallengeDetector.login_wall_verdict(
        _verdict(response), response.text, requested_url=f"{SITE}/app/feed", final_url=f"{SITE}{location}"
    )

    # then
    assert login is not None
    assert login.intervention_type == "login"
    assert login.login_landing


def test_refused_login_page_is_still_a_login_wall(client: TestClient) -> None:
    # given
    response = client.post("/app/login", data={"username": "e2e-user", "password": "wrong-password"})
    address = f"{SITE}/app/login"

    # when
    login = ChallengeDetector.login_wall_verdict(
        _verdict(response), response.text, requested_url=address, final_url=address
    )

    # then
    assert login is not None
    assert login.intervention_type == "login"


def test_feed_page_is_accepted_and_is_no_login_page(client: TestClient) -> None:
    # given
    client.post(
        "/app/login",
        data={
            "username": FAKE_SITE.LOGIN_ACCOUNT["username"],
            "password": FAKE_SITE.LOGIN_ACCOUNT["password"],
        },
    )

    # when
    response = client.get("/app/feed")
    verdict = _verdict(response)

    # then
    assert verdict.accepted, f"feed scored {verdict.score}"
    assert not ChallengeDetector.is_login_required(response.text)
    assert not has_password_input(response.text)
    address = f"{SITE}/app/feed"
    assert (
        ChallengeDetector.login_wall_verdict(verdict, response.text, requested_url=address, final_url=address)
        is None
    )


def test_gate_wall_with_its_button_marker_is_still_a_wall(client: TestClient) -> None:
    # when
    response = client.get(FAKE_SITE.GATE_PATH)

    # then
    assert _verdict(response).wall
    red, green, blue = FAKE_SITE.SECONDARY_COLOR
    assert response.text.count(f"rgb({red},{green},{blue})") == 1
