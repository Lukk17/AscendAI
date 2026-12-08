"""The settings that hold a secret, and the AWS key variables the service refuses."""

from collections.abc import Mapping
from typing import Final

from ascend_python_common.secret_files import file_setting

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
