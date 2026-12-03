"""Secret settings read from the file a `<NAME>_FILE` setting names, as compose secrets reach a container."""

from collections.abc import Mapping
from pathlib import Path
from typing import Final

SECRET_SETTINGS: Final[tuple[str, ...]] = (
    "REDIS_URL",
    "OBJECT_STORE_S3_ACCESS_KEY",
    "OBJECT_STORE_S3_SECRET_KEY",
    "EXTRACTION_LLM_API_KEY",
)
FILE_SETTING_SUFFIX: Final[str] = "_FILE"
_FINAL_LINE_FEED: Final[bytes] = b"\n"


def file_setting(name: str) -> str:
    return f"{name}{FILE_SETTING_SUFFIX}"


def read_secret_files(values: Mapping[str, object]) -> dict[str, object]:
    """*values* with each secret whose file setting is set read from that file, one final line feed dropped.

    Raises:
        ValueError: naming the settings, never a value or a path, when a secret is set both ways or its file
            cannot be read as UTF-8 text.
    """
    read = dict(values)
    for name in SECRET_SETTINGS:
        path = read.get(file_setting(name))
        if not path:
            continue
        if read.get(name):
            raise ValueError(f"{name} and {file_setting(name)} are both set, set only one of them")
        read[name] = _read_secret(name, str(path))

    return read


def _read_secret(name: str, path: str) -> str:
    content: bytes | None
    try:
        content = Path(path).read_bytes()
    except OSError:
        content = None
    if content is None:
        raise ValueError(f"{file_setting(name)} names no file the service can read")

    text: str | None
    try:
        text = content.removesuffix(_FINAL_LINE_FEED).decode("utf-8")
    except UnicodeDecodeError:
        text = None
    if text is None:
        raise ValueError(f"{file_setting(name)} holds no UTF-8 text")

    return text
