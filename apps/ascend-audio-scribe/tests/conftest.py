from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping


def zip_bytes(members: Mapping[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buffer.getvalue()


def write_zip(zip_path: Path, members: Mapping[str, bytes]) -> None:
    zip_path.write_bytes(zip_bytes(members))


_DAMAGED_MEMBER = "Anna.m4a"
_DAMAGED_MEMBER_DATA_OFFSET = 30 + len(_DAMAGED_MEMBER)


def _one_member_zip(compression: int) -> bytearray:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as zf:
        zf.writestr(_DAMAGED_MEMBER, b"Anna speaks here " * 20)
    return bytearray(buffer.getvalue())


def _bad_checksum_zip() -> bytes:
    raw = _one_member_zip(zipfile.ZIP_STORED)
    raw[_DAMAGED_MEMBER_DATA_OFFSET] ^= 0xFF
    return bytes(raw)


def _bad_compressed_data_zip() -> bytes:
    raw = _one_member_zip(zipfile.ZIP_DEFLATED)
    raw[_DAMAGED_MEMBER_DATA_OFFSET : _DAMAGED_MEMBER_DATA_OFFSET + 6] = b"\xff" * 6
    return bytes(raw)


INVALID_ZIP_DETAIL = "The file is not a valid zip."

INVALID_ZIPS: dict[str, bytes] = {
    "not_a_zip": b"RIFF this is a recording, not a zip",
    "cut_short": bytes(_one_member_zip(zipfile.ZIP_STORED)[:200]),
    "bad_checksum": _bad_checksum_zip(),
    "bad_compressed_data": _bad_compressed_data_zip(),
}


def copy_source(input_path: str, output_path: str) -> None:
    Path(output_path).write_bytes(Path(input_path).read_bytes())


class SegmentsOfTrack:
    """Fake local transcription that answers the segments listed for the bytes of the track file."""

    def __init__(self, segments_by_source: Mapping[bytes, list[dict[str, Any]]]) -> None:
        self._segments_by_source = segments_by_source

    def __call__(self, audio_file_path: str, model_path: str, language: str) -> AsyncIterator[dict[str, Any]]:
        return self._segments(self._segments_by_source[Path(audio_file_path).read_bytes()])

    async def _segments(self, segments: list[dict[str, Any]]) -> AsyncIterator[dict[str, Any]]:
        for segment in segments:
            yield dict(segment)
