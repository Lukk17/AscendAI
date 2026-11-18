import hashlib
from pathlib import Path
from unittest.mock import patch

import pytest
from ascend_python_common.uri_guard import FetchPolicy
from curl_cffi.requests.exceptions import RequestException

from src.config.config import settings
from src.fetch.byte_fetch import (
    FIRST_BYTES_WINDOW,
    DocumentTooLargeError,
    FetchedFile,
    FetchRefusal,
    RefusalKind,
    stream_to_file,
)
from tests.download.conftest import FakeAnswer, FakeCurlSite, folder_is_empty
from tests.stored_cookie_values import site_cookies

_POLICY = FetchPolicy(allowed_hosts=(), file_root=None, max_redirect_hops=10)
_FILE_URL = "https://files.example.test/docs/canary.pdf"
_LIMIT = 1024 * 1024


def _refuse_html(first_bytes: bytes) -> str | None:
    return "html" if first_bytes.lstrip().lower().startswith(b"<!doctype html") else None


@pytest.fixture
def spool_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "downloads"
    folder.mkdir()

    return folder


async def test_a_fetched_file_lands_in_the_named_directory_with_its_sha256(
    fake_site: FakeCurlSite, spool_dir: Path
) -> None:
    # given
    body = fake_site.serve_file(_FILE_URL, "canary.pdf", {"Content-Type": "application/pdf"})

    # when
    result = await stream_to_file(_FILE_URL, _LIMIT, policy=_POLICY, directory=spool_dir)

    # then
    assert isinstance(result, FetchedFile)
    assert result.path.parent == spool_dir
    assert result.path.read_bytes() == body
    assert result.sha256 == hashlib.sha256(body).hexdigest()
    assert result.size_bytes == len(body)
    assert result.final_url == _FILE_URL
    assert result.headers["content-type"] == "application/pdf"


async def test_every_hop_is_pinned_to_the_checked_address(fake_site: FakeCurlSite, spool_dir: Path) -> None:
    # given
    fake_site.serve_file(_FILE_URL, "canary.pdf")

    # when
    await stream_to_file(_FILE_URL, _LIMIT, policy=_POLICY, directory=spool_dir)

    # then
    assert fake_site.sent[0].resolve == ["files.example.test:443:93.184.216.34"]


async def test_a_declared_length_above_the_limit_is_refused_and_leaves_no_file(
    fake_site: FakeCurlSite, spool_dir: Path
) -> None:
    # given
    fake_site.serve(_FILE_URL, FakeAnswer(headers={"Content-Length": str(_LIMIT + 1)}, body=b"%PDF-1.7"))

    # when
    with pytest.raises(DocumentTooLargeError):
        await stream_to_file(_FILE_URL, _LIMIT, policy=_POLICY, directory=spool_dir)

    # then
    assert folder_is_empty(spool_dir)
    assert fake_site.responses[0].chunks_sent == 0


async def test_an_undeclared_body_above_the_limit_is_stopped_and_leaves_no_file(
    fake_site: FakeCurlSite, spool_dir: Path
) -> None:
    # given
    fake_site.serve(_FILE_URL, FakeAnswer(body=b"%PDF-1.7\n" + b"0" * (4 * _LIMIT)))

    # when
    with pytest.raises(DocumentTooLargeError):
        await stream_to_file(_FILE_URL, _LIMIT, policy=_POLICY, directory=spool_dir)

    # then
    assert folder_is_empty(spool_dir)
    assert fake_site.responses[0].chunks_sent < (4 * _LIMIT) // (16 * 1024)


@pytest.mark.usefixtures("fast_clock")
async def test_a_slow_body_past_the_deadline_is_a_deadline_refusal_and_leaves_no_file(
    fake_site: FakeCurlSite, spool_dir: Path
) -> None:
    # given
    slow = FakeAnswer(body=b"%PDF-1.7\n" + b"0" * (10 * 16 * 1024), chunk_delay_seconds=60.0)
    fake_site.serve(_FILE_URL, slow)

    # when
    result = await stream_to_file(
        _FILE_URL,
        _LIMIT,
        policy=_POLICY,
        directory=spool_dir,
        deadline_seconds=settings.DOWNLOAD_TIMEOUT_SECONDS,
    )

    # then
    assert result == FetchRefusal(RefusalKind.DEADLINE)
    assert folder_is_empty(spool_dir)


async def test_first_bytes_refused_by_the_check_stop_the_stream_early_with_the_prefix(
    fake_site: FakeCurlSite, spool_dir: Path
) -> None:
    # given
    page = b"<!DOCTYPE html><html><body>" + b"<p>wall</p>" * 40_000
    fake_site.serve(_FILE_URL, FakeAnswer(headers={"Server": "cloudflare"}, body=page))

    # when
    result = await stream_to_file(
        _FILE_URL, _LIMIT, policy=_POLICY, directory=spool_dir, first_bytes_check=_refuse_html
    )

    # then
    assert isinstance(result, FetchRefusal)
    assert result.kind is RefusalKind.FIRST_BYTES
    assert result.reason == "html"
    assert result.status == 200
    assert result.headers["server"] == "cloudflare"
    assert result.body_prefix == page[: settings.CHALLENGE_DETECTION_MAX_BYTES]
    assert fake_site.responses[0].chunks_sent * 16 * 1024 <= 2 * FIRST_BYTES_WINDOW
    assert folder_is_empty(spool_dir)


async def test_a_body_shorter_than_the_window_is_checked_once_whole(
    fake_site: FakeCurlSite, spool_dir: Path
) -> None:
    # given
    body = fake_site.serve_file(_FILE_URL, "circuit.kicad_sch")
    seen: list[bytes] = []

    def check(first_bytes: bytes) -> str | None:
        seen.append(first_bytes)
        return None

    # when
    result = await stream_to_file(
        _FILE_URL, _LIMIT, policy=_POLICY, directory=spool_dir, first_bytes_check=check
    )

    # then
    assert isinstance(result, FetchedFile)
    assert seen == [body]
    result.path.unlink()


async def test_a_long_body_is_checked_once_on_its_first_window(
    fake_site: FakeCurlSite, spool_dir: Path
) -> None:
    # given
    body = b"line of text\n" * 20_000
    fake_site.serve(_FILE_URL, FakeAnswer(body=body))
    seen: list[bytes] = []

    def check(first_bytes: bytes) -> str | None:
        seen.append(first_bytes)
        return None

    # when
    result = await stream_to_file(
        _FILE_URL, _LIMIT, policy=_POLICY, directory=spool_dir, first_bytes_check=check
    )

    # then
    assert isinstance(result, FetchedFile)
    assert seen == [body[:FIRST_BYTES_WINDOW]]
    assert result.sha256 == hashlib.sha256(body).hexdigest()
    result.path.unlink()


async def test_a_short_refused_body_answers_its_whole_body_as_the_prefix(
    fake_site: FakeCurlSite, spool_dir: Path
) -> None:
    # given
    page = b"<!doctype html><title>Just a moment...</title>"
    fake_site.serve(_FILE_URL, FakeAnswer(body=page))

    # when
    result = await stream_to_file(
        _FILE_URL, _LIMIT, policy=_POLICY, directory=spool_dir, first_bytes_check=_refuse_html
    )

    # then
    assert isinstance(result, FetchRefusal)
    assert result.body_prefix == page
    assert folder_is_empty(spool_dir)


async def test_a_refused_body_above_a_small_limit_is_still_a_first_bytes_refusal(
    fake_site: FakeCurlSite, spool_dir: Path
) -> None:
    # given
    page = b"<!doctype html>" + b"x" * (4 * FIRST_BYTES_WINDOW)
    fake_site.serve(_FILE_URL, FakeAnswer(body=page))

    # when
    with patch.object(settings, "CHALLENGE_DETECTION_MAX_BYTES", 3 * FIRST_BYTES_WINDOW):
        result = await stream_to_file(
            _FILE_URL,
            FIRST_BYTES_WINDOW + 10,
            policy=_POLICY,
            directory=spool_dir,
            first_bytes_check=_refuse_html,
        )

    # then
    assert isinstance(result, FetchRefusal)
    assert result.kind is RefusalKind.FIRST_BYTES
    assert result.body_prefix == page[: FIRST_BYTES_WINDOW + 10]
    assert folder_is_empty(spool_dir)


async def test_a_large_prefix_setting_keeps_reading_the_refused_body_up_to_it(
    fake_site: FakeCurlSite, spool_dir: Path
) -> None:
    # given
    page = b"<!doctype html>" + b"y" * (4 * FIRST_BYTES_WINDOW)
    fake_site.serve(_FILE_URL, FakeAnswer(body=page))

    # when
    with patch.object(settings, "CHALLENGE_DETECTION_MAX_BYTES", 2 * FIRST_BYTES_WINDOW + 5):
        result = await stream_to_file(
            _FILE_URL, _LIMIT, policy=_POLICY, directory=spool_dir, first_bytes_check=_refuse_html
        )

    # then
    assert isinstance(result, FetchRefusal)
    assert result.body_prefix == page[: 2 * FIRST_BYTES_WINDOW + 5]


@pytest.mark.parametrize("status", [403, 429, 503])
async def test_an_answer_outside_2xx_is_refused_with_its_status_headers_and_prefix(
    status: int, fake_site: FakeCurlSite, spool_dir: Path
) -> None:
    # given
    page = b"<html><title>Attention Required</title>" + b"z" * 100_000
    fake_site.serve(_FILE_URL, FakeAnswer(status=status, headers={"cf-mitigated": "challenge"}, body=page))

    # when
    result = await stream_to_file(_FILE_URL, _LIMIT, policy=_POLICY, directory=spool_dir)

    # then
    assert isinstance(result, FetchRefusal)
    assert result.kind is RefusalKind.ANSWER
    assert result.status == status
    assert result.headers["cf-mitigated"] == "challenge"
    assert result.body_prefix == page[: settings.CHALLENGE_DETECTION_MAX_BYTES]
    assert folder_is_empty(spool_dir)


async def test_a_private_host_is_an_unsafe_uri_refusal_with_no_request_sent(
    fake_site: FakeCurlSite, spool_dir: Path
) -> None:
    # when
    result = await stream_to_file(
        "https://internal.example.test/a.pdf", _LIMIT, policy=_POLICY, directory=spool_dir
    )

    # then
    assert result == FetchRefusal(RefusalKind.UNSAFE_URI)
    assert fake_site.sent == []


async def test_a_transport_failure_is_its_own_refusal_kind(fake_site: FakeCurlSite, spool_dir: Path) -> None:
    # given
    fake_site.serve_file(_FILE_URL, "canary.pdf")

    # when
    with patch("tests.download.conftest.FakeCurlSession.get", side_effect=RequestException("reset")):
        result = await stream_to_file(_FILE_URL, _LIMIT, policy=_POLICY, directory=spool_dir)

    # then
    assert result == FetchRefusal(RefusalKind.TRANSPORT)
    assert folder_is_empty(spool_dir)


@pytest.mark.parametrize(
    ("first_url", "second_url"),
    [
        ("https://files.example.test/a.pdf", "https://mirror.example.net/a.pdf"),
        ("https://files.example.test/a.pdf", "http://files.example.test/a.pdf"),
    ],
)
async def test_a_cookie_is_dropped_on_a_redirect_off_the_first_site_or_to_http(
    first_url: str, second_url: str, fake_site: FakeCurlSite, spool_dir: Path
) -> None:
    # given
    fake_site.redirect(first_url, second_url)
    fake_site.serve_file(second_url, "canary.pdf")

    # when
    result = await stream_to_file(
        first_url,
        _LIMIT,
        policy=_POLICY,
        directory=spool_dir,
        cookies=site_cookies({"session": "secret"}, "files.example.test"),
    )

    # then
    assert isinstance(result, FetchedFile)
    assert [sent.cookies for sent in fake_site.sent] == [{"session": "secret"}, {}]
    assert result.final_url == second_url
    result.path.unlink()


async def test_a_cookie_follows_a_redirect_inside_the_first_site(
    fake_site: FakeCurlSite, spool_dir: Path
) -> None:
    # given
    fake_site.redirect("https://files.example.test/a.pdf", "https://files.example.test/b.pdf")
    fake_site.serve_file("https://files.example.test/b.pdf", "canary.pdf")

    # when
    result = await stream_to_file(
        "https://files.example.test/a.pdf",
        _LIMIT,
        policy=_POLICY,
        directory=spool_dir,
        cookies=site_cookies({"s": "1"}, "files.example.test"),
    )

    # then
    assert isinstance(result, FetchedFile)
    assert [sent.cookies for sent in fake_site.sent] == [{"s": "1"}, {"s": "1"}]
    result.path.unlink()
