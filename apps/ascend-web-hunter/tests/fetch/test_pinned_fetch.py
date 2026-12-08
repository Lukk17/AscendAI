import asyncio
import contextlib
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from urllib.parse import urlsplit

import pytest
from ascend_python_common.uri_guard import FetchTarget, HopAnswer, UnsafeUriError
from curl_cffi import CurlOpt
from pydantic import HttpUrl

from src.fetch import pinned_fetch
from src.fetch.pinned_fetch import (
    browser_url,
    check_pinned_uri,
    cookies_stay_on_site,
    curl_cookies,
    leave_bodies_undecoded,
    make_send_hop,
    stopping_hops,
)
from src.reader.cloudflare.cookie_manager import CookieManager
from src.session.cookie_shape import url_host
from src.session.stored_cookies import StoredCookie, StoredCookies
from tests.stored_cookie_values import site_cookies


class _Answer:
    def __init__(self, name: str, events: list[str]) -> None:
        self.quit_now = MagicMock()
        self._name = name
        self._events = events

    async def aclose(self) -> None:
        self._events.append(f"closed {self._name}")


def _target(url: str) -> FetchTarget:
    return FetchTarget(url=url, host="example.com", port=443, addresses=("93.184.216.34",))


@pytest.mark.asyncio
async def test_a_redirect_answer_is_stopped_before_the_next_hop_is_sent() -> None:
    # given
    events: list[str] = []
    answers = {"first": _Answer("first", events), "second": _Answer("second", events)}

    async def send_hop(target: FetchTarget) -> HopAnswer[Any]:
        events.append(f"sent {target.url}")
        return HopAnswer(status=302, location=None, answer=answers[target.url])

    # when
    async with stopping_hops(send_hop) as tracked_hop:
        await tracked_hop(_target("first"))
        await tracked_hop(_target("second"))
        during = list(events)

    # then
    assert during == ["sent first", "closed first", "sent second"]
    assert events == [*during, "closed second"]
    answers["first"].quit_now.set.assert_called_once_with()
    answers["second"].quit_now.set.assert_called_once_with()


@pytest.mark.asyncio
async def test_a_hop_that_fails_leaves_nothing_more_to_stop_on_exit() -> None:
    # given a first answer and a second hop that fails
    events: list[str] = []
    answer = _Answer("first", events)

    async def send_hop(target: FetchTarget) -> HopAnswer[Any]:
        if target.url == "second":
            raise RuntimeError("down")
        return HopAnswer(status=302, location=None, answer=answer)

    async def two_hops() -> None:
        async with stopping_hops(send_hop) as tracked_hop:
            await tracked_hop(_target("first"))
            await tracked_hop(_target("second"))

    # when
    with pytest.raises(RuntimeError, match="down"):
        await two_hops()

    # then the first answer was stopped once, before the failing hop
    assert events == ["closed first"]
    answer.quit_now.set.assert_called_once_with()


@pytest.mark.asyncio
async def test_leaving_without_a_hop_stops_nothing() -> None:
    # given
    async def send_hop(target: FetchTarget) -> HopAnswer[Any]:
        raise AssertionError(f"no hop expected, got {target.url}")

    # when / then
    async with stopping_hops(send_hop):
        pass


def test_leave_bodies_undecoded_turns_off_libcurl_content_decoding() -> None:
    # given
    session = MagicMock(curl_options={})

    # when
    leave_bodies_undecoded(session)

    # then
    assert session.curl_options == {CurlOpt.HTTP_CONTENT_DECODING: 0}


@pytest.mark.parametrize(
    ("first_url", "hop_url", "allowed"),
    [
        ("https://shop.example.com/a", "https://shop.example.com/b", True),
        ("https://shop.example.com/a", "https://www.example.com/b", True),
        ("https://shop.example.com/a", "https://SHOP.EXAMPLE.COM/b", True),
        ("https://example.com/a", "https://other.example.org/b", False),
        ("https://example.com/a", "https://example.com.evil.org/b", False),
        ("https://example.com/a", "https://user@evil.org/@example.com", False),
        ("https://example.com/a", "http://example.com/b", False),
        ("http://fake-site:8080/a", "http://fake-site:8080/b", True),
        ("http://fake-site:8080/a", "https://fake-site:8080/b", True),
        ("http://fake-site:8080/a", "http://other-site:8080/b", False),
        ("https://93.184.216.34/a", "https://93.184.216.34/b", True),
        ("https://93.184.216.34/a", "https://93.184.216.35/b", False),
        ("https://ΟΔΟΣ-a.gr/a", "https://xn---a-k9b7bby.gr/b", True),
        ("https://ΟΔΟΣ-a.gr/a", "https://xn---a-k9b7bbs.gr/b", False),
    ],
)
def test_cookies_stay_on_the_site_and_scheme_of_the_first_url(
    first_url: str, hop_url: str, allowed: bool
) -> None:
    # when
    check = cookies_stay_on_site(first_url)

    # then
    assert check(hop_url) is allowed


@pytest.mark.parametrize(
    ("first_url", "hop_url", "allowed"),
    [
        ("https://foo.github.io/a", "https://bar.github.io/b", False),
        ("https://foo.github.io/a", "https://foo.github.io/b", True),
        ("https://foo.github.io/a", "https://www.foo.github.io/b", True),
        ("https://github.io/a", "https://foo.github.io/b", False),
        ("https://login.example.com/a", "https://www.example.com/b", True),
        ("https://www.example.co.uk/a", "https://shop.example.co.uk/b", True),
        ("http://127.0.0.1:8080/a", "http://127.0.0.1:9090/b", True),
        ("http://127.0.0.1/a", "http://127.0.0.2/b", False),
    ],
)
def test_cookies_stay_on_one_owner_of_a_private_suffix(first_url: str, hop_url: str, allowed: bool) -> None:
    # when
    check = cookies_stay_on_site(first_url)

    # then
    assert check(hop_url) is allowed


@pytest.mark.parametrize(
    ("url", "key"),
    [
        ("https://foo.github.io/a", "foo.github.io"),
        ("https://victim.github.io/", "victim.github.io"),
        ("https://attacker.github.io/", "attacker.github.io"),
        ("https://login.example.com/a", "example.com"),
        ("https://login.ΟΔΟΣ-a.gr/", "xn---a-k9b7bby.gr"),
        ("ΟΔΟΣ-a.gr", "xn---a-k9b7bby.gr"),
        ("https://A_B..Example.com/", "example.com"),
    ],
)
def test_the_session_key_domain_counts_the_private_suffix_list(url: str, key: str) -> None:
    # when
    domain = CookieManager.registrable_domain(url)

    # then
    assert domain == key


class _HopSession:
    def __init__(self) -> None:
        self.curl_options: dict[Any, Any] = {}
        self.cookies = MagicMock()
        self.sent: list[dict[str, str]] = []

    async def get(self, _url: str, **kwargs: Any) -> Any:
        self.sent.append(dict(kwargs["cookies"]))
        return MagicMock(status_code=200, headers={})


class _UrlSession(_HopSession):
    def __init__(self) -> None:
        super().__init__()
        self.urls: list[str] = []
        self.resolves: list[list[str]] = []

    async def get(self, _url: str, **kwargs: Any) -> Any:
        self.urls.append(_url)
        self.resolves.append(list(self.curl_options[CurlOpt.RESOLVE]))

        return await super().get(_url, **kwargs)


@pytest.mark.parametrize(
    ("target", "sent_url", "resolve"),
    [
        pytest.param(
            FetchTarget(url="https://é.com/a?q=é", host="é.com", port=443, addresses=("93.184.216.34",)),
            "https://xn--9ca.com/a?q=é",
            ["xn--9ca.com:443:93.184.216.34"],
            id="a-unicode-name",
        ),
        pytest.param(
            FetchTarget(
                url="http://www.É.com:8080/a", host="www.é.com", port=8080, addresses=("2001:db8::1",)
            ),
            "http://www.xn--9ca.com:8080/a",
            ["www.xn--9ca.com:8080:[2001:db8::1]"],
            id="a-unicode-name-in-capitals-with-a-port",
        ),
        pytest.param(
            FetchTarget(
                url="https://example.com./a", host="example.com.", port=443, addresses=("93.184.216.34",)
            ),
            "https://example.com./a",
            ["example.com.:443:93.184.216.34"],
            id="an-ascii-name-left-as-it-is",
        ),
        pytest.param(
            FetchTarget(url="https://faß.de/a", host="faß.de", port=443, addresses=("93.184.216.34",)),
            "https://xn--fa-hia.de/a",
            ["xn--fa-hia.de:443:93.184.216.34"],
            id="a-sharp-s-kept-as-browsers-keep-it",
        ),
    ],
)
@pytest.mark.asyncio
async def test_a_hop_goes_to_the_ascii_name_its_pinned_address_is_entered_under(
    target: FetchTarget, sent_url: str, resolve: list[str]
) -> None:
    # given
    session = _UrlSession()
    send_hop = make_send_hop(session, {}, StoredCookies(), 5.0, {}, lambda _url: True)

    # when
    await send_hop(target)

    # then
    assert session.urls == [sent_url]
    assert session.resolves == [resolve]


@pytest.mark.asyncio
async def test_a_hop_whose_target_names_no_host_is_sent_as_the_guard_returned_it() -> None:
    # given
    session = _UrlSession()
    send_hop = make_send_hop(session, {}, StoredCookies(), 5.0, {}, lambda _url: True)

    # when
    await send_hop(FetchTarget(url="https://example.com/a", host=None, port=None))

    # then
    assert session.urls == ["https://example.com/a"]
    assert session.resolves == [[]]


@pytest.mark.asyncio
@pytest.mark.parametrize("host", ["\u00e9" + "a" * 70 + ".com", "a_b..example.com", "foo.123"])
async def test_a_hop_to_a_name_with_no_ascii_form_is_refused_before_it_is_sent(host: str) -> None:
    # given
    session = _UrlSession()
    send_hop = make_send_hop(session, {}, StoredCookies(), 5.0, {}, lambda _url: True)

    # when / then
    with pytest.raises(UnsafeUriError):
        await send_hop(FetchTarget(url=f"https://{host}/", host=host, port=443))
    assert session.urls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "location",
    [
        "http://%65vil.example/next",
        "http://127.0.0.1\\.evil.example/",
        "http://foo.123/",
        "http://[v1.evil.example]/next",
    ],
)
async def test_a_redirect_location_whose_host_no_browser_reaches_is_refused(location: str) -> None:
    # given
    send_hop = make_send_hop(_RedirectSession(location), {}, StoredCookies(), 5.0, {}, lambda _url: True)

    # when / then
    with pytest.raises(UnsafeUriError):
        await send_hop(_target("https://example.com/start"))


_LOGIN_COOKIES = StoredCookies(
    (
        StoredCookie("login", "host-only", "login.example.com", host_only=True),
        StoredCookie("sid", "secure-domain", "example.com", host_only=False, secure=True),
        StoredCookie("lang", "files-path", "example.com", host_only=False, path="/files"),
    )
)


@pytest.mark.asyncio
async def test_a_hop_the_check_allows_carries_the_cookies_and_keeps_the_session_jar() -> None:
    # given
    session = _HopSession()
    send_hop = make_send_hop(session, {}, site_cookies({"sid": "s1"}), 5.0, {}, lambda _url: True)

    # when
    await send_hop(_target("https://example.com/a"))

    # then
    assert session.sent == [{"sid": "s1"}]
    session.cookies.clear.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("url", "sent"),
    [
        ("https://login.example.com/account", {"login": "host-only", "sid": "secure-domain"}),
        ("https://files.example.com/files/a.pdf", {"sid": "secure-domain", "lang": "files-path"}),
        ("https://files.example.com/other/a.pdf", {"sid": "secure-domain"}),
        ("http://files.example.com/files/a.pdf", {"lang": "files-path"}),
    ],
)
async def test_each_hop_carries_only_the_stored_cookies_its_address_matches(
    url: str, sent: dict[str, str]
) -> None:
    # given
    session = _HopSession()
    send_hop = make_send_hop(session, {}, _LOGIN_COOKIES, 5.0, {}, lambda _url: True)

    # when
    await send_hop(_target(url))

    # then
    assert session.sent == [sent]


@pytest.mark.asyncio
async def test_the_cookies_are_matched_again_on_every_redirect_hop() -> None:
    # given
    session = _HopSession()
    send_hop = make_send_hop(session, {}, _LOGIN_COOKIES, 5.0, {}, lambda _url: True)

    # when
    await send_hop(_target("https://login.example.com/start"))
    await send_hop(_target("https://files.example.com/files/a.pdf"))

    # then
    assert session.sent == [
        {"login": "host-only", "sid": "secure-domain"},
        {"sid": "secure-domain", "lang": "files-path"},
    ]


def test_the_curl_jar_keeps_the_domain_path_and_secure_flag_of_each_cookie() -> None:
    # when
    jar = curl_cookies(_LOGIN_COOKIES.cookies, "login.example.com")

    # then
    assert [(c.name, c.domain, c.domain_specified, c.path, c.secure) for c in jar.jar] == [
        ("login", "login.example.com", False, "/", False),
        ("sid", ".example.com", True, "/", True),
        ("lang", ".example.com", True, "/files", False),
    ]


@pytest.mark.parametrize("host", ["localhost", "e2e-fake-site", "files.example.com"])
def test_a_host_only_cookie_reaches_libcurl_bound_to_the_exact_hop_host(host: str) -> None:
    # given
    cookie = StoredCookie("sid", "v", host, host_only=True)
    request = SimpleNamespace(url=f"http://{host}:8080/a", headers={})

    # when
    morsels = curl_cookies((cookie,), host).get_cookies_for_curl(request)

    # then
    assert [(m.hostname, m.subdomains) for m in morsels] == [(host, False)]


@pytest.mark.parametrize(
    ("url", "stored_domain", "curl_host"),
    [
        pytest.param(
            "https://é.com/a", "xn--9ca.com", "xn--9ca.com", id="a-unicode-name-libcurl-sends-in-ascii"
        ),
        pytest.param(
            "http://[::1]:8080/a", "[::1]", "::1", id="an-ipv6-address-libcurl-compares-without-brackets"
        ),
        pytest.param(
            "https://WWW.FAß.DE/a", "www.xn--fa-hia.de", "www.xn--fa-hia.de", id="a-sharp-s-in-capitals"
        ),
    ],
)
def test_a_host_only_cookie_reaches_libcurl_under_the_host_libcurl_compares(
    url: str, stored_domain: str, curl_host: str
) -> None:
    # given
    cookie = StoredCookie("sid", "v", stored_domain, host_only=True)
    request = SimpleNamespace(url=url, headers={})

    # when
    morsels = curl_cookies((cookie,), url_host(url) or "").get_cookies_for_curl(request)

    # then
    assert [(m.hostname, m.subdomains) for m in morsels] == [(curl_host, False)]


@pytest.mark.parametrize("host", ["a_b..example.com", "foo.123", "\u0378.com"])
def test_a_host_only_cookie_for_a_host_no_browser_reaches_is_refused(host: str) -> None:
    # given
    cookie = StoredCookie("sid", "v", "example.com", host_only=True)

    # when / then
    with pytest.raises(UnsafeUriError):
        curl_cookies((cookie,), host)


@pytest.mark.asyncio
async def test_a_hop_the_check_refuses_gets_no_cookies_and_the_session_jar_is_cleared() -> None:
    # given
    session = _HopSession()
    send_hop = make_send_hop(session, {}, site_cookies({"sid": "s1"}), 5.0, {}, lambda _url: False)

    # when
    await send_hop(_target("https://other.example.org/b"))

    # then
    assert session.sent == [{}]
    session.cookies.clear.assert_called_once_with()


@pytest.mark.asyncio
async def test_a_hop_without_stored_cookies_leaves_the_session_jar_alone() -> None:
    # given
    session = _HopSession()
    send_hop = make_send_hop(session, {}, StoredCookies(), 5.0, {}, lambda _url: False)

    # when
    await send_hop(_target("https://other.example.org/b"))

    # then
    assert session.sent == [{}]
    session.cookies.clear.assert_not_called()


async def test_stopping_a_stream_waits_only_the_grace_period_for_a_silent_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given a stream whose close never returns
    monkeypatch.setattr(pinned_fetch, "_STREAM_STOP_GRACE_SECONDS", 0.01)

    async def silent() -> None:
        await asyncio.Event().wait()

    response = MagicMock()
    response.quit_now = asyncio.Event()
    response.aclose = silent

    # when
    async with asyncio.timeout(5):
        await pinned_fetch.stop_stream(response)

    # then
    assert response.quit_now.is_set()


def test_the_stream_stop_grace_period_is_one_second() -> None:
    # then
    assert pinned_fetch._STREAM_STOP_GRACE_SECONDS == 1.0


@pytest.mark.parametrize(
    ("url", "reached"),
    [
        pytest.param("http://faß.de/a?q=ß", "http://xn--fa-hia.de/a?q=ß", id="sharp-s-kept"),
        pytest.param(
            "https://WWW.FAß.DE:8443/", "https://www.xn--fa-hia.de:8443/", id="capitals-with-a-port"
        ),
        pytest.param(
            "http://\uff46\uff41\u00df\uff0e\uff44\uff45/",
            "http://xn--fa-hia.de/",
            id="full-width-letters-and-full-stop",
        ),
        pytest.param("http://faß。de/", "http://xn--fa-hia.de/", id="ideographic-full-stop"),
        pytest.param("http://ςa.com/", "http://xn--a-xmb.com/", id="final-sigma-kept"),
        pytest.param("http://Σa.com/", "http://xn--a-zmb.com/", id="capital-sigma"),
        pytest.param("http://é.com./", "http://xn--9ca.com./", id="trailing-dot-kept"),
        pytest.param("http://example.com/a", "http://example.com/a", id="an-ascii-name-left-as-it-is"),
        pytest.param("http://[0:0::1]:8080/", "http://[::1]:8080/", id="an-ipv6-address-compressed"),
        pytest.param("http://0x7f.1/", "http://127.0.0.1/", id="an-ipv4-address-in-hex"),
        pytest.param("https://ΟΔΟΣ.gr/", "https://xn--pxavbq.gr/", id="capital-sigma-before-a-dot"),
        pytest.param("https://ΟΔΟΣ-a.gr/", "https://xn---a-k9b7bby.gr/", id="capital-sigma-before-a-hyphen"),
        pytest.param("https://a.ΟΔΟΣ/", "https://a.xn--pxavbq/", id="capital-sigma-at-the-end"),
        pytest.param(
            "https://user@ΟΔΟΣ-a.gr:8443/", "https://user@xn---a-k9b7bby.gr:8443/", id="with-user-and-port"
        ),
    ],
)
def test_a_fetch_address_is_turned_into_the_address_a_browser_reaches(url: str, reached: str) -> None:
    # when / then
    assert browser_url(url) == reached


@pytest.mark.parametrize("url", ["https://ΟΔΟΣ.gr/", "https://ΟΔΟΣ-a.gr/", "https://a.ΟΔΟΣ/"])
def test_a_fetch_address_reaches_the_host_a_url_field_gives(url: str) -> None:
    # when / then
    assert urlsplit(browser_url(url)).hostname == HttpUrl(url).host


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("http://\u0378.com/", id="a-unicode-name"),
        pytest.param("http://a_b..example.com/", id="an-empty-label"),
        pytest.param("http://%65vil.example/", id="a-percent-encoded-name"),
        pytest.param("http://127.0.0.1\\.evil.example/", id="a-backslash-in-the-name"),
        pytest.param("http://foo.123/", id="a-name-ending-in-a-number"),
        pytest.param("http://[v1.example]/", id="an-ipvfuture-form"),
        pytest.param("http://user@[v1.evil.example]:8080/a", id="an-ipvfuture-form-with-user-and-port"),
    ],
)
def test_an_address_whose_host_no_browser_reaches_is_refused(url: str) -> None:
    # when / then
    with pytest.raises(UnsafeUriError):
        browser_url(url)


@pytest.mark.parametrize("url", ["http:///path", "http://:80/", "mailto:someone@example.com"])
def test_an_address_without_a_host_is_left_for_the_guard_to_judge(url: str) -> None:
    # when / then
    assert browser_url(url) == url


@pytest.mark.asyncio
async def test_the_first_address_of_a_pinned_fetch_is_checked_in_the_form_a_browser_reaches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    checked: list[str] = []

    async def check(url: str, _policy: object) -> FetchTarget:
        checked.append(url)

        return _target(url)

    monkeypatch.setattr(pinned_fetch, "check_fetch_uri", check)

    # when
    await check_pinned_uri("https://faß.de/login", MagicMock())

    # then
    assert checked == ["https://xn--fa-hia.de/login"]


class _RedirectSession(_HopSession):
    def __init__(self, location: str) -> None:
        super().__init__()
        self._location = location

    async def get(self, _url: str, **kwargs: Any) -> Any:
        await super().get(_url, **kwargs)

        return MagicMock(status_code=302, headers={"location": self._location})


@pytest.mark.parametrize(
    ("location", "next_url"),
    [
        pytest.param("https://faß.de/next", "https://xn--fa-hia.de/next", id="an-absolute-unicode-location"),
        pytest.param("//ςa.com/next", "https://xn--a-xmb.com/next", id="a-location-without-a-scheme"),
        pytest.param("/next", "https://example.com/next", id="a-relative-location"),
    ],
)
@pytest.mark.asyncio
async def test_a_redirect_location_is_handed_on_in_the_form_a_browser_reaches(
    location: str, next_url: str
) -> None:
    # given
    send_hop = make_send_hop(_RedirectSession(location), {}, StoredCookies(), 5.0, {}, lambda _url: True)

    # when
    answer = await send_hop(_target("https://example.com/start"))

    # then
    assert answer.location == next_url


@pytest.mark.parametrize(
    ("first_url", "hop_url"),
    [
        pytest.param("https://é.com/", "https://xn--9ca.com/next", id="unicode-first-address"),
        pytest.param("https://WWW.FAß.DE/", "https://login.xn--fa-hia.de/", id="sharp-s-in-capitals"),
        pytest.param("http://[0:0::1]/", "http://[::1]/next", id="uncompressed-ipv6-address"),
    ],
)
def test_a_hop_to_the_ascii_name_of_a_unicode_first_address_stays_on_its_site(
    first_url: str, hop_url: str
) -> None:
    # when / then
    assert cookies_stay_on_site(first_url)(hop_url) is True


async def _probe(url: str) -> object:
    from src.crawl.fetcher import conditional_probe

    return await conditional_probe(url)


async def _robots(url: str) -> object:
    from src.crawl.fetcher import fetch_robots_txt

    return await fetch_robots_txt(url, None)


async def _read(url: str) -> object:
    from src.reader.strategies.curl_cffi_fetcher import fetch_with_curl_cffi

    return await fetch_with_curl_cffi(url, lambda: "agent", "test")


async def _download(url: str) -> object:
    from src.fetch.byte_fetch import stream_to_file

    return await stream_to_file(url, 1024, policy=MagicMock())


@pytest.mark.parametrize("fetch", [_probe, _robots, _read, _download])
@pytest.mark.asyncio
async def test_every_pinned_fetch_checks_its_first_address_in_the_form_a_browser_reaches(
    monkeypatch: pytest.MonkeyPatch, fetch: Any
) -> None:
    # given
    checked: list[str] = []

    async def refuse(url: str, _policy: object) -> FetchTarget:
        checked.append(url)
        raise UnsafeUriError("refused")

    monkeypatch.setattr(pinned_fetch, "check_fetch_uri", refuse)

    # when
    with contextlib.suppress(UnsafeUriError):
        await fetch("https://faß.de/page")

    # then
    assert checked == ["https://xn--fa-hia.de/page"]


def test_an_address_that_does_not_parse_is_left_for_the_guard_to_judge() -> None:
    # when / then
    assert browser_url("http://[::1/") == "http://[::1/"


@pytest.mark.asyncio
async def test_a_redirect_location_that_does_not_resolve_is_handed_on_as_written() -> None:
    # given
    send_hop = make_send_hop(
        _RedirectSession("http://[::1/next"), {}, StoredCookies(), 5.0, {}, lambda _url: True
    )

    # when
    answer = await send_hop(_target("https://example.com/start"))

    # then
    assert answer.location == "http://[::1/next"
