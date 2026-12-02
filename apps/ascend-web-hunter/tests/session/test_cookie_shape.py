"""A cookie in Playwright's storage_state shape is restorable exactly when the import would accept it."""

import time
from typing import Any

import pytest

from src.session.cookie_shape import (
    browser_host,
    browser_origin,
    canonical_cookie_domain,
    is_cookie_domain,
    is_restorable_cookie,
    stored_cookie_host,
    url_host,
)
from tests.api.rest.test_session_import import (
    _ACCEPTED_COOKIES,
    _REFUSED_COOKIE_COMBINATIONS,
    _REFUSED_COOKIES,
    _STORAGE,
)


def _cookie(**fields: Any) -> dict[str, Any]:
    return {**_STORAGE["cookies"][0], **fields}


@pytest.mark.parametrize("fields", _ACCEPTED_COOKIES)
def test_a_cookie_the_import_accepts_is_restorable(fields: dict[str, Any]) -> None:
    # when / then
    assert is_restorable_cookie(_cookie(**fields)) is True


@pytest.mark.parametrize(
    "fields",
    [pytest.param(case.values[0], id=case.id) for case in _REFUSED_COOKIES] + _REFUSED_COOKIE_COMBINATIONS,
)
def test_a_cookie_the_import_refuses_is_not_restorable(fields: dict[str, Any]) -> None:
    # when / then
    assert is_restorable_cookie(_cookie(**fields)) is False


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"name": None}, id="name-not-text"),
        pytest.param({"value": 1}, id="value-not-text"),
        pytest.param({"domain": None}, id="domain-not-text"),
        pytest.param({"path": 1}, id="path-not-text"),
        pytest.param({"expires": "soon"}, id="expires-not-a-number"),
    ],
)
def test_a_cookie_with_a_field_of_another_type_is_not_restorable(fields: dict[str, Any]) -> None:
    # when / then
    assert is_restorable_cookie(_cookie(**fields)) is False


def test_a_cookie_without_a_name_is_not_restorable() -> None:
    # given
    cookie = _cookie()
    del cookie["name"]

    # when / then
    assert is_restorable_cookie(cookie) is False


def test_a_cookie_without_path_expiry_and_flags_takes_the_defaults_the_import_takes() -> None:
    # when / then
    assert is_restorable_cookie({"name": "n", "value": "v", "domain": "www.example.net"}) is True


_ACCEPTED_DOMAINS: list[Any] = [
    pytest.param("app.example.com:443", id="host-with-a-port"),
    pytest.param("app.example.com:", id="host-with-an-empty-port"),
    pytest.param("app.example.com:0", id="host-with-port-zero"),
    pytest.param("app.example.com:65535", id="host-with-the-highest-port"),
    pytest.param("app.example.com:0443", id="host-with-a-port-with-leading-zeros"),
    pytest.param("app.example.com:" + "0" * 900 + "1", id="host-with-a-port-after-900-zeros"),
    pytest.param("app.example.com.", id="host-with-a-trailing-dot"),
    pytest.param(".example.com.", id="leading-and-trailing-dot"),
    pytest.param("example.com.:443", id="trailing-dot-and-a-port"),
    pytest.param("[::1]", id="ipv6-address-in-brackets"),
    pytest.param("[::1]:443", id="ipv6-address-with-a-port"),
    pytest.param("[::]", id="ipv6-unspecified-address"),
    pytest.param("[0001::1]", id="ipv6-group-with-leading-zeros"),
    pytest.param("[::ffff:1.2.3.4]", id="ipv6-with-an-ipv4-tail"),
    pytest.param("1.2.3.4", id="ipv4-address"),
    pytest.param("1.2.3.4:80", id="ipv4-address-with-a-port"),
    pytest.param("1.2.3.4.", id="ipv4-address-with-a-trailing-dot"),
    pytest.param("1.2.3", id="ipv4-address-of-three-parts"),
    pytest.param("0x7f.0.0.1", id="ipv4-address-in-hex"),
    pytest.param("01.02.03.04", id="ipv4-address-in-octal"),
    pytest.param("127.1", id="ipv4-address-of-two-parts"),
    pytest.param("4294967295", id="ipv4-address-as-one-number"),
    pytest.param("1.2.3.4.com", id="host-whose-labels-look-like-an-address"),
    pytest.param("example.0x1g", id="last-label-that-is-not-a-number"),
    pytest.param("localhost", id="single-label"),
    pytest.param("co.uk", id="public-suffix-without-a-leading-dot"),
    pytest.param(".a.b", id="leading-dot-under-an-unknown-suffix"),
    pytest.param(".alice.github.io", id="leading-dot-on-the-owner-of-a-private-suffix"),
    pytest.param(".example.co.uk", id="leading-dot-under-a-two-label-suffix"),
    pytest.param("*.example.com", id="wildcard-label"),
    pytest.param("*", id="wildcard-alone"),
    pytest.param("a!b$c&d'e(f+g,h.example.com", id="punctuation-both-browsers-keep"),
    pytest.param('a;b=c{d~e`f"g.example.com', id="more-punctuation-both-browsers-keep"),
    pytest.param("-a.a-.ab--cd.a_b.example.com", id="hyphens-and-underscores"),
    pytest.param("APP.EXAMPLE.COM", id="capitals"),
    pytest.param("a" * 63 + ".com", id="label-of-63-characters"),
    pytest.param(("a" * 63 + ".") * 3 + "a" * 61, id="name-of-253-characters"),
    pytest.param(("a" * 63 + ".") * 3 + "a" * 61 + ".", id="name-of-253-characters-and-a-trailing-dot"),
    pytest.param(("a" * 63 + ".") * 3 + "a" * 61 + ":443", id="name-of-253-characters-and-a-port"),
    pytest.param("." + ("a" * 63 + ".") * 3 + "a" * 61, id="leading-dot-before-a-name-of-253-characters"),
    pytest.param("\u00e9.example.com", id="label-not-ascii"),
    pytest.param("a\u00e9b.example.com", id="letter-not-ascii-inside-a-label"),
    pytest.param("\u017c\u00f3\u0142w.example.com", id="polish-label"),
    pytest.param("a\u00dfb.\u03c2.example.com", id="deviation-characters"),
    pytest.param("a\u00a9b.example.com", id="symbol-idna-2008-disallows"),
    pytest.param("\U0001f300.example.com", id="emoji"),
    pytest.param("a\u3002b.example.com", id="ideographic-full-stop-between-labels"),
    pytest.param("\uff21.example.com", id="fullwidth-letter"),
    pytest.param("a\u2474.example.com", id="character-that-maps-to-ascii-punctuation"),
    pytest.param("a\u0301.example.com", id="combining-mark-after-a-letter"),
    pytest.param("\u05d0.example.com", id="right-to-left-label-beside-left-to-right-labels"),
    pytest.param("\u05d0.\u05d1", id="right-to-left-labels"),
    pytest.param("\u0627\u0661.example.com", id="arabic-letter-and-arabic-digit"),
    pytest.param("\u0915\u094d\u200c.example.com", id="zero-width-non-joiner-after-a-virama"),
    pytest.param("\u0915\u094d\u200d.example.com", id="zero-width-joiner-after-a-virama"),
    pytest.param("\u00e9" * 63 + ".com", id="label-of-63-characters-not-ascii"),
    pytest.param("xn--9ca.example.com", id="punycode-label"),
    pytest.param("XN--AB-bja.example.com", id="punycode-label-in-capitals"),
    pytest.param("xn--ls8h.la", id="punycode-emoji-label"),
    pytest.param("xn--zca.xn--p1ai", id="punycode-deviation-character-and-suffix"),
]

_DOMAINS_FAILING_ONLY_IN_CHROMIUM: list[Any] = [
    pytest.param("app.example.com:65536", id="port-above-65535"),
    pytest.param("app.example.com:abc", id="port-of-letters"),
    pytest.param("app.example.com:+1", id="port-with-a-sign"),
    pytest.param("app.example.com:443:443", id="two-ports"),
    pytest.param(".example.com:443", id="leading-dot-and-a-port"),
    pytest.param(".a.b:", id="leading-dot-and-an-empty-port"),
    pytest.param("a:b.example.com", id="colon-inside-a-label"),
    pytest.param("::1", id="ipv6-address-without-brackets"),
    pytest.param("[::1", id="ipv6-address-without-a-closing-bracket"),
    pytest.param("[::1]]", id="ipv6-address-with-two-closing-brackets"),
    pytest.param("[::1]x", id="text-after-an-ipv6-address"),
    pytest.param("[::1].", id="trailing-dot-after-an-ipv6-address"),
    pytest.param("a.[::1]", id="ipv6-address-after-a-label"),
    pytest.param("[::1]:65536", id="ipv6-address-with-a-port-above-65535"),
    pytest.param("[00001::1]", id="ipv6-group-of-five-digits"),
    pytest.param("[::1.2.3]", id="ipv6-with-a-short-ipv4-tail"),
    pytest.param("[1:2:3:4:5:6:7:8:9]", id="ipv6-of-nine-groups"),
    pytest.param("[fe80::1%25eth0]", id="ipv6-with-a-zone"),
    pytest.param("256.1.1.1", id="ipv4-part-above-255"),
    pytest.param("1.2.3.09", id="ipv4-octal-part-with-a-nine"),
    pytest.param("09", id="octal-number-with-a-nine"),
    pytest.param("1.2.3.4.5", id="ipv4-of-five-parts"),
    pytest.param("4294967296", id="ipv4-number-above-32-bits"),
    pytest.param("1." + "9" * 5000, id="ipv4-number-of-5000-digits"),
    pytest.param("1.16777216", id="ipv4-last-part-too-large"),
    pytest.param("example.123", id="host-ending-in-a-number"),
    pytest.param("example.123.", id="host-ending-in-a-number-and-a-dot"),
    pytest.param("a.0x", id="host-ending-in-an-empty-hex-number"),
    pytest.param(".a;b.example.com", id="semicolon-after-a-leading-dot"),
    pytest.param(".a.example.com;", id="semicolon-at-the-end-after-a-leading-dot"),
    pytest.param(".1.2.3.256", id="leading-dot-before-an-invalid-ipv4-address"),
    pytest.param(".example.123", id="leading-dot-before-a-host-ending-in-a-number"),
    pytest.param("\uff0eexample.com", id="fullwidth-full-stop-that-leaves-an-empty-label"),
    pytest.param("\u00ad.example.com", id="soft-hyphen-alone-in-a-label"),
    pytest.param("\u200b.example.com", id="zero-width-space-alone-in-a-label"),
    pytest.param("\ufe00.example.com", id="variation-selector-alone-in-a-label"),
]

_DOMAINS_FAILING_ONLY_IN_CAMOUFOX: list[Any] = [
    pytest.param("a b.example.com", id="space-inside-a-label"),
    pytest.param(" example.com", id="space-at-the-start"),
    pytest.param("example.com ", id="space-at-the-end"),
    pytest.param("a\tb.example.com", id="tab-inside-a-label"),
    pytest.param("a\nb.example.com", id="line-feed-inside-a-label"),
    pytest.param("a#b.example.com", id="number-sign-inside-a-label"),
    pytest.param("a/b.example.com", id="slash-inside-a-label"),
    pytest.param("a?b.example.com", id="question-mark-inside-a-label"),
    pytest.param("a@b.example.com", id="at-sign-inside-a-label"),
    pytest.param("a\\b.example.com", id="backslash-inside-a-label"),
    pytest.param("%41.example.com", id="percent-escape"),
    pytest.param("a..b.example.com", id="empty-label-inside"),
    pytest.param(".com", id="leading-dot-before-a-single-label"),
    pytest.param(".localhost.", id="leading-dot-before-a-single-label-and-a-dot"),
    pytest.param(".co.uk", id="leading-dot-before-a-public-suffix"),
    pytest.param(".github.io", id="leading-dot-before-a-private-suffix"),
    pytest.param(".co.uk.", id="leading-dot-before-a-public-suffix-and-a-dot"),
    pytest.param(".xn--p1ai", id="leading-dot-before-a-punycode-suffix"),
    pytest.param(".1.2.3.4", id="leading-dot-before-an-ipv4-address"),
    pytest.param(".[::1]", id="leading-dot-before-an-ipv6-address"),
    pytest.param("a\u00a0b.example.com", id="no-break-space"),
    pytest.param("a\u3000b.example.com", id="ideographic-space"),
    pytest.param("a\u00a8b.example.com", id="character-that-maps-to-a-space"),
    pytest.param("xn--a.example.com", id="punycode-that-does-not-decode"),
    pytest.param("xn--99999999999.example.com", id="punycode-that-overflows"),
    pytest.param("xn--abc-.example.com", id="punycode-that-decodes-to-ascii"),
    pytest.param("xn--.example.com", id="empty-punycode"),
    pytest.param("xn--1ug.example.com", id="punycode-of-a-lone-zero-width-non-joiner"),
    pytest.param("xn--zz.example.com", id="punycode-of-a-disallowed-character"),
    pytest.param("xn--a-ecp.example.com", id="punycode-that-is-not-in-normal-form"),
]

_DOMAINS_FAILING_IN_BOTH: list[Any] = [
    pytest.param(".", id="dot-alone"),
    pytest.param("..", id="two-dots-alone"),
    pytest.param("app.example.com..", id="two-trailing-dots"),
    pytest.param("app.example.com: 1", id="port-after-a-space"),
    pytest.param("[]", id="empty-brackets"),
    pytest.param("[1.2.3.4]", id="ipv4-address-in-brackets"),
    pytest.param("[zz]", id="text-in-brackets"),
    pytest.param(".[::1]:443", id="leading-dot-before-an-ipv6-address-and-a-port"),
    pytest.param(".1.2.3", id="leading-dot-before-a-short-ipv4-address"),
    pytest.param(".127.1", id="leading-dot-before-an-ipv4-address-of-two-parts"),
    pytest.param(".1.2.3.4.", id="leading-dot-before-an-ipv4-address-and-a-dot"),
    pytest.param("a<b>c.example.com", id="angle-brackets"),
    pytest.param("a^b.example.com", id="caret"),
    pytest.param("a|b.example.com", id="vertical-bar"),
    pytest.param("a%b.example.com", id="percent-sign-without-an-escape"),
    pytest.param("a.example.com@", id="at-sign-at-the-end"),
    pytest.param("a\x00b.example.com", id="null-character"),
    pytest.param("a\x7fb.example.com", id="delete-character"),
    pytest.param("\x01a.example.com", id="control-character"),
    pytest.param("a\x80b.example.com", id="c1-control-character"),
    pytest.param("a\u0378b.example.com", id="unassigned-code-point"),
    pytest.param("a\u05c8b.example.com", id="code-point-python-3-12-does-not-know"),
    pytest.param("a\ue000b.example.com", id="private-use-code-point"),
    pytest.param("a\uffffb.example.com", id="noncharacter"),
    pytest.param("a\U000e0001b.example.com", id="tag-character"),
    pytest.param("a\u200eb.example.com", id="left-to-right-mark"),
    pytest.param("a\u2028b.example.com", id="line-separator"),
    pytest.param("a\u200cb.example.com", id="zero-width-non-joiner-between-letters"),
    pytest.param("a\u200db.example.com", id="zero-width-joiner-between-letters"),
    pytest.param("\u0627\u200c\u0628.example.com", id="zero-width-non-joiner-after-a-right-joining-letter"),
    pytest.param("a\u05d0b.example.com", id="right-to-left-letter-inside-a-left-to-right-label"),
    pytest.param("\u05d0.1a.example.com", id="label-starting-with-a-digit-in-a-right-to-left-name"),
    pytest.param("\u05d0.a-.example.com", id="label-ending-with-a-hyphen-in-a-right-to-left-name"),
    pytest.param("\u0661\u06f1.example.com", id="arabic-and-extended-arabic-digits"),
    pytest.param("\u0301.example.com", id="combining-mark-at-the-start-of-a-label"),
    pytest.param("\u2024.example.com", id="one-dot-leader"),
    pytest.param("a\u2488.example.com", id="character-that-maps-to-a-trailing-dot"),
    pytest.param("a\uff1ab.example.com", id="fullwidth-colon"),
    pytest.param("\u3002.example.com", id="ideographic-full-stop-alone"),
]

_DOMAINS_REFUSED_BY_LENGTH: list[Any] = [
    pytest.param("a" * 64 + ".com", id="label-of-64-characters"),
    pytest.param("a" * 255, id="name-of-255-characters"),
    pytest.param(("a" * 63 + ".") * 3 + "a" * 62, id="name-of-254-characters"),
    pytest.param(("a" * 63 + ".") * 3 + "a" * 62 + ".", id="name-of-254-characters-and-a-trailing-dot"),
    pytest.param("\u00e9" * 64 + ".com", id="label-of-64-characters-not-ascii"),
    pytest.param("\u00e9" * 300 + ".com", id="label-of-300-characters-not-ascii"),
    pytest.param("." + "a" * 64 + ".com", id="leading-dot-before-a-label-of-64-characters"),
]

_REFUSED_DOMAINS = [
    *_DOMAINS_FAILING_ONLY_IN_CHROMIUM,
    *_DOMAINS_FAILING_ONLY_IN_CAMOUFOX,
    *_DOMAINS_FAILING_IN_BOTH,
    *_DOMAINS_REFUSED_BY_LENGTH,
]


@pytest.mark.parametrize("domain", _ACCEPTED_DOMAINS)
def test_a_domain_both_browsers_restore_is_a_cookie_domain(domain: str) -> None:
    # when / then
    assert is_cookie_domain(domain) is True


@pytest.mark.parametrize("domain", _REFUSED_DOMAINS)
def test_a_domain_chromium_or_camoufox_fails_on_is_not_a_cookie_domain(domain: str) -> None:
    # when / then
    assert is_cookie_domain(domain) is False


@pytest.mark.parametrize(
    ("domain", "host"),
    [
        pytest.param("app.example.com:443", "app.example.com", id="without-the-port"),
        pytest.param("example.com.", "example.com", id="without-the-trailing-dot"),
        pytest.param("\u00e9.com", "xn--9ca.com", id="in-ascii-form"),
        pytest.param("WWW.Example.COM.:443", "www.example.com", id="without-port-trailing-dot-and-capitals"),
        pytest.param(".Example.COM", "example.com", id="without-the-leading-dot"),
        pytest.param("XN--9CA.com", "xn--9ca.com", id="punycode-in-lower-case"),
        pytest.param("a\u3002b.example.com", "a.b.example.com", id="with-mapped-dots"),
        pytest.param("[::1]:443", "[::1]", id="ipv6-address-without-the-port"),
        pytest.param("[0:0::1]", "[::1]", id="ipv6-address-compressed"),
        pytest.param("[0:0:0:0:0:0:0:1]", "[::1]", id="ipv6-address-written-in-full-compressed"),
        pytest.param("[::FFFF:1.2.3.4]", "[::ffff:102:304]", id="ipv4-mapped-ipv6-address-in-hex"),
        pytest.param("[1:0:0:2:0:0:0:3]", "[1:0:0:2::3]", id="ipv6-address-longest-zero-run-compressed"),
        pytest.param("[1:0:0:2:0:0:3:4]", "[1::2:0:0:3:4]", id="ipv6-address-first-of-equal-runs"),
        pytest.param("[1:0:2:3:4:5:6:7]", "[1:0:2:3:4:5:6:7]", id="ipv6-address-single-zero-kept"),
        pytest.param("0x7f.1", "127.0.0.1", id="ipv4-address-of-hex-parts"),
        pytest.param("127.1", "127.0.0.1", id="ipv4-address-of-two-parts"),
        pytest.param("0177.0.0.1", "127.0.0.1", id="ipv4-address-of-octal-parts"),
        pytest.param("2130706433", "127.0.0.1", id="ipv4-address-of-one-number"),
        pytest.param("https://WWW.example.net/a", "https://www.example.net/a", id="no-domain-in-lower-case"),
        pytest.param("..example.net", "example.net", id="no-cookie-domain-without-its-leading-dots"),
        pytest.param("A" * 64 + ".com", "a" * 64 + ".com", id="domain-too-long-in-lower-case"),
    ],
)
def test_the_stored_host_of_a_domain_is_the_host_the_browsers_store(domain: str, host: str) -> None:
    # when / then
    assert stored_cookie_host(domain) == host


@pytest.mark.parametrize(
    ("domain", "canonical"),
    [
        pytest.param("example.com.", "example.com", id="host-without-the-trailing-dot"),
        pytest.param(".Example.COM.", ".example.com", id="domain-cookie-keeps-its-leading-dot"),
        pytest.param("WWW.example.com:443", "www.example.com", id="host-without-the-port"),
        pytest.param(".\u00e9.com", ".xn--9ca.com", id="domain-cookie-in-ascii-form"),
        pytest.param("[::1]:443", "[::1]", id="ipv6-address-without-the-port"),
    ],
)
def test_the_canonical_domain_is_the_stored_host_after_the_leading_dot_of_a_domain_cookie(
    domain: str, canonical: str
) -> None:
    # when / then
    assert canonical_cookie_domain(domain) == canonical


@pytest.mark.parametrize(
    "domain",
    [
        pytest.param("xn--a-" + "b" * 200_000, id="punycode-label"),
        pytest.param("app.xn--a-" + "b" * 200_000 + ".example.com", id="punycode-label-inside-a-name"),
        pytest.param(
            ".xn--a-" + "b" * 200_000 + ".com:443", id="punycode-label-after-a-leading-dot-with-a-port"
        ),
    ],
)
def test_a_domain_with_a_label_of_200000_characters_is_refused_within_one_second(domain: str) -> None:
    # given
    started = time.perf_counter()

    # when
    refused = not is_cookie_domain(domain)
    host = stored_cookie_host(domain)

    # then
    assert time.perf_counter() - started < 1.0
    assert refused
    assert host == domain.lstrip(".").lower()


@pytest.mark.parametrize(
    ("url", "host"),
    [
        pytest.param("https://user@ΟΔΟΣ-a.gr:8443/x", "ΟΔΟΣ-a.gr", id="a-name-as-written"),
        pytest.param("http://a@b@Example.COM/", "Example.COM", id="after-the-last-at-sign"),
        pytest.param("http://[0:0::1]:80/", "[0:0::1]", id="an-address-in-its-brackets"),
        pytest.param("http://[v1.example]/", "[v1.example]", id="an-ipvfuture-form-in-its-brackets"),
        pytest.param("http://%65vil.example/", "%65vil.example", id="percent-encoding-kept"),
    ],
)
def test_the_host_of_a_url_is_its_host_text_as_written(url: str, host: str) -> None:
    # when / then
    assert url_host(url) == host


@pytest.mark.parametrize(
    "url", ["http:///path", "http://:80/", "http://user@/", "http://[::1/", "example.com"]
)
def test_a_url_that_does_not_parse_or_names_no_host_has_no_host(url: str) -> None:
    # when / then
    assert url_host(url) is None


@pytest.mark.parametrize(
    ("host", "reached"),
    [
        pytest.param("[0:0::1]", "::1", id="an-ipv6-address-in-brackets"),
        pytest.param("0:0::1", "::1", id="an-ipv6-address-without-brackets"),
        pytest.param("[::FFFF:1.2.3.4]", "::ffff:102:304", id="an-ipv4-mapped-address-in-brackets"),
    ],
)
def test_a_bracketed_host_reaches_its_ipv6_address(host: str, reached: str) -> None:
    # when / then
    assert browser_host(host) == reached


@pytest.mark.parametrize("host", ["[v1.example]", "[vF.addr]", "[1.2.3.4]", "[evil.example]", "[]"])
def test_a_bracketed_host_that_is_no_ipv6_address_has_no_browser_form(host: str) -> None:
    # when / then
    assert browser_host(host) is None


@pytest.mark.parametrize(
    ("origin", "serialized"),
    [
        pytest.param("https://app.example.com", "https://app.example.com", id="already-in-browser-form"),
        pytest.param("HTTPS://App.Example.COM", "https://app.example.com", id="upper-case-scheme-and-host"),
        pytest.param("https://app.example.com:443", "https://app.example.com", id="default-https-port"),
        pytest.param("http://app.example.com:80", "http://app.example.com", id="default-http-port"),
        pytest.param("https://app.example.com:8443", "https://app.example.com:8443", id="another-port"),
        pytest.param("https://bücher.example", "https://xn--bcher-kva.example", id="unicode-host"),
        pytest.param("https://[0:0::1]:443", "https://[::1]", id="ipv6-address"),
    ],
)
def test_an_origin_comes_back_as_a_browser_serializes_it(origin: str, serialized: str) -> None:
    # when / then
    assert browser_origin(origin) == serialized


@pytest.mark.parametrize(
    "origin", ["", "not an origin", "https://", "https://[v1.example]", "https://a:99999"]
)
def test_an_origin_a_browser_cannot_reach_comes_back_unchanged(origin: str) -> None:
    # when / then
    assert browser_origin(origin) == origin
