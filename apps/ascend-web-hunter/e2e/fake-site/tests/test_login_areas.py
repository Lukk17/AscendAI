import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from conftest import FAKE_SITE, FAKE_SITE_DIR, FakeClock, issued_cookie
from starlette.testclient import TestClient

ACCOUNT = json.loads((FAKE_SITE_DIR / "fixtures" / "login.json").read_text(encoding="utf-8"))
SCRIPT_AREAS = {area.name: area for area in FAKE_SITE.SCRIPT_LOGIN_AREAS}
API_AREAS = sorted(name for name, area in SCRIPT_AREAS.items() if area.page_from_api)
WALLS = {wall.area: wall for wall in FAKE_SITE.PASS_WALLS}
SSO_SITE = f"http://{FAKE_SITE.SSO_SITE_HOST}:7031"
SSO_AUTH = f"http://{FAKE_SITE.SSO_AUTH_HOST}:7031"
SSO_FEED = f"{SSO_SITE}/sso/feed"
SOLVING_AGENT = "Mozilla/5.0 (X11; Linux x86_64) e2e-solving-browser"
OTHER_AGENT = "Mozilla/5.0 (Windows NT 10.0) e2e-other-browser"


def _rgb(color: list[int]) -> str:
    red, green, blue = color
    return f"rgb({red},{green},{blue})"


def _credentials(**overrides: str) -> dict[str, str]:
    fields = {"username": ACCOUNT["username"], "password": ACCOUNT["password"]}
    fields.update(overrides)
    return fields


def _api_token(client: TestClient, area: str) -> str:
    response = client.post(SCRIPT_AREAS[area].api_login_path, data=_credentials())
    token: str = response.json()["token"]
    return token


def _with_cookie(name: str, value: str) -> dict[str, str]:
    return {"cookie": f"{name}={value}"}


def _sso_sign_in(client: TestClient, overrides: dict[str, str] | None = None) -> httpx.Response:
    fields = _credentials(next=SSO_FEED)
    fields.update(overrides or {})
    return client.post(f"{SSO_AUTH}/sso/login", data=fields)


def _short_sign_in(client: TestClient) -> httpx.Response:
    return client.post("/short/login", data=_credentials(next="/short/feed"))


def _open_wall(client: TestClient, area: str, user_agent: str = SOLVING_AGENT) -> str:
    response = client.post(WALLS[area].verify_path, headers={"user-agent": user_agent})
    return issued_cookie(response, WALLS[area].cookie).value


@pytest.mark.parametrize("area", sorted(SCRIPT_AREAS))
def test_script_login_page_holds_the_form_its_markers_and_the_keeping_script(
    client: TestClient, area: str
) -> None:
    # given
    login_area = SCRIPT_AREAS[area]

    # when
    response = client.get(login_area.login_path, params={"next": login_area.feed_path})

    # then
    html = response.text
    assert response.status_code == 200
    assert f'action="{login_area.api_login_path}"' in html
    assert f'<input type="hidden" name="next" value="{login_area.feed_path}">' in html
    assert "store.keep(token)" in html
    assert "event.preventDefault()" in html
    for color in (FAKE_SITE.PRIMARY_COLOR, FAKE_SITE.TERTIARY_COLOR, FAKE_SITE.SECONDARY_COLOR):
        assert html.count(_rgb(color)) == 1


@pytest.mark.parametrize("area", sorted(SCRIPT_AREAS))
@pytest.mark.parametrize("next_path", ["https://evil.example/feed", "//evil.example/feed", ""])
def test_script_login_page_replaces_a_foreign_or_empty_return_address_with_its_feed(
    client: TestClient, area: str, next_path: str
) -> None:
    # when
    html = client.get(SCRIPT_AREAS[area].login_path, params={"next": next_path}).text

    # then
    assert f'<input type="hidden" name="next" value="{SCRIPT_AREAS[area].feed_path}">' in html


def test_js_cookie_login_page_keeps_the_token_in_a_script_cookie(client: TestClient) -> None:
    # when
    html = client.get(SCRIPT_AREAS["js-cookie"].login_path).text

    # then
    assert 'document.cookie = "e2e_js_session=" + token + "; path=/"' in html


def test_local_storage_login_page_keeps_the_token_in_local_storage(client: TestClient) -> None:
    # when
    html = client.get(SCRIPT_AREAS["local-storage"].login_path).text

    # then
    assert 'localStorage.setItem("e2e_ls_token", token)' in html


def test_indexeddb_login_page_keeps_the_token_where_firebase_keeps_it(client: TestClient) -> None:
    # when
    html = client.get(SCRIPT_AREAS["indexeddb"].login_path).text

    # then
    assert 'indexedDB.open("firebaseLocalStorageDb", 1)' in html
    assert 'createObjectStore("firebaseLocalStorage", { keyPath: "fbase_key" })' in html
    assert '"firebase:authUser:e2e-fake-api-key:[DEFAULT]"' in html
    assert "localStorage" not in html
    assert "document.cookie" not in html


@pytest.mark.parametrize("area", sorted(SCRIPT_AREAS))
def test_api_login_with_right_credentials_answers_a_token_and_sets_no_cookie(
    client: TestClient, area: str
) -> None:
    # when
    response = client.post(SCRIPT_AREAS[area].api_login_path, data=_credentials())

    # then
    assert response.status_code == 200
    assert response.json()["token"]
    assert "set-cookie" not in response.headers


@pytest.mark.parametrize("area", sorted(SCRIPT_AREAS))
@pytest.mark.parametrize("overrides", [{"password": "wrong-password"}, {"username": "someone-else"}])
def test_api_login_with_wrong_credentials_answers_401_and_no_token(
    client: TestClient, area: str, overrides: dict[str, str]
) -> None:
    # when
    response = client.post(SCRIPT_AREAS[area].api_login_path, data=_credentials(**overrides))

    # then
    assert response.status_code == 401
    assert response.json() == {"error": FAKE_SITE.LOGIN_ERROR_LINE}
    assert "set-cookie" not in response.headers


def test_js_cookie_feed_without_the_cookie_redirects_to_its_login_page(client: TestClient) -> None:
    # when
    response = client.get("/app-js/feed")

    # then
    assert response.status_code == 302
    assert response.headers["location"] == "/app-js/login?next=/app-js/feed"


def test_js_cookie_feed_with_the_issued_token_as_cookie_is_the_feed(client: TestClient) -> None:
    # given
    token = _api_token(client, "js-cookie")

    # when
    response = client.get("/app-js/feed", headers=_with_cookie("e2e_js_session", token))

    # then
    assert response.status_code == 200
    assert FAKE_SITE.AREA_CANARIES["js-cookie"] in response.text


def test_js_cookie_feed_with_a_forged_cookie_redirects_to_login(client: TestClient) -> None:
    # when
    response = client.get("/app-js/feed", headers=_with_cookie("e2e_js_session", "never-issued"))

    # then
    assert response.status_code == 302


@pytest.mark.parametrize("area", API_AREAS)
def test_shell_feed_holds_no_canary_and_sends_a_tokenless_reader_to_login(
    client: TestClient, area: str
) -> None:
    # given
    login_area = SCRIPT_AREAS[area]

    # when
    response = client.get(login_area.feed_path)

    # then
    assert response.status_code == 200
    assert FAKE_SITE.AREA_CANARIES[area] not in response.text
    assert f'location.replace("{login_area.login_path}?next={login_area.feed_path}")' in response.text
    assert f'fetch("{login_area.api_feed_path}", {{ headers: {{ Authorization: "Bearer " + token }} }})' in (
        response.text
    )


@pytest.mark.parametrize("area", API_AREAS)
def test_api_feed_with_the_bearer_token_answers_the_journal(client: TestClient, area: str) -> None:
    # given
    token = _api_token(client, area)

    # when
    response = client.get(SCRIPT_AREAS[area].api_feed_path, headers={"authorization": f"Bearer {token}"})

    # then
    assert response.status_code == 200
    assert response.json()["title"] == FAKE_SITE.FEED_TITLE
    assert FAKE_SITE.AREA_CANARIES[area] in response.json()["article"]


@pytest.mark.parametrize("area", API_AREAS)
@pytest.mark.parametrize(
    "headers",
    [{}, {"authorization": "Bearer never-issued"}, {"authorization": "Basic e2e"}],
    ids=["none", "forged", "other-scheme"],
)
def test_api_feed_without_a_valid_bearer_token_answers_401(
    client: TestClient, area: str, headers: dict[str, str]
) -> None:
    # when
    response = client.get(SCRIPT_AREAS[area].api_feed_path, headers=headers)

    # then
    assert response.status_code == 401
    assert FAKE_SITE.AREA_CANARIES[area] not in response.text


def test_token_of_one_area_does_not_open_another(client: TestClient) -> None:
    # given
    token = _api_token(client, "local-storage")

    # when
    response = client.get("/app-idb/api/feed", headers={"authorization": f"Bearer {token}"})

    # then
    assert response.status_code == 401


def test_sub_domain_feed_without_the_cookie_redirects_to_the_auth_host(client: TestClient) -> None:
    # when
    response = client.get(SSO_FEED)

    # then
    assert response.status_code == 302
    location = urlsplit(response.headers["location"])
    assert (location.scheme, location.netloc, location.path) == (
        "http",
        f"{FAKE_SITE.SSO_AUTH_HOST}:7031",
        "/sso/login",
    )
    assert parse_qs(location.query) == {"next": [SSO_FEED]}


@pytest.mark.parametrize(
    ("method", "address"),
    [
        ("GET", "http://e2e-fake-site:7031/sso/feed"),
        ("GET", f"{SSO_AUTH}/sso/feed"),
        ("GET", f"{SSO_SITE}/sso/login"),
        ("POST", f"{SSO_SITE}/sso/login"),
    ],
)
def test_sub_domain_pages_answer_only_on_their_own_host(
    client: TestClient, method: str, address: str
) -> None:
    # when
    response = client.request(method, address, data=_credentials(next=SSO_FEED) if method == "POST" else None)

    # then
    assert response.status_code == 404
    assert "set-cookie" not in response.headers


def test_sub_domain_login_page_returns_to_the_asked_feed(client: TestClient) -> None:
    # when
    html = client.get(f"{SSO_AUTH}/sso/login", params={"next": SSO_FEED}).text

    # then
    assert f'<input type="hidden" name="next" value="{SSO_FEED}">' in html
    assert 'action="/sso/login"' in html


def test_sub_domain_login_page_replaces_a_foreign_return_address(client: TestClient) -> None:
    # when
    html = client.get(f"{SSO_AUTH}/sso/login", params={"next": "https://evil.example/sso/feed"}).text

    # then
    assert f'<input type="hidden" name="next" value="{SSO_FEED}">' in html


def test_sub_domain_login_sets_a_cookie_for_the_whole_site_and_returns_to_next(client: TestClient) -> None:
    # when
    response = _sso_sign_in(client)

    # then
    assert response.status_code == 303
    assert response.headers["location"] == SSO_FEED
    cookie = issued_cookie(response, "e2e_sso_session")
    assert cookie["domain"] == FAKE_SITE.SSO_BASE_DOMAIN
    assert cookie["path"] == "/"
    assert cookie["httponly"] is True


def test_sub_domain_feed_with_the_site_cookie_is_the_feed(client: TestClient) -> None:
    # given
    token = issued_cookie(_sso_sign_in(client), "e2e_sso_session").value

    # when
    response = client.get(SSO_FEED, headers=_with_cookie("e2e_sso_session", token))

    # then
    assert response.status_code == 200
    assert FAKE_SITE.AREA_CANARIES["sub-domain"] in response.text


def test_sub_domain_login_with_wrong_credentials_answers_401(client: TestClient) -> None:
    # when
    response = _sso_sign_in(client, {"password": "wrong-password"})

    # then
    assert response.status_code == 401
    assert FAKE_SITE.LOGIN_ERROR_LINE in response.text
    assert "set-cookie" not in response.headers


@pytest.mark.parametrize(
    "next_address",
    [
        "https://evil.example/sso/feed",
        f"http://{FAKE_SITE.SSO_AUTH_HOST}/sso/feed",
        f"http://e2e@{FAKE_SITE.SSO_SITE_HOST}/sso/feed",
        f"http://{FAKE_SITE.SSO_SITE_HOST}:port/sso/feed",
        f"javascript://{FAKE_SITE.SSO_SITE_HOST}/sso/feed",
        f"http://{FAKE_SITE.SSO_SITE_HOST}/sso\\feed",
        f"http://{FAKE_SITE.SSO_SITE_HOST}/sso\nfeed",
        "/sso/feed",
        "",
    ],
)
def test_sub_domain_login_refuses_a_return_address_off_the_site_host(
    client: TestClient, next_address: str
) -> None:
    # when
    response = _sso_sign_in(client, {"next": next_address})

    # then
    assert response.status_code == 400
    assert "set-cookie" not in response.headers


def test_short_login_cookie_carries_the_short_lifetime(client: TestClient) -> None:
    # when
    response = _short_sign_in(client)

    # then
    assert response.status_code == 303
    assert response.headers["location"] == "/short/feed"
    cookie = issued_cookie(response, "e2e_short_session")
    assert cookie["max-age"] == str(FAKE_SITE.SHORT_LIFETIME_SECONDS)
    assert cookie["httponly"] is True


def test_short_login_holds_until_its_lifetime_ends(client: TestClient, clock: FakeClock) -> None:
    # given
    token = issued_cookie(_short_sign_in(client), "e2e_short_session").value
    clock.advance(FAKE_SITE.SHORT_LIFETIME_SECONDS - 1)

    # when
    response = client.get("/short/feed", headers=_with_cookie("e2e_short_session", token))

    # then
    assert response.status_code == 200
    assert FAKE_SITE.AREA_CANARIES["short-login"] in response.text


def test_short_login_after_its_lifetime_redirects_to_login(client: TestClient, clock: FakeClock) -> None:
    # given
    token = issued_cookie(_short_sign_in(client), "e2e_short_session").value
    clock.advance(FAKE_SITE.SHORT_LIFETIME_SECONDS)

    # when
    response = client.get("/short/feed", headers=_with_cookie("e2e_short_session", token))

    # then
    assert response.status_code == 302
    assert response.headers["location"] == "/short/login?next=/short/feed"


def test_short_login_refuses_a_foreign_return_address(client: TestClient) -> None:
    # when
    response = client.post("/short/login", data=_credentials(next="https://evil.example/"))

    # then
    assert response.status_code == 400
    assert "set-cookie" not in response.headers


def test_short_login_page_posts_to_its_own_login(client: TestClient) -> None:
    # when
    html = client.get("/short/login", params={"next": "//evil.example/"}).text

    # then
    assert 'action="/short/login"' in html
    assert '<input type="hidden" name="next" value="/short/feed">' in html


@pytest.mark.parametrize(
    ("environ", "seconds"),
    [({}, 60), ({"E2E_SHORT_LIFETIME_SECONDS": ""}, 60), ({"E2E_SHORT_LIFETIME_SECONDS": " 15 "}, 15)],
)
def test_short_lifetime_comes_from_the_environment_or_the_default(
    environ: dict[str, str], seconds: int
) -> None:
    # when / then
    assert FAKE_SITE.short_lifetime_seconds(environ) == seconds


@pytest.mark.parametrize("value", ["0", "-5", "soon", "1.5"])
def test_short_lifetime_refuses_a_value_that_is_no_whole_number_above_zero(value: str) -> None:
    # when / then
    with pytest.raises(ValueError, match=r"E2E_SHORT_LIFETIME_SECONDS|invalid literal"):
        FAKE_SITE.short_lifetime_seconds({"E2E_SHORT_LIFETIME_SECONDS": value})


@pytest.mark.parametrize("area", sorted(WALLS))
def test_pass_wall_answers_403_with_one_button_and_its_marker(client: TestClient, area: str) -> None:
    # when
    response = client.get(WALLS[area].path)

    # then
    assert response.status_code == 403
    assert f'<form id="pass-open" action="{WALLS[area].verify_path}" method="post">' in response.text
    assert response.text.count(_rgb(FAKE_SITE.SECONDARY_COLOR)) == 1
    assert FAKE_SITE.AREA_CANARIES[area] not in response.text


@pytest.mark.parametrize("area", sorted(WALLS))
def test_pass_wall_button_sets_the_pass_cookie_and_returns_to_the_wall(client: TestClient, area: str) -> None:
    # when
    response = client.post(WALLS[area].verify_path, headers={"user-agent": SOLVING_AGENT})

    # then
    assert response.status_code == 303
    assert response.headers["location"] == WALLS[area].path
    cookie = issued_cookie(response, WALLS[area].cookie)
    assert cookie["path"] == WALLS[area].path
    assert cookie["httponly"] is True


def test_user_agent_pass_opens_the_page_for_the_user_agent_that_solved_it(client: TestClient) -> None:
    # given
    token = _open_wall(client, "ua-pass")

    # when
    response = client.get(
        "/ua-pass/", headers={**_with_cookie("e2e_ua_pass", token), "user-agent": SOLVING_AGENT}
    )

    # then
    assert response.status_code == 200
    assert FAKE_SITE.AREA_CANARIES["ua-pass"] in response.text


def test_user_agent_pass_shows_the_wall_to_another_user_agent(client: TestClient) -> None:
    # given
    token = _open_wall(client, "ua-pass")

    # when
    response = client.get(
        "/ua-pass/", headers={**_with_cookie("e2e_ua_pass", token), "user-agent": OTHER_AGENT}
    )

    # then
    assert response.status_code == 403
    assert FAKE_SITE.AREA_CANARIES["ua-pass"] not in response.text


def test_user_agent_pass_has_no_short_lifetime(client: TestClient, clock: FakeClock) -> None:
    # given
    token = _open_wall(client, "ua-pass")
    clock.advance(FAKE_SITE.SHORT_LIFETIME_SECONDS * 10)

    # when
    response = client.get(
        "/ua-pass/", headers={**_with_cookie("e2e_ua_pass", token), "user-agent": SOLVING_AGENT}
    )

    # then
    assert response.status_code == 200


def test_short_pass_cookie_carries_the_short_lifetime(client: TestClient) -> None:
    # when
    response = client.post("/short-pass/verify")

    # then
    assert issued_cookie(response, "e2e_short_pass")["max-age"] == str(FAKE_SITE.SHORT_LIFETIME_SECONDS)


def test_short_pass_opens_any_user_agent_until_its_lifetime_ends(
    client: TestClient, clock: FakeClock
) -> None:
    # given
    token = _open_wall(client, "short-pass")
    clock.advance(FAKE_SITE.SHORT_LIFETIME_SECONDS - 1)

    # when
    response = client.get(
        "/short-pass/", headers={**_with_cookie("e2e_short_pass", token), "user-agent": OTHER_AGENT}
    )

    # then
    assert response.status_code == 200
    assert FAKE_SITE.AREA_CANARIES["short-pass"] in response.text


def test_short_pass_after_its_lifetime_shows_the_wall(client: TestClient, clock: FakeClock) -> None:
    # given
    token = _open_wall(client, "short-pass")
    clock.advance(FAKE_SITE.SHORT_LIFETIME_SECONDS)

    # when
    response = client.get("/short-pass/", headers=_with_cookie("e2e_short_pass", token))

    # then
    assert response.status_code == 403


def test_revoke_ends_the_login_of_every_area_and_keeps_the_passes(client: TestClient) -> None:
    # given
    tokens = {area: _api_token(client, area) for area in API_AREAS}
    sso = issued_cookie(_sso_sign_in(client), "e2e_sso_session").value
    short = issued_cookie(_short_sign_in(client), "e2e_short_session").value
    js = _api_token(client, "js-cookie")
    ua = _open_wall(client, "ua-pass")

    # when
    revoked = client.post("/__revoke")

    # then
    assert revoked.json() == {"revoked": True}
    for area, token in tokens.items():
        assert (
            client.get(
                SCRIPT_AREAS[area].api_feed_path, headers={"authorization": f"Bearer {token}"}
            ).status_code
            == 401
        )
    assert client.get(SSO_FEED, headers=_with_cookie("e2e_sso_session", sso)).status_code == 302
    assert client.get("/short/feed", headers=_with_cookie("e2e_short_session", short)).status_code == 302
    assert client.get("/app-js/feed", headers=_with_cookie("e2e_js_session", js)).status_code == 302
    assert (
        client.get(
            "/ua-pass/", headers={**_with_cookie("e2e_ua_pass", ua), "user-agent": SOLVING_AGENT}
        ).status_code
        == 200
    )


def test_reset_ends_every_login_and_every_pass(client: TestClient) -> None:
    # given
    ls = _api_token(client, "local-storage")
    ua = _open_wall(client, "ua-pass")
    short = _open_wall(client, "short-pass")

    # when
    client.post("/__reset")

    # then
    assert client.get("/app-ls/api/feed", headers={"authorization": f"Bearer {ls}"}).status_code == 401
    assert (
        client.get(
            "/ua-pass/", headers={**_with_cookie("e2e_ua_pass", ua), "user-agent": SOLVING_AGENT}
        ).status_code
        == 403
    )
    assert client.get("/short-pass/", headers=_with_cookie("e2e_short_pass", short)).status_code == 403


def test_area_requests_are_logged_by_path(client: TestClient) -> None:
    # given
    client.get("/app-ls/feed")
    client.post("/app-ls/api/login", data=_credentials())
    client.get("/app-ls/api/feed")
    client.get(SSO_FEED)
    client.post("/ua-pass/verify")

    # when
    entries = client.get("/__requests").json()["requests"]

    # then
    assert [(entry["method"], entry["path"]) for entry in entries] == [
        ("GET", "/app-ls/feed"),
        ("POST", "/app-ls/api/login"),
        ("GET", "/app-ls/api/feed"),
        ("GET", "/sso/feed"),
        ("POST", "/ua-pass/verify"),
    ]
