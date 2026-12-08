import logging
from pathlib import Path, PurePosixPath

from src.config.config import settings
from src.transcription.audio_conversion import VALID_AUDIO_EXTS, convert_and_normalize, safe_token
from src.transcription.safe_zip import safe_zip_extract, zip_member_names

logger = logging.getLogger(__name__)

NO_AUDIO_TRACK_MESSAGE = "The zip holds no audio track."

_MACOS_METADATA_FOLDER = "__MACOSX"
_MACOS_METADATA_PREFIX = "._"
_WINDOWS_FOLDER_SEPARATOR = "\\"

TRACK_AUDIO_EXTS = VALID_AUDIO_EXTS | {".aac", ".opus"}


def _member_path(member_name: str) -> PurePosixPath:
    return PurePosixPath(member_name.replace(_WINDOWS_FOLDER_SEPARATOR, "/"))


def speaker_name_from_file_name(file_name: str) -> str:
    return _member_path(file_name).stem


def _is_audio_track(member_name: str) -> bool:
    member = _member_path(member_name)
    if _MACOS_METADATA_FOLDER in member.parts or member.name.startswith(_MACOS_METADATA_PREFIX):
        return False
    return member.suffix.lower() in TRACK_AUDIO_EXTS


def _check_track_count(audio_members: list[str]) -> None:
    cap = settings.MAX_SPEAKER_TRACKS
    if len(audio_members) > cap:
        raise ValueError(f"The zip holds more than {cap} speaker tracks.")


def _member_by_speaker(audio_members: list[str]) -> dict[str, str]:
    member_by_speaker: dict[str, str] = {}
    for member_name in sorted(audio_members):
        speaker = speaker_name_from_file_name(member_name)
        if speaker in member_by_speaker:
            raise ValueError(
                f"Two tracks give the same speaker name '{speaker}': "
                f"'{member_by_speaker[speaker]}' and '{member_name}'. Name each file after one person."
            )
        member_by_speaker[speaker] = member_name
    return member_by_speaker


def _convert_track(source: Path, track_index: int, extraction_dir: str) -> str:
    track_wav = str(Path(extraction_dir).resolve() / f"track_{track_index}_{safe_token()}.wav")
    convert_and_normalize(str(source), track_wav)
    return track_wav


def extract_tracks_from_zip(zip_path: str, extraction_dir: str) -> dict[str, str]:
    """Unpack the audio files of a zip of one audio file per speaker and convert each to 16 kHz mono wav.

    The entry count, the speaker track count and the speaker names are checked on the entry list before
    anything is unpacked, and only the audio files are unpacked.

    Returns:
        the wav path of every track keyed by its speaker name, empty when the zip holds no audio.

    Raises:
        ValueError: when the file is not a valid zip, holds more than MAX_ZIP_ENTRIES entries or more
            than MAX_SPEAKER_TRACKS audio files, two tracks give the same speaker name, or a member escapes
            the folder.
        FileSizeExceededError: when the audio files unpack to more than MAX_ZIP_UNCOMPRESSED_BYTES.
    """

    audio_members = [name for name in zip_member_names(zip_path) if _is_audio_track(name)]
    _check_track_count(audio_members)
    member_by_speaker = _member_by_speaker(audio_members)
    extracted = safe_zip_extract(zip_path, extraction_dir, members=set(member_by_speaker.values()))
    logger.info(f"Found {len(member_by_speaker)} audio tracks in the zip.")
    return {
        speaker: _convert_track(extracted[member_name], track_index, extraction_dir)
        for track_index, (speaker, member_name) in enumerate(member_by_speaker.items())
    }
