"""The distribution the service is installed as, and the version installed under it."""

from importlib.metadata import version as package_version
from typing import Final

SERVICE_DISTRIBUTION: Final[str] = "ascend-web-hunter"
SERVICE_VERSION: Final[str] = package_version(SERVICE_DISTRIBUTION)
