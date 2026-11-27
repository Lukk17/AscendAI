from typing import Any

import pytest

from src.session.stored_cookies import StoredCookie, StoredCookies

_NOW = 1_800_000_000.0


def _names(cookies: StoredCookies, url: str) -> list[str]:
    return [cookie.name for cookie in cookies.for_url(url, now=_NOW)]


def _jar(*entries: dict[str, Any]) -> StoredCookies:
    return StoredCookies.from_storage_state({"cookies": list(entries), "origins": []})


def _entry(name: str, domain: str, **fields: Any) -> dict[str, Any]:
    return {"name": name, "value": f"{name}-value", "domain": domain, "path": "/", **fields}


def test_a_session_stored_for_one_owner_of_a_private_suffix_sends_nothing_to_another_owner() -> None:
    # given
    cookies = _jar(_entry("sid", "victim.github.io"), _entry("pref", ".victim.github.io"))

    # when
    sent = _names(cookies, "https://attacker.github.io/repo/file.zip")

    # then
    assert sent == []


def test_a_host_only_cookie_goes_to_its_own_host_only() -> None:
    # given
    cookies = _jar(_entry("sid", "login.example.com"))

    # when
    on_login = _names(cookies, "https://login.example.com/account")
    on_files = _names(cookies, "https://files.example.com/a.pdf")

    # then
    assert (on_login, on_files) == (["sid"], [])


def test_a_secure_cookie_never_goes_over_plain_http() -> None:
    # given
    cookies = _jar(_entry("sid", ".example.com", secure=True), _entry("lang", ".example.com"))

    # when
    over_http = _names(cookies, "http://files.example.com/a.pdf")
    over_https = _names(cookies, "https://files.example.com/a.pdf")

    # then
    assert (over_http, over_https) == (["lang"], ["sid", "lang"])


@pytest.mark.parametrize(
    "url",
    ["https://files.example.com/a.pdf", "https://example.com/a.pdf", "https://deep.files.example.com/"],
)
def test_a_domain_cookie_goes_to_its_domain_and_every_subdomain_over_https(url: str) -> None:
    # given
    cookies = _jar(_entry("sid", ".example.com", secure=True))

    # when
    sent = _names(cookies, url)

    # then
    assert sent == ["sid"]


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com.evil.org/a",
        "https://notexample.com/a",
        "https://com/a",
        "https://user@evil.org/@example.com",
    ],
)
def test_a_domain_cookie_never_goes_to_a_host_that_only_looks_alike(url: str) -> None:
    # given
    cookies = _jar(_entry("sid", ".example.com"))

    # when
    sent = _names(cookies, url)

    # then
    assert sent == []


@pytest.mark.parametrize(
    ("cookie_path", "request_path", "sent"),
    [
        ("/docs", "/docs", True),
        ("/docs", "/docs/a.pdf", True),
        ("/docs/", "/docs/a.pdf", True),
        ("/docs", "/docsearch", False),
        ("/docs", "/", False),
        ("/", "", True),
    ],
)
def test_a_cookie_goes_only_to_a_request_path_its_path_matches(
    cookie_path: str, request_path: str, sent: bool
) -> None:
    # given
    cookies = _jar(_entry("sid", "files.example.com", path=cookie_path))

    # when
    names = _names(cookies, f"https://files.example.com{request_path}")

    # then
    assert (names == ["sid"]) is sent


def test_an_expired_cookie_is_not_sent_and_a_session_cookie_is() -> None:
    # given
    cookies = _jar(
        _entry("old", "files.example.com", expires=_NOW - 1),
        _entry("live", "files.example.com", expires=_NOW + 60),
        _entry("session", "files.example.com", expires=-1),
    )

    # when
    sent = _names(cookies, "https://files.example.com/a.pdf")

    # then
    assert sent == ["live", "session"]


def test_a_domain_cookie_never_goes_to_an_address_that_ends_with_its_domain() -> None:
    # given
    cookies = StoredCookies((StoredCookie("sub", "v", "184.216.34", host_only=False),))

    # when
    sent = _names(cookies, "https://93.184.216.34/a.pdf")

    # then
    assert sent == []


def test_only_a_host_only_cookie_of_an_address_goes_to_that_address() -> None:
    # given
    cookies = _jar(
        _entry("dotted", ".93.184.216.34"), _entry("sub", ".184.216.34"), _entry("sid", "93.184.216.34")
    )

    # when
    sent = _names(cookies, "https://93.184.216.34/a.pdf")

    # then
    assert sent == ["sid"]


@pytest.mark.parametrize(
    "entry",
    [
        {"name": "sid", "value": "v", "domain": ""},
        {"name": "sid", "value": "v"},
        {"name": "sid", "value": 3, "domain": "example.com"},
        {"value": "v", "domain": "example.com"},
        {"name": "sid", "value": "v", "domain": "."},
    ],
)
def test_an_entry_without_a_domain_name_or_text_value_is_dropped(entry: dict[str, Any]) -> None:
    # when
    cookies = _jar(entry)

    # then
    assert not cookies


def test_a_playwright_entry_keeps_its_attributes() -> None:
    # when
    cookie = StoredCookie.from_playwright(
        {
            "name": "sid",
            "value": "v",
            "domain": ".Example.COM",
            "path": "relative",
            "secure": True,
            "expires": True,
        }
    )

    # then
    assert cookie == StoredCookie("sid", "v", "example.com", host_only=False, path="/", secure=True)


def test_an_address_without_a_host_gets_no_cookie() -> None:
    # given
    cookies = _jar(_entry("sid", "example.com"))

    # when
    sent = cookies.for_url("file:///etc/passwd")

    # then
    assert sent == ()


def test_the_current_time_is_used_when_none_is_given() -> None:
    # given
    cookies = _jar(_entry("past", "example.com", expires=1.0), _entry("future", "example.com", expires=4e9))

    # when
    sent = cookies.for_url("https://example.com/")

    # then
    assert [cookie.name for cookie in sent] == ["future"]


@pytest.mark.parametrize(
    ("domain", "stored", "host_only"),
    [
        pytest.param("example.com.", "example.com", True, id="host-with-a-trailing-dot"),
        pytest.param(".Example.COM.", "example.com", False, id="domain-cookie-with-a-trailing-dot"),
        pytest.param("é.com", "xn--9ca.com", True, id="host-not-ascii"),
        pytest.param("www.example.com:443", "www.example.com", True, id="host-with-a-port"),
    ],
)
def test_a_stored_cookie_holds_the_host_the_browsers_store(domain: str, stored: str, host_only: bool) -> None:
    # when
    cookie = StoredCookie.from_playwright(_entry("sid", domain))

    # then
    assert cookie is not None
    assert (cookie.domain, cookie.host_only) == (stored, host_only)


@pytest.mark.parametrize(
    "domain",
    [
        pytest.param(".github.io", id="private-suffix"),
        pytest.param(".com", id="public-suffix"),
        pytest.param(".localhost", id="dot-before-a-single-label"),
        pytest.param("::1", id="address-without-brackets"),
        pytest.param("https://example.com", id="address-with-a-scheme"),
    ],
)
def test_a_stored_entry_whose_domain_no_browser_restores_builds_no_cookie(domain: str) -> None:
    # when / then
    assert StoredCookie.from_playwright(_entry("sid", domain)) is None


def test_a_cookie_stored_for_a_private_suffix_is_sent_to_no_owner_of_it() -> None:
    # given
    cookies = _jar(_entry("sid", ".github.io"))

    # when
    sent = [_names(cookies, f"https://{owner}.github.io/") for owner in ("alice", "bob")]

    # then
    assert sent == [[], []]


def _host_only(domain: str) -> StoredCookies:
    return StoredCookies.from_storage_state(
        {"cookies": [{"name": "sid", "value": "v", "domain": domain, "path": "/"}]}
    )


@pytest.mark.parametrize(
    ("stored_domain", "url"),
    [
        pytest.param("[::1]", "http://[::1]/", id="an-ipv6-address"),
        pytest.param(
            "[2001:db8::1]", "http://[2001:DB8::1]:8080/a", id="an-ipv6-address-in-capitals-with-a-port"
        ),
        pytest.param("xn--9ca.com", "https://é.com/", id="a-name-in-unicode-stored-in-ascii"),
        pytest.param("é.com", "https://xn--9ca.com/", id="a-name-in-ascii-stored-from-unicode"),
        pytest.param("[::1]", "http://[0:0::1]/", id="an-ipv6-address-written-uncompressed"),
        pytest.param("[0:0::1]", "http://[::1]/", id="an-uncompressed-ipv6-address-of-an-older-record"),
        pytest.param("127.0.0.1", "http://0x7f.1/", id="an-ipv4-address-written-in-hex"),
        pytest.param("127.1", "http://127.0.0.1/", id="a-short-ipv4-address-of-an-older-record"),
    ],
)
def test_a_host_only_cookie_goes_to_its_host_in_the_form_the_browsers_store_it(
    stored_domain: str, url: str
) -> None:
    # when
    sent = _host_only(stored_domain).for_url(url)

    # then
    assert [cookie.name for cookie in sent] == ["sid"]


def test_a_domain_cookie_stored_in_ascii_goes_to_a_unicode_subdomain() -> None:
    # given
    cookies = StoredCookies.from_storage_state(
        {"cookies": [{"name": "sid", "value": "v", "domain": ".xn--9ca.com", "path": "/"}]}
    )

    # when
    sent = cookies.for_url("https://www.é.com/")

    # then
    assert [cookie.name for cookie in sent] == ["sid"]


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("https://example.com./", id="the-host-with-a-trailing-dot"),
        pytest.param("https://www.example.com./", id="a-subdomain-with-a-trailing-dot"),
        pytest.param("http://[fe80::1%25eth0]/", id="an-ipv6-address-with-a-zone"),
    ],
)
def test_a_host_the_browsers_send_no_stored_cookie_to_gets_none(url: str) -> None:
    # given
    cookies = StoredCookies.from_storage_state(
        {
            "cookies": [
                {"name": "host", "value": "v", "domain": "example.com", "path": "/"},
                {"name": "site", "value": "v", "domain": ".example.com", "path": "/"},
                {"name": "address", "value": "v", "domain": "[fe80::1]", "path": "/"},
            ]
        }
    )

    # when
    sent = cookies.for_url(url)

    # then
    assert sent == ()
