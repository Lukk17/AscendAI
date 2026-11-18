"""Decide the family of a downloaded file from its bytes, never from its name or headers.

The refused types are checked first, then the families in the order pdf, image, office,
archive and text. The first ``FIRST_BYTES_WINDOW`` bytes decide everything but a zip,
whose entries are listed once the file is complete, because a Java archive, an Android
package and a macro-enabled Office file are all zips. The size of a zip's central directory and
its entries are read from the directory before ``zipfile`` reads it, so a zip of too many entries
or of a huge directory is refused unread. While the malware scan is on, every entry that is not
encrypted is inflated in a stream of bounded chunks and counted, because the directory can lie
about the unpacked size, and clamd cuts what passes its limits without saying so.
"""

import bz2
import lzma
import re
import struct
import zipfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Final, Protocol

import filetype
from filetype.types import archive, image

from src.download.families import FileFamily
from src.fetch.byte_fetch import FIRST_BYTES_WINDOW

HTML_REFUSAL: Final[str] = "html"
TYPE_REFUSAL: Final[str] = "file_type_not_allowed"
ZIP_ENTRY_TOO_LARGE_REFUSAL: Final[str] = "zip_entry_too_large"
ZIP_ENTRY_INFLATES_TOO_LARGE_REFUSAL: Final[str] = "zip_entry_inflates_too_large"
ZIP_ENTRY_SIZE_MISMATCH_REFUSAL: Final[str] = "zip_entry_size_mismatch"
ZIP_INFLATED_TOO_LARGE_REFUSAL: Final[str] = "zip_inflated_too_large"
ZIP_DIRECTORY_TOO_LARGE_REFUSAL: Final[str] = "zip_directory_too_large"
ZIP_MAX_INFLATED_BYTES: Final[int] = 419430400

_PDF_WINDOW: Final[int] = 1024
_CONTENT_TYPES_ENTRY: Final[str] = "[Content_Types].xml"
_CONTENT_TYPES_MAX_BYTES: Final[int] = 1024 * 1024
_JAR_MANIFEST: Final[str] = "meta-inf/manifest.mf"
_APK_ENTRIES: Final[frozenset[str]] = frozenset({"androidmanifest.xml", "classes.dex"})
_MACRO_MARKERS: Final[tuple[bytes, ...]] = (b"macroenabled", b"vbaproject")
_VBA_PROJECT: Final[str] = "vbaproject.bin"
_UTF8_BOM: Final[bytes] = b"\xef\xbb\xbf"
_CUT_CHARACTER: Final[str] = "unexpected end of data"

_PE_MAGIC: Final[bytes] = b"MZ"
_ELF_MAGIC: Final[bytes] = b"\x7fELF"
_MACH_O_MAGICS: Final[tuple[bytes, ...]] = (
    b"\xfe\xed\xfa\xce",
    b"\xfe\xed\xfa\xcf",
    b"\xce\xfa\xed\xfe",
    b"\xcf\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
)
_OLE_MAGIC: Final[bytes] = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_SHEBANG: Final[bytes] = b"#!"
_LOCAL_HEADER: Final[bytes] = b"PK\x03\x04"
_ZIP_MAGICS: Final[tuple[bytes, ...]] = (_LOCAL_HEADER, b"PK\x05\x06", b"PK\x07\x08" + _LOCAL_HEADER)

_END_RECORD: Final[bytes] = b"PK\x05\x06"
_END_RECORD_FORMAT: Final[str] = "<4s4H2LH"
_END_RECORD_SIZE: Final[int] = struct.calcsize(_END_RECORD_FORMAT)
_MAX_COMMENT_BYTES: Final[int] = 0xFFFF
_ZIP64_LOCATOR: Final[bytes] = b"PK\x06\x07"
_ZIP64_LOCATOR_FORMAT: Final[str] = "<4sLQL"
_ZIP64_LOCATOR_SIZE: Final[int] = struct.calcsize(_ZIP64_LOCATOR_FORMAT)
_ZIP64_END_RECORD: Final[bytes] = b"PK\x06\x06"
_ZIP64_END_RECORD_FORMAT: Final[str] = "<4sQ2H2L4Q"
_ZIP64_END_RECORD_SIZE: Final[int] = struct.calcsize(_ZIP64_END_RECORD_FORMAT)
_CENTRAL_HEADER: Final[bytes] = b"PK\x01\x02"
_CENTRAL_HEADER_FORMAT: Final[str] = "<4s6H3L5H2L"
_CENTRAL_HEADER_SIZE: Final[int] = struct.calcsize(_CENTRAL_HEADER_FORMAT)
_CENTRAL_NAME_LENGTH_FIELD: Final[int] = 10
_LOCAL_HEADER_FORMAT: Final[str] = "<4s5H3L2H"
_LOCAL_HEADER_SIZE: Final[int] = struct.calcsize(_LOCAL_HEADER_FORMAT)
_LZMA_HEADER_FORMAT: Final[str] = "<2H"
_LZMA_HEADER_SIZE: Final[int] = struct.calcsize(_LZMA_HEADER_FORMAT)
_LZMA_PROPERTIES_SIZE: Final[int] = 5
_LZMA_DICTIONARY_SIZE_FIELD: Final[slice] = slice(1, 5)
_LZMA_LITERAL_CONTEXTS: Final[int] = 9
_LZMA_LITERAL_POSITIONS: Final[int] = 5
_LZMA_MIN_DICTIONARY_BYTES: Final[int] = 4096
_ENCRYPTED_FLAG: Final[int] = 0x1
_INFLATE_CHUNK_BYTES: Final[int] = 1024 * 1024

_MARKUP_PROLOG: Final[re.Pattern[bytes]] = re.compile(
    rb"\A(?:\s+|<\?.*?\?>|<!--.*?-->|<!doctype(?!\s+html)[^>\[]*(?:\[.*?\]\s*)?>)*", re.IGNORECASE | re.DOTALL
)
_HTML_DOCTYPE: Final[re.Pattern[bytes]] = re.compile(rb"<!doctype\s+html", re.IGNORECASE)
_ROOT_ELEMENT: Final[re.Pattern[bytes]] = re.compile(rb"<([a-z][\w.:-]*)", re.IGNORECASE)
_HTML_ROOTS: Final[frozenset[bytes]] = frozenset({b"html", b"head", b"body"})
_SVG_ROOT: Final[bytes] = b"svg"

_IMAGE_MATCHERS: Final = (image.Png(), image.Jpeg(), image.Gif(), image.Webp(), image.Tiff(), image.Bmp())
_ARCHIVE_MATCHERS: Final = (
    archive.Zip(),
    archive.Gz(),
    archive.Bz2(),
    archive.Xz(),
    archive.SevenZ(),
    archive.Tar(),
    archive.Rar(),
    archive.Zstd(),
)

_OFFICE_TYPES: Final[dict[str, tuple[str, str]]] = {
    "word/": ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "xl/": ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "ppt/": ("pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
}
_ARCHIVE_TYPES: Final[dict[str, str]] = {
    "zip": "application/zip",
    "gz": "application/gzip",
    "bz2": "application/x-bzip2",
    "xz": "application/x-xz",
    "7z": "application/x-7z-compressed",
    "tar": "application/x-tar",
    "rar": "application/vnd.rar",
    "zst": "application/zstd",
}
_TEXT_TYPE: Final[tuple[str, str]] = ("txt", "text/plain; charset=utf-8")
_PDF_TYPE: Final[tuple[str, str]] = ("pdf", "application/pdf")
_EXTENSIONS: Final[dict[str, str]] = {
    _PDF_TYPE[1]: _PDF_TYPE[0],
    **{matcher.mime: matcher.extension for matcher in _IMAGE_MATCHERS},
    **{content_type: extension for extension, content_type in _OFFICE_TYPES.values()},
    **{content_type: extension for extension, content_type in _ARCHIVE_TYPES.items()},
    _TEXT_TYPE[1]: _TEXT_TYPE[0],
}
_CANONICAL_EXTENSIONS: Final[dict[FileFamily, str]] = {
    "pdf": _PDF_TYPE[0],
    "image": "png",
    "archive": "zip",
    "text": _TEXT_TYPE[0],
    "office": "docx",
}


@dataclass(frozen=True)
class SniffedType:
    family: FileFamily
    extension: str
    content_type: str


def stored_type(family: FileFamily, content_type: str) -> SniffedType:
    """The type a stored record names.

    A content type no sniffing answers takes the canonical extension of the record's family.
    """
    return SniffedType(family, _EXTENSIONS.get(content_type, _CANONICAL_EXTENSIONS[family]), content_type)


class RefusedTypeError(Exception):
    """The bytes are a type no download may store, or a family the settings leave out."""

    def __init__(self, refusal: str) -> None:
        self.refusal = refusal
        super().__init__(refusal)


def _markup_start(head: bytes) -> bytes:
    body = head.removeprefix(_UTF8_BOM)
    prolog = _MARKUP_PROLOG.match(body)

    return body[prolog.end() if prolog else 0 :]


def _root_element(markup: bytes) -> bytes | None:
    element = _ROOT_ELEMENT.match(markup)
    if element is None:
        return None

    return element.group(1).lower().rpartition(b":")[2]


def _is_html(head: bytes) -> bool:
    markup = _markup_start(head)

    return _HTML_DOCTYPE.match(markup) is not None or _root_element(markup) in _HTML_ROOTS


def _refused_by_magic(head: bytes) -> bool:
    return (
        head.startswith((_PE_MAGIC, _ELF_MAGIC, _OLE_MAGIC, _SHEBANG, *_MACH_O_MAGICS))
        or _root_element(_markup_start(head)) == _SVG_ROOT
    )


def _is_text(head: bytes) -> bool:
    if b"\x00" in head:
        return False
    try:
        head.removeprefix(_UTF8_BOM).decode("utf-8")
    except UnicodeDecodeError as failure:
        return failure.reason == _CUT_CHARACTER

    return True


def _magic_type(head: bytes) -> SniffedType | None:
    if b"%PDF-" in head[:_PDF_WINDOW]:
        return SniffedType("pdf", *_PDF_TYPE)
    found = filetype.match(head, matchers=list(_IMAGE_MATCHERS))
    if found is not None:
        return SniffedType("image", found.extension, found.mime)
    found = filetype.match(head, matchers=list(_ARCHIVE_MATCHERS))
    if found is not None:
        return SniffedType("archive", found.extension, _ARCHIVE_TYPES[found.extension])
    if _is_text(head):
        return SniffedType("text", *_TEXT_TYPE)

    return None


def sniff_head(head: bytes, allowed: tuple[str, ...]) -> SniffedType:
    """The type of the first bytes of a file, a zip still waiting for ``sniff_zip``.

    Raises:
        RefusedTypeError: with ``HTML_REFUSAL`` for a web page, ``TYPE_REFUSAL`` for any other refusal.
    """
    window = head[:FIRST_BYTES_WINDOW]
    if _is_html(window):
        raise RefusedTypeError(HTML_REFUSAL)
    if _refused_by_magic(window):
        raise RefusedTypeError(TYPE_REFUSAL)
    sniffed = _magic_type(window)
    if sniffed is None or (sniffed.family not in allowed and not is_zip(window)):
        raise RefusedTypeError(TYPE_REFUSAL)

    return sniffed


class FirstBytesRefusal:
    """The first bytes check ``stream_to_file`` runs, answering the refusal or None."""

    def __init__(self, allowed: tuple[str, ...]) -> None:
        self._allowed = allowed

    def __call__(self, head: bytes) -> str | None:
        try:
            sniff_head(head, self._allowed)
        except RefusedTypeError as refused:
            return refused.refusal

        return None


def is_zip(head: bytes) -> bool:
    return head.startswith(_ZIP_MAGICS)


def _central_directory(stream: BinaryIO) -> tuple[int, int, int]:
    """The declared entry count, the size and the start of the central directory of a zip.

    Raises:
        RefusedTypeError: with ``TYPE_REFUSAL`` when no end of central directory record is found.
    """
    file_size = stream.seek(0, 2)
    tail_start = max(file_size - _END_RECORD_SIZE - _MAX_COMMENT_BYTES, 0)
    stream.seek(tail_start)
    tail = stream.read()
    found = tail.rfind(_END_RECORD)
    if found < 0 or len(tail) - found < _END_RECORD_SIZE:
        raise RefusedTypeError(TYPE_REFUSAL)
    record = struct.unpack(_END_RECORD_FORMAT, tail[found : found + _END_RECORD_SIZE])
    entries, size, end_position = record[4], record[5], tail_start + found
    locator_start = found - _ZIP64_LOCATOR_SIZE
    if locator_start < 0 or tail[locator_start : locator_start + len(_ZIP64_LOCATOR)] != _ZIP64_LOCATOR:
        return entries, size, end_position - size

    return _zip64_directory(stream, end_position - _ZIP64_LOCATOR_SIZE - _ZIP64_END_RECORD_SIZE)


def _zip64_directory(stream: BinaryIO, record_position: int) -> tuple[int, int, int]:
    if record_position < 0:
        raise RefusedTypeError(TYPE_REFUSAL)
    stream.seek(record_position)
    raw = stream.read(_ZIP64_END_RECORD_SIZE)
    if len(raw) < _ZIP64_END_RECORD_SIZE or not raw.startswith(_ZIP64_END_RECORD):
        raise RefusedTypeError(TYPE_REFUSAL)
    record = struct.unpack(_ZIP64_END_RECORD_FORMAT, raw)
    entries, size = record[7], record[8]

    return entries, size, record_position - size


def _counted_entries(stream: BinaryIO, start: int, size: int, limit: int) -> int:
    """The entries of the central directory, counted header by header and stopped above *limit*."""
    if start < 0:
        raise RefusedTypeError(TYPE_REFUSAL)
    stream.seek(start)
    counted = 0
    read = 0
    while read < size and counted <= limit:
        header = stream.read(_CENTRAL_HEADER_SIZE)
        if len(header) < _CENTRAL_HEADER_SIZE or not header.startswith(_CENTRAL_HEADER):
            raise RefusedTypeError(TYPE_REFUSAL)
        fields = struct.unpack(_CENTRAL_HEADER_FORMAT, header)
        variable = sum(fields[_CENTRAL_NAME_LENGTH_FIELD : _CENTRAL_NAME_LENGTH_FIELD + 3])
        stream.seek(variable, 1)
        read += _CENTRAL_HEADER_SIZE + variable
        counted += 1

    return counted


def check_zip_entries(path: Path, limit: int, max_directory_bytes: int) -> int:
    """Refuse a zip whose central directory is too large or holds more than *limit* entries.

    Answers where the central directory starts.

    Raises:
        RefusedTypeError: ``ZIP_DIRECTORY_TOO_LARGE_REFUSAL`` above *max_directory_bytes*, else
            ``TYPE_REFUSAL`` above *limit* or for an unreadable central directory.
    """
    with path.open("rb") as stream:
        declared, size, start = _central_directory(stream)
        if size > max_directory_bytes:
            raise RefusedTypeError(ZIP_DIRECTORY_TOO_LARGE_REFUSAL)
        if declared > limit or _counted_entries(stream, start, size, limit) > limit:
            raise RefusedTypeError(TYPE_REFUSAL)

    return start


def _office_type(archive_file: zipfile.ZipFile, names: list[str]) -> SniffedType | None:
    if _CONTENT_TYPES_ENTRY not in names:
        return None
    if any(name.lower().rpartition("/")[2] == _VBA_PROJECT for name in names):
        raise RefusedTypeError(TYPE_REFUSAL)
    with archive_file.open(_CONTENT_TYPES_ENTRY) as entry:
        content_types = entry.read(_CONTENT_TYPES_MAX_BYTES).lower()
    if any(marker in content_types for marker in _MACRO_MARKERS):
        raise RefusedTypeError(TYPE_REFUSAL)
    for folder, (extension, content_type) in _OFFICE_TYPES.items():
        if any(name.startswith(folder) for name in names):
            return SniffedType("office", extension, content_type)

    return None


def _is_java_or_android(names: list[str]) -> bool:
    lowered = {name.lower() for name in names}

    return _JAR_MANIFEST in lowered or not lowered.isdisjoint(_APK_ENTRIES)


@dataclass(frozen=True)
class ZipLimits:
    """What a zip may hold: entries, declared and inflated sizes, and whether entries are inflated."""

    max_entries: int
    max_entry_bytes: int
    max_directory_bytes: int
    inflate: bool = False
    max_inflated_bytes: int = ZIP_MAX_INFLATED_BYTES


class _Decompressor(Protocol):
    @property
    def eof(self) -> bool: ...

    @property
    def needs_input(self) -> bool: ...

    def decompress(self, data: bytes, max_length: int = -1) -> bytes: ...


class _RawDeflate:
    """``zlib`` raw deflate behind the ``needs_input`` interface of ``bz2`` and ``lzma``."""

    def __init__(self) -> None:
        self._inflater = zlib.decompressobj(-zlib.MAX_WBITS)
        self._output_was_full = False

    @property
    def eof(self) -> bool:
        return self._inflater.eof

    @property
    def needs_input(self) -> bool:
        return not self._inflater.unconsumed_tail and not self._output_was_full

    def decompress(self, data: bytes, max_length: int = -1) -> bytes:
        out = self._inflater.decompress(self._inflater.unconsumed_tail + data, max_length)
        self._output_was_full = len(out) == max_length
        return out


def _lzma_decompressor(stream: BinaryIO, entry: zipfile.ZipInfo) -> tuple[_Decompressor, int]:
    """The raw LZMA1 decoder of a zip entry, and the bytes its header took.

    The dictionary is the declared size held between 4096 bytes and the unpacked size of *entry*.
    """
    _version, properties_size = struct.unpack(_LZMA_HEADER_FORMAT, stream.read(_LZMA_HEADER_SIZE))
    properties = stream.read(properties_size)
    if len(properties) < _LZMA_PROPERTIES_SIZE:
        raise RefusedTypeError(TYPE_REFUSAL)
    declared_dictionary = int.from_bytes(properties[_LZMA_DICTIONARY_SIZE_FIELD], "little")
    literal_contexts, rest = properties[0] % _LZMA_LITERAL_CONTEXTS, properties[0] // _LZMA_LITERAL_CONTEXTS
    literal_positions, position_bits = rest % _LZMA_LITERAL_POSITIONS, rest // _LZMA_LITERAL_POSITIONS
    lzma_filter = {
        "id": lzma.FILTER_LZMA1,
        "lc": literal_contexts,
        "lp": literal_positions,
        "pb": position_bits,
        "dict_size": max(min(declared_dictionary, entry.file_size), _LZMA_MIN_DICTIONARY_BYTES),
    }
    decoder = lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=[lzma_filter])

    return decoder, _LZMA_HEADER_SIZE + properties_size


def _decompressor(entry: zipfile.ZipInfo, stream: BinaryIO) -> tuple[_Decompressor | None, int]:
    """The decoder of the method of *entry* with the header bytes it read, None for a stored entry."""
    method = entry.compress_type
    if method == zipfile.ZIP_STORED:
        return None, 0
    if method == zipfile.ZIP_DEFLATED:
        return _RawDeflate(), 0
    if method == zipfile.ZIP_BZIP2:
        return bz2.BZ2Decompressor(), 0
    if method == zipfile.ZIP_LZMA:
        return _lzma_decompressor(stream, entry)
    raise RefusedTypeError(TYPE_REFUSAL)


def _compressed_chunks(stream: BinaryIO, length: int) -> Iterator[bytes]:
    for start in range(0, length, _INFLATE_CHUNK_BYTES):
        yield stream.read(min(_INFLATE_CHUNK_BYTES, length - start))


def _decoded(decoder: _Decompressor, chunk: bytes) -> Iterator[bytes]:
    yield decoder.decompress(chunk, _INFLATE_CHUNK_BYTES)
    while not decoder.eof and not decoder.needs_input:
        yield decoder.decompress(b"", _INFLATE_CHUNK_BYTES)


def _inflated_chunks(stream: BinaryIO, entry: zipfile.ZipInfo, directory_start: int) -> Iterator[bytes]:
    """The unpacked bytes of *entry*, a bounded chunk at a time, read from its own data only."""
    stream.seek(entry.header_offset)
    header = stream.read(_LOCAL_HEADER_SIZE)
    if not header.startswith(_LOCAL_HEADER):
        raise RefusedTypeError(TYPE_REFUSAL)
    fields = struct.unpack(_LOCAL_HEADER_FORMAT, header)
    data_start = entry.header_offset + _LOCAL_HEADER_SIZE + fields[-2] + fields[-1]
    stream.seek(data_start)
    decoder, header_bytes = _decompressor(entry, stream)
    length = min(entry.compress_size, directory_start - data_start) - header_bytes
    for chunk in _compressed_chunks(stream, length):
        if decoder is None:
            yield chunk
        else:
            yield from _decoded(decoder, chunk)
            if decoder.eof:
                return


def _check_inflated_sizes(
    path: Path, entries: list[zipfile.ZipInfo], directory_start: int, limits: ZipLimits
) -> None:
    """Inflate every entry that is not encrypted and refuse a size the directory hides or that is too large.

    Raises:
        RefusedTypeError: for an entry above the entry limit, an entry whose size differs from the declared
            one, entries above the total limit together, or an entry that cannot be inflated.
    """
    total = 0
    with path.open("rb") as stream:
        for entry in entries:
            if entry.flag_bits & _ENCRYPTED_FLAG:
                continue
            counted = 0
            for chunk in _inflated_chunks(stream, entry, directory_start):
                counted += len(chunk)
                total += len(chunk)
                if counted > limits.max_entry_bytes:
                    raise RefusedTypeError(ZIP_ENTRY_INFLATES_TOO_LARGE_REFUSAL)
                if counted > entry.file_size:
                    raise RefusedTypeError(ZIP_ENTRY_SIZE_MISMATCH_REFUSAL)
                if total > limits.max_inflated_bytes:
                    raise RefusedTypeError(ZIP_INFLATED_TOO_LARGE_REFUSAL)
            if counted != entry.file_size:
                raise RefusedTypeError(ZIP_ENTRY_SIZE_MISMATCH_REFUSAL)


def sniff_zip(path: Path, limits: ZipLimits) -> SniffedType:
    """The type of a complete zip: a Java archive or Android package is refused, Office Open XML is office.

    Raises:
        RefusedTypeError: ``ZIP_DIRECTORY_TOO_LARGE_REFUSAL``, ``ZIP_ENTRY_TOO_LARGE_REFUSAL``, one of the
            inflated size refusals while *limits* inflates, else ``TYPE_REFUSAL``.
    """
    try:
        directory_start = check_zip_entries(path, limits.max_entries, limits.max_directory_bytes)
        with zipfile.ZipFile(path) as archive_file:
            entries = archive_file.infolist()
            if any(entry.file_size > limits.max_entry_bytes for entry in entries):
                raise RefusedTypeError(ZIP_ENTRY_TOO_LARGE_REFUSAL)
            names = archive_file.namelist()
            if _is_java_or_android(names):
                raise RefusedTypeError(TYPE_REFUSAL)
            office = _office_type(archive_file, names)
        if limits.inflate:
            _check_inflated_sizes(path, entries, directory_start, limits)
    except (
        zipfile.BadZipFile,
        OSError,
        EOFError,
        KeyError,
        RuntimeError,
        NotImplementedError,
        zlib.error,
        lzma.LZMAError,
        struct.error,
        MemoryError,
        UnicodeDecodeError,
    ) as failure:
        raise RefusedTypeError(TYPE_REFUSAL) from failure

    return office or SniffedType("archive", "zip", _ARCHIVE_TYPES["zip"])


def sniff_file(
    path: Path,
    allowed: tuple[str, ...],
    *,
    max_zip_entries: int,
    max_zip_entry_bytes: int,
    max_zip_directory_bytes: int,
    inflate_zip_entries: bool = False,
    max_zip_inflated_bytes: int = ZIP_MAX_INFLATED_BYTES,
) -> SniffedType:
    """The final type of a complete file, its zip entries counted, listed and inflated when it is a zip.

    Raises:
        RefusedTypeError: for a refused type or a family outside *allowed*.
    """
    with path.open("rb") as stream:
        head = stream.read(FIRST_BYTES_WINDOW)
    sniffed = sniff_head(head, allowed)
    if is_zip(head):
        limits = ZipLimits(
            max_zip_entries,
            max_zip_entry_bytes,
            max_zip_directory_bytes,
            inflate_zip_entries,
            max_zip_inflated_bytes,
        )
        sniffed = sniff_zip(path, limits)
    if sniffed.family not in allowed:
        raise RefusedTypeError(TYPE_REFUSAL)

    return sniffed
