from typing import Final, Literal

FileFamily = Literal["pdf", "image", "archive", "text", "office"]

FILE_FAMILIES: Final[tuple[FileFamily, ...]] = ("pdf", "image", "archive", "text", "office")

DOWNLOAD_MODULE: Final[str] = "web-download"
