"""Secret settings read from the file a `<NAME>_FILE` setting names, as compose secrets reach a container."""

import os
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import Final

SECRET_SETTINGS: Final[tuple[str, ...]] = (
    "REDIS_URL",
    "OBJECT_STORE_S3_ACCESS_KEY",
    "OBJECT_STORE_S3_SECRET_KEY",
    "EXTRACTION_LLM_API_KEY",
    "PROXY_URL",
    "CRAWL_PROXY_URL",
)
AWS_KEY_VARIABLES: Final[tuple[str, ...]] = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_SECURITY_TOKEN",
    "AWS_CONTAINER_AUTHORIZATION_TOKEN",
)
SECRET_FILE_MAX_BYTES: Final[int] = 65536
FILE_SETTING_SUFFIX: Final[str] = "_FILE"
_FINAL_LINE_FEED: Final[bytes] = b"\n"
_OPEN_FLAGS: Final[int] = os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC


def file_setting(name: str) -> str:
    return f"{name}{FILE_SETTING_SUFFIX}"


def read_secret_files(values: Mapping[str, object]) -> dict[str, object]:
    """*values* with each secret whose file setting is set read from that file, one final line feed dropped.

    Raises:
        ValueError: naming the settings, never a value or a path, when a secret is set both ways or its file
            is no regular file of at most SECRET_FILE_MAX_BYTES bytes the service can read as UTF-8 text.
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


def refuse_aws_key_variables(environment: Mapping[str, str]) -> None:
    """Refuse an AWS key variable boto3 would read from *environment*, where every child process inherits it.

    Raises:
        ValueError: naming the first such variable present, never its value.
    """
    for name in AWS_KEY_VARIABLES:
        if name in environment:
            raise ValueError(
                f"{name} is set, remove it and give the store keys through "
                f"{file_setting('OBJECT_STORE_S3_ACCESS_KEY')} and "
                f"{file_setting('OBJECT_STORE_S3_SECRET_KEY')}"
            )


def _read_secret(name: str, path: str) -> str:
    content = _regular_file_content(path)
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


def _regular_file_content(path: str) -> bytes | None:
    try:
        if not stat.S_ISREG(Path(path).stat().st_mode):
            return None
        with os.fdopen(os.open(path, _OPEN_FLAGS), "rb") as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                return None
            content = file.read(SECRET_FILE_MAX_BYTES + 1)
    except OSError:
        return None

    return content if len(content) <= SECRET_FILE_MAX_BYTES else None
