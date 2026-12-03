import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from pydantic import SecretStr, ValidationError

from src.config.config import Settings

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_settings_defaults() -> None:
    # when
    settings = Settings()

    # then
    assert settings.API_PORT == 7021
    assert settings.API_HOST == "0.0.0.0"
    assert settings.SEARXNG_BASE_URL == "http://localhost:9020"


def test_the_browser_sandbox_is_on_unless_the_setting_turns_it_off(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.delenv("BROWSER_SANDBOX_ENABLED", raising=False)
    default = Settings(_env_file=None)  # type: ignore[call-arg]
    monkeypatch.setenv("BROWSER_SANDBOX_ENABLED", "false")

    # when
    turned_off = Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert (default.BROWSER_SANDBOX_ENABLED, turned_off.BROWSER_SANDBOX_ENABLED) == (True, False)


def test_redis_url_default_uses_ipv4_loopback_not_localhost(monkeypatch: Any) -> None:
    # given
    monkeypatch.delenv("REDIS_URL", raising=False)

    # when
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert settings.REDIS_URL.get_secret_value() == "redis://127.0.0.1:6379/0"


def test_a_repr_of_the_settings_shows_no_part_of_the_redis_url_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", "redis://webhunter:hunter2@redis.internal:6379/0")

    # when
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    for shown in (repr(settings), str(settings), repr(settings.REDIS_URL), str(settings.model_dump())):
        assert "hunter2" not in shown
        assert "webhunter:" not in shown
    assert settings.REDIS_URL.get_secret_value() == "redis://webhunter:hunter2@redis.internal:6379/0"


def test_settings_env_override() -> None:
    # given
    # Mocking environment variables
    with patch.dict(os.environ, {"API_PORT": "9000"}):
        # when
        settings = Settings()

        # then
        assert settings.API_PORT == 9000


def test_blocklist_path_defaults_to_vendored_asset() -> None:
    # when
    settings = Settings()

    # then
    assert settings.BLOCKLIST_PATH == "src/assets/fanboy-annoyance.txt"


def test_blocklist_path_env_override(tmp_path: Any) -> None:
    # given
    # Mocking environment variables
    override = str(tmp_path / "custom-blocklist.txt")
    with patch.dict(os.environ, {"BLOCKLIST_PATH": override}):
        # when
        settings = Settings()

        # then
        assert override == settings.BLOCKLIST_PATH


def test_blocklist_refresh_min_interval_default() -> None:
    # given
    settings = Settings()

    # then
    assert settings.BLOCKLIST_REFRESH_MIN_INTERVAL_SECONDS == 60.0


def test_novnc_max_concurrent_flows_default() -> None:
    # given
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("NOVNC_MAX_CONCURRENT_FLOWS", None)

        # when
        settings = Settings()

        # then
        assert settings.NOVNC_MAX_CONCURRENT_FLOWS == 4


def test_novnc_max_concurrent_flows_valid_override() -> None:
    # given
    with patch.dict(os.environ, {"NOVNC_MAX_CONCURRENT_FLOWS": "2"}):
        # when
        settings = Settings()

        # then
        assert settings.NOVNC_MAX_CONCURRENT_FLOWS == 2


def test_novnc_max_concurrent_flows_rejects_zero() -> None:
    # given
    with patch.dict(os.environ, {"NOVNC_MAX_CONCURRENT_FLOWS": "0"}):
        # when / then
        with pytest.raises(ValidationError):
            Settings()


def test_dockerfile_novnc_display_size_matches_settings_default() -> None:
    # given
    dockerfile = Path(__file__).resolve().parents[2] / "Dockerfile"
    values = [
        line.split("=", 1)[1].strip()
        for line in dockerfile.read_text(encoding="utf-8").splitlines()
        if line.startswith("ENV NOVNC_DISPLAY_SIZE=")
    ]

    # when
    settings = Settings()

    # then
    assert values == [settings.NOVNC_DISPLAY_SIZE]


def test_novnc_display_size_default() -> None:
    # given
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("NOVNC_DISPLAY_SIZE", None)

        # when
        settings = Settings()

        # then
        assert settings.NOVNC_DISPLAY_SIZE == "1920x1080"


def test_novnc_display_size_valid_override() -> None:
    # given
    with patch.dict(os.environ, {"NOVNC_DISPLAY_SIZE": "1600x900"}):
        # when
        settings = Settings()

        # then
        assert settings.NOVNC_DISPLAY_SIZE == "1600x900"


def test_novnc_display_size_malformed_value_is_rejected() -> None:
    # given
    with patch.dict(os.environ, {"NOVNC_DISPLAY_SIZE": "wide"}):
        # when / then
        with pytest.raises(ValidationError, match="NOVNC_DISPLAY_SIZE"):
            Settings()


@pytest.mark.parametrize("value", ["1920", "1920x1080x24", "1920x", "x1080", "1920xhigh", "-5x5"])
def test_novnc_display_size_rejects_values_not_reading_width_by_height(value: Any) -> None:
    # given
    with patch.dict(os.environ, {"NOVNC_DISPLAY_SIZE": value}):
        # when / then
        with pytest.raises(ValidationError, match="must read <width>x<height>"):
            Settings()


def test_novnc_display_size_rejects_display_narrower_than_window_width() -> None:
    # given
    with patch.dict(os.environ, {"NOVNC_DISPLAY_SIZE": "640x1080"}):
        # when / then
        with pytest.raises(ValidationError) as exc:
            Settings()

    # then
    message = _messages(exc.value)
    assert "NOVNC_DISPLAY_SIZE" in message
    assert "640x1080" not in message
    assert "NOVNC_WINDOW_WIDTH_PX" in message


def test_novnc_display_size_rejects_display_shorter_than_window_height() -> None:
    # given
    with patch.dict(os.environ, {"NOVNC_DISPLAY_SIZE": "1920x400"}):
        # when / then
        with pytest.raises(ValidationError) as exc:
            Settings()

    # then
    message = _messages(exc.value)
    assert "NOVNC_DISPLAY_SIZE" in message
    assert "1920x400" not in message
    assert "NOVNC_WINDOW_HEIGHT_PX" in message


_SCREEN_SETTINGS = ("NOVNC_DISPLAY", "AUTOMATIC_BROWSER_DISPLAY", "AUTOMATIC_BROWSER_DISPLAY_SIZE")


def _messages(refusal: ValidationError) -> str:
    return " ".join(error["msg"] for error in refusal.errors(include_input=False))


def _settings_with_screens(**screens: str) -> Settings:
    with patch.dict(os.environ, screens):
        for name in set(_SCREEN_SETTINGS) - set(screens):
            os.environ.pop(name, None)

        return Settings()


def _dockerfile_env(name: str) -> list[str]:
    dockerfile = PROJECT_ROOT / "Dockerfile"

    return [
        line.split("=", 1)[1].strip()
        for line in dockerfile.read_text(encoding="utf-8").splitlines()
        if line.startswith(f"ENV {name}=")
    ]


def test_both_screen_names_default_to_empty_and_are_accepted() -> None:
    # when
    settings = _settings_with_screens()

    # then
    assert settings.NOVNC_DISPLAY == ""
    assert settings.AUTOMATIC_BROWSER_DISPLAY == ""
    assert settings.AUTOMATIC_BROWSER_DISPLAY_SIZE == "1920x1080"


def test_two_different_screen_names_are_accepted() -> None:
    # when
    settings = _settings_with_screens(NOVNC_DISPLAY=":99", AUTOMATIC_BROWSER_DISPLAY=":98")

    # then
    assert settings.NOVNC_DISPLAY == ":99"
    assert settings.AUTOMATIC_BROWSER_DISPLAY == ":98"


@pytest.mark.parametrize(
    "value", ["99", ":", ":x", ":99.0", ":099", " :99", ":-1", "localhost:99", ":99 -ac"]
)
@pytest.mark.parametrize(
    ("setting", "other_setting", "other_value"),
    [
        ("NOVNC_DISPLAY", "AUTOMATIC_BROWSER_DISPLAY", ":98"),
        ("AUTOMATIC_BROWSER_DISPLAY", "NOVNC_DISPLAY", ":99"),
    ],
)
def test_a_screen_name_that_is_not_a_colon_and_a_number_is_refused(
    setting: str, other_setting: str, other_value: str, value: str
) -> None:
    # when / then
    with pytest.raises(ValidationError, match=f"{setting} must read a colon and a number"):
        _settings_with_screens(**{setting: value, other_setting: other_value})


@pytest.mark.parametrize(
    ("present", "missing"),
    [("NOVNC_DISPLAY", "AUTOMATIC_BROWSER_DISPLAY"), ("AUTOMATIC_BROWSER_DISPLAY", "NOVNC_DISPLAY")],
)
def test_only_one_screen_name_set_is_refused_naming_the_missing_one(present: str, missing: str) -> None:
    # when / then
    with pytest.raises(ValidationError, match=f"{missing} is empty while {present} is set"):
        _settings_with_screens(**{present: ":99"})


def test_the_same_screen_named_twice_is_refused_naming_both_settings() -> None:
    # when / then
    with pytest.raises(
        ValidationError, match="NOVNC_DISPLAY and AUTOMATIC_BROWSER_DISPLAY both name one screen"
    ) as refusal:
        _settings_with_screens(NOVNC_DISPLAY=":99", AUTOMATIC_BROWSER_DISPLAY=":99")

    # then
    assert ":99" not in _messages(refusal.value)


@pytest.mark.parametrize(
    "value", ["wide", "1920", "1920x1080x24", "1920x", "x1080", "0x1080", "1920x0", "-5x5"]
)
def test_an_automatic_browser_display_size_not_reading_width_by_height_is_refused(value: str) -> None:
    # given
    refusal = r"AUTOMATIC_BROWSER_DISPLAY_SIZE must read <width>x<height>"

    # when / then
    with pytest.raises(ValidationError, match=refusal):
        _settings_with_screens(AUTOMATIC_BROWSER_DISPLAY_SIZE=value)


def test_a_custom_automatic_browser_display_size_is_accepted() -> None:
    # when
    settings = _settings_with_screens(AUTOMATIC_BROWSER_DISPLAY_SIZE="1366x768")

    # then
    assert settings.AUTOMATIC_BROWSER_DISPLAY_SIZE == "1366x768"


def test_resizing_the_human_screen_leaves_the_automatic_browser_screen_size_alone() -> None:
    # when
    with patch.dict(os.environ, {"NOVNC_DISPLAY_SIZE": "2560x1440"}):
        settings = _settings_with_screens()

    # then
    assert settings.NOVNC_DISPLAY_SIZE == "2560x1440"
    assert settings.AUTOMATIC_BROWSER_DISPLAY_SIZE == "1920x1080"


def test_dockerfile_automatic_browser_display_size_matches_settings_default() -> None:
    # when
    settings = _settings_with_screens()

    # then
    assert _dockerfile_env("AUTOMATIC_BROWSER_DISPLAY_SIZE") == [settings.AUTOMATIC_BROWSER_DISPLAY_SIZE]


def test_dockerfile_screen_names_are_a_pair_the_settings_accept() -> None:
    # given
    [novnc_display] = _dockerfile_env("NOVNC_DISPLAY")
    [automatic_display] = _dockerfile_env("AUTOMATIC_BROWSER_DISPLAY")

    # when
    settings = _settings_with_screens(
        NOVNC_DISPLAY=novnc_display, AUTOMATIC_BROWSER_DISPLAY=automatic_display
    )

    # then
    assert (settings.NOVNC_DISPLAY, settings.AUTOMATIC_BROWSER_DISPLAY) == (":99", ":98")


_PROCESS_DISPLAY_ENV = re.compile(r"^ENV\b.*\bDISPLAY[= ]")


@pytest.mark.parametrize(
    ("line", "sets_the_process_display"),
    [
        ("ENV DISPLAY=:99", True),
        ("ENV DISPLAY :99", True),
        ("ENV PYTHONUNBUFFERED=1 DISPLAY=:99", True),
        ("ENV NOVNC_DISPLAY=:99", False),
        ("ENV AUTOMATIC_BROWSER_DISPLAY=:98", False),
        ("ENV NOVNC_DISPLAY_SIZE=1920x1080", False),
    ],
)
def test_the_process_display_pattern_tells_display_from_the_screen_settings(
    line: str, sets_the_process_display: bool
) -> None:
    # when
    matched = _PROCESS_DISPLAY_ENV.search(line) is not None

    # then
    assert matched is sets_the_process_display


def test_dockerfile_sets_no_process_display() -> None:
    # given
    dockerfile = PROJECT_ROOT / "Dockerfile"

    # when
    lines = [
        line
        for line in dockerfile.read_text(encoding="utf-8").splitlines()
        if _PROCESS_DISPLAY_ENV.search(line)
    ]

    # then
    assert lines == []


def test_novnc_window_width_px_default_override_and_rejected() -> None:
    # given
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("NOVNC_WINDOW_WIDTH_PX", None)

        # when
        settings = Settings()

        # then
        assert settings.NOVNC_WINDOW_WIDTH_PX == 1280

    # given
    with patch.dict(os.environ, {"NOVNC_WINDOW_WIDTH_PX": "640"}):
        # when
        settings = Settings()

        # then
        assert settings.NOVNC_WINDOW_WIDTH_PX == 640

    # given
    with patch.dict(os.environ, {"NOVNC_WINDOW_WIDTH_PX": "0"}):
        # when / then
        with pytest.raises(ValidationError):
            Settings()


def test_novnc_window_height_px_default_override_and_rejected() -> None:
    # given
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("NOVNC_WINDOW_HEIGHT_PX", None)

        # when
        settings = Settings()

        # then
        assert settings.NOVNC_WINDOW_HEIGHT_PX == 800

    # given
    with patch.dict(os.environ, {"NOVNC_WINDOW_HEIGHT_PX": "600"}):
        # when
        settings = Settings()

        # then
        assert settings.NOVNC_WINDOW_HEIGHT_PX == 600

    # given
    with patch.dict(os.environ, {"NOVNC_WINDOW_HEIGHT_PX": "0"}):
        # when / then
        with pytest.raises(ValidationError):
            Settings()


def test_novnc_window_cascade_offset_px_default_override_and_rejected() -> None:
    # given
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("NOVNC_WINDOW_CASCADE_OFFSET_PX", None)

        # when
        settings = Settings()

        # then
        assert settings.NOVNC_WINDOW_CASCADE_OFFSET_PX == 48

    # given
    with patch.dict(os.environ, {"NOVNC_WINDOW_CASCADE_OFFSET_PX": "24"}):
        # when
        settings = Settings()

        # then
        assert settings.NOVNC_WINDOW_CASCADE_OFFSET_PX == 24

    # given
    with patch.dict(os.environ, {"NOVNC_WINDOW_CASCADE_OFFSET_PX": "0"}):
        # when / then
        with pytest.raises(ValidationError):
            Settings()


def test_novnc_flow_lease_grace_seconds_default_override_and_rejected() -> None:
    # given
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("NOVNC_FLOW_LEASE_GRACE_SECONDS", None)

        # when
        settings = Settings()

        # then
        assert settings.NOVNC_FLOW_LEASE_GRACE_SECONDS == 30.0

    # given
    with patch.dict(os.environ, {"NOVNC_FLOW_LEASE_GRACE_SECONDS": "45.0"}):
        # when
        settings = Settings()

        # then
        assert settings.NOVNC_FLOW_LEASE_GRACE_SECONDS == 45.0

    # given
    with patch.dict(os.environ, {"NOVNC_FLOW_LEASE_GRACE_SECONDS": "0"}):
        # when / then
        with pytest.raises(ValidationError):
            Settings()


def test_novnc_flow_sweep_interval_seconds_default_override_and_rejected() -> None:
    # given
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("NOVNC_FLOW_SWEEP_INTERVAL_SECONDS", None)

        # when
        settings = Settings()

        # then
        assert settings.NOVNC_FLOW_SWEEP_INTERVAL_SECONDS == 30.0

    # given
    with patch.dict(os.environ, {"NOVNC_FLOW_SWEEP_INTERVAL_SECONDS": "10.0"}):
        # when
        settings = Settings()

        # then
        assert settings.NOVNC_FLOW_SWEEP_INTERVAL_SECONDS == 10.0

    # given
    with patch.dict(os.environ, {"NOVNC_FLOW_SWEEP_INTERVAL_SECONDS": "0"}):
        # when / then
        with pytest.raises(ValidationError):
            Settings()


def test_novnc_flow_cancel_grace_seconds_default_override_and_rejected() -> None:
    # given
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("NOVNC_FLOW_CANCEL_GRACE_SECONDS", None)

        # when
        settings = Settings()

        # then
        assert settings.NOVNC_FLOW_CANCEL_GRACE_SECONDS == 10.0

    # given
    with patch.dict(os.environ, {"NOVNC_FLOW_CANCEL_GRACE_SECONDS": "5.0"}):
        # when
        settings = Settings()

        # then
        assert settings.NOVNC_FLOW_CANCEL_GRACE_SECONDS == 5.0

    # given
    with patch.dict(os.environ, {"NOVNC_FLOW_CANCEL_GRACE_SECONDS": "0"}):
        # when / then
        with pytest.raises(ValidationError):
            Settings()


def test_novnc_busy_retry_after_seconds_default_override_and_rejected() -> None:
    # given
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("NOVNC_BUSY_RETRY_AFTER_SECONDS", None)

        # when
        settings = Settings()

        # then
        assert settings.NOVNC_BUSY_RETRY_AFTER_SECONDS == 30

    # given
    with patch.dict(os.environ, {"NOVNC_BUSY_RETRY_AFTER_SECONDS": "15"}):
        # when
        settings = Settings()

        # then
        assert settings.NOVNC_BUSY_RETRY_AFTER_SECONDS == 15

    # given
    with patch.dict(os.environ, {"NOVNC_BUSY_RETRY_AFTER_SECONDS": "0"}):
        # when / then
        with pytest.raises(ValidationError):
            Settings()


def test_novnc_public_url_unset_by_default() -> None:
    # given
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("NOVNC_PUBLIC_URL", None)

        # when
        settings = Settings()

        # then
        assert settings.NOVNC_PUBLIC_URL is None


def test_novnc_public_url_empty_string_means_unset() -> None:
    # given
    with patch.dict(os.environ, {"NOVNC_PUBLIC_URL": ""}):
        # when
        settings = Settings()

        # then
        assert settings.NOVNC_PUBLIC_URL is None


@pytest.mark.parametrize("value", ["https://edge.example.com", "http://edge.example.com:8443"])
def test_novnc_public_url_accepts_absolute_url_without_path(value: Any) -> None:
    # given
    with patch.dict(os.environ, {"NOVNC_PUBLIC_URL": value}):
        # when
        settings = Settings()

        # then
        assert value == settings.NOVNC_PUBLIC_URL


@pytest.mark.parametrize(
    ("value", "problem"),
    [
        ("edge.example.com", "the scheme is not http or https"),
        ("/novnc", "the scheme is not http or https"),
        ("ftp://edge.example.com", "the scheme is not http or https"),
        ("https://", "it has no host"),
    ],
)
def test_novnc_public_url_refuses_non_absolute_url(value: Any, problem: str) -> None:
    # given
    with patch.dict(os.environ, {"NOVNC_PUBLIC_URL": value}):
        # when / then
        with pytest.raises(ValidationError, match=f"NOVNC_PUBLIC_URL .*: {problem}"):
            Settings()


@pytest.mark.parametrize(
    "value",
    [
        "https://edge.example.com/novnc",
        "https://edge.example.com/",
        "https://edge.example.com?key=1",
        "https://edge.example.com#top",
        "https://edge.example.com?",
        "https://edge.example.com#",
    ],
)
def test_novnc_public_url_refuses_url_with_path(value: Any) -> None:
    # given
    with patch.dict(os.environ, {"NOVNC_PUBLIC_URL": value}):
        # when / then
        with pytest.raises(ValidationError, match=r"NOVNC_PUBLIC_URL .*: it has a path, query or fragment"):
            Settings()


def test_novnc_public_url_refusal_shows_the_origin_only() -> None:
    # given
    marker = "public-url-marker-2718"
    value = f"https://user:{marker}@edge.example.com/{marker}?key={marker}"
    with patch.dict(os.environ, {"NOVNC_PUBLIC_URL": value}):
        # when
        with pytest.raises(ValidationError) as refusal:
            Settings()

    # then
    message = refusal.value.errors()[0]["msg"]
    assert "it has a user part, got 'https://edge.example.com'" in message
    assert marker not in str(refusal.value)


@pytest.mark.parametrize(
    "value",
    [
        "https://user@edge.example.com",
        "https://user:secret-2718@edge.example.com",
        "https://@edge.example.com",
    ],
)
def test_novnc_public_url_refuses_url_with_user_part(value: Any) -> None:
    # given
    with patch.dict(os.environ, {"NOVNC_PUBLIC_URL": value}):
        # when / then
        with pytest.raises(ValidationError, match=r"NOVNC_PUBLIC_URL .*: it has a user part") as refusal:
            Settings()

    # then
    assert "secret-2718" not in str(refusal.value)


_CHALLENGE_DEFAULTS: dict[str, Any] = {
    "CHALLENGE_SCORE_THRESHOLD": 100,
    "CHALLENGE_RICH_CONTENT_WORDS": 150,
    "CHALLENGE_FORM_DOMINANCE_RATIO": 0.6,
    "CHALLENGE_MIN_WORDS_PER_KB": 2.0,
    "CHALLENGE_THIN_LINK_COUNT": 5,
    "CHALLENGE_RICH_LINK_COUNT": 20,
    "CHALLENGE_SHAPE_MAX_BYTES": 500_000,
    "CHALLENGE_WEIGHT_DEFINITIVE_HEADER": 200,
    "CHALLENGE_WEIGHT_INTERSTITIAL_STRUCTURE": 80,
    "CHALLENGE_WEIGHT_VENDOR_SCRIPT": 60,
    "CHALLENGE_WEIGHT_VENDOR_PRESENCE": 30,
    "CHALLENGE_WEIGHT_STATUS_EMPTY_BODY": 200,
    "CHALLENGE_WEIGHT_STATUS_SMALL_BODY": 50,
    "CHALLENGE_WEIGHT_STATUS_LARGE_BODY": 20,
    "CHALLENGE_WEIGHT_CAPTCHA_INPUT": 50,
    "CHALLENGE_WEIGHT_CAPTCHA_ELEMENT": 40,
    "CHALLENGE_WEIGHT_FORM_DOMINANCE": 40,
    "CHALLENGE_WEIGHT_SCRIPT_ONLY_BODY": 40,
    "CHALLENGE_WEIGHT_THIN_TEXT": 20,
    "CHALLENGE_WEIGHT_FEW_LINKS": 20,
    "CHALLENGE_WEIGHT_NO_ARTICLE": 20,
    "CHALLENGE_WEIGHT_RICH_CONTENT": -70,
    "CHALLENGE_WEIGHT_MANY_LINKS": -20,
    "CHALLENGE_WEIGHT_SERVED_PAGE": -30,
    "CHALLENGE_WEIGHT_PHRASE_TITLE": 60,
    "CHALLENGE_WEIGHT_PHRASE_BODY": 30,
}

_CHALLENGE_VALID_OVERRIDES: dict[str, str] = {
    "CHALLENGE_SCORE_THRESHOLD": "120",
    "CHALLENGE_RICH_CONTENT_WORDS": "200",
    "CHALLENGE_FORM_DOMINANCE_RATIO": "0.5",
    "CHALLENGE_MIN_WORDS_PER_KB": "1.5",
    "CHALLENGE_THIN_LINK_COUNT": "3",
    "CHALLENGE_RICH_LINK_COUNT": "25",
    "CHALLENGE_SHAPE_MAX_BYTES": "600000",
    "CHALLENGE_WEIGHT_DEFINITIVE_HEADER": "210",
    "CHALLENGE_WEIGHT_INTERSTITIAL_STRUCTURE": "70",
    "CHALLENGE_WEIGHT_VENDOR_SCRIPT": "55",
    "CHALLENGE_WEIGHT_VENDOR_PRESENCE": "25",
    "CHALLENGE_WEIGHT_STATUS_EMPTY_BODY": "210",
    "CHALLENGE_WEIGHT_STATUS_SMALL_BODY": "45",
    "CHALLENGE_WEIGHT_STATUS_LARGE_BODY": "15",
    "CHALLENGE_WEIGHT_CAPTCHA_INPUT": "45",
    "CHALLENGE_WEIGHT_CAPTCHA_ELEMENT": "35",
    "CHALLENGE_WEIGHT_FORM_DOMINANCE": "35",
    "CHALLENGE_WEIGHT_SCRIPT_ONLY_BODY": "35",
    "CHALLENGE_WEIGHT_THIN_TEXT": "15",
    "CHALLENGE_WEIGHT_FEW_LINKS": "15",
    "CHALLENGE_WEIGHT_NO_ARTICLE": "15",
    "CHALLENGE_WEIGHT_RICH_CONTENT": "-50",
    "CHALLENGE_WEIGHT_MANY_LINKS": "-10",
    "CHALLENGE_WEIGHT_SERVED_PAGE": "-15",
    "CHALLENGE_WEIGHT_PHRASE_TITLE": "55",
    "CHALLENGE_WEIGHT_PHRASE_BODY": "25",
}

_CHALLENGE_REJECTED: dict[str, str] = {
    "CHALLENGE_SCORE_THRESHOLD": "0",
    "CHALLENGE_RICH_CONTENT_WORDS": "0",
    "CHALLENGE_FORM_DOMINANCE_RATIO": "0",
    "CHALLENGE_MIN_WORDS_PER_KB": "0",
    "CHALLENGE_THIN_LINK_COUNT": "-1",
    "CHALLENGE_RICH_LINK_COUNT": "-1",
    "CHALLENGE_SHAPE_MAX_BYTES": "0",
    "CHALLENGE_WEIGHT_DEFINITIVE_HEADER": "2000",
    "CHALLENGE_WEIGHT_INTERSTITIAL_STRUCTURE": "2000",
    "CHALLENGE_WEIGHT_VENDOR_SCRIPT": "2000",
    "CHALLENGE_WEIGHT_VENDOR_PRESENCE": "2000",
    "CHALLENGE_WEIGHT_STATUS_EMPTY_BODY": "2000",
    "CHALLENGE_WEIGHT_STATUS_SMALL_BODY": "2000",
    "CHALLENGE_WEIGHT_STATUS_LARGE_BODY": "2000",
    "CHALLENGE_WEIGHT_CAPTCHA_INPUT": "2000",
    "CHALLENGE_WEIGHT_CAPTCHA_ELEMENT": "2000",
    "CHALLENGE_WEIGHT_FORM_DOMINANCE": "2000",
    "CHALLENGE_WEIGHT_SCRIPT_ONLY_BODY": "2000",
    "CHALLENGE_WEIGHT_THIN_TEXT": "2000",
    "CHALLENGE_WEIGHT_FEW_LINKS": "2000",
    "CHALLENGE_WEIGHT_NO_ARTICLE": "2000",
    "CHALLENGE_WEIGHT_RICH_CONTENT": "-2000",
    "CHALLENGE_WEIGHT_MANY_LINKS": "-2000",
    "CHALLENGE_WEIGHT_SERVED_PAGE": "-2000",
    "CHALLENGE_WEIGHT_PHRASE_TITLE": "2000",
    "CHALLENGE_WEIGHT_PHRASE_BODY": "2000",
}


def test_challenge_tuning_and_weight_defaults() -> None:
    # given
    with patch.dict(os.environ, {}, clear=False):
        for name in list(_CHALLENGE_DEFAULTS):
            os.environ.pop(name, None)

        # when
        settings = Settings()

        # then
        for name, expected in _CHALLENGE_DEFAULTS.items():
            assert getattr(settings, name) == expected


@pytest.mark.parametrize("name", sorted(_CHALLENGE_DEFAULTS))
def test_challenge_setting_valid_override(name: str) -> None:
    # given
    raw = _CHALLENGE_VALID_OVERRIDES[name]

    # when
    with patch.dict(os.environ, {name: raw}):
        settings = Settings()

    # then
    value = getattr(settings, name)
    if isinstance(_CHALLENGE_DEFAULTS[name], float):
        assert value == pytest.approx(float(raw))
    else:
        assert value == int(raw)


@pytest.mark.parametrize("name", sorted(_CHALLENGE_DEFAULTS))
def test_challenge_setting_rejects_value_outside_constraint(name: str) -> None:
    # given
    with patch.dict(os.environ, {name: _CHALLENGE_REJECTED[name]}):
        # when / then
        with pytest.raises(ValidationError):
            Settings()


def test_challenge_detection_and_wall_byte_limits_keep_defaults() -> None:
    # given
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("CHALLENGE_DETECTION_MAX_BYTES", None)
        os.environ.pop("CHALLENGE_WALL_MAX_BYTES", None)

        # when
        settings = Settings()

        # then
        assert settings.CHALLENGE_DETECTION_MAX_BYTES == 50_000
        assert settings.CHALLENGE_WALL_MAX_BYTES == 50_000


def test_challenge_validator_rejects_wall_above_shape() -> None:
    # given
    env = {"CHALLENGE_WALL_MAX_BYTES": "600000", "CHALLENGE_SHAPE_MAX_BYTES": "500000"}

    # when / then
    with patch.dict(os.environ, env):
        with pytest.raises(ValidationError, match=r"CHALLENGE_WALL_MAX_BYTES.*CHALLENGE_SHAPE_MAX_BYTES"):
            Settings()


def test_challenge_validator_rejects_single_signal_at_threshold() -> None:
    # given
    env = {"CHALLENGE_WEIGHT_VENDOR_SCRIPT": "100"}

    # when / then
    with patch.dict(os.environ, env):
        with pytest.raises(
            ValidationError, match=r"CHALLENGE_WEIGHT_VENDOR_SCRIPT.*CHALLENGE_SCORE_THRESHOLD"
        ):
            Settings()


def test_challenge_validator_rejects_positive_rich_content() -> None:
    # given
    env = {"CHALLENGE_WEIGHT_RICH_CONTENT": "10"}

    # when / then
    with patch.dict(os.environ, env):
        with pytest.raises(ValidationError, match="CHALLENGE_WEIGHT_RICH_CONTENT"):
            Settings()


def test_challenge_validator_rejects_positive_many_links() -> None:
    # given
    env = {"CHALLENGE_WEIGHT_MANY_LINKS": "5"}

    # when / then
    with patch.dict(os.environ, env):
        with pytest.raises(ValidationError, match="CHALLENGE_WEIGHT_MANY_LINKS"):
            Settings()


def test_challenge_validator_rejects_positive_served_page() -> None:
    # given
    env = {"CHALLENGE_WEIGHT_SERVED_PAGE": "5"}

    # when / then
    with patch.dict(os.environ, env):
        with pytest.raises(ValidationError, match="CHALLENGE_WEIGHT_SERVED_PAGE"):
            Settings()


def test_challenge_validator_rejects_negative_other_signal() -> None:
    # given
    env = {"CHALLENGE_WEIGHT_VENDOR_SCRIPT": "-5"}

    # when / then
    with patch.dict(os.environ, env):
        with pytest.raises(ValidationError, match="CHALLENGE_WEIGHT_VENDOR_SCRIPT"):
            Settings()


def test_challenge_validator_rejects_thin_above_rich_link_count() -> None:
    # given
    env = {"CHALLENGE_THIN_LINK_COUNT": "30", "CHALLENGE_RICH_LINK_COUNT": "20"}

    # when / then
    with patch.dict(os.environ, env):
        with pytest.raises(ValidationError, match=r"CHALLENGE_THIN_LINK_COUNT.*CHALLENGE_RICH_LINK_COUNT"):
            Settings()


def test_camoufox_enabled_default() -> None:
    # when
    settings = Settings()

    # then
    assert settings.CAMOUFOX_ENABLED is True


def test_camoufox_enabled_valid_override() -> None:
    # given
    with patch.dict(os.environ, {"CAMOUFOX_ENABLED": "false"}):
        # when
        settings = Settings()

        # then
        assert settings.CAMOUFOX_ENABLED is False


def test_camoufox_enabled_rejects_non_boolean() -> None:
    # given
    with patch.dict(os.environ, {"CAMOUFOX_ENABLED": "maybe"}):
        # when / then
        with pytest.raises(ValidationError):
            Settings()


def test_tier_memory_ttl_seconds_default() -> None:
    # when
    settings = Settings()

    # then
    assert settings.TIER_MEMORY_TTL_SECONDS == 86400


def test_tier_memory_ttl_seconds_valid_override() -> None:
    # given
    with patch.dict(os.environ, {"TIER_MEMORY_TTL_SECONDS": "3600"}):
        # when
        settings = Settings()

        # then
        assert settings.TIER_MEMORY_TTL_SECONDS == 3600


def test_tier_memory_ttl_seconds_rejects_below_minimum() -> None:
    # given
    with patch.dict(os.environ, {"TIER_MEMORY_TTL_SECONDS": "59"}):
        # when / then
        with pytest.raises(ValidationError):
            Settings()


def test_networkidle_poll_ms_default() -> None:
    # when
    settings = Settings()

    # then
    assert settings.NETWORKIDLE_POLL_MS == 1000


def test_networkidle_poll_ms_valid_override() -> None:
    # given
    with patch.dict(os.environ, {"NETWORKIDLE_POLL_MS": "500"}):
        # when
        settings = Settings()

        # then
        assert settings.NETWORKIDLE_POLL_MS == 500


def test_networkidle_poll_ms_rejects_non_integer() -> None:
    # given
    with patch.dict(os.environ, {"NETWORKIDLE_POLL_MS": "soon"}):
        # when / then
        with pytest.raises(ValidationError):
            Settings()


def test_scroll_pause_ms_default() -> None:
    # when
    settings = Settings()

    # then
    assert settings.SCROLL_PAUSE_MS == 200


def test_scroll_pause_ms_valid_override() -> None:
    # given
    with patch.dict(os.environ, {"SCROLL_PAUSE_MS": "100"}):
        # when
        settings = Settings()

        # then
        assert settings.SCROLL_PAUSE_MS == 100


def test_scroll_pause_ms_rejects_non_integer() -> None:
    # given
    with patch.dict(os.environ, {"SCROLL_PAUSE_MS": "soon"}):
        # when / then
        with pytest.raises(ValidationError):
            Settings()


_EXTRACTION_DEFAULTS: dict[str, Any] = {
    "EXTRACTION_SCHEMA_MAX_BYTES": 16384,
    "EXTRACTION_LLM_BASE_URL": "",
    "EXTRACTION_LLM_MODEL": "",
    "EXTRACTION_LLM_API_KEY": SecretStr(""),
    "EXTRACTION_LLM_MAX_INPUT_CHARS": 60000,
    "EXTRACTION_LLM_TIMEOUT_SECONDS": 60.0,
    "RECIPE_TTL_SECONDS": 604800,
    "RECIPE_SELECTOR_MAX_CHARS": 512,
    "DOCUMENT_MAX_BYTES": 52428800,
    "READ_RESPONSE_MAX_BYTES": 52428800,
    "DOCLING_SERVE_URL": "http://docling-serve:5001",
    "ASCEND_OCR_URL": "http://ascend-ocr:7022",
    "OCR_ROUTE_TIMEOUT_SECONDS": 300.0,
    "OCR_DELETE_DRAIN_SECONDS": 5.0,
    "AUDIO_SCRIBE_URL": "http://ascend-audio-scribe:7017",
    "READ_CACHE_PURGE_RECONNECT_SECONDS": 5.0,
}

_EXTRACTION_VALID_OVERRIDES: dict[str, str] = {
    "EXTRACTION_SCHEMA_MAX_BYTES": "8192",
    "EXTRACTION_LLM_BASE_URL": "http://localhost:11434",
    "EXTRACTION_LLM_MODEL": "test-model",
    "EXTRACTION_LLM_API_KEY": "test-key",
    "EXTRACTION_LLM_MAX_INPUT_CHARS": "1000",
    "EXTRACTION_LLM_TIMEOUT_SECONDS": "30",
    "RECIPE_TTL_SECONDS": "3600",
    "RECIPE_SELECTOR_MAX_CHARS": "256",
    "DOCUMENT_MAX_BYTES": "1048576",
    "READ_RESPONSE_MAX_BYTES": "1",
    "DOCLING_SERVE_URL": "http://localhost:5001",
    "ASCEND_OCR_URL": "http://localhost:7022",
    "OCR_ROUTE_TIMEOUT_SECONDS": "60",
    "OCR_DELETE_DRAIN_SECONDS": "2.5",
    "AUDIO_SCRIBE_URL": "http://localhost:7017",
    "READ_CACHE_PURGE_RECONNECT_SECONDS": "1",
}

_EXTRACTION_REJECTED: dict[str, str] = {
    "EXTRACTION_SCHEMA_MAX_BYTES": "0",
    "EXTRACTION_LLM_MAX_INPUT_CHARS": "0",
    "EXTRACTION_LLM_TIMEOUT_SECONDS": "0",
    "RECIPE_TTL_SECONDS": "59",
    "RECIPE_SELECTOR_MAX_CHARS": "0",
    "DOCUMENT_MAX_BYTES": "0",
    "READ_RESPONSE_MAX_BYTES": "0",
    "OCR_ROUTE_TIMEOUT_SECONDS": "0",
    "OCR_DELETE_DRAIN_SECONDS": "0",
    "READ_CACHE_PURGE_RECONNECT_SECONDS": "0",
}


def test_extraction_and_routing_setting_defaults() -> None:
    # given
    with patch.dict(os.environ, {}, clear=False):
        for name in list(_EXTRACTION_DEFAULTS):
            os.environ.pop(name, None)

        # when
        settings = Settings()

        # then
        for name, expected in _EXTRACTION_DEFAULTS.items():
            assert getattr(settings, name) == expected


@pytest.mark.parametrize("name", sorted(_EXTRACTION_DEFAULTS))
def test_extraction_and_routing_setting_valid_override(name: str) -> None:
    # given
    raw = _EXTRACTION_VALID_OVERRIDES[name]

    # when
    with patch.dict(os.environ, {name: raw}):
        settings = Settings()

    # then
    value = getattr(settings, name)
    expected = _EXTRACTION_DEFAULTS[name]
    if isinstance(expected, SecretStr):
        assert value.get_secret_value() == raw
    elif isinstance(expected, float):
        assert value == pytest.approx(float(raw))
    elif isinstance(expected, int):
        assert value == int(raw)
    else:
        assert value == raw


@pytest.mark.parametrize("name", sorted(_EXTRACTION_REJECTED))
def test_extraction_and_routing_setting_rejects_value_outside_constraint(name: str) -> None:
    # given
    with patch.dict(os.environ, {name: _EXTRACTION_REJECTED[name]}):
        # when / then
        with pytest.raises(ValidationError):
            Settings()


_CRAWL_DEFAULTS: dict[str, Any] = {
    "CRAWL_MAX_SEEDS": 20,
    "CRAWL_MAX_PATTERNS": 50,
    "CRAWL_MAX_DEPTH": 5,
    "CRAWL_DEFAULT_DEPTH": 2,
    "CRAWL_MAX_PAGES": 10000,
    "CRAWL_DEFAULT_PAGE_BUDGET": 100,
    "CRAWL_RESULT_S3_BUCKET": "web-hunter-crawls",
    "CRAWL_RESULT_S3_PREFIX": "crawl-results/",
    "CRAWL_JOB_RETENTION_SECONDS": 604800,
    "CRAWL_DOMAIN_CONCURRENCY": 2,
    "CRAWL_DEFAULT_DELAY_SECONDS": 1.0,
    "CRAWL_PROXY_URL": SecretStr(""),
    "CRAWL_CLAIM_LEASE_SECONDS": 120,
    "CRAWL_CLAIM_MAX_EXPIRIES": 2,
    "CRAWL_WORKER_CONCURRENCY": 4,
    "CRAWL_WORKER_IDLE_SECONDS": 1.0,
    "CRAWL_POLL_AFTER_SECONDS": 5,
    "CRAWL_SITEMAP_MAX_DOCUMENTS": 50,
    "CRAWL_SITEMAP_MAX_BYTES": 52428800,
    "CRAWL_ROBOTS_MAX_BYTES": 512000,
    "CRAWL_ROBOTS_MAX_RULES": 1000000,
    "CRAWL_ROBOTS_CACHE_MAX_ORIGINS": 256,
    "CRAWL_ROBOTS_CACHE_MAX_RULES": 2000000,
    "CRAWL_ROBOTS_SKIP_FACTOR": 10,
    "DOCUMENT_FETCH_TIMEOUT_SECONDS": 300.0,
    "CRAWL_ROBOTS_TIMEOUT_SECONDS": 30.0,
    "CRAWL_SITEMAP_TIMEOUT_SECONDS": 60.0,
    "CRAWL_MAX_DELAY_SECONDS": 60.0,
    "OBJECT_STORE_S3_ENDPOINT": "http://localhost:4566",
    "OBJECT_STORE_S3_PUBLIC_ENDPOINT": "http://localhost:4566",
    "OBJECT_STORE_S3_ACCESS_KEY": SecretStr(""),
    "OBJECT_STORE_S3_SECRET_KEY": SecretStr(""),
}

_CRAWL_VALID_OVERRIDES: dict[str, str] = {
    "CRAWL_MAX_SEEDS": "10",
    "CRAWL_MAX_PATTERNS": "25",
    "CRAWL_MAX_DEPTH": "3",
    "CRAWL_DEFAULT_DEPTH": "1",
    "CRAWL_MAX_PAGES": "500",
    "CRAWL_DEFAULT_PAGE_BUDGET": "50",
    "CRAWL_RESULT_S3_BUCKET": "custom-crawls",
    "CRAWL_RESULT_S3_PREFIX": "custom-prefix/",
    "CRAWL_JOB_RETENTION_SECONDS": "86400",
    "CRAWL_DOMAIN_CONCURRENCY": "4",
    "CRAWL_DEFAULT_DELAY_SECONDS": "2.5",
    "CRAWL_PROXY_URL": "http://proxy.example.com:8080",
    "CRAWL_CLAIM_LEASE_SECONDS": "90",
    "CRAWL_CLAIM_MAX_EXPIRIES": "3",
    "CRAWL_WORKER_CONCURRENCY": "2",
    "CRAWL_WORKER_IDLE_SECONDS": "0.5",
    "CRAWL_POLL_AFTER_SECONDS": "10",
    "CRAWL_SITEMAP_MAX_DOCUMENTS": "5",
    "CRAWL_SITEMAP_MAX_BYTES": "1048576",
    "CRAWL_ROBOTS_MAX_BYTES": "1048576",
    "CRAWL_ROBOTS_MAX_RULES": "5000",
    "CRAWL_ROBOTS_CACHE_MAX_ORIGINS": "16",
    "CRAWL_ROBOTS_CACHE_MAX_RULES": "3000000",
    "CRAWL_ROBOTS_SKIP_FACTOR": "3",
    "DOCUMENT_FETCH_TIMEOUT_SECONDS": "12.5",
    "CRAWL_ROBOTS_TIMEOUT_SECONDS": "5.5",
    "CRAWL_SITEMAP_TIMEOUT_SECONDS": "30",
    "CRAWL_MAX_DELAY_SECONDS": "90",
    "OBJECT_STORE_S3_ENDPOINT": "http://host.docker.internal:4566",
    "OBJECT_STORE_S3_PUBLIC_ENDPOINT": "http://203.0.113.5:4566",
    "OBJECT_STORE_S3_ACCESS_KEY": "test-key",
    "OBJECT_STORE_S3_SECRET_KEY": "test-secret",
}

_CRAWL_REJECTED: dict[str, str] = {
    "CRAWL_MAX_SEEDS": "0",
    "CRAWL_MAX_PATTERNS": "0",
    "CRAWL_MAX_DEPTH": "-1",
    "CRAWL_DEFAULT_DEPTH": "-1",
    "CRAWL_MAX_PAGES": "0",
    "CRAWL_DEFAULT_PAGE_BUDGET": "0",
    "CRAWL_JOB_RETENTION_SECONDS": "59",
    "CRAWL_DOMAIN_CONCURRENCY": "0",
    "CRAWL_DEFAULT_DELAY_SECONDS": "-1",
    "CRAWL_CLAIM_LEASE_SECONDS": "0",
    "CRAWL_CLAIM_MAX_EXPIRIES": "0",
    "CRAWL_WORKER_CONCURRENCY": "0",
    "CRAWL_WORKER_IDLE_SECONDS": "0",
    "CRAWL_POLL_AFTER_SECONDS": "0",
    "CRAWL_SITEMAP_MAX_DOCUMENTS": "0",
    "CRAWL_SITEMAP_MAX_BYTES": "0",
    "CRAWL_ROBOTS_MAX_BYTES": "511999",
    "CRAWL_ROBOTS_MAX_RULES": "0",
    "CRAWL_ROBOTS_CACHE_MAX_ORIGINS": "0",
    "CRAWL_ROBOTS_CACHE_MAX_RULES": "0",
    "CRAWL_ROBOTS_SKIP_FACTOR": "0",
    "DOCUMENT_FETCH_TIMEOUT_SECONDS": "0",
    "CRAWL_ROBOTS_TIMEOUT_SECONDS": "0",
    "CRAWL_SITEMAP_TIMEOUT_SECONDS": "0",
    "CRAWL_MAX_DELAY_SECONDS": "0",
}


def test_robots_opt_out_setting_is_gone() -> None:
    assert "CRAWL_ROBOTS_OPT_OUT_DOMAINS" not in Settings.model_fields


def test_crawl_setting_defaults() -> None:
    # given
    with patch.dict(os.environ, {}, clear=False):
        for name in list(_CRAWL_DEFAULTS):
            os.environ.pop(name, None)

        # when
        settings = Settings()

        # then
        for name, expected in _CRAWL_DEFAULTS.items():
            assert getattr(settings, name) == expected


@pytest.mark.parametrize("name", sorted(_CRAWL_DEFAULTS))
def test_crawl_setting_valid_override(name: str) -> None:
    # given
    raw = _CRAWL_VALID_OVERRIDES[name]

    # when
    with patch.dict(os.environ, {name: raw}):
        settings = Settings()

    # then
    value = getattr(settings, name)
    expected = _CRAWL_DEFAULTS[name]
    if isinstance(expected, SecretStr):
        assert value.get_secret_value() == raw
    elif isinstance(expected, tuple):
        assert value == tuple(item.strip() for item in raw.split(",") if item.strip())
    elif isinstance(expected, float):
        assert value == pytest.approx(float(raw))
    elif isinstance(expected, int):
        assert value == int(raw)
    else:
        assert value == raw


@pytest.mark.parametrize("name", sorted(_CRAWL_REJECTED))
def test_crawl_setting_rejects_value_outside_constraint(name: str) -> None:
    # given
    with patch.dict(os.environ, {name: _CRAWL_REJECTED[name]}):
        # when / then
        with pytest.raises(ValidationError):
            Settings()


def test_crawl_validator_rejects_default_depth_above_max() -> None:
    # given
    env = {"CRAWL_DEFAULT_DEPTH": "6", "CRAWL_MAX_DEPTH": "5"}

    # when / then
    with patch.dict(os.environ, env):
        with pytest.raises(ValidationError, match=r"CRAWL_DEFAULT_DEPTH.*CRAWL_MAX_DEPTH"):
            Settings()


def test_crawl_validator_refuses_a_rule_cache_below_the_rule_limit_of_one_file() -> None:
    # given
    env = {"CRAWL_ROBOTS_CACHE_MAX_RULES": "999", "CRAWL_ROBOTS_MAX_RULES": "1000"}

    # when / then
    with patch.dict(os.environ, env):
        with pytest.raises(ValidationError, match=r"CRAWL_ROBOTS_CACHE_MAX_RULES.*CRAWL_ROBOTS_MAX_RULES"):
            Settings()


def test_crawl_validator_accepts_a_rule_cache_equal_to_the_rule_limit_of_one_file() -> None:
    # given
    env = {"CRAWL_ROBOTS_CACHE_MAX_RULES": "1000", "CRAWL_ROBOTS_MAX_RULES": "1000"}

    # when
    with patch.dict(os.environ, env):
        settings = Settings()

    # then
    assert settings.CRAWL_ROBOTS_CACHE_MAX_RULES == 1000


def test_crawl_validator_refuses_a_sitemap_timeout_equal_to_the_claim_lease() -> None:
    # given
    env = {"CRAWL_SITEMAP_TIMEOUT_SECONDS": "120", "CRAWL_CLAIM_LEASE_SECONDS": "120"}

    # when / then
    with patch.dict(os.environ, env):
        with pytest.raises(ValidationError, match=r"CRAWL_SITEMAP_TIMEOUT_SECONDS.*CLAIM_LEASE"):
            Settings()


def test_crawl_validator_accepts_a_sitemap_timeout_just_below_the_claim_lease() -> None:
    # given
    env = {"CRAWL_SITEMAP_TIMEOUT_SECONDS": "119.5", "CRAWL_CLAIM_LEASE_SECONDS": "120"}

    # when
    with patch.dict(os.environ, env):
        settings = Settings()

    # then
    assert settings.CRAWL_SITEMAP_TIMEOUT_SECONDS == 119.5


def test_crawl_validator_rejects_default_page_budget_above_max() -> None:
    # given
    env = {"CRAWL_DEFAULT_PAGE_BUDGET": "20000", "CRAWL_MAX_PAGES": "10000"}

    # when / then
    with patch.dict(os.environ, env):
        with pytest.raises(ValidationError, match=r"CRAWL_DEFAULT_PAGE_BUDGET.*CRAWL_MAX_PAGES"):
            Settings()


@pytest.mark.parametrize("profile", ["default", "work_profile-2", "a", "x" * 64])
def test_session_default_profile_accepts_a_profile_identifier(profile: str) -> None:
    # when
    with patch.dict(os.environ, {"SESSION_DEFAULT_PROFILE": profile}):
        settings = Settings()

    # then
    assert profile == settings.SESSION_DEFAULT_PROFILE


@pytest.mark.parametrize("profile", ["", "x" * 65, "../other", "work profile", "default\n", "prof:1"])
def test_session_default_profile_refuses_a_value_that_is_not_a_profile_identifier(profile: str) -> None:
    # when / then
    with patch.dict(os.environ, {"SESSION_DEFAULT_PROFILE": profile}):
        with pytest.raises(ValidationError, match="SESSION_DEFAULT_PROFILE"):
            Settings()


def test_the_config_module_does_not_import_the_mcp_framework() -> None:
    # given
    probe = "import sys, src.config.config; print('fastmcp' in sys.modules)"

    # when
    answer = subprocess.run(  # noqa: S603
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True, cwd=PROJECT_ROOT
    )

    # then
    assert answer.stdout.strip() == "False"


_DOWNLOAD_DEFAULTS: dict[str, object] = {
    "ASCEND_MODULES": (),
    "DOWNLOAD_MAX_BYTES": 104857600,
    "DOWNLOAD_TIMEOUT_SECONDS": 300.0,
    "DOWNLOAD_MAX_CONCURRENT": 2,
    "DOWNLOAD_BUSY_RETRY_AFTER_SECONDS": 10,
    "RATE_LIMIT_DOWNLOAD": "60/minute",
    "DOWNLOAD_LIST_DEFAULT_LIMIT": 20,
    "DOWNLOAD_LIST_MAX_LIMIT": 100,
    "DOWNLOAD_FILE_NAME_MAX_LENGTH": 200,
    "DOWNLOAD_ZIP_MAX_ENTRIES": 10000,
    "DOWNLOAD_ZIP_MAX_ENTRY_BYTES": 419430400,
    "DOWNLOAD_ZIP_MAX_DIRECTORY_BYTES": 8388608,
    "DOWNLOAD_WATCHDOG_INTERVAL_SECONDS": 0.5,
    "DOWNLOAD_BUDGET_COUNTER_EXPIRY_DAYS": 40,
    "DOWNLOAD_LINK_TTL_SECONDS": 86400,
    "DOWNLOAD_ALLOWED_FAMILIES": ("pdf", "image", "archive", "text", "office"),
    "DOWNLOAD_S3_BUCKET": "web-hunter-downloads",
    "DOWNLOAD_KEPT_S3_BUCKET": "web-hunter-files",
    "DOWNLOAD_SCAN_MODE": "off",
    "CLAMAV_HOST": "clamav",
    "CLAMAV_PORT": 3310,
    "CLAMAV_TIMEOUT_SECONDS": 60.0,
    "DOWNLOAD_MONTHLY_BUDGET_BYTES": 10000000000,
    "DOWNLOAD_MONTHLY_TOTAL_BUDGET_BYTES": 50000000000,
    "DOWNLOAD_KEPT_MAX_BYTES": 10000000000,
    "DOWNLOAD_BUDGET_TIME_ZONE": "Europe/Warsaw",
    "DOWNLOAD_RETENTION_SECONDS": 86400,
    "DOWNLOAD_RETENTION_SWEEP_SECONDS": 900,
    "DOWNLOAD_EXPIRY_RULE_DAYS": 2,
    "DOWNLOAD_STORE_LOCK_SECONDS": 300.0,
}


def _clean_download_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (*_DOWNLOAD_DEFAULTS, "DOWNLOAD_TEMP_DIR", "OBJECT_STORE_S3_PUBLIC_ENDPOINT"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(("name", "expected"), list(_DOWNLOAD_DEFAULTS.items()))
def test_download_setting_has_its_design_default(
    name: str, expected: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    _clean_download_environment(monkeypatch)

    # when
    loaded = Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert getattr(loaded, name) == expected


def test_download_temp_dir_defaults_to_a_folder_under_the_system_temp_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    _clean_download_environment(monkeypatch)
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    # when
    loaded = Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert str(tmp_path) == loaded.DOWNLOAD_TEMP_DIR
    assert loaded.download_work_dir == tmp_path / "ascend-web-hunter-downloads"


def test_an_empty_download_temp_dir_means_the_derived_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # given
    _clean_download_environment(monkeypatch)
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    monkeypatch.setenv("DOWNLOAD_TEMP_DIR", "")

    # when
    loaded = Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert str(tmp_path) == loaded.DOWNLOAD_TEMP_DIR
    assert loaded.download_work_dir == tmp_path / "ascend-web-hunter-downloads"


def test_a_set_download_temp_dir_is_kept(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # given
    _clean_download_environment(monkeypatch)
    monkeypatch.setenv("DOWNLOAD_TEMP_DIR", str(tmp_path / "own"))

    # when
    loaded = Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert str(tmp_path / "own") == loaded.DOWNLOAD_TEMP_DIR
    assert loaded.download_work_dir == tmp_path / "own" / "ascend-web-hunter-downloads"


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("DOWNLOAD_LINK_TTL_SECONDS", "86401", "DOWNLOAD_LINK_TTL_SECONDS"),
        ("DOWNLOAD_ALLOWED_FAMILIES", "pdf,executable", "executable"),
        ("DOWNLOAD_SCAN_MODE", "virustotal", "DOWNLOAD_SCAN_MODE"),
        ("DOWNLOAD_MONTHLY_BUDGET_BYTES", "0", "DOWNLOAD_MONTHLY_BUDGET_BYTES"),
        ("DOWNLOAD_MONTHLY_BUDGET_BYTES", "-1", "DOWNLOAD_MONTHLY_BUDGET_BYTES"),
        ("DOWNLOAD_BUDGET_TIME_ZONE", "Europe/Atlantis", "Europe/Atlantis"),
        ("DOWNLOAD_RETENTION_SECONDS", "86401", "DOWNLOAD_RETENTION_SECONDS"),
        ("DOWNLOAD_RETENTION_SECONDS", "0", "DOWNLOAD_RETENTION_SECONDS"),
        ("DOWNLOAD_RETENTION_SWEEP_SECONDS", "0", "DOWNLOAD_RETENTION_SWEEP_SECONDS"),
        ("DOWNLOAD_EXPIRY_RULE_DAYS", "1", "DOWNLOAD_EXPIRY_RULE_DAYS"),
        ("DOWNLOAD_KEPT_S3_BUCKET", "web-hunter-downloads", "DOWNLOAD_KEPT_S3_BUCKET"),
        ("RATE_LIMIT_DOWNLOAD", "sixty a minute", "RATE_LIMIT_DOWNLOAD"),
        ("DOWNLOAD_LIST_MAX_LIMIT", "0", "DOWNLOAD_LIST_MAX_LIMIT"),
        ("DOWNLOAD_LIST_DEFAULT_LIMIT", "0", "DOWNLOAD_LIST_DEFAULT_LIMIT"),
        ("DOWNLOAD_LIST_DEFAULT_LIMIT", "101", "DOWNLOAD_LIST_DEFAULT_LIMIT"),
        ("DOWNLOAD_FILE_NAME_MAX_LENGTH", "0", "DOWNLOAD_FILE_NAME_MAX_LENGTH"),
        ("DOWNLOAD_ZIP_MAX_ENTRIES", "0", "DOWNLOAD_ZIP_MAX_ENTRIES"),
        ("DOWNLOAD_ZIP_MAX_ENTRY_BYTES", "0", "DOWNLOAD_ZIP_MAX_ENTRY_BYTES"),
        ("DOWNLOAD_ZIP_MAX_DIRECTORY_BYTES", "0", "DOWNLOAD_ZIP_MAX_DIRECTORY_BYTES"),
        ("DOWNLOAD_MONTHLY_TOTAL_BUDGET_BYTES", "0", "DOWNLOAD_MONTHLY_TOTAL_BUDGET_BYTES"),
        ("DOWNLOAD_KEPT_MAX_BYTES", "0", "DOWNLOAD_KEPT_MAX_BYTES"),
        ("DOWNLOAD_WATCHDOG_INTERVAL_SECONDS", "0", "DOWNLOAD_WATCHDOG_INTERVAL_SECONDS"),
        ("DOWNLOAD_BUSY_RETRY_AFTER_SECONDS", "0", "DOWNLOAD_BUSY_RETRY_AFTER_SECONDS"),
        ("DOWNLOAD_BUDGET_COUNTER_EXPIRY_DAYS", "30", "DOWNLOAD_BUDGET_COUNTER_EXPIRY_DAYS"),
        ("DOWNLOAD_STORE_LOCK_SECONDS", "0", "DOWNLOAD_STORE_LOCK_SECONDS"),
    ],
)
def test_a_download_setting_out_of_bounds_refuses_startup(
    name: str, value: str, message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    _clean_download_environment(monkeypatch)
    monkeypatch.setenv(name, value)

    # when / then
    with pytest.raises(ValidationError, match=message):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_one_bucket_name_for_both_download_buckets_names_both_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    _clean_download_environment(monkeypatch)
    monkeypatch.setenv("DOWNLOAD_KEPT_S3_BUCKET", "web-hunter-downloads")

    # when / then
    with pytest.raises(ValidationError) as refused:
        Settings(_env_file=None)  # type: ignore[call-arg]
    assert "DOWNLOAD_KEPT_S3_BUCKET" in str(refused.value)
    assert "DOWNLOAD_S3_BUCKET" in str(refused.value)


def test_a_file_lock_no_longer_than_a_scan_refuses_startup_while_scanning_is_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    _clean_download_environment(monkeypatch)
    monkeypatch.setenv("DOWNLOAD_SCAN_MODE", "clamav")
    monkeypatch.setenv("CLAMAV_TIMEOUT_SECONDS", "60")
    monkeypatch.setenv("DOWNLOAD_STORE_LOCK_SECONDS", "60")

    # when / then
    with pytest.raises(ValidationError) as refused:
        Settings(_env_file=None)  # type: ignore[call-arg]
    assert "DOWNLOAD_STORE_LOCK_SECONDS" in str(refused.value)
    assert "CLAMAV_TIMEOUT_SECONDS" in str(refused.value)


def test_a_short_file_lock_is_accepted_while_scanning_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    _clean_download_environment(monkeypatch)
    monkeypatch.setenv("DOWNLOAD_STORE_LOCK_SECONDS", "30")

    # when
    loaded = Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert loaded.DOWNLOAD_STORE_LOCK_SECONDS == 30.0


def test_downloads_on_without_a_public_endpoint_refuses_startup_naming_the_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # given
    _clean_download_environment(monkeypatch)
    monkeypatch.setenv("ASCEND_MODULES", "web-search,web-download")
    monkeypatch.setenv("OBJECT_STORE_S3_PUBLIC_ENDPOINT", "")

    # when / then
    with pytest.raises(ValidationError, match="OBJECT_STORE_S3_PUBLIC_ENDPOINT"):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_downloads_off_accepts_an_empty_public_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    _clean_download_environment(monkeypatch)
    monkeypatch.setenv("ASCEND_MODULES", "web-search")
    monkeypatch.setenv("OBJECT_STORE_S3_PUBLIC_ENDPOINT", "")

    # when
    loaded = Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert loaded.downloads_enabled is False
    assert loaded.OBJECT_STORE_S3_PUBLIC_ENDPOINT == ""


def test_ascend_modules_with_web_download_switches_downloads_on(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    _clean_download_environment(monkeypatch)
    monkeypatch.setenv("ASCEND_MODULES", "web-search, web-download ,clamav")

    # when
    loaded = Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert loaded.ASCEND_MODULES == ("web-search", "web-download", "clamav")
    assert loaded.downloads_enabled is True


def test_the_public_endpoint_description_names_ocr_results_and_download_links() -> None:
    # when
    description = Settings.model_fields["OBJECT_STORE_S3_PUBLIC_ENDPOINT"].description or ""

    # then
    assert "ascend-ocr" in description
    assert "download links" in description


def test_session_replay_max_other_site_origins_defaults_to_sixteen(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.delenv("SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS", raising=False)

    # when
    loaded = Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert loaded.SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS == 16


def test_session_auth_ttl_seconds_rejects_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setenv("SESSION_AUTH_TTL_SECONDS", "0")

    # when / then
    with pytest.raises(ValidationError, match="SESSION_AUTH_TTL_SECONDS"):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_session_auth_ttl_seconds_accepts_one_second(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setenv("SESSION_AUTH_TTL_SECONDS", "1")

    # when
    loaded = Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert loaded.SESSION_AUTH_TTL_SECONDS == 1


def test_session_replay_max_other_site_origins_rejects_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setenv("SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS", "0")

    # when / then
    with pytest.raises(ValidationError, match="SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS"):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_the_other_site_origin_cap_description_names_local_storage_and_indexed_db() -> None:
    # when
    description = Settings.model_fields["SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS"].description or ""

    # then
    assert "localStorage and IndexedDB" in description


def test_the_other_site_origin_cap_description_names_the_login_state_ranking_and_the_save() -> None:
    # when
    description = Settings.model_fields["SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS"].description or ""

    # then
    assert "login state first" in description
    assert "does not replace the login keeps" in description
    assert "the order the stored session lists them" not in description


def test_the_other_site_origin_cap_description_names_the_cap_on_the_origins_a_save_keeps() -> None:
    # when
    description = Settings.model_fields["SESSION_REPLAY_MAX_OTHER_SITE_ORIGINS"].description or ""

    # then
    assert "an IndexedDB database or a localStorage key of login state first" in description
    assert "NoVNC window that does not replace the login keeps at most this many" in description
