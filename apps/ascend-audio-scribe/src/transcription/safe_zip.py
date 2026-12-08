import contextlib
import zipfile
import zlib
from collections.abc import Callable, Collection
from pathlib import Path
from typing import TypeVar

from src.api.exception_handlers import FileSizeExceededError
from src.config.config import settings
from src.transcription.audio_conversion import safe_token

ROOT_REMOVED_MESSAGE = "The extraction folder was removed."
INVALID_ZIP_MESSAGE = "The file is not a valid zip."

_CORRUPT_ZIP_ERRORS = (zipfile.BadZipFile, zlib.error)

_ZipResult = TypeVar("_ZipResult")


def _check_zip_size_cap(total_uncompressed: int) -> None:
    cap = settings.MAX_ZIP_UNCOMPRESSED_BYTES
    if total_uncompressed > cap:
        raise FileSizeExceededError(f"Zip uncompressed size exceeds {cap} bytes")


def _check_entry_count(zip_ref: zipfile.ZipFile) -> None:
    cap = settings.MAX_ZIP_ENTRIES
    if len(zip_ref.infolist()) > cap:
        raise ValueError(f"The zip holds more than {cap} entries.")


def _read_zip(zip_path: str, read: Callable[[zipfile.ZipFile], _ZipResult]) -> _ZipResult:
    with contextlib.suppress(*_CORRUPT_ZIP_ERRORS), zipfile.ZipFile(zip_path, "r") as zip_ref:
        _check_entry_count(zip_ref)
        return read(zip_ref)
    raise ValueError(INVALID_ZIP_MESSAGE)


def _check_root_still_exists(root: Path) -> None:
    if not root.is_dir():
        raise FileNotFoundError(ROOT_REMOVED_MESSAGE)


def _create_folder_below_root(root: Path, folder: Path) -> None:
    """Create `folder` one level at a time below `root`, never `root` itself.

    A removed root therefore stays removed and the first `mkdir` raises FileNotFoundError.
    """

    current = root
    for part in folder.relative_to(root).parts:
        current = current / part
        current.mkdir(exist_ok=True)


def _handle_zip_directory_entry(name: str, root: Path) -> None:
    target_dir = (root / name).resolve()
    if not target_dir.is_relative_to(root):
        raise ValueError(f"Zip directory entry escapes extraction root: {name}")
    _create_folder_below_root(root, target_dir)


def _resolve_zip_member_target(name: str, root: Path) -> Path:
    """Compute the on-disk target for a zip member, after stripping absolute
    prefixes and renaming any flag-shaped basenames (`-foo.wav` →
    `_dash_<token>.wav`) so ffmpeg can never mis-parse the path as a flag."""

    sanitised = name.lstrip("/\\")
    stem = Path(sanitised).name
    if stem.startswith("-"):
        renamed = f"_dash_{safe_token()}{Path(sanitised).suffix}"
        sanitised = str(Path(sanitised).parent / renamed)
    target = (root / sanitised).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"Zip member escapes extraction root: {name}")
    return target


def _stream_member_to_disk(
    zip_ref: zipfile.ZipFile, member: zipfile.ZipInfo, target: Path, root: Path
) -> None:
    _create_folder_below_root(root, target.parent)
    with zip_ref.open(member) as src, target.open("wb") as dst:
        while True:
            chunk = src.read(settings.UPLOAD_BUFFER_BYTES)
            if not chunk:
                break
            dst.write(chunk)


def _extract_members(
    zip_ref: zipfile.ZipFile, root: Path, members: Collection[str] | None
) -> dict[str, Path]:
    total_uncompressed = 0
    extracted: dict[str, Path] = {}

    for member in zip_ref.infolist():
        name = member.filename
        if members is not None and name not in members:
            continue

        total_uncompressed += member.file_size
        _check_zip_size_cap(total_uncompressed)
        _check_root_still_exists(root)

        if not name or name.endswith("/"):
            _handle_zip_directory_entry(name, root)
            continue

        target = _resolve_zip_member_target(name, root)
        _stream_member_to_disk(zip_ref, member, target, root)
        extracted[name] = target

    return extracted


def zip_member_names(zip_path: str) -> list[str]:
    """List every entry name of a zip without unpacking anything.

    Raises:
        ValueError: when the file is not a valid zip or holds more than MAX_ZIP_ENTRIES entries.
    """

    return _read_zip(zip_path, zipfile.ZipFile.namelist)


def safe_zip_extract(
    zip_path: str, extraction_dir: str, members: Collection[str] | None = None
) -> dict[str, Path]:
    """Unpack a zip into `extraction_dir`, guarded against zip slip and zip bombs.

    A member whose path resolves outside the folder is refused, leading slashes and backslashes are
    stripped first, and a flag-shaped file name is renamed. The uncompressed sizes of the unpacked
    members count against MAX_ZIP_UNCOMPRESSED_BYTES. A symlink entry is written as a plain file
    holding the link text, never as a link. A drive letter gets no special handling. The folder is
    never created, so unpacking stops once it was removed.

    Args:
        members: the member names to unpack, every member when None.

    Returns:
        every extracted file, keyed by its member name inside the zip.

    Raises:
        ValueError: when a member escapes the folder, the file is not a valid zip, or it holds more than
            MAX_ZIP_ENTRIES entries.
        FileSizeExceededError: when the unpacked members exceed MAX_ZIP_UNCOMPRESSED_BYTES.
        FileNotFoundError: when the folder was removed while unpacking.
    """

    root = Path(extraction_dir).resolve()
    return _read_zip(zip_path, lambda zip_ref: _extract_members(zip_ref, root, members))
