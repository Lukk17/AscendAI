from ascend_python_common.errors import (
    INTERNAL,
    INTERNAL_FIXED_DETAIL,
    VALIDATION,
    ErrorRegistry,
    ProblemCode,
)

FILE_TOO_LARGE = ProblemCode("file_too_large", 413)
UPSTREAM_PROVIDER = ProblemCode("upstream_provider", 502)
GPU_OUT_OF_MEMORY = ProblemCode("gpu_out_of_memory", 503)

GPU_OUT_OF_MEMORY_DETAIL = (
    "The graphics card ran out of memory while transcribing, also on the retry with the smallest decoder "
    "settings. Free graphics card memory or use a smaller model, then try again."
)


class FileSizeExceededError(Exception):
    """Raised when upload, download, or zip extraction exceeds the configured
    cap. Distinct from ValueError so it can map to 413 (Content Too Large)
    rather than 400 (Validation Failed)."""


class UpstreamProviderError(Exception):
    """Raised when an upstream transcription provider's HTTP call fails
    (timeout, 5xx, connection reset). Distinct from ValueError so it maps to
    502 (Bad Gateway) rather than 400 (Bad Request): the caller's input was
    fine, the provider was unavailable."""


class MediaToolError(OSError):
    """Raised when ffmpeg or ffprobe fails or times out. The failure is logged once where it happens,
    so the boundary answers the fixed internal error without logging it again."""


class GpuOutOfMemoryError(Exception):
    """Raised when the local decoder runs out of graphics card memory on a chunk and again on its one retry.
    It carries the fixed detail only, never the engine error."""

    def __init__(self) -> None:
        super().__init__(GPU_OUT_OF_MEMORY_DETAIL)


def build_error_registry() -> ErrorRegistry:
    registry = ErrorRegistry(internal_code=INTERNAL)
    registry.register(ValueError, VALIDATION, str)
    registry.register(FileSizeExceededError, FILE_TOO_LARGE, str)
    registry.register(UpstreamProviderError, UPSTREAM_PROVIDER, str, expected=True)
    registry.register(GpuOutOfMemoryError, GPU_OUT_OF_MEMORY, GPU_OUT_OF_MEMORY_DETAIL, expected=True)
    registry.register(MediaToolError, INTERNAL, INTERNAL_FIXED_DETAIL, expected=True)
    return registry


error_registry = build_error_registry()
