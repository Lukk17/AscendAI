from pathlib import Path

from ascend_python_common.uri_guard import FetchPolicy

from src.fetch.byte_fetch import FetchRefusal, RefusalKind, stream_to_file

_SRC = Path(__file__).resolve().parents[2] / "src"


async def test_the_real_address_lookup_still_refuses_the_loopback_address(tmp_path: Path) -> None:
    # given
    policy = FetchPolicy(allowed_hosts=(), file_root=None, max_redirect_hops=10)

    # when
    result = await stream_to_file("http://127.0.0.1:9/a.pdf", 1024, policy=policy, directory=tmp_path)

    # then
    assert result == FetchRefusal(RefusalKind.UNSAFE_URI)


def test_the_service_code_names_no_test_host() -> None:
    # when
    sources = {path: path.read_text(encoding="utf-8") for path in _SRC.rglob("*.py")}
    offenders = [path for path, text in sources.items() if "example.test" in text or "fake_site" in text]

    # then
    assert offenders == []
