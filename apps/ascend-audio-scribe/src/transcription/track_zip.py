from collections.abc import Callable
from dataclasses import dataclass

from src.transcription.audacity_parser import NO_USABLE_TRACK_MESSAGE, extract_tracks_from_aup
from src.transcription.tracks_parser import NO_AUDIO_TRACK_MESSAGE, extract_tracks_from_zip


@dataclass(frozen=True, slots=True)
class TrackZipKind:
    """One kind of multi-track zip, shared by the REST route and the MCP tool that read it."""

    extract_tracks: Callable[[str, str], dict[str, str]]
    temp_dir_prefix: str
    no_tracks_message: str


AUDACITY_ZIP = TrackZipKind(
    extract_tracks=extract_tracks_from_aup,
    temp_dir_prefix="audacity_",
    no_tracks_message=NO_USABLE_TRACK_MESSAGE,
)

TRACKS_ZIP = TrackZipKind(
    extract_tracks=extract_tracks_from_zip,
    temp_dir_prefix="tracks_",
    no_tracks_message=NO_AUDIO_TRACK_MESSAGE,
)
