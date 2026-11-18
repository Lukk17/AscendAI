import bz2
import gzip
import io
import lzma
import random
import struct
import tarfile
import zipfile
import zlib
from pathlib import Path

import pytest
import zstandard

from src.download import sniffing
from src.download.families import FILE_FAMILIES, FileFamily
from src.download.sniffing import (
    HTML_REFUSAL,
    TYPE_REFUSAL,
    ZIP_DIRECTORY_TOO_LARGE_REFUSAL,
    ZIP_ENTRY_INFLATES_TOO_LARGE_REFUSAL,
    ZIP_ENTRY_SIZE_MISMATCH_REFUSAL,
    ZIP_ENTRY_TOO_LARGE_REFUSAL,
    ZIP_INFLATED_TOO_LARGE_REFUSAL,
    ZIP_MAX_INFLATED_BYTES,
    FirstBytesRefusal,
    RefusedTypeError,
    SniffedType,
    sniff_file,
    sniff_head,
    stored_type,
)
from tests.download.conftest import FIXTURE_FILES

_ALL = FILE_FAMILIES
_MAX_ENTRIES = 10000
_MAX_ENTRY_BYTES = 419430400
_MAX_DIRECTORY_BYTES = 8388608

_GIF = (
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00"
    b",\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
)
_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
_WEBP = b"RIFF\x1a\x00\x00\x00WEBPVP8L\x0d\x00\x00\x00/\x00\x00\x00\x10\x07\x10\x11\x11\x88\x88\xfe\x07\x00"
_TIFF = b"II*\x00\x08\x00\x00\x00\x00\x00\x00\x00\x00\x00"
_BMP = (
    b"BM:\x00\x00\x00\x00\x00\x00\x006\x00\x00\x00(\x00\x00\x00"
    b"\x01\x00\x00\x00\x01\x00\x00\x00\x01\x00\x18\x00"
)
_DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_SEVEN_Z = b"7z\xbc\xaf\x27\x1c\x00\x04" + b"\x00" * 24
_RAR = b"Rar!\x1a\x07\x01\x00" + b"\x00" * 24


def _fixture(name: str) -> bytes:
    return (FIXTURE_FILES / name).read_bytes()


def _zip(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive_file:
        for name, data in entries.items():
            archive_file.writestr(name, data)

    return buffer.getvalue()


def _tar() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive_file:
        data = b"netlist\n"
        info = tarfile.TarInfo("board.net")
        info.size = len(data)
        archive_file.addfile(info, io.BytesIO(data))

    return buffer.getvalue()


def _write(tmp_path: Path, data: bytes) -> Path:
    path = tmp_path / "sample"
    path.write_bytes(data)

    return path


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (_fixture("canary.pdf"), SniffedType("pdf", "pdf", "application/pdf")),
        (b"\x00\x00garbage before the marker %PDF-1.7\n", SniffedType("pdf", "pdf", "application/pdf")),
        (_fixture("canary.png"), SniffedType("image", "png", "image/png")),
        (_JPEG, SniffedType("image", "jpg", "image/jpeg")),
        (_GIF, SniffedType("image", "gif", "image/gif")),
        (_WEBP, SniffedType("image", "webp", "image/webp")),
        (_TIFF, SniffedType("image", "tif", "image/tiff")),
        (_BMP, SniffedType("image", "bmp", "image/bmp")),
        (_fixture("canary.zip"), SniffedType("archive", "zip", "application/zip")),
        (gzip.compress(b"gerber\n"), SniffedType("archive", "gz", "application/gzip")),
        (bz2.compress(b"gerber\n"), SniffedType("archive", "bz2", "application/x-bzip2")),
        (lzma.compress(b"gerber\n"), SniffedType("archive", "xz", "application/x-xz")),
        (_SEVEN_Z, SniffedType("archive", "7z", "application/x-7z-compressed")),
        (_tar(), SniffedType("archive", "tar", "application/x-tar")),
        (_RAR, SniffedType("archive", "rar", "application/vnd.rar")),
        (zstandard.ZstdCompressor().compress(b"gerber\n"), SniffedType("archive", "zst", "application/zstd")),
        (
            _fixture("clean-doc.docx"),
            SniffedType("office", "docx", _DOCX_TYPE),
        ),
        (_fixture("circuit.kicad_sch"), SniffedType("text", "txt", "text/plain; charset=utf-8")),
        (b"ISO-10303-21;\nHEADER;\n", SniffedType("text", "txt", "text/plain; charset=utf-8")),
        (b"G04 gerber*\n%FSLAX24Y24*%\n", SniffedType("text", "txt", "text/plain; charset=utf-8")),
        ("Zażółć gęślą jaźń".encode()[:-1], SniffedType("text", "txt", "text/plain; charset=utf-8")),
        (b"\xef\xbb\xbfa,b\n1,2\n", SniffedType("text", "txt", "text/plain; charset=utf-8")),
    ],
)
def test_every_family_is_found_from_its_bytes(data: bytes, expected: SniffedType, tmp_path: Path) -> None:
    # when
    sniffed = sniff_file(
        _write(tmp_path, data),
        _ALL,
        max_zip_entries=_MAX_ENTRIES,
        max_zip_entry_bytes=_MAX_ENTRY_BYTES,
        max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
    )

    # then
    assert sniffed == expected


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"MZ\x90\x00\x03\x00\x00\x00\x04\x00", id="windows-pe"),
        pytest.param(_fixture("firmware.elf"), id="elf"),
        pytest.param(b"\xcf\xfa\xed\xfe\x07\x00\x00\x01", id="mach-o-64"),
        pytest.param(b"\xfe\xed\xfa\xce\x00\x00\x00\x07", id="mach-o-32"),
        pytest.param(b"\xca\xfe\xba\xbe\x00\x00\x00\x02", id="mach-o-fat"),
        pytest.param(_zip({"META-INF/MANIFEST.MF": b"Manifest-Version: 1.0\n", "a.class": b"x"}), id="jar"),
        pytest.param(_zip({"AndroidManifest.xml": b"<manifest/>", "classes.dex": b"dex\n035"}), id="apk"),
        pytest.param(b"#!/bin/sh\necho hi\n", id="shebang"),
        pytest.param(b"<svg xmlns='http://www.w3.org/2000/svg'><script>x</script></svg>", id="svg"),
        pytest.param(
            b'<?xml version="1.0"?>\n<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN">\n<svg/>', id="svg-prolog"
        ),
        pytest.param(_fixture("macro-doc.docm"), id="office-with-vba-project"),
        pytest.param(
            _zip(
                {
                    "[Content_Types].xml": b'<Types><Override ContentType="application/vnd.ms-word.document.'
                    b'macroEnabled.main+xml" PartName="/word/document.xml"/></Types>',
                    "word/document.xml": b"<w:document/>",
                }
            ),
            id="office-macro-content-type",
        ),
        pytest.param(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 504, id="legacy-ole"),
        pytest.param(b"%NOT-A-PDF\x00binary", id="binary-with-nul"),
        pytest.param(b"abc\xff\xfedef", id="invalid-utf8"),
        pytest.param(_fixture("canary.mp3"), id="audio"),
        pytest.param(b"PK\x03\x04 this is not really a zip", id="broken-zip"),
    ],
)
def test_a_refused_type_is_refused_whatever_the_settings(data: bytes, tmp_path: Path) -> None:
    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        sniff_file(
            _write(tmp_path, data),
            _ALL,
            max_zip_entries=_MAX_ENTRIES,
            max_zip_entry_bytes=_MAX_ENTRY_BYTES,
            max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
        )
    assert refused.value.refusal == TYPE_REFUSAL


@pytest.mark.parametrize(
    "data",
    [
        b"<!DOCTYPE html><html><body>wall</body></html>",
        b"\n\n  <!doctype HTML>\n<title>x</title>",
        b"<html lang='en'><head></head></html>",
        b"<!-- served by edge -->\n<!DOCTYPE html>\n<html></html>",
        b'<?xml version="1.0" encoding="UTF-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml"></html>',
        b"\xef\xbb\xbf<head><title>Just a moment</title></head>",
        b"<body>Access denied</body>",
    ],
)
def test_a_web_page_is_the_html_refusal(data: bytes) -> None:
    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        sniff_head(data, _ALL)
    assert refused.value.refusal == HTML_REFUSAL


def test_a_family_outside_the_allowed_list_is_refused(tmp_path: Path) -> None:
    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        sniff_file(
            _write(tmp_path, _fixture("canary.pdf")),
            ("image", "text"),
            max_zip_entries=_MAX_ENTRIES,
            max_zip_entry_bytes=_MAX_ENTRY_BYTES,
            max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
        )
    assert refused.value.refusal == TYPE_REFUSAL


def test_an_office_file_passes_the_first_bytes_when_only_office_is_allowed(tmp_path: Path) -> None:
    # given
    check = FirstBytesRefusal(("office",))
    docx = _fixture("clean-doc.docx")

    # when
    refusal = check(docx)

    # then
    assert refusal is None
    assert (
        sniff_file(
            _write(tmp_path, docx),
            ("office",),
            max_zip_entries=_MAX_ENTRIES,
            max_zip_entry_bytes=_MAX_ENTRY_BYTES,
            max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
        ).family
        == "office"
    )


def test_a_plain_zip_is_refused_when_only_office_is_allowed(tmp_path: Path) -> None:
    # when / then
    with pytest.raises(RefusedTypeError):
        sniff_file(
            _write(tmp_path, _fixture("canary.zip")),
            ("office",),
            max_zip_entries=_MAX_ENTRIES,
            max_zip_entry_bytes=_MAX_ENTRY_BYTES,
            max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
        )


def test_open_xml_without_a_known_main_part_is_a_zip_archive(tmp_path: Path) -> None:
    # given
    data = _zip({"[Content_Types].xml": b"<Types/>", "visio/document.xml": b"<x/>"})

    # when
    sniffed = sniff_file(
        _write(tmp_path, data),
        _ALL,
        max_zip_entries=_MAX_ENTRIES,
        max_zip_entry_bytes=_MAX_ENTRY_BYTES,
        max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
    )

    # then
    assert sniffed == SniffedType("archive", "zip", "application/zip")


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"<!doctype html><p>wall</p>", HTML_REFUSAL),
        (_fixture("firmware.elf"), TYPE_REFUSAL),
        (_fixture("canary.pdf"), None),
        (_fixture("macro-doc.docm"), None),
    ],
)
def test_the_first_bytes_check_answers_the_refusal_or_none(data: bytes, expected: str | None) -> None:
    # when
    refusal = FirstBytesRefusal(_ALL)(data)

    # then
    assert refusal == expected


def test_an_empty_file_is_empty_text(tmp_path: Path) -> None:
    # when
    sniffed = sniff_file(
        _write(tmp_path, b""),
        _ALL,
        max_zip_entries=_MAX_ENTRIES,
        max_zip_entry_bytes=_MAX_ENTRY_BYTES,
        max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
    )

    # then
    assert sniffed.family == "text"


_JAR_ENTRIES = {"meta-inf/manifest.mf": b"Manifest-Version: 1.0\n", "a.class": b"x"}


def _spanned(data: bytes) -> bytes:
    return b"PK\x07\x08" + data


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(
            b'<?xml version="1.0"?>\n<!DOCTYPE svg [ <!ENTITY owner "a > b"> ]>\n'
            b"<svg><script>x</script></svg>",
            id="svg-with-an-internal-subset",
        ),
        pytest.param(_zip(_JAR_ENTRIES), id="jar-with-a-lowercase-manifest"),
        pytest.param(
            _zip({"AndroidManifest.xml": b"<manifest/>", "res/a.xml": b"<a/>"}), id="apk-without-dex"
        ),
        pytest.param(_zip({"classes.dex": b"dex\n035", "lib/a.so": b"x"}), id="apk-without-manifest"),
        pytest.param(_spanned(_zip(_JAR_ENTRIES)), id="jar-behind-a-spanning-marker"),
        pytest.param(
            _spanned(_zip({"[Content_Types].xml": b"<Types/>", "word/vbaProject.bin": b"x"})),
            id="macro-office-behind-a-spanning-marker",
        ),
    ],
)
def test_a_refused_type_hidden_by_its_layout_is_still_refused(data: bytes, tmp_path: Path) -> None:
    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        sniff_file(
            _write(tmp_path, data),
            _ALL,
            max_zip_entries=_MAX_ENTRIES,
            max_zip_entry_bytes=_MAX_ENTRY_BYTES,
            max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
        )
    assert refused.value.refusal == TYPE_REFUSAL


def test_a_web_page_after_a_doctype_with_an_internal_subset_is_the_html_refusal() -> None:
    # given
    page = b'<!DOCTYPE note [ <!ENTITY a "x > y"> ]>\n<html><body>wall</body></html>'

    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        sniff_head(page, _ALL)
    assert refused.value.refusal == HTML_REFUSAL


def test_a_plain_zip_behind_a_spanning_marker_is_a_zip_archive(tmp_path: Path) -> None:
    # when
    sniffed = sniff_file(
        _write(tmp_path, _spanned(_zip({"board.net": b"netlist"}))),
        _ALL,
        max_zip_entries=1,
        max_zip_entry_bytes=_MAX_ENTRY_BYTES,
        max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
    )

    # then
    assert sniffed == SniffedType("archive", "zip", "application/zip")


@pytest.fixture(scope="module")
def two_hundred_thousand_entries(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("zip-bomb") / "entries.zip"
    with zipfile.ZipFile(path, "w") as archive_file:
        for number in range(200000):
            archive_file.writestr(f"e{number}", b"")

    return path


def test_a_zip_of_200000_empty_entries_is_refused_before_zipfile_reads_it(
    two_hundred_thousand_entries: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setattr(zipfile, "ZipFile", _NoZipFile)

    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        sniff_file(
            two_hundred_thousand_entries,
            _ALL,
            max_zip_entries=_MAX_ENTRIES,
            max_zip_entry_bytes=_MAX_ENTRY_BYTES,
            max_zip_directory_bytes=_MAX_DIRECTORY_BYTES * 4,
        )
    assert refused.value.refusal == TYPE_REFUSAL


class _NoZipFile:
    def __init__(self, *_args: object, **_options: object) -> None:
        raise AssertionError("zipfile read a zip that was over the entry limit")


def _with_declared_entries(data: bytes, entries: int) -> bytes:
    end = data.rfind(b"PK\x05\x06")
    record = bytearray(data[end:])
    struct.pack_into("<2H", record, 8, entries, entries)

    return data[:end] + bytes(record)


def test_a_zip_that_declares_fewer_entries_than_it_holds_is_refused(tmp_path: Path) -> None:
    # given
    understated = _with_declared_entries(_zip({f"e{number}": b"" for number in range(5)}), 1)

    # when / then
    with pytest.raises(RefusedTypeError):
        sniff_file(
            _write(tmp_path, understated),
            _ALL,
            max_zip_entries=3,
            max_zip_entry_bytes=_MAX_ENTRY_BYTES,
            max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
        )


def test_a_zip_at_the_entry_limit_is_read(tmp_path: Path) -> None:
    # when
    sniffed = sniff_file(
        _write(tmp_path, _zip({f"e{number}": b"" for number in range(3)})),
        _ALL,
        max_zip_entries=3,
        max_zip_entry_bytes=_MAX_ENTRY_BYTES,
        max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
    )

    # then
    assert sniffed.family == "archive"


def test_a_zip_with_an_entry_that_unpacks_above_the_entry_size_limit_is_refused(tmp_path: Path) -> None:
    # given
    data = _zip({"small.txt": b"tiny", "large.bin": b"x" * 5})

    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        sniff_file(
            _write(tmp_path, data),
            _ALL,
            max_zip_entries=_MAX_ENTRIES,
            max_zip_entry_bytes=4,
            max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
        )
    assert refused.value.refusal == ZIP_ENTRY_TOO_LARGE_REFUSAL


def test_a_zip_whose_largest_entry_unpacks_to_the_entry_size_limit_is_read(tmp_path: Path) -> None:
    # given
    data = _zip({"small.txt": b"tiny", "exact.bin": b"x" * 5})

    # when
    sniffed = sniff_file(
        _write(tmp_path, data),
        _ALL,
        max_zip_entries=_MAX_ENTRIES,
        max_zip_entry_bytes=5,
        max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
    )

    # then
    assert sniffed == SniffedType("archive", "zip", "application/zip")


def test_an_office_file_with_an_entry_above_the_entry_size_limit_is_refused(tmp_path: Path) -> None:
    # given
    docx = _zip({"[Content_Types].xml": b"<Types/>", "word/document.xml": b"<w:document/>"})

    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        sniff_file(
            _write(tmp_path, docx),
            _ALL,
            max_zip_entries=_MAX_ENTRIES,
            max_zip_entry_bytes=8,
            max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
        )
    assert refused.value.refusal == ZIP_ENTRY_TOO_LARGE_REFUSAL


def test_a_zip64_directory_is_counted_from_its_zip64_record(tmp_path: Path) -> None:
    # given
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive_file:
        for number in range(3):
            with archive_file.open(f"e{number}", "w", force_zip64=True) as entry:
                entry.write(b"x")
    zip64 = _zip64_end(buffer.getvalue())

    # when / then
    assert (
        sniff_file(
            _write(tmp_path, zip64),
            _ALL,
            max_zip_entries=3,
            max_zip_entry_bytes=_MAX_ENTRY_BYTES,
            max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
        ).family
        == "archive"
    )
    with pytest.raises(RefusedTypeError):
        sniff_file(
            _write(tmp_path, zip64),
            _ALL,
            max_zip_entries=2,
            max_zip_entry_bytes=_MAX_ENTRY_BYTES,
            max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
        )


def _zip64_end(data: bytes) -> bytes:
    """*data* with a zip64 end record and locator written in front of its end record."""
    end = data.rfind(b"PK\x05\x06")
    _sig, _disk, _cd_disk, _on_disk, entries, size, offset, _comment = struct.unpack(
        "<4s4H2LH", data[end : end + 22]
    )
    record = struct.pack("<4sQ2H2L4Q", b"PK\x06\x06", 44, 45, 45, 0, 0, entries, entries, size, offset)
    locator = struct.pack("<4sLQL", b"PK\x06\x07", 0, end, 1)
    ending = struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0)

    return data[:end] + record + locator + ending


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"PK\x03\x04" + b"\x00" * 40 + b"PK\x05\x06\x00\x00", id="end-record-cut-short"),
        pytest.param(
            b"PK\x03\x04" + struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, 1, 1, 46, 0, 0),
            id="directory-before-the-file",
        ),
        pytest.param(
            b"PK\x03\x04" + b"\x00" * 60 + struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, 1, 1, 46, 0, 0),
            id="directory-without-a-central-header",
        ),
        pytest.param(
            b"PK\x03\x04"
            + struct.pack("<4sLQL", b"PK\x06\x07", 0, 0, 1)
            + struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, 0xFFFF, 0xFFFF, 0, 0, 0),
            id="zip64-locator-at-the-start-of-the-file",
        ),
        pytest.param(
            b"PK\x03\x04"
            + b"\x00" * 80
            + struct.pack("<4sLQL", b"PK\x06\x07", 0, 0, 1)
            + struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, 0xFFFF, 0xFFFF, 0, 0, 0),
            id="zip64-locator-without-its-record",
        ),
    ],
)
def test_a_zip_whose_directory_cannot_be_read_is_refused(data: bytes, tmp_path: Path) -> None:
    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        sniff_file(
            _write(tmp_path, data),
            _ALL,
            max_zip_entries=_MAX_ENTRIES,
            max_zip_entry_bytes=_MAX_ENTRY_BYTES,
            max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
        )
    assert refused.value.refusal == TYPE_REFUSAL


def test_an_empty_zip_is_a_zip_archive(tmp_path: Path) -> None:
    # when
    sniffed = sniff_file(
        _write(tmp_path, _zip({})),
        _ALL,
        max_zip_entries=_MAX_ENTRIES,
        max_zip_entry_bytes=_MAX_ENTRY_BYTES,
        max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
    )

    # then
    assert sniffed == SniffedType("archive", "zip", "application/zip")


@pytest.mark.parametrize(
    ("family", "content_type", "extension"),
    [
        ("pdf", "application/pdf", "pdf"),
        ("image", "image/jpeg", "jpg"),
        ("image", "image/tiff", "tif"),
        ("office", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
        ("archive", "application/zip", "zip"),
        ("archive", "application/zstd", "zst"),
        ("text", "text/plain; charset=utf-8", "txt"),
    ],
)
def test_a_stored_type_takes_the_extension_the_sniffing_gives(
    family: str, content_type: str, extension: str
) -> None:
    # when / then
    assert stored_type(family, content_type) == SniffedType(family, extension, content_type)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("family", "extension"),
    [("pdf", "pdf"), ("image", "png"), ("archive", "zip"), ("text", "txt"), ("office", "docx")],
)
def test_a_stored_type_of_an_unknown_content_type_takes_the_canonical_extension_of_its_family(
    family: FileFamily, extension: str
) -> None:
    # when / then
    assert stored_type(family, "application/x-unknown") == SniffedType(
        family, extension, "application/x-unknown"
    )


def test_a_zip_whose_entry_cannot_be_opened_is_refused(tmp_path: Path) -> None:
    # given
    data = bytearray(_zip({"a.txt": b"x", "[Content_Types].xml": b"<Types/>", "word/document.xml": b"<w/>"}))
    with zipfile.ZipFile(io.BytesIO(bytes(data))) as archive_file:
        offset = archive_file.getinfo("[Content_Types].xml").header_offset
    data[offset : offset + 4] = b"XXXX"

    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        sniff_file(
            _write(tmp_path, bytes(data)),
            _ALL,
            max_zip_entries=_MAX_ENTRIES,
            max_zip_entry_bytes=_MAX_ENTRY_BYTES,
            max_zip_directory_bytes=_MAX_DIRECTORY_BYTES,
        )
    assert refused.value.refusal == TYPE_REFUSAL
    assert isinstance(refused.value.__cause__, zipfile.BadZipFile)


def _sniff_zip_of(tmp_path: Path, data: bytes, **limits: int | bool) -> SniffedType:
    options: dict[str, int | bool] = {
        "max_zip_entries": _MAX_ENTRIES,
        "max_zip_entry_bytes": _MAX_ENTRY_BYTES,
        "max_zip_directory_bytes": _MAX_DIRECTORY_BYTES,
    }
    options.update(limits)
    return sniff_file(_write(tmp_path, data), _ALL, **options)  # type: ignore[arg-type]


def _directory_size(data: bytes) -> int:
    end = data.rfind(b"PK\x05\x06")
    return int(struct.unpack_from("<L", data, end + 12)[0])


def test_a_zip_whose_central_directory_is_above_the_directory_limit_is_refused_before_zipfile_reads_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    data = _zip({f"e{number}": b"" for number in range(3)})
    monkeypatch.setattr(zipfile, "ZipFile", _NoZipFile)

    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        _sniff_zip_of(tmp_path, data, max_zip_directory_bytes=_directory_size(data) - 1)
    assert refused.value.refusal == ZIP_DIRECTORY_TOO_LARGE_REFUSAL


def test_a_zip_whose_central_directory_is_at_the_directory_limit_is_read(tmp_path: Path) -> None:
    # given
    data = _zip({f"e{number}": b"" for number in range(3)})

    # when
    sniffed = _sniff_zip_of(tmp_path, data, max_zip_directory_bytes=_directory_size(data))

    # then
    assert sniffed.family == "archive"


def test_the_inflated_total_limit_is_the_default_scan_size_of_clamd() -> None:
    # when / then
    assert ZIP_MAX_INFLATED_BYTES == 419430400


_CENTRAL_SIZE_OFFSET = 24
_LOCAL_SIZE_OFFSET = 22
_CENTRAL_FLAGS_OFFSET = 8
_LOCAL_FLAGS_OFFSET = 6
_CENTRAL_METHOD_OFFSET = 10


def _central_header(data: bytes, index: int) -> int:
    position = data.find(b"PK\x01\x02")
    for _ in range(index):
        position = data.find(b"PK\x01\x02", position + 4)
    return position


def _local_header(data: bytes, index: int) -> int:
    with zipfile.ZipFile(io.BytesIO(data)) as archive_file:
        return archive_file.infolist()[index].header_offset


def _declaring(data: bytes, index: int, size: int, *, local_too: bool = False) -> bytes:
    """*data* whose entry *index* declares *size* unpacked bytes in its central directory header."""
    changed = bytearray(data)
    struct.pack_into("<L", changed, _central_header(data, index) + _CENTRAL_SIZE_OFFSET, size)
    if local_too:
        struct.pack_into("<L", changed, _local_header(data, index) + _LOCAL_SIZE_OFFSET, size)
    return bytes(changed)


def _packed(entries: dict[str, bytes], method: int = zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=method) as archive_file:
        for name, data in entries.items():
            archive_file.writestr(name, data)
    return buffer.getvalue()


@pytest.mark.parametrize(
    "method",
    [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA],
    ids=["stored", "deflated", "bzip2", "lzma"],
)
def test_an_honest_zip_is_inflated_and_read_while_scanning_is_on(method: int, tmp_path: Path) -> None:
    # given
    data = _packed({"a.txt": b"alpha " * 500, "empty": b"", "b.txt": b"beta"}, method)

    # when
    sniffed = _sniff_zip_of(tmp_path, data, inflate_zip_entries=True, max_zip_inflated_bytes=3004)

    # then
    assert sniffed == SniffedType("archive", "zip", "application/zip")


@pytest.mark.parametrize(
    "method",
    [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA],
    ids=["stored", "deflated", "bzip2", "lzma"],
)
def test_an_entry_that_unpacks_to_more_than_its_directory_declares_is_refused_while_scanning_is_on(
    method: int, tmp_path: Path
) -> None:
    # given
    data = _declaring(_packed({"a.txt": b"tiny", "lie.bin": b"x" * 50}, method), 1, 5)

    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        _sniff_zip_of(tmp_path, data, inflate_zip_entries=True)
    assert refused.value.refusal == ZIP_ENTRY_SIZE_MISMATCH_REFUSAL


def test_an_entry_that_unpacks_to_less_than_its_directory_declares_is_refused_while_scanning_is_on(
    tmp_path: Path,
) -> None:
    # given
    data = _declaring(_packed({"short.bin": b"x" * 5}), 0, 50, local_too=True)

    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        _sniff_zip_of(tmp_path, data, inflate_zip_entries=True)
    assert refused.value.refusal == ZIP_ENTRY_SIZE_MISMATCH_REFUSAL


def test_a_lying_entry_passes_when_scanning_is_off(tmp_path: Path) -> None:
    # given
    data = _declaring(_packed({"lie.bin": b"x" * 50}), 0, 5)

    # when
    sniffed = _sniff_zip_of(tmp_path, data)

    # then
    assert sniffed.family == "archive"


def test_an_entry_that_really_unpacks_above_the_entry_size_limit_is_refused_while_scanning_is_on(
    tmp_path: Path,
) -> None:
    # given
    data = _declaring(_packed({"bomb.bin": b"\0" * 4096}), 0, 5)

    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        _sniff_zip_of(tmp_path, data, inflate_zip_entries=True, max_zip_entry_bytes=100)
    assert refused.value.refusal == ZIP_ENTRY_INFLATES_TOO_LARGE_REFUSAL


def test_entries_that_unpack_above_the_total_limit_together_are_refused_while_scanning_is_on(
    tmp_path: Path,
) -> None:
    # given
    data = _packed({"a.bin": b"a" * 30, "b.bin": b"b" * 30})

    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        _sniff_zip_of(tmp_path, data, inflate_zip_entries=True, max_zip_inflated_bytes=50)
    assert refused.value.refusal == ZIP_INFLATED_TOO_LARGE_REFUSAL


def test_a_large_entry_is_inflated_a_bounded_chunk_at_a_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    sizes: list[int] = []
    real_decompressobj = zlib.decompressobj

    class Recorded:
        def __init__(self, wbits: int) -> None:
            self._real = real_decompressobj(wbits)

        def __getattr__(self, name: str) -> object:
            return getattr(self._real, name)

        def decompress(self, data: bytes, max_length: int = 0) -> bytes:
            out = self._real.decompress(data, max_length)
            sizes.append(len(out))
            return out

    monkeypatch.setattr(zlib, "decompressobj", Recorded)
    monkeypatch.setattr(sniffing, "_INFLATE_CHUNK_BYTES", 4096)
    random_part = random.Random(7).randbytes(20 * 1024)
    data = _packed({"zeros.bin": b"\0" * (64 * 1024), "random.bin": random_part})

    # when
    sniffed = _sniff_zip_of(tmp_path, data, inflate_zip_entries=True)

    # then
    assert sniffed.family == "archive"
    assert sum(sizes) == 84 * 1024
    assert max(sizes) <= 4096


def test_an_lzma_entry_with_too_short_properties_is_refused_while_scanning_is_on(tmp_path: Path) -> None:
    # given
    data = _packed({"a.bin": b"x" * 50}, zipfile.ZIP_LZMA)
    changed = bytearray(data)
    struct.pack_into("<H", changed, _local_header(data, 0) + 30 + len("a.bin") + 2, 2)

    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        _sniff_zip_of(tmp_path, bytes(changed), inflate_zip_entries=True)
    assert refused.value.refusal == TYPE_REFUSAL


def test_an_encrypted_entry_is_left_to_the_scanner(tmp_path: Path) -> None:
    # given
    changed = bytearray(_declaring(_packed({"secret.bin": b"x" * 50}), 0, 5))
    struct.pack_into("<H", changed, _central_header(bytes(changed), 0) + _CENTRAL_FLAGS_OFFSET, 1)
    struct.pack_into("<H", changed, _local_header(bytes(changed), 0) + _LOCAL_FLAGS_OFFSET, 1)

    # when
    sniffed = _sniff_zip_of(tmp_path, bytes(changed), inflate_zip_entries=True)

    # then
    assert sniffed.family == "archive"


def test_an_entry_of_an_unknown_compression_method_is_refused_while_scanning_is_on(tmp_path: Path) -> None:
    # given
    changed = bytearray(_packed({"a.bin": b"x" * 50}))
    struct.pack_into("<H", changed, _central_header(bytes(changed), 0) + _CENTRAL_METHOD_OFFSET, 99)

    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        _sniff_zip_of(tmp_path, bytes(changed), inflate_zip_entries=True)
    assert refused.value.refusal == TYPE_REFUSAL


@pytest.mark.parametrize("damage", ["local-header", "deflate-stream"])
def test_an_entry_that_cannot_be_inflated_is_refused_while_scanning_is_on(
    damage: str, tmp_path: Path
) -> None:
    # given
    data = _packed({"first.bin": b"x", "a.bin": bytes(range(256)) * 40})
    offset = _local_header(data, 1)
    changed = bytearray(data)
    if damage == "local-header":
        changed[offset : offset + 4] = b"XXXX"
    else:
        start = offset + 30 + len("a.bin")
        changed[start : start + 8] = b"\xff" * 8

    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        _sniff_zip_of(tmp_path, bytes(changed), inflate_zip_entries=True)
    assert refused.value.refusal == TYPE_REFUSAL


def test_an_office_file_is_inflated_and_stays_office_while_scanning_is_on(tmp_path: Path) -> None:
    # given
    docx = _packed({"[Content_Types].xml": b"<Types/>", "word/document.xml": b"<w:document/>"})

    # when
    sniffed = _sniff_zip_of(tmp_path, docx, inflate_zip_entries=True)

    # then
    assert sniffed == SniffedType("office", "docx", _DOCX_TYPE)


_LZMA_HEADER_BYTES = 4
_LZMA_DICTIONARY_OFFSET = _LZMA_HEADER_BYTES + 1
_LZMA_MIN_DICTIONARY_BYTES = 4096
_LOCAL_EXTRA_LENGTH_OFFSET = 28
_UTF8_NAME_FLAG = 0x800


def _lzma_data_start(data: bytes, name: str) -> int:
    return _local_header(data, 0) + 30 + len(name)


def test_an_lzma_entry_whose_properties_are_cut_off_by_the_end_of_the_file_is_refused_while_scanning_is_on(
    tmp_path: Path,
) -> None:
    # given
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_LZMA) as archive_file:
        archive_file.writestr("a.bin", b"x" * 50)
        archive_file.comment = b"\x09\x14\x05\x00"
    data = bytearray(buffer.getvalue())
    extra_length = len(data) - _LZMA_HEADER_BYTES - _lzma_data_start(bytes(data), "a.bin")
    struct.pack_into("<H", data, _local_header(bytes(data), 0) + _LOCAL_EXTRA_LENGTH_OFFSET, extra_length)

    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        _sniff_zip_of(tmp_path, bytes(data), inflate_zip_entries=True)
    assert refused.value.refusal == TYPE_REFUSAL


@pytest.mark.parametrize(
    ("declared", "unpacked", "expected"),
    [
        (0xFFFFFFFF, 50, _LZMA_MIN_DICTIONARY_BYTES),
        (0xFFFFFFFF, 10000, 10000),
        (6000, 10000, 6000),
        (0, 10000, _LZMA_MIN_DICTIONARY_BYTES),
    ],
    ids=["4-gib-small-entry", "4-gib-larger-entry", "declared-below-entry", "declared-zero"],
)
def test_an_lzma_dictionary_is_bounded_by_the_unpacked_size_of_its_entry(
    declared: int, unpacked: int, expected: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    data = bytearray(_packed({"a.bin": b"x" * unpacked}, zipfile.ZIP_LZMA))
    struct.pack_into("<L", data, _lzma_data_start(bytes(data), "a.bin") + _LZMA_DICTIONARY_OFFSET, declared)
    dictionaries: list[int] = []
    real_decompressor = lzma.LZMADecompressor

    def recorded(decoder_format: int, *, filters: list[dict[str, int]]) -> lzma.LZMADecompressor:
        dictionaries.append(filters[0]["dict_size"])
        return real_decompressor(decoder_format, filters=filters)

    monkeypatch.setattr(lzma, "LZMADecompressor", recorded)

    # when
    sniffed = _sniff_zip_of(tmp_path, bytes(data), inflate_zip_entries=True)

    # then
    assert sniffed.family == "archive"
    assert dictionaries == [expected]


@pytest.mark.parametrize(
    "failure",
    [
        MemoryError(),
        EOFError("End of stream already reached"),
        zlib.error("invalid stored block lengths"),
        lzma.LZMAError("Corrupt input data"),
        OSError("Invalid data stream"),
        struct.error("unpack requires a buffer of 4 bytes"),
        NotImplementedError("compression type"),
    ],
    ids=["memory", "eof", "zlib", "lzma", "bz2", "struct", "not-implemented"],
)
def test_an_inflation_failure_of_any_kind_is_refused_while_scanning_is_on(
    failure: BaseException, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    def broken(_decoder: object, _data: bytes, _max_length: int = -1) -> bytes:
        raise failure

    monkeypatch.setattr(sniffing._RawDeflate, "decompress", broken)

    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        _sniff_zip_of(tmp_path, _packed({"a.bin": b"x" * 50}), inflate_zip_entries=True)
    assert refused.value.refusal == TYPE_REFUSAL
    assert refused.value.__cause__ is failure


def test_a_zip_whose_utf8_flagged_name_is_not_utf8_is_refused(tmp_path: Path) -> None:
    # given
    data = bytearray(_packed({"a_.txt": b"x"}))
    central = _central_header(bytes(data), 0)
    local = _local_header(bytes(data), 0)
    for header, flags_offset in ((central, _CENTRAL_FLAGS_OFFSET), (local, _LOCAL_FLAGS_OFFSET)):
        struct.pack_into("<H", data, header + flags_offset, _UTF8_NAME_FLAG)
    data[central + 46 + 1] = 0xFF
    data[local + 30 + 1] = 0xFF

    # when / then
    with pytest.raises(RefusedTypeError) as refused:
        _sniff_zip_of(tmp_path, bytes(data))
    assert refused.value.refusal == TYPE_REFUSAL
    assert isinstance(refused.value.__cause__, UnicodeDecodeError)
