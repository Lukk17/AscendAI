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
