import stat
import zipfile
from pathlib import Path

import pytest

from src.api.exception_handlers import FileSizeExceededError
from src.config.config import settings
from src.transcription import safe_zip as sz


def test_safe_zip_extract_rejects_traversal(tmp_path: Path) -> None:
    # given
    zip_path = tmp_path / "bad.zip"
    # Create a zip with a traversal entry. We need to bypass ZipFile's sanitization
    # by constructing the zip raw bytes - alternative: use a relative path that resolves outside.
    with zipfile.ZipFile(zip_path, "w") as zf:
        info = zipfile.ZipInfo(filename="../escape.txt")
        zf.writestr(info, b"bad")
    extract = tmp_path / "out"
    extract.mkdir()

    # when / then
    with pytest.raises(ValueError, match="escapes"):
        sz.safe_zip_extract(str(zip_path), str(extract))


def test_safe_zip_extract_rejects_directory_traversal(tmp_path: Path) -> None:
    # given
    zip_path = tmp_path / "baddir.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        info = zipfile.ZipInfo(filename="../baddir/")
        zf.writestr(info, b"")
    extract = tmp_path / "out2"
    extract.mkdir()

    # when / then
    with pytest.raises(ValueError, match="directory entry escapes"):
        sz.safe_zip_extract(str(zip_path), str(extract))


def test_safe_zip_extract_size_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    zip_path = tmp_path / "big.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("big.bin", b"x" * 10_000)
    extract = tmp_path / "ok"
    extract.mkdir()
    monkeypatch.setattr(settings, "MAX_ZIP_UNCOMPRESSED_BYTES", 100)

    # when / then
    with pytest.raises(FileSizeExceededError):
        sz.safe_zip_extract(str(zip_path), str(extract))


def test_safe_zip_extract_renames_dash_prefix(tmp_path: Path) -> None:
    # given
    zip_path = tmp_path / "dash.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("-flagshape.wav", b"data")
    extract = tmp_path / "ok2"
    extract.mkdir()

    # when
    sz.safe_zip_extract(str(zip_path), str(extract))

    # then
    files = list(extract.iterdir())
    assert files
    assert not files[0].name.startswith("-")


def test_safe_zip_extract_handles_directory_entry(tmp_path: Path) -> None:
    # given
    zip_path = tmp_path / "dir.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("subdir/", b"")
        zf.writestr("subdir/file.txt", b"x")
    extract = tmp_path / "ok3"
    extract.mkdir()

    # when
    sz.safe_zip_extract(str(zip_path), str(extract))

    # then
    assert (extract / "subdir" / "file.txt").exists()


def test_safe_zip_extract_writes_only_the_named_members_and_caps_only_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    zip_path = tmp_path / "some.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("keep/a.wav", b"a" * 10)
        zf.writestr("skip/big.bin", b"x" * 1000)
        zf.writestr("skip/", b"")
    extract = tmp_path / "out"
    extract.mkdir()
    monkeypatch.setattr(settings, "MAX_ZIP_UNCOMPRESSED_BYTES", 100)

    # when
    extracted = sz.safe_zip_extract(str(zip_path), str(extract), members={"keep/a.wav"})

    # then
    assert list(extracted) == ["keep/a.wav"]
    assert sorted(str(path.relative_to(extract)) for path in extract.rglob("*")) == ["keep", "keep/a.wav"]


def test_safe_zip_extract_still_caps_the_named_members(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    zip_path = tmp_path / "big.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("a.wav", b"a" * 1000)
    extract = tmp_path / "out"
    extract.mkdir()
    monkeypatch.setattr(settings, "MAX_ZIP_UNCOMPRESSED_BYTES", 100)

    # when / then
    with pytest.raises(FileSizeExceededError, match=r"^Zip uncompressed size exceeds 100 bytes$"):
        sz.safe_zip_extract(str(zip_path), str(extract), members={"a.wav"})


def test_safe_zip_extract_stops_instead_of_recreating_a_removed_folder(tmp_path: Path) -> None:
    # given
    zip_path = tmp_path / "some.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("a.wav", b"a")
        zf.writestr("folder/b.wav", b"b")
        zf.writestr("empty/", b"")
    removed = tmp_path / "removed"

    # when
    with pytest.raises(FileNotFoundError, match=r"^The extraction folder was removed\.$"):
        sz.safe_zip_extract(str(zip_path), str(removed))

    # then
    assert not removed.exists()


def test_create_folder_below_root_never_creates_a_removed_root(tmp_path: Path) -> None:
    # given
    removed = tmp_path / "removed"

    # when
    with pytest.raises(FileNotFoundError):
        sz._create_folder_below_root(removed, removed / "folder" / "inner")

    # then
    assert not removed.exists()


def test_safe_zip_extract_writes_a_symlink_entry_as_a_plain_file(tmp_path: Path) -> None:
    # given
    zip_path = tmp_path / "link.zip"
    link = zipfile.ZipInfo("link.wav")
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(link, "/etc/passwd")
    extract = tmp_path / "out"
    extract.mkdir()

    # when
    extracted = sz.safe_zip_extract(str(zip_path), str(extract))

    # then
    assert not extracted["link.wav"].is_symlink()
    assert extracted["link.wav"].read_text() == "/etc/passwd"


def test_zip_member_names_lists_every_entry_without_unpacking(tmp_path: Path) -> None:
    # given
    zip_path = tmp_path / "names.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("a.wav", b"a")
        zf.writestr("folder/", b"")

    # when / then
    assert sz.zip_member_names(str(zip_path)) == ["a.wav", "folder/"]
