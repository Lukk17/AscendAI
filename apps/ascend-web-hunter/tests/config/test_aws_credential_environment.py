"""The service refuses to start while an AWS key variable boto3 would read sits in its environment, where
every process the service starts would inherit it, and keeps the role-based credential chain when no key is
given."""

from typing import Final

import pytest
from pydantic import ValidationError

from src.config.config import Settings

_AWS_KEY_VARIABLES: Final[tuple[str, ...]] = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_SECURITY_TOKEN",
    "AWS_CONTAINER_AUTHORIZATION_TOKEN",
)
_ROLE_CHAIN_VARIABLES: Final[dict[str, str]] = {
    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI": "/v2/credentials/role-of-the-task",
    "AWS_CONTAINER_CREDENTIALS_FULL_URI": "http://169.254.170.23/v1/credentials",
    "AWS_EC2_METADATA_DISABLED": "false",
    "AWS_REGION": "eu-central-1",
}
_SECRET_VALUE: Final[str] = "hunter2-aws-key"


@pytest.fixture(autouse=True)
def _no_aws_key_in_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (*_AWS_KEY_VARIABLES, *_ROLE_CHAIN_VARIABLES):
        monkeypatch.delenv(name, raising=False)


def _load() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.mark.parametrize("name", _AWS_KEY_VARIABLES)
@pytest.mark.parametrize("value", [_SECRET_VALUE, ""], ids=["with-a-value", "empty"])
def test_an_aws_key_variable_in_the_environment_is_refused_naming_only_the_variable(
    name: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setenv(name, value)

    # when
    with pytest.raises(ValidationError) as refusal:
        _load()

    # then
    shown = str(refusal.value)
    assert (
        f"{name} is set, remove it and give the store keys through OBJECT_STORE_S3_ACCESS_KEY_FILE and "
        "OBJECT_STORE_S3_SECRET_KEY_FILE"
    ) in shown
    assert _SECRET_VALUE not in shown
    cause = refusal.value.errors()[0]["ctx"]["error"]
    assert cause.__cause__ is None
    assert cause.__context__ is None


def test_the_role_based_credential_chain_variables_are_accepted_with_no_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    for name, value in _ROLE_CHAIN_VARIABLES.items():
        monkeypatch.setenv(name, value)

    # when
    loaded = _load()

    # then
    assert loaded.OBJECT_STORE_S3_ACCESS_KEY.get_secret_value() == ""
    assert loaded.OBJECT_STORE_S3_SECRET_KEY.get_secret_value() == ""
