import json
import time
from urllib.parse import quote, quote_plus, unquote

import pytest
from pydantic import SecretStr

from ascend_python_common import secret_masking
from ascend_python_common.secret_masking import (
    MASKING_FAILED,
    SecretMasker,
    mask_or_withhold,
    secret_masker,
)
from ascend_python_common.settings import CsvTuple, RateLimit, ServiceSettings

AWKWARD = "pä ss/w@rd'\"\\\n%41+"


def _masker(*secrets: str) -> SecretMasker:
    masker = SecretMasker()
    masker.register(secrets)

    return masker


@pytest.mark.parametrize(
    "spelling",
    [
        AWKWARD,
        quote(AWKWARD),
        quote(AWKWARD, safe=""),
        quote(AWKWARD, safe="").lower(),
        quote(quote(AWKWARD, safe=""), safe=""),
        quote_plus(AWKWARD),
        unquote(AWKWARD),
        repr(AWKWARD)[1:-1],
        repr(repr(AWKWARD))[1:-1],
        ascii(AWKWARD)[1:-1],
        repr(AWKWARD.encode())[2:-1],
        json.dumps(AWKWARD)[1:-1],
        json.dumps(AWKWARD, ensure_ascii=False)[1:-1],
        json.dumps(json.dumps(AWKWARD))[1:-1],
        repr(KeyError(AWKWARD)),
    ],
    ids=[
        "raw",
        "percent-encoded-path",
        "percent-encoded",
        "percent-encoded-in-lower-case",
        "percent-encoded-twice",
        "form-encoded",
        "percent-decoded",
        "repr",
        "repr-twice",
        "ascii",
        "bytes",
        "json",
        "json-unicode",
        "json-twice",
        "exception-repr",
    ],
)
def test_a_secret_is_masked_in_every_spelling_and_the_rest_of_the_text_stays(spelling: str) -> None:
    # given
    masker = _masker(AWKWARD)
    # when
    shown = masker.mask(f"before {spelling} after")
    # then
    assert shown.startswith("before ")
    assert shown.endswith(" after")
    assert "****" in shown
    assert "rd" not in shown.removeprefix("before ").removesuffix(" after")


def test_an_empty_or_blank_secret_masks_nothing() -> None:
    # given
    masker = _masker("", "  ", "\n")
    # when
    shown = masker.mask("a line\nwith  spaces")
    # then
    assert shown == "a line\nwith  spaces"


def test_a_secret_stripped_of_its_line_feed_is_masked() -> None:
    assert _masker("long-secret-key\r").mask("Bearer long-secret-key refused") == "Bearer **** refused"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("login as local failed", "login as **** failed"),
        ("http://localhost:4566", "http://localhost:4566"),
        ("locale and relocal", "locale and relocal"),
        ("key='local'", "key='****'"),
        (r"first\nlocal", r"first\n****"),
        (r"first\x0alocal", r"first\x0a****"),
        (r"first\u000alocal", r"first\u000a****"),
        ("key%3Dlocal", "key%3D****"),
        ("\x1b[32mlocal\x1b[0m", "\x1b[32m****\x1b[0m"),
    ],
)
def test_a_short_secret_is_masked_as_a_whole_word_only(text: str, expected: str) -> None:
    assert _masker("local").mask(text) == expected


def test_a_short_secret_with_a_symbol_at_its_edge_is_masked_next_to_a_letter() -> None:
    assert _masker("!pw!").mask("x!pw!x") == "x****x"


def test_a_longer_secret_is_masked_inside_a_word() -> None:
    assert _masker("s3cr3t-k").mask("xs3cr3t-kx") == "x****x"


def test_the_longest_secret_is_masked_first() -> None:
    assert _masker("long-secret", "long-secret-tail").mask("long-secret-tail") == "****"


@pytest.mark.parametrize(
    ("secret", "text", "expected"),
    [
        (
            "redis://:hunter2@redis.internal:6379/0",
            "lost redis://:hunter2@redis.internal:6379/0",
            "lost redis://redis.internal:6379",
        ),
        ("redis://:hunter2@redis.internal:6379/0", "AUTH hunter2 refused", "AUTH **** refused"),
        ("http://bob:p%40ssword@proxy:3128", "tried p@ssword", "tried ****"),
        ("http://bob:p%40ssword@proxy:3128", "bob asked", "bob asked"),
        ("http://proxy-token@proxy:3128", "tried proxy-token", "tried ****"),
        (
            "rediss://redis:6379/0?ssl_certfile=/c.pem&ssl_password=key%2Dphrase",
            "bad key-phrase of /c.pem",
            "bad **** of /c.pem",
        ),
        (
            "redis://127.0.0.1:6379/0",
            "no answer of redis://127.0.0.1:6379/0",
            "no answer of redis://127.0.0.1:6379",
        ),
        ("http://bob:unparsable@[::1:4317", "at http://bob:unparsable@[::1:4317", "at ****"),
        ("http://bob/unparsable%40host", "at http://bob/unparsable%40host", "at ****"),
    ],
    ids=[
        "whole",
        "password",
        "decoded-password",
        "user-next-to-a-password",
        "user-alone",
        "query-password",
        "no-credential",
        "unparsable",
        "unclear-host",
    ],
)
def test_a_secret_url_keeps_its_host_and_port_and_loses_its_credentials(
    secret: str, text: str, expected: str
) -> None:
    assert _masker(secret).mask(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("GET https://bob:pw@site.example/a?b=c", "GET https://****@site.example/a?b=c"),
        ("https://token@site.example and ftp://u:p@h", "https://****@site.example and ftp://****@h"),
        ("url=https%3A%2F%2Fbob%3Apw%40site.example%2Fa", "url=https%3A%2F%2F****%40site.example%2Fa"),
        ("https%3A%2F%2Fsite.example%2F%3Fto%3Da%40b.c", "https%3A%2F%2Fsite.example%2F%3Fto%3Da%40b.c"),
        ("https://site.example/@bob", "https://site.example/@bob"),
    ],
)
def test_the_user_info_of_any_url_is_masked(text: str, expected: str) -> None:
    assert SecretMasker().mask(text) == expected


def test_a_long_text_is_masked_in_one_pass() -> None:
    # given
    masker = _masker(AWKWARD, "\\" * 8 + "\"'" * 8, "redis://:hunter2@redis.internal:6379/0")
    text = "\\" * 100_000 + "a" * 100_000 + "https://" + "a" * 100_000
    started = time.perf_counter()
    # when
    shown = masker.mask(text)
    # then
    assert shown == text
    assert time.perf_counter() - started < 2.0


def test_a_masking_failure_withholds_the_text(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    def fail(text: str) -> str:
        raise RecursionError(text)

    monkeypatch.setattr(secret_masking.secret_masker, "mask", fail)
    # when
    shown = mask_or_withhold("hunter2")
    # then
    assert shown == f"{MASKING_FAILED} (RecursionError)"


def test_loading_the_settings_registers_their_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    class _Settings(ServiceSettings):
        API_PORT: int = 9917
        RATE_LIMIT_DEFAULT: RateLimit = "100/minute"
        MCP_ALLOWED_HOST_HEADERS: CsvTuple = ("testserver",)
        API_KEY: SecretStr | None = None
        OTHER_KEY: SecretStr | None = None
        PLAIN: str = "plain-visible-value"

    monkeypatch.setenv("API_KEY", "registered-api-key")
    monkeypatch.setenv("REDIS_URL", "redis://:registered-password@redis:6379/0")
    # when
    _Settings()
    # then
    assert (
        secret_masker.mask("registered-api-key registered-password plain-visible-value")
        == "**** **** plain-visible-value"
    )
