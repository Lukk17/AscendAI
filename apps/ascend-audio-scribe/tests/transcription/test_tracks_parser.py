from pathlib import Path
from unittest.mock import MagicMock

import pytest

from src.api.exception_handlers import FileSizeExceededError
from src.config.config import settings
from src.transcription import tracks_parser as tp
from tests.conftest import write_zip


@pytest.fixture
def fake_convert(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    convert = MagicMock()
    monkeypatch.setattr(tp, "convert_and_normalize", convert)
    return convert


@pytest.mark.parametrize(
    ("file_name", "speaker"),
    [
        ("audioZoomuser11138848889.m4a", "audioZoomuser11138848889"),
        ("audioPioter31138848889.m4a", "audioPioter31138848889"),
        ("audioLukkSarna21138848889.m4a", "audioLukkSarna21138848889"),
        ("1-LukkSarna.flac", "1-LukkSarna"),
        ("meeting/Anna Nowak.wav", "Anna Nowak"),
        ("Zoom\\audioAnna.m4a", "audioAnna"),
        ("day1\\sub\\Anna.m4a", "Anna"),
    ],
)
def test_speaker_name_is_the_file_name_without_its_extension(file_name: str, speaker: str) -> None:
    # when
    name = tp.speaker_name_from_file_name(file_name)

    # then
    assert name == speaker


def test_extract_names_every_zoom_track_after_its_file(tmp_path: Path, fake_convert: MagicMock) -> None:
    # given
    zip_path = tmp_path / "zoom.zip"
    write_zip(
        zip_path,
        {
            "audioZoomuser11138848889.m4a": b"a",
            "audioPioter31138848889.m4a": b"b",
            "audioLukkSarna21138848889.m4a": b"c",
        },
    )
    out = tmp_path / "out"
    out.mkdir()

    # when
    tracks = tp.extract_tracks_from_zip(str(zip_path), str(out))

    # then
    assert set(tracks) == {
        "audioZoomuser11138848889",
        "audioPioter31138848889",
        "audioLukkSarna21138848889",
    }
    assert fake_convert.call_count == 3


def test_extract_converts_each_track_to_its_own_wav_in_the_extraction_folder(
    tmp_path: Path, fake_convert: MagicMock
) -> None:
    # given
    zip_path = tmp_path / "craig.zip"
    write_zip(zip_path, {"1-LukkSarna.flac": b"a", "2-Pioter.flac": b"b"})
    out = tmp_path / "out"
    out.mkdir()

    # when
    tracks = tp.extract_tracks_from_zip(str(zip_path), str(out))

    # then
    sources = {Path(call.args[0]).name: call.args[1] for call in fake_convert.call_args_list}
    assert sources == {"1-LukkSarna.flac": tracks["1-LukkSarna"], "2-Pioter.flac": tracks["2-Pioter"]}
    assert all(Path(wav).parent == out.resolve() and wav.endswith(".wav") for wav in tracks.values())
    assert len(set(tracks.values())) == 2


def test_extract_ignores_files_that_are_not_audio_and_folders(
    tmp_path: Path, fake_convert: MagicMock
) -> None:
    # given
    zip_path = tmp_path / "craig.zip"
    write_zip(
        zip_path,
        {
            "info.txt": b"Craig recording",
            "notes/": b"",
            "notes/readme.md": b"x",
            "tracks/1-Anna.flac": b"a",
            "__MACOSX/tracks/._1-Anna.flac": b"apple double",
        },
    )
    out = tmp_path / "out"
    out.mkdir()

    # when
    tracks = tp.extract_tracks_from_zip(str(zip_path), str(out))

    # then
    assert list(tracks) == ["1-Anna"]
    assert fake_convert.call_count == 1


def test_extract_returns_no_track_when_the_zip_holds_no_audio(
    tmp_path: Path, fake_convert: MagicMock
) -> None:
    # given
    zip_path = tmp_path / "empty.zip"
    write_zip(zip_path, {"info.txt": b"nothing here", "folder/": b""})
    out = tmp_path / "out"
    out.mkdir()

    # when
    tracks = tp.extract_tracks_from_zip(str(zip_path), str(out))

    # then
    assert tracks == {}
    fake_convert.assert_not_called()


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("LukkSarna.flac", "LukkSarna.m4a"),
        ("day1/LukkSarna.m4a", "day2/LukkSarna.m4a"),
        ("day1\\LukkSarna.m4a", "day2\\LukkSarna.m4a"),
    ],
)
def test_extract_refuses_two_tracks_with_the_same_speaker_name_naming_both_files(
    tmp_path: Path, fake_convert: MagicMock, first: str, second: str
) -> None:
    # given
    zip_path = tmp_path / "dup.zip"
    write_zip(zip_path, {first: b"a", second: b"b"})
    out = tmp_path / "out"
    out.mkdir()

    # when
    with pytest.raises(ValueError, match="same speaker name") as exc_info:
        tp.extract_tracks_from_zip(str(zip_path), str(out))

    # then
    message = str(exc_info.value)
    assert first in message
    assert second in message
    assert str(tmp_path) not in message
    fake_convert.assert_not_called()


def test_extract_refuses_a_zip_above_the_uncompressed_cap(
    tmp_path: Path, fake_convert: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    zip_path = tmp_path / "big.zip"
    write_zip(zip_path, {"audioAnna1.m4a": b"x" * 10_000})
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(settings, "MAX_ZIP_UNCOMPRESSED_BYTES", 100)

    # when
    with pytest.raises(FileSizeExceededError) as exc_info:
        tp.extract_tracks_from_zip(str(zip_path), str(out))

    # then
    assert str(tmp_path) not in str(exc_info.value)
    fake_convert.assert_not_called()


def test_extract_reads_a_flag_shaped_file_name_from_its_renamed_copy(
    tmp_path: Path, fake_convert: MagicMock
) -> None:
    # given
    zip_path = tmp_path / "dash.zip"
    write_zip(zip_path, {"-Anna.wav": b"a"})
    out = tmp_path / "out"
    out.mkdir()

    # when
    tracks = tp.extract_tracks_from_zip(str(zip_path), str(out))

    # then
    source = Path(fake_convert.call_args.args[0])
    assert list(tracks) == ["-Anna"]
    assert source.exists()
    assert not source.name.startswith("-")


def test_extract_unpacks_only_the_audio_tracks(tmp_path: Path, fake_convert: MagicMock) -> None:
    # given
    zip_path = tmp_path / "zoom.zip"
    write_zip(
        zip_path,
        {
            "audioAnna1.m4a": b"a",
            "recording.conf": b"c",
            "notes/readme.md": b"x",
            "__MACOSX/._audioAnna1.m4a": b"m",
        },
    )
    out = tmp_path / "out"
    out.mkdir()

    # when
    tp.extract_tracks_from_zip(str(zip_path), str(out))

    # then
    assert sorted(path.name for path in out.rglob("*")) == ["audioAnna1.m4a"]


def test_extract_counts_only_the_audio_tracks_against_the_uncompressed_cap(
    tmp_path: Path, fake_convert: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    zip_path = tmp_path / "zoom.zip"
    write_zip(zip_path, {"audioAnna1.m4a": b"a" * 10, "mixed_video.mp4": b"v" * 1000})
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(settings, "MAX_ZIP_UNCOMPRESSED_BYTES", 100)

    # when
    tracks = tp.extract_tracks_from_zip(str(zip_path), str(out))

    # then
    assert list(tracks) == ["audioAnna1"]


def test_extract_refuses_two_tracks_with_one_speaker_name_before_unpacking_anything(
    tmp_path: Path, fake_convert: MagicMock
) -> None:
    # given
    zip_path = tmp_path / "dup.zip"
    write_zip(zip_path, {"Anna.m4a": b"a", "Anna.flac": b"b"})
    out = tmp_path / "out"
    out.mkdir()

    # when
    with pytest.raises(ValueError, match="same speaker name"):
        tp.extract_tracks_from_zip(str(zip_path), str(out))

    # then
    assert list(out.iterdir()) == []


def test_extract_accepts_aac_and_opus_tracks(tmp_path: Path, fake_convert: MagicMock) -> None:
    # given
    zip_path = tmp_path / "tracks.zip"
    write_zip(zip_path, {"Anna.aac": b"a", "Bartek.opus": b"b", "Celina.AAC": b"c"})
    out = tmp_path / "out"
    out.mkdir()

    # when
    tracks = tp.extract_tracks_from_zip(str(zip_path), str(out))

    # then
    assert sorted(tracks) == ["Anna", "Bartek", "Celina"]


def test_extract_refuses_more_speaker_tracks_than_the_limit_before_unpacking_anything(
    tmp_path: Path, fake_convert: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    zip_path = tmp_path / "crowd.zip"
    write_zip(zip_path, {"Anna.m4a": b"a", "Bartek.m4a": b"b", "Celina.m4a": b"c", "info.txt": b"i"})
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(settings, "MAX_SPEAKER_TRACKS", 2)

    # when
    with pytest.raises(ValueError, match=r"^The zip holds more than 2 speaker tracks\.$"):
        tp.extract_tracks_from_zip(str(zip_path), str(out))

    # then
    assert list(out.iterdir()) == []
    fake_convert.assert_not_called()


def test_extract_accepts_exactly_the_speaker_track_limit(
    tmp_path: Path, fake_convert: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    zip_path = tmp_path / "pair.zip"
    write_zip(zip_path, {"Anna.m4a": b"a", "Bartek.m4a": b"b", "info.txt": b"i"})
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(settings, "MAX_SPEAKER_TRACKS", 2)

    # when
    tracks = tp.extract_tracks_from_zip(str(zip_path), str(out))

    # then
    assert sorted(tracks) == ["Anna", "Bartek"]
