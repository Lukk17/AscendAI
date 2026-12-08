import logging
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import Element

from defusedxml import ElementTree  # XXE / billion-laughs hardening for untrusted XML

from src.observability.metrics import AUDACITY_TRACKS_EXTRACTED_TOTAL
from src.transcription.audio_conversion import (
    TARGET_SAMPLE_RATE,
    VALID_AUDIO_EXTS,
    convert_and_normalize,
    normalize_args,
    read_audio_duration_seconds,
    run_ffmpeg,
    safe_token,
)
from src.transcription.safe_zip import safe_zip_extract

logger = logging.getLogger(__name__)

NO_USABLE_TRACK_MESSAGE = "No usable audio tracks found in the uploaded Audacity project."


def _find_elements(element: Element, tag_name: str) -> Iterator[Element]:
    for child in element.iter():
        tag = child.tag
        if tag == tag_name or ("}" in tag and tag.split("}", 1)[1] == tag_name):
            yield child


def _generate_silence(output_path: str, duration_seconds: float) -> None:
    args = [
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"anullsrc=r={TARGET_SAMPLE_RATE}:cl=mono",
        "-t",
        f"{duration_seconds:.6f}",
        *normalize_args(),
        output_path,
    ]
    run_ffmpeg(args)


def _write_concat_list(file_paths: list[str], list_file_path: str) -> None:
    with Path(list_file_path).open("w", encoding="utf-8") as f:
        for path in file_paths:
            safe_path = path.replace("\\", "/")
            f.write(f"file '{safe_path}'\n")


def _concat_via_list(concat_list_path: str, output_path: str, normalize: bool = True) -> None:
    args = ["-y", "-f", "concat", "-safe", "0", "-i", concat_list_path]
    if normalize:
        args += normalize_args()
    else:
        args += ["-c", "copy"]
    args.append(output_path)
    run_ffmpeg(args)


def _assemble_clip_blocks(
    au_files: list[str], au_file_map: dict[str, str], clip_index: int, extraction_dir: str
) -> str | None:
    valid_paths = [au_file_map[name] for name in au_files if name in au_file_map]
    if len(valid_paths) != len(au_files):
        missing_count = len(au_files) - len(valid_paths)
        logger.warning(
            f"Could not find {missing_count} of {len(au_files)} audio block files of clip {clip_index + 1}."
        )

    if not valid_paths:
        return None

    clip_wav = str(Path(extraction_dir) / f"clip_{clip_index}_{safe_token()}.wav")
    if len(valid_paths) == 1:
        convert_and_normalize(valid_paths[0], clip_wav)
        return clip_wav

    concat_list = str(Path(extraction_dir) / f"clip_{clip_index}_list.txt")
    _write_concat_list(valid_paths, concat_list)
    _concat_via_list(concat_list, clip_wav, normalize=True)
    return clip_wav


def _build_track_from_clips(
    clips: list[dict[str, Any]], au_file_map: dict[str, str], track_idx: int, extraction_dir: str
) -> str | None:
    clips.sort(key=lambda c: float(c["offset"]))

    assembled_parts: list[str] = []
    current_time_sec = 0.0

    for clip_idx, clip in enumerate(clips):
        offset_sec = float(clip["offset"])

        gap_sec = offset_sec - current_time_sec
        if gap_sec > 0.001:
            gap_path = str(Path(extraction_dir) / f"gap_{track_idx}_{clip_idx}_{safe_token()}.wav")
            _generate_silence(gap_path, gap_sec)
            assembled_parts.append(gap_path)

        au_files = clip["au_files"]
        clip_wav = _assemble_clip_blocks(au_files, au_file_map, clip_idx, extraction_dir)
        if not clip_wav:
            continue

        assembled_parts.append(clip_wav)
        current_time_sec = offset_sec + read_audio_duration_seconds(clip_wav)

    if not assembled_parts:
        return None

    track_wav = str(Path(extraction_dir) / f"track_{track_idx}_{safe_token()}.wav")
    if len(assembled_parts) == 1:
        Path(assembled_parts[0]).rename(track_wav)
        return track_wav

    final_list = str(Path(extraction_dir) / f"track_{track_idx}_final_list.txt")
    _write_concat_list(assembled_parts, final_list)
    _concat_via_list(final_list, track_wav, normalize=False)
    return track_wav


def _find_single_aup_path(extraction_dir: str) -> str:
    aup_files = [
        str(Path(root_dir) / f)
        for root_dir, _, files in os.walk(extraction_dir)
        for f in files
        if f.endswith(".aup")
    ]

    if not aup_files:
        raise ValueError("No .aup file found in the ZIP folder.")
    if len(aup_files) > 1:
        raise ValueError("Multiple .aup files found in the ZIP! Expected exactly one project.")
    return aup_files[0]


def _build_au_file_map(aup_dir: str) -> dict[str, str]:
    return {
        f: str(Path(root_dir) / f)
        for root_dir, _, files in os.walk(aup_dir)
        for f in files
        if Path(f).suffix.lower() in VALID_AUDIO_EXTS
    }


def _parse_aup_root(aup_path: str) -> Element:
    tree = ElementTree.parse(aup_path)
    xml_root: Element | None = tree.getroot()
    if xml_root is None:
        raise ValueError("AUP file has no root element")
    return xml_root


def extract_tracks_from_aup(zip_path: str, extraction_dir: str) -> dict[str, str]:
    logger.info("Extracting the Audacity project zip.")
    safe_zip_extract(zip_path, extraction_dir)

    aup_path = _find_single_aup_path(extraction_dir)
    aup_dir = str(Path(aup_path).parent)
    au_file_map = _build_au_file_map(aup_dir)

    xml_root = _parse_aup_root(aup_path)
    rate = float(xml_root.attrib.get("rate", 44100.0))

    tracks: dict[str, str] = {}
    imports = list(_find_elements(xml_root, "import"))
    if imports:
        tracks = _process_craig_imports(imports, au_file_map, extraction_dir, rate, tracks)
    else:
        wavetracks = list(_find_elements(xml_root, "wavetrack"))
        tracks = _process_standard_wavetracks(wavetracks, au_file_map, extraction_dir, tracks)

    if tracks:
        AUDACITY_TRACKS_EXTRACTED_TOTAL.inc(len(tracks))
    return tracks


def _process_craig_imports(
    imports: list[Element],
    au_file_map: dict[str, str],
    extraction_dir: str,
    rate: float,
    tracks: dict[str, str],
) -> dict[str, str]:
    del rate  # The Craig path overrides offset directly; rate is informational only.
    total_tracks = len(imports)
    logger.info(f"Found {total_tracks} Craig/import tracks in the project.")
    for track_idx, imp in enumerate(imports):
        track_label = f"{track_idx + 1}/{total_tracks}"
        filename = imp.attrib.get("filename")
        if not filename:
            continue

        offset_sec = float(imp.attrib.get("offset", 0.0))
        track_name = Path(filename).stem

        found_path = au_file_map.get(filename) or au_file_map.get(Path(filename).name)
        if not found_path:
            logger.warning(f"Could not find the imported file of track {track_label}.")
            continue

        track_wav_path = str(Path(extraction_dir) / f"track_{track_idx}_{safe_token()}.wav")
        offset_ms = int(offset_sec * 1000)

        track_start = time.monotonic()
        convert_and_normalize(found_path, track_wav_path, offset_ms)
        logger.info(f"Track {track_label} extracted in {time.monotonic() - track_start:.2f}s")

        tracks[track_name] = track_wav_path

    return tracks


def _process_standard_wavetracks(
    wavetracks: list[Element],
    au_file_map: dict[str, str],
    extraction_dir: str,
    tracks: dict[str, str],
) -> dict[str, str]:
    total_tracks = len(wavetracks)
    logger.info(f"Found {total_tracks} Standard Audacity tracks in the project.")

    for track_idx, track in enumerate(wavetracks):
        track_name = track.attrib.get("name", f"Track_{track_idx + 1}")
        track_label = f"{track_idx + 1}/{total_tracks}"
        logger.info(f"Processing track {track_label}.")
        track_start = time.monotonic()

        clips = _parse_clips_from_track(track)
        track_wav = _build_track_from_clips(clips, au_file_map, track_idx, extraction_dir)

        if track_wav:
            logger.info(f"Track {track_label} extracted in {time.monotonic() - track_start:.2f}s")
            tracks[track_name] = track_wav
        else:
            logger.info(f"Track {track_label} is empty. Skipping.")

    return tracks


def _parse_clips_from_track(track: Element) -> list[dict[str, object]]:
    clips: list[dict[str, object]] = []
    for clip in _find_elements(track, "waveclip"):
        offset_sec = float(clip.attrib.get("offset", 0.0))
        au_files_in_clip: list[str] = []

        blocks = list(_find_elements(clip, "waveblock"))
        blocks.sort(key=lambda b: int(b.attrib.get("start", 0)))

        for block in blocks:
            for simplefile in _find_elements(block, "simpleblockfile"):
                filename = simplefile.attrib.get("filename")
                if filename:
                    au_files_in_clip.append(filename)

            for aliasfile in _find_elements(block, "pcmaliasblockfile"):
                filename = aliasfile.attrib.get("aliasfile")
                if filename:
                    au_files_in_clip.append(Path(filename).name)

        clips.append({"offset": offset_sec, "au_files": au_files_in_clip})
    return clips
