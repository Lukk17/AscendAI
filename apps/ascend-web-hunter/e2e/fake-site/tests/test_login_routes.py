import json

import httpx
import pytest
from conftest import FAKE_SITE, FAKE_SITE_DIR, issued_cookie
from starlette.testclient import TestClient

ACCOUNT = json.loads((FAKE_SITE_DIR / "fixtures" / "login.json").read_text(encoding="utf-8"))
LOGIN_PATH = "/app/login"
FEED_PATH = "/app/feed"


def _rgb(color: list[int]) -> str:
    red, green, blue = color
    return f"rgb({red},{green},{blue})"


def _sign_in(client: TestClient, **overrides: str) -> httpx.Response:
    fields = {"username": ACCOUNT["username"], "password": ACCOUNT["password"], "next": FEED_PATH}
    fields.update(overrides)
    return client.post(LOGIN_PATH, data=fields)


def test_feed_without_a_session_redirects_to_the_login_page(client: TestClient) -> None:
    # when
    response = client.get(FEED_PATH)

    # then
    assert response.status_code == 302
    assert response.headers["location"] == "/app/login?next=/app/feed"


def test_login_page_holds_the_form_and_its_three_markers(client: TestClient) -> None:
    # when
    response = client.get(LOGIN_PATH, params={"next": FEED_PATH})

    # then
    html = response.text
    assert response.status_code == 200
    assert "<title>Sign in</title>" in html
    assert 'name="username" type="text"' in html
    assert 'name="password" type="password"' in html
    assert '<input type="hidden" name="next" value="/app/feed">' in html
    for color in (FAKE_SITE.PRIMARY_COLOR, FAKE_SITE.TERTIARY_COLOR, FAKE_SITE.SECONDARY_COLOR):
        assert html.count(_rgb(color)) == 1


@pytest.mark.parametrize("params", [{}, {"next": ""}], ids=["absent", "empty"])
def test_login_page_without_a_return_address_returns_to_the_feed(
    client: TestClient, params: dict[str, str]
) -> None:
    # when
    html = client.get(LOGIN_PATH, params=params).text

    # then
    assert '<input type="hidden" name="next" value="/app/feed">' in html


def test_login_page_escapes_the_return_address(client: TestClient) -> None:
    # when
    html = client.get(LOGIN_PATH, params={"next": '/app/feed"><script>'}).text

    # then
    assert "<script>" not in html
    assert 'value="/app/feed&quot;&gt;&lt;script&gt;"' in html


def test_right_credentials_issue_the_session_and_redirect_to_next(client: TestClient) -> None:
    # when
    response = _sign_in(client)

    # then
    assert response.status_code == 303
    assert response.headers["location"] == FEED_PATH
    cookie = issued_cookie(response, "e2e_session")
    assert cookie.value
    assert cookie["path"] == "/"
    assert cookie["httponly"] is True


def test_feed_with_the_session_is_the_feed_page(client: TestClient) -> None:
    # given
    _sign_in(client)

    # when
    response = client.get(FEED_PATH)

    # then
    assert response.status_code == 200
    assert FAKE_SITE.FEED_CANARY in response.text


def test_empty_next_returns_to_the_feed(client: TestClient) -> None:
    # when
    response = _sign_in(client, next="")

    # then
    assert response.status_code == 303
    assert response.headers["location"] == FEED_PATH


def test_same_site_next_is_followed(client: TestClient) -> None:
    # when
    response = _sign_in(client, next="/article?from=login")

    # then
    assert response.status_code == 303
    assert response.headers["location"] == "/article?from=login"


@pytest.mark.parametrize(
    "overrides",
    [{"password": "wrong-password"}, {"username": "someone-else"}, {"password": ""}],
    ids=["wrong-password", "wrong-user", "empty-password"],
)
def test_wrong_credentials_answer_401_with_the_error_line_and_no_session(
    client: TestClient, overrides: dict[str, str]
) -> None:
    # when
    response = _sign_in(client, **overrides)

    # then
    assert response.status_code == 401
    assert FAKE_SITE.LOGIN_ERROR_LINE in response.text
    assert "set-cookie" not in response.headers
    assert ACCOUNT["password"] not in response.text


def test_missing_fields_answer_401(client: TestClient) -> None:
    # when
    response = client.post(LOGIN_PATH, data={})

    # then
    assert response.status_code == 401
    assert "set-cookie" not in response.headers


@pytest.mark.parametrize(
    "next_path",
    [
        "https://evil.example/feed",
        "//evil.example/feed",
        "/\\evil.example/feed",
        "javascript:alert(1)",
        "app/feed",
        "/app\nfeed",
    ],
)
def test_next_outside_this_site_is_refused_with_no_session(client: TestClient, next_path: str) -> None:
    # when
    response = _sign_in(client, next=next_path)

    # then
    assert response.status_code == 400
    assert "set-cookie" not in response.headers


def test_forged_session_cookie_still_redirects_to_login(client: TestClient) -> None:
    # given
    client.cookies.set("e2e_session", "never-issued")

    # when
    response = client.get(FEED_PATH)

    # then
    assert response.status_code == 302


def test_revoke_ends_every_session(client: TestClient) -> None:
    # given
    _sign_in(client)

    # when
    revoked = client.post("/__revoke")

    # then
    assert revoked.json() == {"revoked": True}
    assert client.get(FEED_PATH).status_code == 302


def test_reset_ends_every_session(client: TestClient) -> None:
    # given
    _sign_in(client)

    # when
    client.post("/__reset")

    # then
    assert client.get(FEED_PATH).status_code == 302


def test_login_requests_are_logged(client: TestClient) -> None:
    # given
    client.get(FEED_PATH)
    client.get(LOGIN_PATH)
    _sign_in(client)

    # when
    entries = client.get("/__requests").json()["requests"]

    # then
    assert [(entry["method"], entry["path"]) for entry in entries] == [
        ("GET", FEED_PATH),
        ("GET", LOGIN_PATH),
        ("POST", LOGIN_PATH),
    ]
