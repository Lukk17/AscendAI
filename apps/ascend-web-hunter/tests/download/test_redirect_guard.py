import socket
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from ascend_python_common.uri_guard import FetchPolicy, follow_guarded_redirects

from src.fetch import byte_fetch
from src.fetch.byte_fetch import FetchedFile, FetchRefusal, RefusalKind, stream_to_file
from src.fetch.pinned_fetch import make_send_hop
from tests.download.conftest import FakeCurlSite, folder_is_empty

_FIRST = "https://files.example.test/start.pdf"
_LIMIT = 1024 * 1024


def _policy(hops: int = 10) -> FetchPolicy:
    return FetchPolicy(allowed_hosts=(), file_root=None, max_redirect_hops=hops)


@pytest.mark.parametrize(
    "location",
    [
        "https://internal.example.test/secret.pdf",
        "//internal.example.test/secret.pdf",
        "http://10.0.0.7/secret.pdf",
    ],
)
async def test_a_redirect_to_a_private_address_is_refused_before_it_is_sent(
    location: str, fake_site: FakeCurlSite, tmp_path: Path
) -> None:
    # given
    fake_site.redirect(_FIRST, location)

    # when
    result = await stream_to_file(_FIRST, _LIMIT, policy=_policy(), directory=tmp_path)

    # then
    assert result == FetchRefusal(RefusalKind.UNSAFE_URI)
    assert [sent.url for sent in fake_site.sent] == [_FIRST]
    assert folder_is_empty(tmp_path)


async def test_a_relative_redirect_whose_host_now_resolves_private_is_refused(
    fake_site: FakeCurlSite, tmp_path: Path
) -> None:
    # given
    first = "https://rebind.example.test/start.pdf"
    fake_site.redirect(first, "/secret.pdf")
    answers = iter(["93.184.216.40", "10.0.0.9"])

    async def rebinding_lookup(_host: str, port: int) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (next(answers), port))]

    # when
    with patch("ascend_python_common.uri_guard._lookup", side_effect=rebinding_lookup):
        result = await stream_to_file(first, _LIMIT, policy=_policy(), directory=tmp_path)

    # then
    assert result == FetchRefusal(RefusalKind.UNSAFE_URI)
    assert [sent.url for sent in fake_site.sent] == [first]


async def test_a_redirect_chain_past_the_hop_budget_is_not_followed(
    fake_site: FakeCurlSite, tmp_path: Path
) -> None:
    # given
    for hop in range(4):
        fake_site.redirect(f"https://files.example.test/{hop}", f"https://files.example.test/{hop + 1}")
    fake_site.serve_file("https://files.example.test/4", "canary.pdf")

    # when
    result = await stream_to_file(
        "https://files.example.test/0", _LIMIT, policy=_policy(hops=2), directory=tmp_path
    )

    # then
    assert isinstance(result, FetchRefusal)
    assert result.kind is RefusalKind.ANSWER
    assert result.status == 302
    assert len(fake_site.sent) == 3


async def test_every_hop_goes_through_the_library_redirect_loop_with_the_pinned_hop(
    fake_site: FakeCurlSite, tmp_path: Path
) -> None:
    # given
    fake_site.redirect(_FIRST, "https://cdn.example.test/file.pdf")
    fake_site.serve_file("https://cdn.example.test/file.pdf", "canary.pdf")

    # when
    with (
        patch.object(byte_fetch, "follow_guarded_redirects", wraps=follow_guarded_redirects) as loop_spy,
        patch.object(byte_fetch, "make_send_hop", wraps=make_send_hop) as hop_spy,
    ):
        result = await stream_to_file(_FIRST, _LIMIT, policy=_policy(), directory=tmp_path)

    # then
    assert isinstance(result, FetchedFile)
    assert loop_spy.call_count == 1
    assert hop_spy.call_count == 1
    assert [sent.resolve for sent in fake_site.sent] == [
        ["files.example.test:443:93.184.216.34"],
        ["cdn.example.test:443:93.184.216.35"],
    ]
    result.path.unlink()
