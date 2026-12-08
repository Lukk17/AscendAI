import logging
import zipfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from defusedxml import ElementTree

from src.transcription import audacity_parser as ap
from tests.conftest import write_zip


def test_generate_silence(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(ap, "run_ffmpeg", MagicMock())

    # when / then
    ap._generate_silence("silence.wav", 0.5)


def test_write_and_concat_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    list_path = tmp_path / "list.txt"

    # when
    ap._write_concat_list([str(tmp_path / "a.wav"), str(tmp_path / "b.wav")], str(list_path))

    # then
    body = list_path.read_text(encoding="utf-8")
    assert "a.wav" in body
    assert "b.wav" in body


def test_concat_via_list_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(ap, "run_ffmpeg", MagicMock())
    ap._concat_via_list("list.txt", "out.wav", normalize=False)

    # when / then
    ap._concat_via_list("list.txt", "out.wav", normalize=True)


def test_assemble_clip_blocks_single(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # given
    monkeypatch.setattr(ap, "convert_and_normalize", MagicMock())

    # when
    out = ap._assemble_clip_blocks(["one.au"], {"one.au": "/tmp/one.au"}, 0, str(tmp_path))

    # then
    assert out is not None


def test_assemble_clip_blocks_concat(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # given
    monkeypatch.setattr(ap, "_write_concat_list", MagicMock())
    monkeypatch.setattr(ap, "_concat_via_list", MagicMock())

    # when
    out = ap._assemble_clip_blocks(
        ["a.au", "b.au"],
        {"a.au": "/x/a.au", "b.au": "/x/b.au"},
        1,
        str(tmp_path),
    )

    # then
    assert out is not None


def test_assemble_clip_blocks_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # when / then
    assert ap._assemble_clip_blocks(["missing.au"], {}, 0, str(tmp_path)) is None


def test_build_track_from_clips_empty(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # when / then
    assert ap._build_track_from_clips([], {}, 0, str(tmp_path)) is None


def test_build_track_from_clips_single_with_gap(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # given
    monkeypatch.setattr(ap, "_generate_silence", MagicMock())
    monkeypatch.setattr(ap, "_assemble_clip_blocks", MagicMock(return_value=str(tmp_path / "clip.wav")))
    monkeypatch.setattr(ap, "read_audio_duration_seconds", MagicMock(return_value=1.0))
    monkeypatch.setattr(ap, "_write_concat_list", MagicMock())
    monkeypatch.setattr(ap, "_concat_via_list", MagicMock())
    (tmp_path / "clip.wav").write_bytes(b"x")
    clips = [{"offset": 0.5, "au_files": ["x.au"]}]

    # when
    out = ap._build_track_from_clips(clips, {"x.au": str(tmp_path / "x")}, 0, str(tmp_path))

    # then
    assert out is not None


def test_build_track_from_clips_multi_concat(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # given
    paths = [str(tmp_path / f"c{i}.wav") for i in range(3)]
    for p in paths:
        Path(p).write_bytes(b"x")
    monkeypatch.setattr(ap, "_generate_silence", MagicMock())
    monkeypatch.setattr(ap, "_assemble_clip_blocks", MagicMock(side_effect=paths))
    monkeypatch.setattr(ap, "read_audio_duration_seconds", MagicMock(return_value=1.0))
    monkeypatch.setattr(ap, "_write_concat_list", MagicMock())
    monkeypatch.setattr(ap, "_concat_via_list", MagicMock())
    clips = [
        {"offset": 0.0, "au_files": ["a.au"]},
        {"offset": 1.0, "au_files": ["b.au"]},
        {"offset": 2.0, "au_files": ["c.au"]},
    ]

    # when
    out = ap._build_track_from_clips(clips, {f"{name}.au": "/x" for name in "abc"}, 0, str(tmp_path))

    # then
    assert out is not None


def test_build_track_from_clips_skips_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # given
    monkeypatch.setattr(ap, "_assemble_clip_blocks", MagicMock(return_value=None))
    clips = [{"offset": 0.0, "au_files": ["x.au"]}]

    # when
    out = ap._build_track_from_clips(clips, {}, 0, str(tmp_path))

    # then
    assert out is None


def _build_minimal_aup_zip(zip_path: Path, *, kind: str) -> None:
    """Create a minimal valid Audacity project zip for parser exercising."""
    if kind == "craig":
        aup_xml = (
            '<?xml version="1.0"?>'
            '<project xmlns="http://audacity.sourceforge.net/xml/" rate="44100.0">'
            '  <import filename="speaker_a.wav" offset="0.0"/>'
            "</project>"
        )
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("project.aup", aup_xml)
            zf.writestr("speaker_a.wav", b"\x00" * 16)
    elif kind == "wavetrack":
        aup_xml = (
            '<?xml version="1.0"?>'
            '<project xmlns="http://audacity.sourceforge.net/xml/" rate="44100.0">'
            '  <wavetrack name="Track1">'
            '    <waveclip offset="0.0">'
            '      <waveblock start="0">'
            '        <simpleblockfile filename="b0.au"/>'
            "      </waveblock>"
            "    </waveclip>"
            "  </wavetrack>"
            "</project>"
        )
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("project.aup", aup_xml)
            zf.writestr("b0.au", b"\x00" * 16)


def test_extract_tracks_no_aup_in_zip(tmp_path: Path) -> None:
    # given
    zip_path = tmp_path / "no_aup.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("foo.txt", b"x")
    out = tmp_path / "out"
    out.mkdir()

    # when / then
    with pytest.raises(ValueError, match=r"No .aup"):
        ap.extract_tracks_from_aup(str(zip_path), str(out))


def test_extract_tracks_multiple_aups(tmp_path: Path) -> None:
    # given
    zip_path = tmp_path / "multi.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("a.aup", b"<x/>")
        zf.writestr("b.aup", b"<x/>")
    out = tmp_path / "out"
    out.mkdir()

    # when / then
    with pytest.raises(ValueError, match="Multiple"):
        ap.extract_tracks_from_aup(str(zip_path), str(out))


def test_extract_tracks_craig_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    zip_path = tmp_path / "craig.zip"
    _build_minimal_aup_zip(zip_path, kind="craig")
    out = tmp_path / "out_c"
    out.mkdir()
    monkeypatch.setattr(ap, "convert_and_normalize", MagicMock())

    # when
    tracks = ap.extract_tracks_from_aup(str(zip_path), str(out))

    # then
    assert "speaker_a" in tracks


def test_extract_tracks_wavetrack_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    zip_path = tmp_path / "wt.zip"
    _build_minimal_aup_zip(zip_path, kind="wavetrack")
    out = tmp_path / "out_w"
    out.mkdir()
    monkeypatch.setattr(ap, "convert_and_normalize", MagicMock())
    monkeypatch.setattr(ap, "_assemble_clip_blocks", MagicMock(return_value=str(out / "clip.wav")))
    monkeypatch.setattr(ap, "read_audio_duration_seconds", MagicMock(return_value=1.0))
    (out / "clip.wav").write_bytes(b"x")

    # when
    tracks = ap.extract_tracks_from_aup(str(zip_path), str(out))

    # then
    assert "Track1" in tracks


def test_process_craig_imports_skips_no_filename(tmp_path: Path) -> None:
    # given
    from xml.etree.ElementTree import Element

    el = Element("import")

    # when
    tracks = ap._process_craig_imports([el], {}, str(tmp_path), 44100.0, {})

    # then
    assert tracks == {}


def test_process_craig_imports_skips_missing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    from xml.etree.ElementTree import Element

    el = Element("import")
    el.set("filename", "absent.wav")
    el.set("offset", "0.0")

    # when
    tracks = ap._process_craig_imports([el], {}, str(tmp_path), 44100.0, {})

    # then
    assert tracks == {}


def test_process_standard_wavetracks_handles_empty(tmp_path: Path) -> None:
    # when
    tracks = ap._process_standard_wavetracks([], {}, str(tmp_path), {})

    # then
    assert tracks == {}


def test_process_standard_wavetracks_logs_empty_track(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    from xml.etree.ElementTree import Element

    track = Element("wavetrack")
    track.set("name", "Empty1")
    monkeypatch.setattr(ap, "_parse_clips_from_track", lambda _t: [])
    monkeypatch.setattr(ap, "_build_track_from_clips", lambda *_a, **_kw: None)

    # when
    out = ap._process_standard_wavetracks([track], {}, str(tmp_path), {})

    # then
    assert out == {}


def test_parse_clips_skips_empty_simpleblockfile_filename() -> None:
    """A `<simpleblockfile>` element with a missing/empty `filename` attr
    must not be appended to au_files (else the assemble step explodes
    looking up the empty key)."""

    # given
    from xml.etree.ElementTree import Element

    track = Element("wavetrack")
    clip = Element("waveclip")
    clip.set("offset", "0.0")
    block = Element("waveblock")
    block.set("start", "0")
    simple = Element("simpleblockfile")
    # No `filename` attribute set - should be silently skipped.
    block.append(simple)
    clip.append(block)
    track.append(clip)

    # when
    clips = ap._parse_clips_from_track(track)

    # then
    assert clips[0]["au_files"] == []


def test_parse_clips_skips_empty_pcmaliasblockfile_aliasfile() -> None:
    # given
    from xml.etree.ElementTree import Element

    track = Element("wavetrack")
    clip = Element("waveclip")
    clip.set("offset", "0.0")
    block = Element("waveblock")
    block.set("start", "0")
    alias = Element("pcmaliasblockfile")
    # No `aliasfile` attribute - silently skipped.
    block.append(alias)
    clip.append(block)
    track.append(clip)

    # when
    clips = ap._parse_clips_from_track(track)

    # then
    assert clips[0]["au_files"] == []


def test_extract_tracks_returns_empty_when_aup_has_no_tracks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the AUP file has neither `<import>` nor `<wavetrack>` elements
    the returned dict is empty - and the metric inc is skipped (covers the
    `if tracks:` False branch in extract_tracks_from_aup)."""

    # given
    import zipfile as _zip

    zip_path = tmp_path / "barren.zip"
    aup_xml = (
        '<?xml version="1.0"?><project xmlns="http://audacity.sourceforge.net/xml/" rate="44100.0"></project>'
    )
    with _zip.ZipFile(zip_path, "w") as zf:
        zf.writestr("project.aup", aup_xml)
    out = tmp_path / "out_barren"
    out.mkdir()

    # when
    tracks = ap.extract_tracks_from_aup(str(zip_path), str(out))

    # then
    assert tracks == {}


def test_parse_clips_handles_pcmaliasblockfile() -> None:
    # given
    from xml.etree.ElementTree import Element

    track = Element("wavetrack")
    clip = Element("waveclip")
    clip.set("offset", "0.0")
    block = Element("waveblock")
    block.set("start", "0")
    alias = Element("pcmaliasblockfile")
    alias.set("aliasfile", "/abs/path/to/external.wav")
    block.append(alias)
    clip.append(block)
    track.append(clip)

    # when
    clips = ap._parse_clips_from_track(track)

    # then
    assert clips
    assert clips[0]["au_files"] == ["external.wav"]


def test_extract_tracks_handles_missing_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    import zipfile

    zip_path = tmp_path / "p.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("p.aup", "<x/>")
    out = tmp_path / "out_null"
    out.mkdir()

    class _Tree:
        def getroot(self) -> None:
            return None

    monkeypatch.setattr(ElementTree, "parse", lambda _path: _Tree())

    # when / then
    with pytest.raises(ValueError, match="no root element"):
        ap.extract_tracks_from_aup(str(zip_path), str(out))


def test_extract_tracks_logs_no_server_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    zip_path = tmp_path / "craig.zip"
    _build_minimal_aup_zip(zip_path, kind="craig")
    out = tmp_path / "out_log"
    out.mkdir()
    monkeypatch.setattr(ap, "convert_and_normalize", MagicMock())
    caplog.set_level(logging.DEBUG, logger=ap.__name__)

    # when
    ap.extract_tracks_from_aup(str(zip_path), str(out))

    # then
    assert str(tmp_path) not in caplog.text


def test_extract_tracks_refuses_a_zip_above_the_uncompressed_cap_with_the_shared_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    from src.api.exception_handlers import FileSizeExceededError
    from src.config.config import settings

    zip_path = tmp_path / "big.zip"
    write_zip(zip_path, {"project.aup": b"<x/>", "b0.au": b"x" * 100})
    out = tmp_path / "out_big"
    out.mkdir()
    monkeypatch.setattr(settings, "MAX_ZIP_UNCOMPRESSED_BYTES", 10)

    # when / then
    with pytest.raises(FileSizeExceededError, match=r"^Zip uncompressed size exceeds 10 bytes$"):
        ap.extract_tracks_from_aup(str(zip_path), str(out))


def test_no_usable_track_message_is_the_one_the_routes_answer() -> None:
    # when / then
    assert ap.NO_USABLE_TRACK_MESSAGE == "No usable audio tracks found in the uploaded Audacity project."


PARTICIPANT_NAMES = ("Anna Kowalska", "Anna_Kowalska", "Jan_Nowak", "Piotr Zielinski", "Ewa_Lis")


def _write_participant_project(zip_path: Path, aup_xml: str, audio_files: tuple[str, ...]) -> None:
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("project.aup", '<?xml version="1.0"?>' + aup_xml)
        for audio_file in audio_files:
            zf.writestr(audio_file, b"\x00" * 16)


def _copy_to_output(input_path: str, output_path: str, _offset_ms: int = 0) -> None:
    Path(output_path).write_bytes(Path(input_path).read_bytes())


def test_extract_craig_tracks_logs_track_numbers_and_no_participant_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    zip_path = tmp_path / "craig.zip"
    _write_participant_project(
        zip_path,
        '<project rate="44100.0">'
        '  <import filename="Anna_Kowalska.wav" offset="0.0"/>'
        '  <import filename="Jan_Nowak.wav" offset="1.0"/>'
        "</project>",
        ("Anna_Kowalska.wav",),
    )
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(ap, "convert_and_normalize", MagicMock(side_effect=_copy_to_output))
    caplog.set_level(logging.DEBUG, logger=ap.__name__)

    # when
    tracks = ap.extract_tracks_from_aup(str(zip_path), str(out))

    # then
    assert list(tracks) == ["Anna_Kowalska"]
    assert not [name for name in PARTICIPANT_NAMES if name in caplog.text]
    assert "Track 1/2 extracted in" in caplog.text
    assert "Could not find the imported file of track 2/2." in caplog.text


def test_extract_standard_tracks_logs_track_numbers_and_no_participant_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    zip_path = tmp_path / "standard.zip"
    _write_participant_project(
        zip_path,
        '<project rate="44100.0">'
        '  <wavetrack name="Anna Kowalska">'
        '    <waveclip offset="0.0"><waveblock start="0">'
        '      <simpleblockfile filename="b0.au"/>'
        '      <pcmaliasblockfile aliasfile="C:/rec/Jan_Nowak.wav"/>'
        "    </waveblock></waveclip>"
        "  </wavetrack>"
        '  <wavetrack name="Piotr Zielinski">'
        '    <waveclip offset="0.0"><waveblock start="0">'
        '      <pcmaliasblockfile aliasfile="Ewa_Lis.wav"/>'
        "    </waveblock></waveclip>"
        "  </wavetrack>"
        "</project>",
        ("b0.au",),
    )
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(ap, "convert_and_normalize", MagicMock(side_effect=_copy_to_output))
    monkeypatch.setattr(ap, "read_audio_duration_seconds", MagicMock(return_value=1.0))
    caplog.set_level(logging.DEBUG, logger=ap.__name__)

    # when
    tracks = ap.extract_tracks_from_aup(str(zip_path), str(out))

    # then
    assert list(tracks) == ["Anna Kowalska"]
    assert not [name for name in PARTICIPANT_NAMES if name in caplog.text]
    assert "Processing track 1/2." in caplog.text
    assert "Track 1/2 extracted in" in caplog.text
    assert "Could not find 1 of 2 audio block files of clip 1." in caplog.text
    assert "Track 2/2 is empty. Skipping." in caplog.text


def test_build_au_file_map_keeps_its_own_audio_list_without_the_track_only_formats(tmp_path: Path) -> None:
    # given
    for name in ("block.au", "clip.wav", "voice.aac", "voice.opus"):
        (tmp_path / name).write_bytes(b"x")

    # when
    au_file_map = ap._build_au_file_map(str(tmp_path))

    # then
    assert sorted(au_file_map) == ["block.au", "clip.wav"]
