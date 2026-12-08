import unicodedata
from datetime import datetime
from email.message import Message
from pathlib import PurePosixPath
from typing import Any, Final, Literal
from urllib.parse import quote, unquote, urlsplit

from pydantic import BaseModel, Field, SerializerFunctionWrapHandler, model_serializer

from src.download.errors import InvalidFileNameError
from src.download.families import FileFamily
from src.download.sniffing import SniffedType
from src.session.profile import Profile, ReadUrl

FALLBACK_FILE_NAME: Final[str] = "download"
DOWNLOAD_ID_PATTERN: Final[str] = r"^[0-9a-f]{64}$"
FILE_NAME_FIELD_MAX_LENGTH: Final[int] = 1024

DENIED_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {
        "exe",
        "dll",
        "msi",
        "bat",
        "cmd",
        "com",
        "scr",
        "ps1",
        "psm1",
        "vbs",
        "vbe",
        "js",
        "jse",
        "wsf",
        "hta",
        "jar",
        "sh",
        "apk",
        "app",
        "dmg",
        "pkg",
        "lnk",
        "reg",
        "svg",
        "html",
        "htm",
        "xhtml",
    }
)
_FORBIDDEN_CHARACTERS: Final[frozenset[str]] = frozenset('/\\:*?"<>|')
_TRAILING_IGNORED: Final[str] = " ."
_ALLOWED_EXTENSIONS: Final[dict[FileFamily, frozenset[str]]] = {
    "pdf": frozenset({"pdf"}),
    "image": frozenset({"png", "jpg", "jpeg", "gif", "webp", "tif", "tiff", "bmp"}),
    "archive": frozenset({"zip", "gz", "tgz", "bz2", "xz", "7z", "tar", "rar", "zst"}),
    "office": frozenset({"docx", "xlsx", "pptx"}),
    "text": frozenset(
        {
            "txt",
            "csv",
            "tsv",
            "md",
            "json",
            "log",
            "kicad_sch",
            "kicad_pcb",
            "kicad_pro",
            "kicad_sym",
            "kicad_mod",
            "sch",
            "brd",
            "lbr",
            "gbr",
            "gtl",
            "gbl",
            "gto",
            "gbo",
            "gts",
            "gbs",
            "gtp",
            "gbp",
            "gko",
            "gm1",
            "g1",
            "g2",
            "drl",
            "xln",
            "step",
            "stp",
            "cir",
            "net",
            "sp",
            "spi",
            "asc",
            "asy",
        }
    ),
}

FetchPath = Literal["direct", "browser_session", "browser_download"]
ScanStatus = Literal["skipped", "clean"]


def _is_control(character: str) -> bool:
    return unicodedata.category(character).startswith("C")


def _extension(name: str) -> str:
    suffix = PurePosixPath(name).suffix

    return suffix[1:].lower() if len(suffix) > 1 else ""


def check_caller_name(name: str, max_length: int) -> str:
    """A caller's file name as given, or a refusal naming the rule it breaks.

    Raises:
        InvalidFileNameError: for an empty, too long, unsafe or executable name, or a bad start or end.
    """
    if not name:
        raise InvalidFileNameError("must not be empty")
    if len(name) > max_length:
        raise InvalidFileNameError(f"must have at most {max_length} characters")
    if any(character in _FORBIDDEN_CHARACTERS or _is_control(character) for character in name):
        raise InvalidFileNameError('must not hold a path separator, a control character or one of :*?"<>|')
    if name.startswith("."):
        raise InvalidFileNameError("must not start with a dot")
    extension = _extension(name.rstrip(_TRAILING_IGNORED))
    if extension in DENIED_EXTENSIONS:
        raise InvalidFileNameError(f"must not end in .{extension}")
    if name.endswith(tuple(_TRAILING_IGNORED)):
        raise InvalidFileNameError("must not end in a space or a dot")

    return name


def _cut_keeping_extension(name: str, max_length: int) -> str:
    if len(name) <= max_length:
        return name
    extension = _extension(name)
    room = max_length - len(extension) - 1
    if not extension or room < 1:
        return name[:max_length]

    return f"{name[:room]}.{extension}"


def clean_server_name(name: str, max_length: int) -> str | None:
    """A name a server sent, with the unsafe characters removed and cut keeping its extension."""
    kept = "".join(
        character
        for character in name
        if character not in _FORBIDDEN_CHARACTERS and not _is_control(character)
    )
    kept = kept.strip().lstrip(".").strip()
    if not kept:
        return None

    return _cut_keeping_extension(kept, max_length)


def _disposition_name(headers: dict[str, str]) -> str | None:
    disposition = headers.get("content-disposition")
    if not disposition:
        return None
    message = Message()
    message["content-disposition"] = disposition

    return message.get_filename()


def server_name(headers: dict[str, str], final_url: str, max_length: int) -> str:
    """The name the server gave: Content-Disposition, else the last path segment, else the fallback."""
    for candidate in (_disposition_name(headers), unquote(PurePosixPath(urlsplit(final_url).path).name)):
        cleaned = clean_server_name(candidate, max_length) if candidate else None
        if cleaned:
            return cleaned

    return FALLBACK_FILE_NAME


def attachment_disposition(name: str) -> str:
    """A Content-Disposition of type attachment that names *name*, percent-encoded as UTF-8."""
    return f"attachment; filename*=UTF-8''{quote(name, safe='')}"


def final_name(name: str, sniffed: SniffedType, max_length: int) -> str:
    """*name* with its extension replaced by the sniffed one unless the sniffed family allows it."""
    extension = _extension(name)
    if extension in _ALLOWED_EXTENSIONS[sniffed.family]:
        return _cut_keeping_extension(name, max_length)
    stem = name[: -len(extension) - 1] if extension else name

    return _cut_keeping_extension(f"{stem}.{sniffed.extension}", max_length)


class DownloadRequest(BaseModel):
    url: ReadUrl = Field(description="Address of the file to download, http or https.")
    expected_type: FileFamily | None = Field(
        default=None, description="Family the file must be: pdf, image, archive, text or office."
    )
    file_name: str | None = Field(
        default=None, max_length=FILE_NAME_FIELD_MAX_LENGTH, description="Name to store the file under."
    )
    profile: Profile | None = Field(default=None, description="Session profile, as on web_read.")


class KeepRequest(BaseModel):
    file_name: str | None = Field(
        default=None, max_length=FILE_NAME_FIELD_MAX_LENGTH, description="Name to keep the file under."
    )


class ScanRecord(BaseModel):
    status: ScanStatus


class StorageLocation(BaseModel):
    bucket: str
    key: str


class DownloadMeta(BaseModel):
    download_id: str = Field(pattern=DOWNLOAD_ID_PATTERN)
    file_name: str
    family: FileFamily
    content_type: str
    size_bytes: int = Field(ge=0)
    sha256: str = Field(pattern=DOWNLOAD_ID_PATTERN)
    source_url: str
    source_host: str
    first_fetched_at: datetime
    last_fetched_at: datetime
    fetch_count: int = Field(ge=1)
    fetch_path: FetchPath
    scan: ScanRecord


class KeptMeta(DownloadMeta):
    kept_at: datetime


class _Linked(BaseModel):
    """A record with a fresh link, and its storage location only for the single record reads."""

    download_url: str
    link_expires_at: datetime
    storage: StorageLocation | None = None

    @model_serializer(mode="wrap")
    def _without_empty_storage(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if data.get("storage") is None:
            data.pop("storage", None)
        return data


class DownloadView(_Linked, DownloadMeta):
    deduplicated: bool = False


class KeptView(_Linked, KeptMeta):
    pass


class DownloadPage(BaseModel):
    items: list[DownloadView]
    next_cursor: str | None


class KeptPage(BaseModel):
    items: list[KeptView]
    next_cursor: str | None
