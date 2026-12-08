"""Every browser starts with an environment of a few named variables, never a copy of the service
environment."""

import pytest

from src.reader.browser_environment import BROWSER_ENVIRONMENT_NAMES, browser_environment

_SECRETS = {
    "REDIS_URL": "redis://:hunter2@redis.internal:6379/0",
    "OBJECT_STORE_S3_SECRET_KEY": "s3-hunter2",
    "EXTRACTION_LLM_API_KEY": "llm-hunter2",
    "VNC_PASSWORD": "vnc-hunter2",
    "HTTPS_PROXY": "http://user:hunter2@proxy:3128",
    "LD_PRELOAD": "/home/webhunter/evil.so",
}
_KEPT = {
    "DISPLAY": ":98",
    "HOME": "/home/webhunter",
    "PATH": "/opt/venv/bin:/usr/bin",
    "LANG": "C.UTF-8",
    "LANGUAGE": "en",
    "LC_ALL": "C.UTF-8",
    "LC_CTYPE": "C.UTF-8",
    "TZ": "Etc/UTC",
    "TMPDIR": "/home/webhunter/scratch",
    "XAUTHORITY": "/home/webhunter/.Xauthority",
    "XDG_RUNTIME_DIR": "/run/user/10001",
    "DBUS_SESSION_BUS_ADDRESS": "autolaunch:",
}


def test_the_browser_environment_keeps_only_the_named_variables() -> None:
    # given
    process_environment = {**_SECRETS, **_KEPT}

    # when
    environment = browser_environment(process_environment)

    # then
    assert environment == _KEPT
    assert "hunter2" not in str(environment)


def test_the_browser_environment_draws_on_the_named_display_and_leaves_the_process_environment_alone() -> (
    None
):
    # given
    process_environment = {**_SECRETS, "DISPLAY": ":98", "HOME": "/home/webhunter"}

    # when
    environment = browser_environment(process_environment, display=":99")

    # then
    assert environment == {"DISPLAY": ":99", "HOME": "/home/webhunter"}
    assert process_environment["DISPLAY"] == ":98"


def test_the_browser_environment_names_the_display_when_the_process_has_none() -> None:
    # when
    environment = browser_environment({"HOME": "/home/webhunter"}, display=":99")

    # then
    assert environment == {"HOME": "/home/webhunter", "DISPLAY": ":99"}


@pytest.mark.parametrize("name", sorted(BROWSER_ENVIRONMENT_NAMES))
def test_no_named_variable_is_a_setting_of_the_service(name: str) -> None:
    # given
    from src.config.config import Settings

    # when
    settings_names = set(Settings.model_fields)

    # then
    assert name not in settings_names
