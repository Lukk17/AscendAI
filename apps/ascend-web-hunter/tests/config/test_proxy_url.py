"""PROXY_URL and CRAWL_PROXY_URL load only in the one shape every reader of them parses the same way: an
http or https proxy with a host and a port, no path, query or fragment, and a user part of unreserved or
percent-encoded characters. A refusal names the setting and never shows the value."""

import logging
from typing import Final

import pytest
from pydantic import ValidationError

from src.config.config import Settings
from src.config.proxy_url import require_proxy_url

_PASSWORD: Final[str] = "hunter2proxy"
_SETTINGS: Final[tuple[str, ...]] = ("PROXY_URL", "CRAWL_PROXY_URL")
_ACCEPTED: Final[tuple[str, ...]] = (
    "",
    "http://proxy.internal:8080",
    "https://proxy.internal:8443",
    f"http://user:{_PASSWORD}@proxy.internal:3128",
    f"http://user:{_PASSWORD}%2Fpart%40more@proxy.internal:3128",
    f"http://user:{_PASSWORD}%20%7e%C5%81@proxy.internal:3128",
    "http://us.er-_~:p.a-s_s~@10.0.0.7:8080",
    "http://user@proxy.internal:8080",
    "http://user:@proxy.internal:8080",
    "http://[2001:db8::7]:8080",
    "https://PROXY.Internal:1",
    "http://proxy.internal:65535",
)
_ACCEPTED_IDS: Final[tuple[str, ...]] = (
    "empty",
    "http",
    "https",
    "with-a-user-part",
    "percent-encoded-reserved-characters",
    "percent-encoded-space-tilde-and-letter-outside-ascii",
    "unreserved-characters-and-an-address",
    "user-only",
    "empty-password",
    "ipv6-address",
    "uppercase-host-and-port-one",
    "highest-port",
)
_REFUSED: Final[tuple[str, ...]] = (
    f"socks5://user:{_PASSWORD}@proxy.internal:1080",
    f"socks5h://user:{_PASSWORD}@proxy.internal:1080",
    f"HTTP://user:{_PASSWORD}@proxy.internal:8080",
    f"ftp://user:{_PASSWORD}@proxy.internal:21",
    f"user:{_PASSWORD}@proxy.internal:8080",
    f"http://user:{_PASSWORD[:4]}/{_PASSWORD[4:]}@proxy.internal:8080",
    f"http://user:{_PASSWORD[:4]}@{_PASSWORD[4:]}@proxy.internal:8080",
    f"http://user:{_PASSWORD[:4]}:{_PASSWORD[4:]}@proxy.internal:8080",
    f"http://user:{_PASSWORD[:4]}!{_PASSWORD[4:]}@proxy.internal:8080",
    f"http://user:{_PASSWORD[:4]}%G1{_PASSWORD[4:]}@proxy.internal:8080",
    f"http://user:{_PASSWORD[:4]} {_PASSWORD[4:]}@proxy.internal:8080",
    f"http://user:{_PASSWORD[:4]}\t{_PASSWORD[4:]}@proxy.internal:8080",
    f"http://user:{_PASSWORD[:4]}\u00e9{_PASSWORD[4:]}@proxy.internal:8080",
    f" http://user:{_PASSWORD}@proxy.internal:8080",
    f"http://user:{_PASSWORD}@proxy.internal:8080\n",
    f"http://user:{_PASSWORD}@proxy.internal",
    f"http://user:{_PASSWORD}@proxy.internal:",
    f"http://user:{_PASSWORD}@proxy.internal:0",
    f"http://user:{_PASSWORD}@proxy.internal:65536",
    f"http://user:{_PASSWORD}@proxy.internal:80a",
    f"http://user:{_PASSWORD}@:8080",
    f"http://user:{_PASSWORD}@proxy.internal:8080/",
    f"http://user:{_PASSWORD}@proxy.internal:8080/path",
    f"http://user:{_PASSWORD}@proxy.internal:8080?",
    f"http://user:{_PASSWORD}@proxy.internal:8080?key=value",
    f"http://user:{_PASSWORD}@proxy.internal:8080#",
    f"http://user:{_PASSWORD}@proxy.internal:8080#part",
    f"http://user:{_PASSWORD}@proxy%2Einternal:8080",
    f"http://user:{_PASSWORD}@[2001:db8::7%25eth0]:8080",
    f"http://user:{_PASSWORD}@[not-an-address]:8080",
    f"http://user:{_PASSWORD}@2001:db8::7:8080",
    f"http://user:{_PASSWORD}%0A@proxy.internal:8080",
    f"http://user:{_PASSWORD}%00@proxy.internal:8080",
    f"http://user%1f:{_PASSWORD}@proxy.internal:8080",
    f"http://user:{_PASSWORD}%7F@proxy.internal:8080",
    f"http://user:{_PASSWORD}%FF@proxy.internal:8080",
)
_REFUSED_IDS: Final[tuple[str, ...]] = (
    "socks5",
    "socks5h",
    "uppercase-scheme",
    "ftp",
    "no-scheme",
    "unencoded-slash-in-the-password",
    "unencoded-at-sign-in-the-password",
    "second-colon-in-the-user-part",
    "sub-delimiter-in-the-password",
    "broken-percent-encoding",
    "space",
    "tab",
    "non-ascii-character",
    "leading-space",
    "trailing-line-feed",
    "no-port",
    "empty-port",
    "port-zero",
    "port-above-65535",
    "port-that-is-no-number",
    "no-host",
    "slash-path",
    "path",
    "empty-query",
    "query",
    "empty-fragment",
    "fragment",
    "percent-encoded-host",
    "ipv6-zone",
    "bracketed-host-that-is-no-ipv6-address",
    "unbracketed-ipv6-address",
    "percent-encoded-line-feed",
    "percent-encoded-null",
    "percent-encoded-control-character-in-the-user-name",
    "percent-encoded-delete",
    "percent-encoding-that-is-no-utf-8",
)


def _load() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.mark.parametrize("value", _REFUSED, ids=_REFUSED_IDS)
def test_a_proxy_url_outside_the_one_shape_is_refused_naming_only_the_setting(value: str) -> None:
    # when
    with pytest.raises(ValueError, match=r"^PROXY_URL is not") as refused:
        require_proxy_url("PROXY_URL", value)

    # then
    shown = str(refused.value)
    assert _PASSWORD[:4] not in shown
    assert _PASSWORD[4:] not in shown
    assert "proxy.internal" not in shown
    assert refused.value.__cause__ is None
    assert refused.value.__context__ is None


@pytest.mark.parametrize("name", _SETTINGS)
@pytest.mark.parametrize("value", _REFUSED, ids=_REFUSED_IDS)
def test_the_settings_refuse_a_proxy_url_outside_the_one_shape_without_showing_it(
    name: str, value: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    monkeypatch.setenv(name, value)

    # when
    with caplog.at_level(logging.DEBUG), pytest.raises(ValidationError) as refused:
        _load()

    # then
    shown = str(refused.value)
    assert f"{name}\n  Value error, {name} is not an http:// or https:// proxy URL" in shown
    for fragment in (_PASSWORD[:4], _PASSWORD[4:], "proxy.internal"):
        assert fragment not in shown
        assert fragment not in str(refused.value.errors(include_input=False))
        assert fragment not in caplog.text
    (error,) = refused.value.errors()
    inner = error["ctx"]["error"]
    assert inner.__cause__ is None
    assert inner.__context__ is None


@pytest.mark.parametrize("name", _SETTINGS)
@pytest.mark.parametrize("value", _ACCEPTED, ids=_ACCEPTED_IDS)
def test_the_settings_load_an_accepted_proxy_url_unchanged(
    name: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setenv(name, value)

    # when
    loaded = _load()

    # then
    assert getattr(loaded, name).get_secret_value() == value
