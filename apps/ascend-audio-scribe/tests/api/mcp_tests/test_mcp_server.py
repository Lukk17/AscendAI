import os

os.environ["OPENAI_API_KEY"] = "dummy"  # Set dummy key before importing modules that init OpenAI client
import asyncio
import json
import tempfile
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from typing import Any, NoReturn

import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager
from fastmcp import Client
from httpx import ASGITransport, AsyncClient, Response

import src.api.mcp.mcp_server as mcp_server_module
from src.config.config import settings
from src.main import create_app
from src.transcription.track_zip import AUDACITY_ZIP

pytestmark = pytest.mark.asyncio

PROTOCOL_VERSION = "2024-11-05"
STREAMABLE_ACCEPT = "application/json, text/event-stream"
JSON_CONTENT_TYPE = "application/json"


def base_headers() -> dict[str, str]:
    return {
        "Accept": STREAMABLE_ACCEPT,
        "Content-Type": JSON_CONTENT_TYPE,
    }


@pytest.fixture
def temp_audio_file() -> str:
    fd, path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    return path


async def _fake_local_transcription(
    *, audio_file_path: str, model_path: str, language: str
) -> AsyncIterator[dict[str, Any]]:
    # Removed sleeps to prevent potential event loop hangs
    yield {"text": "to look like", "start": 0.0, "end": 0.5}
    yield {"text": "just like a basket", "start": 0.5, "end": 1.0}


def _initialize_body() -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "0.0.0"},
        },
    }


def _assert_content_type_contains(resp: Response, *expected_parts: str) -> None:
    """Assert response Content-Type contains all expected substrings (case-insensitive).

    This avoids brittle exact matches and header ordering issues between frameworks.
    """
    content_type = resp.headers.get("content-type", "").lower()
    for part in expected_parts:
        assert part.lower() in content_type, (
            f"Expected Content-Type to contain '{part}', got '{content_type or '<missing>'}'"
        )


def _assert_content_type_one_of(resp: Response, *allowed_types: str) -> None:
    """Assert response Content-Type contains at least one of the allowed types.

    Useful for Streamable HTTP where responses may be JSON or event-stream depending on
    environment and transport configuration.
    """
    content_type = resp.headers.get("content-type", "").lower()
    assert any(t.lower() in content_type for t in allowed_types), (
        f"Expected Content-Type to contain one of {allowed_types}, got '{content_type or '<missing>'}'"
    )


def _parse_mcp_response(resp: Response) -> dict[str, Any]:
    """Parse MCP response supporting both JSON and text/event-stream bodies.

    - If Content-Type contains application/json: return resp.json().
    - If Content-Type contains text/event-stream: extract the last JSON after a 'data: ' line.
    """
    ct = resp.headers.get("content-type", "").lower()
    if "application/json" in ct:
        payload: dict[str, Any] = resp.json()
        return payload
    if "text/event-stream" in ct:
        # Body is SSE-framed, e.g.: 'event: message\r\ndata: {..}\r\n\r\n'
        body = resp.text
        # Collect all lines starting with 'data:' and try the last one first
        data_lines = [line for line in body.splitlines() if line.startswith("data:")]
        assert data_lines, f"Expected at least one 'data:' line in SSE body, got: {body!r}"
        last_payload = data_lines[-1][len("data:") :].strip()
        parsed: dict[str, Any] = json.loads(last_payload)
        return parsed
    raise AssertionError(f"Unsupported Content-Type for MCP response: '{ct or '<missing>'}'")


def _first_text_block(payload: dict[str, Any]) -> str:
    """Return the text from the first content block in an MCP result, as string."""
    try:
        content = payload["result"]["content"][0]
        return str(content.get("text", ""))
    except Exception:
        return ""


async def _initialize(ac: AsyncClient) -> Response:
    # given
    body = _initialize_body()

    # when
    resp = await ac.post(
        "/mcp",
        json=body,
        headers=base_headers(),
    )

    # then
    assert resp.status_code == 200, resp.text
    # Streamable HTTP may return JSON or event-stream depending on mode; accept either
    _assert_content_type_one_of(resp, "application/json", "text/event-stream")
    assert "mcp-session-id" not in resp.headers, (
        f"Stateless mode must not return an mcp-session-id header, got {resp.headers.get('mcp-session-id')!r}"
    )
    return resp


async def _tools_list(ac: AsyncClient) -> dict[str, Any]:
    resp = await ac.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        headers=base_headers(),
    )
    assert resp.status_code == 200, resp.text
    data = _parse_mcp_response(resp)
    assert data.get("result"), data
    return data


@pytest_asyncio.fixture(scope="function")
async def asgi_client() -> AsyncIterator[AsyncClient]:
    """
    Creates a test client using the App Factory pattern.
    This ensures each test gets a fresh, isolated app instance, solving state conflicts.
    """
    app = create_app()
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver", timeout=30.0) as ac:
            yield ac


async def test_streamable_http_initialize_returns_utf8_and_session_id(asgi_client: AsyncClient) -> None:
    # given
    body = _initialize_body()

    # when
    resp = await asgi_client.post("/mcp", json=body, headers=base_headers())

    # then
    assert resp.status_code == 200, resp.text
    _assert_content_type_one_of(resp, "application/json", "text/event-stream")
    assert "mcp-session-id" not in resp.headers


async def test_streamable_http_tools_list_then_transcribe_local_with_monkeypatch(
    monkeypatch: pytest.MonkeyPatch, temp_audio_file: str, asgi_client: AsyncClient
) -> None:
    # given
    monkeypatch.setattr(mcp_server_module, "local_speech_transcription", _fake_local_transcription)

    # Mock download_to_temp_async to return the temp_audio_file path directly
    async def _fake_download(uri: str) -> str:
        return temp_audio_file

    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)

    await _initialize(asgi_client)
    await _tools_list(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {
            "name": "transcribe_local",
            "arguments": {
                "audio_uri": f"file://{temp_audio_file}",
                "model": "Systran/faster-whisper-large-v3",
                "language": "en",
                "with_timestamps": False,
            },
        },
    }

    # when
    resp = await asgi_client.post(
        "/mcp",
        json=req,
        headers=base_headers(),
    )

    # then
    assert resp.status_code == 200, resp.text
    # Streamable HTTP may return JSON or event-stream; accept either
    _assert_content_type_one_of(resp, "application/json", "text/event-stream")
    payload = _parse_mcp_response(resp)
    content = payload["result"]["content"][0]
    assert content["type"] == "text"
    inner = json.loads(content["text"])
    assert inner == {
        "status": "success",
        "source": "local",
        "model": "Systran/faster-whisper-large-v3",
        "language": "en",
        "transcription": "to look like just like a basket",
    }


async def test_streamable_http_health_tool(asgi_client: AsyncClient) -> None:
    # given
    await _initialize(asgi_client)
    await _tools_list(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 10,
        "method": "tools/call",
        "params": {"name": "health", "arguments": {}},
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    assert resp.status_code == 200, resp.text
    _assert_content_type_one_of(resp, "application/json", "text/event-stream")
    payload = _parse_mcp_response(resp)
    content = payload["result"]["content"][0]
    assert content["type"] == "text"
    # Some environments may wrap as JSON string; accept substring match
    assert "ok" in str(content.get("text", "")).lower()


async def test_streamable_http_transcribe_openai_with_monkeypatch(
    monkeypatch: pytest.MonkeyPatch, temp_audio_file: str, asgi_client: AsyncClient
) -> None:
    # given
    def _fake_openai_transcription(*, audio_file_path: str, model: str, language: str) -> str:
        return "OPENAI OK"

    monkeypatch.setattr(mcp_server_module, "openai_speech_transcription", _fake_openai_transcription)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test")

    async def _fake_download(uri: str) -> str:
        return temp_audio_file

    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)

    await _initialize(asgi_client)
    await _tools_list(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 11,
        "method": "tools/call",
        "params": {
            "name": "transcribe_openai",
            "arguments": {
                "audio_uri": f"file://{temp_audio_file}",
                "model": "whisper-1",
                "language": "en",
            },
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    assert resp.status_code == 200, resp.text
    _assert_content_type_one_of(resp, "application/json", "text/event-stream")
    payload = _parse_mcp_response(resp)
    content = payload["result"]["content"][0]
    assert content["type"] == "text"
    inner = json.loads(content["text"])
    assert inner == {
        "status": "success",
        "source": "openai",
        "model": "whisper-1",
        "language": "en",
        "transcription": "OPENAI OK",
    }


async def test_streamable_http_transcribe_hf_with_monkeypatch(
    monkeypatch: pytest.MonkeyPatch, temp_audio_file: str, asgi_client: AsyncClient
) -> None:
    # given
    def _fake_hf_transcription(*, audio_file_path: str, model: str, provider: str) -> str:
        return "HF OK"

    monkeypatch.setattr(mcp_server_module, "hf_speech_transcription", _fake_hf_transcription)
    monkeypatch.setattr(settings, "HF_TOKEN", "test")

    async def _fake_download(uri: str) -> str:
        return temp_audio_file

    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)

    await _initialize(asgi_client)
    await _tools_list(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 12,
        "method": "tools/call",
        "params": {
            "name": "transcribe_hf",
            "arguments": {
                "audio_uri": f"file://{temp_audio_file}",
                "model": "openai/whisper-large-v3",
                "hf_provider": "hf-inference",
            },
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    assert resp.status_code == 200, resp.text
    _assert_content_type_one_of(resp, "application/json", "text/event-stream")
    payload = _parse_mcp_response(resp)
    content = payload["result"]["content"][0]
    assert content["type"] == "text"
    inner = json.loads(content["text"])
    assert inner == {
        "status": "success",
        "source": "huggingface",
        "model": "openai/whisper-large-v3",
        "provider": "hf-inference",
        "transcription": "HF OK",
    }


async def test_streamable_http_transcribe_local_with_timestamps_true(
    monkeypatch: pytest.MonkeyPatch, temp_audio_file: str, asgi_client: AsyncClient
) -> None:
    # given
    async def _fake_segments(
        *, audio_file_path: str, model_path: str, language: str
    ) -> AsyncIterator[dict[str, Any]]:
        yield {"text": "one", "start": 0.0, "end": 0.5}
        yield {"text": "two", "start": 0.5, "end": 1.0}

    monkeypatch.setattr(mcp_server_module, "local_speech_transcription", _fake_segments)

    async def _fake_download(uri: str) -> str:
        return temp_audio_file

    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)

    await _initialize(asgi_client)
    await _tools_list(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 20,
        "method": "tools/call",
        "params": {
            "name": "transcribe_local",
            "arguments": {
                "audio_uri": f"file://{temp_audio_file}",
                "model": "Systran/faster-whisper-large-v3",
                "language": "en",
                "with_timestamps": True,
            },
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    assert resp.status_code == 200, resp.text
    _assert_content_type_one_of(resp, "application/json", "text/event-stream")
    payload = _parse_mcp_response(resp)
    content = payload["result"]["content"][0]
    assert content["type"] == "text"
    inner = json.loads(content["text"])
    assert inner == {
        "status": "success",
        "source": "local",
        "model": "Systran/faster-whisper-large-v3",
        "language": "en",
        "transcription": [
            {"text": "one", "timestamp": [0.0, 0.5]},
            {"text": "two", "timestamp": [0.5, 1.0]},
        ],
    }


async def test_streamable_http_transcribe_local_file_not_found(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, asgi_client: AsyncClient
) -> None:
    # given
    # A drive-lettered "X:/nope.wav" is absolute on Windows but relative on
    # POSIX (no drive concept there), so it doesn't fail for the same reason
    # on both hosts. tmp_path is always a real, absolute, host-native path
    # that just has no file at this name, so the pipeline fails identically
    # everywhere: not found, not a parsing quirk.
    missing_path = str(tmp_path / "nope.wav")

    async def _fake_download(uri: str) -> str:
        return missing_path

    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)

    await _initialize(asgi_client)
    await _tools_list(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 21,
        "method": "tools/call",
        "params": {
            "name": "transcribe_local",
            "arguments": {
                "audio_uri": (tmp_path / "nope.wav").as_uri(),
                "with_timestamps": True,
            },
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    assert resp.status_code == 200, resp.text
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    # ADR-002: generic OSError → redacted envelope; exception text never leaks.
    assert "internal:" in text
    assert "An unexpected error occurred" in text


async def test_streamable_http_transcribe_local_generator_value_error(
    monkeypatch: pytest.MonkeyPatch, temp_audio_file: str, asgi_client: AsyncClient
) -> None:
    # given
    async def _err_gen(
        *, audio_file_path: str, model_path: str, language: str, _fail: bool = True
    ) -> AsyncIterator[dict[str, Any]]:
        # _fail keeps a reachable yield so this stays an async generator
        # function (async-for over it is valid) while always raising first.
        if _fail:
            raise ValueError("bad local input")
        yield {}

    monkeypatch.setattr(mcp_server_module, "local_speech_transcription", _err_gen)

    async def _fake_download(uri: str) -> str:
        return temp_audio_file

    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)

    await _initialize(asgi_client)
    await _tools_list(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 22,
        "method": "tools/call",
        "params": {
            "name": "transcribe_local",
            "arguments": {
                "audio_uri": f"file://{temp_audio_file}",
                "model": "Systran/faster-whisper-large-v3",
                "language": "en",
                "with_timestamps": False,
            },
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    assert "bad local input" in text


async def test_streamable_http_transcribe_local_generator_generic_error(
    monkeypatch: pytest.MonkeyPatch, temp_audio_file: str, asgi_client: AsyncClient
) -> None:
    # given
    async def _err_gen2(
        *, audio_file_path: str, model_path: str, language: str, _fail: bool = True
    ) -> AsyncIterator[dict[str, Any]]:
        # _fail keeps a reachable yield so this stays an async generator
        # function (async-for over it is valid) while always raising first.
        if _fail:
            raise RuntimeError("boom")
        yield {}

    monkeypatch.setattr(mcp_server_module, "local_speech_transcription", _err_gen2)

    async def _fake_download(uri: str) -> str:
        return temp_audio_file

    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)

    await _initialize(asgi_client)
    await _tools_list(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 23,
        "method": "tools/call",
        "params": {
            "name": "transcribe_local",
            "arguments": {
                "audio_uri": f"file://{temp_audio_file}",
                "model": "Systran/faster-whisper-large-v3",
                "language": "en",
                "with_timestamps": False,
            },
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    assert "internal:" in text
    assert "An unexpected error occurred" in text


async def test_streamable_http_transcribe_openai_missing_api_key(
    monkeypatch: pytest.MonkeyPatch, temp_audio_file: str, asgi_client: AsyncClient
) -> None:
    # given
    # Unset key
    monkeypatch.setattr(settings, "OPENAI_API_KEY", None)

    async def _fake_download(uri: str) -> str:
        return temp_audio_file

    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)

    await _initialize(asgi_client)
    await _tools_list(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 30,
        "method": "tools/call",
        "params": {
            "name": "transcribe_openai",
            "arguments": {
                "audio_uri": f"file://{temp_audio_file}",
            },
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    assert "OPENAI_API_KEY is not configured" in text


async def test_streamable_http_transcribe_openai_file_not_found(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, asgi_client: AsyncClient
) -> None:
    # given
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test")

    await _initialize(asgi_client)
    await _tools_list(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 31,
        "method": "tools/call",
        "params": {
            "name": "transcribe_openai",
            "arguments": {
                "audio_uri": (tmp_path / "nope.wav").as_uri(),
            },
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    # file:// without MCP_FILE_URI_ROOT → ValueError → validation tool error.
    assert "validation:" in text
    assert "file" in text.lower()


async def test_streamable_http_transcribe_openai_raises_value_error(
    monkeypatch: pytest.MonkeyPatch, temp_audio_file: str, asgi_client: AsyncClient
) -> None:
    # given
    def _raise_value_error(*, audio_file_path: str, model: str, language: str) -> NoReturn:
        raise ValueError("openai bad")

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test")
    monkeypatch.setattr(mcp_server_module, "openai_speech_transcription", _raise_value_error)

    async def _fake_download(uri: str) -> str:
        return temp_audio_file

    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)

    await _initialize(asgi_client)
    await _tools_list(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 32,
        "method": "tools/call",
        "params": {
            "name": "transcribe_openai",
            "arguments": {
                "audio_uri": f"file://{temp_audio_file}",
                "model": "whisper-1",
                "language": "en",
            },
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    assert "openai bad" in text


async def test_streamable_http_transcribe_openai_raises_io_error(
    monkeypatch: pytest.MonkeyPatch, temp_audio_file: str, asgi_client: AsyncClient
) -> None:
    # given
    def _raise_io_error(*, audio_file_path: str, model: str, language: str) -> NoReturn:
        raise OSError("disk full")

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test")
    monkeypatch.setattr(mcp_server_module, "openai_speech_transcription", _raise_io_error)

    async def _fake_download(uri: str) -> str:
        return temp_audio_file

    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)

    await _initialize(asgi_client)
    await _tools_list(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 33,
        "method": "tools/call",
        "params": {
            "name": "transcribe_openai",
            "arguments": {
                "audio_uri": f"file://{temp_audio_file}",
                "model": "whisper-1",
                "language": "en",
            },
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    # ADR-002: IOError → redacted envelope; "disk full" must not leak.
    assert "disk full" not in text
    assert "internal:" in text


async def test_streamable_http_transcribe_openai_raises_generic_exception(
    monkeypatch: pytest.MonkeyPatch, temp_audio_file: str, asgi_client: AsyncClient
) -> None:
    # given
    def _raise_generic(*, audio_file_path: str, model: str, language: str) -> NoReturn:
        raise RuntimeError("explode")

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test")
    monkeypatch.setattr(mcp_server_module, "openai_speech_transcription", _raise_generic)

    async def _fake_download(uri: str) -> str:
        return temp_audio_file

    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)

    await _initialize(asgi_client)
    await _tools_list(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 34,
        "method": "tools/call",
        "params": {
            "name": "transcribe_openai",
            "arguments": {
                "audio_uri": f"file://{temp_audio_file}",
                "model": "whisper-1",
                "language": "pl",
            },
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    assert "explode" not in text
    assert "internal:" in text


async def test_streamable_http_transcribe_hf_missing_token(
    monkeypatch: pytest.MonkeyPatch, temp_audio_file: str, asgi_client: AsyncClient
) -> None:
    # given
    monkeypatch.setattr(settings, "HF_TOKEN", "")

    await _initialize(asgi_client)
    await _tools_list(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 40,
        "method": "tools/call",
        "params": {
            "name": "transcribe_hf",
            "arguments": {
                "audio_uri": f"file://{temp_audio_file}",
            },
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    assert "HF_TOKEN is not configured" in text


async def test_streamable_http_transcribe_hf_file_not_found(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, asgi_client: AsyncClient
) -> None:
    # given
    monkeypatch.setattr(settings, "HF_TOKEN", "test")

    # A drive-lettered "X:/nope.wav" is absolute on Windows but relative on
    # POSIX (no drive concept there), so it doesn't fail for the same reason
    # on both hosts. tmp_path is always a real, absolute, host-native path
    # that just has no file at this name, so the pipeline fails identically
    # everywhere: not found, not a parsing quirk.
    missing_path = str(tmp_path / "nope.wav")

    async def _fake_download(uri: str) -> str:
        return missing_path

    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)

    await _initialize(asgi_client)
    await _tools_list(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 41,
        "method": "tools/call",
        "params": {
            "name": "transcribe_hf",
            "arguments": {
                "audio_uri": (tmp_path / "nope.wav").as_uri(),
            },
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    assert "internal:" in text
    assert "An unexpected error occurred" in text


async def test_streamable_http_transcribe_hf_raises_value_error(
    monkeypatch: pytest.MonkeyPatch, temp_audio_file: str, asgi_client: AsyncClient
) -> None:
    # given
    def _raise_value_error_hf(*, audio_file_path: str, model: str, provider: str) -> NoReturn:
        raise ValueError("hf bad")

    monkeypatch.setattr(settings, "HF_TOKEN", "test")
    monkeypatch.setattr(mcp_server_module, "hf_speech_transcription", _raise_value_error_hf)

    async def _fake_download(uri: str) -> str:
        return temp_audio_file

    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)

    await _initialize(asgi_client)
    await _tools_list(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 42,
        "method": "tools/call",
        "params": {
            "name": "transcribe_hf",
            "arguments": {
                "audio_uri": f"file://{temp_audio_file}",
                "model": "openai/whisper-large-v3",
                "hf_provider": "hf-inference",
            },
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    assert "hf bad" in text


async def test_streamable_http_transcribe_hf_raises_io_error(
    monkeypatch: pytest.MonkeyPatch, temp_audio_file: str, asgi_client: AsyncClient
) -> None:
    # given
    def _raise_io_error_hf(*, audio_file_path: str, model: str, provider: str) -> NoReturn:
        raise OSError("network down")

    monkeypatch.setattr(settings, "HF_TOKEN", "test")
    monkeypatch.setattr(mcp_server_module, "hf_speech_transcription", _raise_io_error_hf)

    async def _fake_download(uri: str) -> str:
        return temp_audio_file

    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)

    await _initialize(asgi_client)
    await _tools_list(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 43,
        "method": "tools/call",
        "params": {
            "name": "transcribe_hf",
            "arguments": {
                "audio_uri": f"file://{temp_audio_file}",
                "model": "openai/whisper-large-v3",
                "hf_provider": "hf-inference",
            },
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    assert "network down" not in text
    assert "internal:" in text


async def test_streamable_http_transcribe_hf_raises_generic_exception(
    monkeypatch: pytest.MonkeyPatch, temp_audio_file: str, asgi_client: AsyncClient
) -> None:
    # given
    def _raise_generic_hf(*, audio_file_path: str, model: str, provider: str) -> NoReturn:
        raise RuntimeError("kaboom")

    monkeypatch.setattr(settings, "HF_TOKEN", "test")
    monkeypatch.setattr(mcp_server_module, "hf_speech_transcription", _raise_generic_hf)

    async def _fake_download(uri: str) -> str:
        return temp_audio_file

    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)

    await _initialize(asgi_client)
    await _tools_list(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 44,
        "method": "tools/call",
        "params": {
            "name": "transcribe_hf",
            "arguments": {
                "audio_uri": f"file://{temp_audio_file}",
                "model": "openai/whisper-large-v3",
                "hf_provider": "hf-inference",
            },
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    assert "kaboom" not in text
    assert "internal:" in text


async def test_transcribe_local_validation_error_missing_uri(asgi_client: AsyncClient) -> None:
    # given
    await _initialize(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 50,
        "method": "tools/call",
        "params": {
            "name": "transcribe_local",
            "arguments": {
                # Missing audio_uri
                "model": "base",
                "language": "en",
            },
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    # FastMCP/Pydantic will likely raise an internal validation error returned in the result or as an JSON-RPC error
    # We check if the result indicates failure or error
    if "error" in payload:
        # JSON-RPC error
        assert "Invalid params" in payload["error"]["message"] or "Validation" in payload["error"]["message"]
    else:
        # Tool execution error
        text = _first_text_block(payload)
        # Expecting indication of missing field
        assert "audio_uri" in text or "required" in text or "URI not provided" in text


async def test_transcribe_local_download_failure(
    monkeypatch: pytest.MonkeyPatch, asgi_client: AsyncClient
) -> None:
    # given
    async def _fail_download(uri: str) -> str:
        raise ValueError("Download Failed")

    # Patch download_to_temp_async in mcp_server_module
    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fail_download)

    await _initialize(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 51,
        "method": "tools/call",
        "params": {
            "name": "transcribe_local",
            "arguments": {"audio_uri": "http://fail.com/audio.wav", "model": "base", "language": "en"},
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    assert "Error" in text or "Failed" in text
    assert "Download Failed" in text


async def test_transcribe_openai_missing_api_key_check(
    monkeypatch: pytest.MonkeyPatch, asgi_client: AsyncClient
) -> None:
    # given
    # Patch the actual settings object in src.config.config
    monkeypatch.setattr("src.config.config.settings.OPENAI_API_KEY", None)

    await _initialize(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 52,
        "method": "tools/call",
        "params": {
            "name": "transcribe_openai",
            "arguments": {"audio_uri": "file://test.wav"},
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    assert "OPENAI_API_KEY is not configured" in text


async def test_transcribe_hf_missing_token_check(
    monkeypatch: pytest.MonkeyPatch, asgi_client: AsyncClient
) -> None:
    # given
    # Patch the actual settings object in src.config.config
    monkeypatch.setattr("src.config.config.settings.HF_TOKEN", None)

    await _initialize(asgi_client)

    req = {
        "jsonrpc": "2.0",
        "id": 53,
        "method": "tools/call",
        "params": {
            "name": "transcribe_hf",
            "arguments": {"audio_uri": "file://test.wav", "model": "base", "hf_provider": "hf-inference"},
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    assert "HF_TOKEN is not configured" in text


async def _call_tool_with_empty_uri(
    asgi_client: AsyncClient, tool_name: str, extra: dict[str, Any] | None = None
) -> str:
    await _initialize(asgi_client)
    arguments = {"audio_uri": ""}
    if extra:
        arguments.update(extra)
    req = {
        "jsonrpc": "2.0",
        "id": 60,
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments},
    }
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())
    payload = _parse_mcp_response(resp)
    return _first_text_block(payload)


async def test_transcribe_local_empty_uri_returns_validation_error(asgi_client: AsyncClient) -> None:
    # given
    tool_name = "transcribe_local"

    # when
    text = await _call_tool_with_empty_uri(asgi_client, tool_name)

    # then
    assert "validation:" in text
    assert "URI not provided" in text


async def test_transcribe_openai_empty_uri_returns_validation_error(
    monkeypatch: pytest.MonkeyPatch, asgi_client: AsyncClient
) -> None:
    # given
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test")

    # when
    text = await _call_tool_with_empty_uri(asgi_client, "transcribe_openai")

    # then
    assert "validation:" in text
    assert "URI not provided" in text


async def test_transcribe_hf_empty_uri_returns_validation_error(
    monkeypatch: pytest.MonkeyPatch, asgi_client: AsyncClient
) -> None:
    # given
    monkeypatch.setattr(settings, "HF_TOKEN", "test")

    # when
    text = await _call_tool_with_empty_uri(asgi_client, "transcribe_hf")

    # then
    assert "validation:" in text
    assert "URI not provided" in text


async def test_transcribe_audacity_empty_uri_returns_validation_error(asgi_client: AsyncClient) -> None:
    # given
    tool_name = "transcribe_audacity"

    # when
    text = await _call_tool_with_empty_uri(asgi_client, tool_name)

    # then
    assert "validation:" in text
    assert "URI not provided" in text


async def test_transcribe_audacity_no_tracks_returns_validation_error(
    monkeypatch: pytest.MonkeyPatch, temp_audio_file: str, asgi_client: AsyncClient
) -> None:
    # given
    async def _fake_download(uri: str) -> str:
        return temp_audio_file

    def _no_tracks(zip_path: str, extraction_dir: str) -> dict[str, str]:
        return {}

    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)
    monkeypatch.setattr(mcp_server_module, "AUDACITY_ZIP", replace(AUDACITY_ZIP, extract_tracks=_no_tracks))

    await _initialize(asgi_client)
    req = {
        "jsonrpc": "2.0",
        "id": 70,
        "method": "tools/call",
        "params": {
            "name": "transcribe_audacity",
            "arguments": {"audio_uri": f"file://{temp_audio_file}"},
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    assert "validation:" in text
    assert "No usable audio tracks" in text


async def test_transcribe_audacity_success(
    monkeypatch: pytest.MonkeyPatch, temp_audio_file: str, asgi_client: AsyncClient
) -> None:
    # given
    async def _fake_download(uri: str) -> str:
        return temp_audio_file

    def _two_tracks(zip_path: str, extraction_dir: str) -> dict[str, str]:
        return {"track1": "track1.wav", "track2": "track2.wav"}

    async def _fake_merge(
        *, tracks: dict[str, str], provider: str, model: str, language: str, hf_provider: str
    ) -> str:
        return "merged transcript"

    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)
    monkeypatch.setattr(mcp_server_module, "AUDACITY_ZIP", replace(AUDACITY_ZIP, extract_tracks=_two_tracks))
    monkeypatch.setattr(mcp_server_module, "transcribe_and_merge_tracks", _fake_merge)

    await _initialize(asgi_client)
    req = {
        "jsonrpc": "2.0",
        "id": 71,
        "method": "tools/call",
        "params": {
            "name": "transcribe_audacity",
            "arguments": {
                "audio_uri": f"file://{temp_audio_file}",
                "provider": "local",
                "language": "en",
            },
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    inner = json.loads(text)
    assert inner == {
        "status": "success",
        "source": "local",
        "model": "Systran/faster-whisper-large-v3",
        "language": "en",
        "transcription": "merged transcript",
    }


async def test_transcribe_audacity_propagates_runtime_error_as_internal_error(
    monkeypatch: pytest.MonkeyPatch, temp_audio_file: str, asgi_client: AsyncClient
) -> None:
    # given
    async def _fake_download(uri: str) -> str:
        return temp_audio_file

    def _boom(zip_path: str, extraction_dir: str) -> dict[str, str]:
        raise RuntimeError("zip corrupt")

    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)
    monkeypatch.setattr(mcp_server_module, "AUDACITY_ZIP", replace(AUDACITY_ZIP, extract_tracks=_boom))

    await _initialize(asgi_client)
    req = {
        "jsonrpc": "2.0",
        "id": 72,
        "method": "tools/call",
        "params": {
            "name": "transcribe_audacity",
            "arguments": {"audio_uri": f"file://{temp_audio_file}"},
        },
    }

    # when
    resp = await asgi_client.post("/mcp", json=req, headers=base_headers())

    # then
    payload = _parse_mcp_response(resp)
    text = _first_text_block(payload)
    assert "zip corrupt" not in text
    assert "internal:" in text


# --- the audio length is measured outside the event loop -------------------

SINGLE_FILE_TOOLS = ["transcribe_local", "transcribe_openai", "transcribe_hf"]


def _fake_remote_transcription(**_kwargs: object) -> str:
    return "REMOTE OK"


@pytest.mark.parametrize("tool_name", SINGLE_FILE_TOOLS)
async def test_single_file_tool_measures_the_audio_length_outside_the_event_loop(
    monkeypatch: pytest.MonkeyPatch, temp_audio_file: str, tool_name: str
) -> None:
    # given
    outside_loop: list[bool] = []

    def measure(_path: str) -> float:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            outside_loop.append(True)
        else:
            outside_loop.append(False)
        return 1.0

    async def _fake_download(_uri: str) -> str:
        return temp_audio_file

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test")
    monkeypatch.setattr(settings, "HF_TOKEN", "test")
    monkeypatch.setattr(mcp_server_module, "download_to_temp_async", _fake_download)
    monkeypatch.setattr(mcp_server_module, "local_speech_transcription", _fake_local_transcription)
    monkeypatch.setattr(mcp_server_module, "openai_speech_transcription", _fake_remote_transcription)
    monkeypatch.setattr(mcp_server_module, "hf_speech_transcription", _fake_remote_transcription)
    monkeypatch.setattr(mcp_server_module, "probe_audio_duration_seconds", measure)

    # when
    async with Client(mcp_server_module.mcp) as client:
        result = await client.call_tool(
            tool_name, {"audio_uri": "https://example.com/a.wav"}, raise_on_error=False
        )

    # then
    assert result.is_error is False
    assert outside_loop == [True]
