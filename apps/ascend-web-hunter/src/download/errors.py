class InvalidFileNameError(Exception):
    def __init__(self, reason: str) -> None:
        self.message = f"file_name {reason}."
        super().__init__(self.message)


class NotAFileError(Exception):
    def __init__(self) -> None:
        self.message = (
            "The address serves a web page, not a file. Read the page with web_read and include_links "
            "to find the file link."
        )
        super().__init__(self.message)


class FileTypeNotAllowedError(Exception):
    def __init__(self, message: str = "The file type is not allowed for downloads.") -> None:
        self.message = message
        super().__init__(self.message)

    @classmethod
    def zip_entry_too_large(cls, max_entry_bytes: int) -> "FileTypeNotAllowedError":
        return cls(
            "The zip holds an entry that declares an unpacked size above DOWNLOAD_ZIP_MAX_ENTRY_BYTES "
            f"({max_entry_bytes} bytes)."
        )

    @classmethod
    def zip_entry_inflates_too_large(cls, max_entry_bytes: int) -> "FileTypeNotAllowedError":
        return cls(
            "The zip holds an entry that unpacks to more than DOWNLOAD_ZIP_MAX_ENTRY_BYTES "
            f"({max_entry_bytes} bytes)."
        )

    @classmethod
    def zip_entry_size_mismatch(cls) -> "FileTypeNotAllowedError":
        return cls("The zip holds an entry that unpacks to another size than its central directory declares.")

    @classmethod
    def zip_inflated_too_large(cls, max_inflated_bytes: int) -> "FileTypeNotAllowedError":
        return cls(
            f"The entries of the zip unpack to more than {max_inflated_bytes} bytes together, the most the "
            "malware scanner checks."
        )

    @classmethod
    def zip_directory_too_large(cls, max_directory_bytes: int) -> "FileTypeNotAllowedError":
        return cls(
            "The central directory of the zip is larger than DOWNLOAD_ZIP_MAX_DIRECTORY_BYTES "
            f"({max_directory_bytes} bytes)."
        )


class TypeMismatchError(Exception):
    def __init__(self, expected: str, found: str) -> None:
        self.message = f"The file is {found}, not the expected {expected}."
        super().__init__(self.message)


class DownloadTooLargeError(Exception):
    def __init__(self, max_bytes: int) -> None:
        self.message = f"The file is larger than DOWNLOAD_MAX_BYTES ({max_bytes} bytes)."
        super().__init__(self.message)


class MalwareDetectedError(Exception):
    def __init__(
        self, message: str = "The malware scan found a known signature in the file. Nothing was stored."
    ) -> None:
        self.message = message
        super().__init__(self.message)


class UncheckedFileError(MalwareDetectedError):
    def __init__(self) -> None:
        super().__init__(
            "The malware scanner could not check the whole file, because it is encrypted or larger than "
            "the scanner's limits, and refuses what it could not check. Nothing was stored."
        )


class DownloadNotFoundError(Exception):
    def __init__(self) -> None:
        self.message = "No download or kept file with this id exists for the tenant."
        super().__init__(self.message)


class DownloadSessionExpiredError(Exception):
    def __init__(self, profile: str, message: str) -> None:
        self.profile = profile
        self.message = message
        super().__init__(message)


class DownloadFailedError(Exception):
    def __init__(self, reason: str) -> None:
        self.message = f"The download failed: {reason}."
        super().__init__(self.message)


class DownloadTimeoutError(Exception):
    def __init__(self, seconds: float) -> None:
        self.message = f"The download passed DOWNLOAD_TIMEOUT_SECONDS ({seconds:g} seconds)."
        super().__init__(self.message)


class TooManyDownloadsError(Exception):
    def __init__(self, running: int, retry_after_seconds: int) -> None:
        self.retry_after_seconds = retry_after_seconds
        self.message = f"{running} downloads are already running, the most DOWNLOAD_MAX_CONCURRENT allows."
        super().__init__(self.message)


class DownloadBudgetExceededError(Exception):
    """A byte budget is used up: *retry_after_seconds* is None when waiting does not free it."""

    def __init__(self, message: str, retry_after_seconds: int | None) -> None:
        self.retry_after_seconds = retry_after_seconds
        self.message = message
        super().__init__(self.message)

    @classmethod
    def monthly(
        cls, budget_bytes: int, used_bytes: int, retry_after_seconds: int
    ) -> "DownloadBudgetExceededError":
        return cls(
            f"The monthly download budget of {budget_bytes} bytes is reached or would be passed, "
            f"{used_bytes} bytes are used this month.",
            retry_after_seconds,
        )

    @classmethod
    def monthly_total(
        cls, budget_bytes: int, used_bytes: int, retry_after_seconds: int
    ) -> "DownloadBudgetExceededError":
        return cls(
            f"The monthly download budget of all tenants together, {budget_bytes} bytes, is reached or would "
            f"be passed, {used_bytes} bytes are used this month.",
            retry_after_seconds,
        )

    @classmethod
    def kept(cls, max_bytes: int, kept_bytes: int, size_bytes: int) -> "DownloadBudgetExceededError":
        return cls(
            f"Keeping this file of {size_bytes} bytes would pass DOWNLOAD_KEPT_MAX_BYTES "
            f"({max_bytes} bytes), the tenant already keeps {kept_bytes} bytes. "
            "Delete kept files to make room.",
            None,
        )


class ScannerUnavailableError(Exception):
    def __init__(self, reason: str) -> None:
        self.message = f"The malware scanner could not scan the file: {reason}. Nothing was stored."
        super().__init__(self.message)


class StorageUnavailableError(Exception):
    def __init__(self, what: str) -> None:
        self.message = f"The {what} could not be reached."
        super().__init__(self.message)
