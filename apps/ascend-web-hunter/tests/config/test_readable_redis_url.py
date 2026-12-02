"""A REDIS_URL that is not a redis:// or rediss:// URL redis-py can read refuses the settings before the rate
limiter or any Redis client is built, and neither the refusal, a log line nor the startup output shows any
part of the address."""

import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.config.config import Settings

PROJECT_ROOT = Path(__file__).resolve().parents[2]
_PASSWORD = "s3cret"
_SOCKET_URL = f"unix:///run/redis.sock?password={_PASSWORD}"
_REFUSAL = (
    "REDIS_URL is not a redis:// or rediss:// URL that redis-py can read, "
    "percent-encode reserved characters in the password"
)
_AT_AFTER_THE_NETWORK_LOCATION = (
    "redis://:123/abc@redis:6379/0",
    "redis://:/abc@host:6379/0",
    "redis://us/er:pw@host",
)
_AT_AFTER_THE_NETWORK_LOCATION_IDS = (
    "slash-in-the-password-read-as-port",
    "password-starts-with-a-slash",
    "slash-in-the-user-name",
)
_CREDENTIAL_FRAGMENTS = (":123", "123/", "/abc", "abc@", "us/er", ":pw")
_MISSING = "REDIS_URL is required, ascend-web-hunter needs Redis"
_ENCODED_SEPARATOR = (
    "redis://user%3Asecret%40redis.internal:6379/0",
    "redis://:123/abc%40redis:6379/0",
)
_ENCODED_SEPARATOR_IDS = ("encoded-colon-and-at-in-the-host", "encoded-at-in-the-path-and-no-host")
_ENCODED_FRAGMENTS = ("secret", "user", "123/abc")
_UNUSABLE_QUERY = (
    "redis://redis.internal:6379/0?max_connections=-1",
    "redis://redis.internal:6379/0?cache=1",
    "redis://redis.internal:6379/0?encoding=bogus",
    "redis://redis.internal:6379/0?foo=bar",
    "redis://redis.internal:6379/0?ssl_cert_reqs=required",
    "rediss://redis.internal:6380/0?ssl_validate_ocsp=false",
    "redis://redis.internal:6379/0?encoder_class=x",
)
_UNUSABLE_QUERY_IDS = (
    "negative-pool-size",
    "cache",
    "unknown-encoding",
    "unknown-key",
    "tls-key-on-a-plain-url",
    "key-only-the-sync-package-takes",
    "key-only-the-asyncio-package-takes",
)
_INTERPRETER_VARIABLES = ("PATH", "SYSTEMROOT")


def _run_python(
    working_directory: Path, *arguments: str, **environment: str
) -> subprocess.CompletedProcess[str]:
    interpreter = {name: os.environ[name] for name in _INTERPRETER_VARIABLES if name in os.environ}

    return subprocess.run(  # noqa: S603
        [sys.executable, *arguments],
        capture_output=True,
        text=True,
        check=False,
        cwd=working_directory,
        env={
            **interpreter,
            "HOME": str(working_directory),
            "PYTHONPATH": os.pathsep.join((str(PROJECT_ROOT), str(PROJECT_ROOT / "src"))),
            "NOVNC_DISPLAY": ":99",
            "AUTOMATIC_BROWSER_DISPLAY": ":98",
            **environment,
        },
    )


@pytest.mark.parametrize(
    "redis_url",
    [
        _SOCKET_URL,
        f"admin:{_PASSWORD}@redis.internal:6379/0",
        f"redis://:{_PASSWORD}@[::1:6379/0",
        f"redis://:{_PASSWORD}@redis\uff03internal:6379/0",
        f"REDIS://:{_PASSWORD}@redis.internal:6379/0",
        f" redis://:{_PASSWORD}@redis.internal:6379/0",
        f"redis://:{_PASSWORD[:3]}/{_PASSWORD[3:]}@redis.internal:6379/0",
    ],
    ids=[
        "unix-socket",
        "no-scheme",
        "unparsable",
        "netloc-refused-by-the-parser",
        "uppercase-scheme",
        "leading-space",
        "unencoded-slash-in-the-password",
    ],
)
def test_a_redis_url_redis_py_cannot_read_refuses_the_settings_without_showing_it(
    redis_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", redis_url)

    # when
    with caplog.at_level(logging.DEBUG), pytest.raises(ValidationError) as refused:
        Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert "REDIS_URL" in str(refused.value)
    assert _REFUSAL in str(refused.value)
    assert _PASSWORD[:3] not in str(refused.value)
    assert _PASSWORD[:3] not in caplog.text


@pytest.mark.parametrize("redis_url", _AT_AFTER_THE_NETWORK_LOCATION, ids=_AT_AFTER_THE_NETWORK_LOCATION_IDS)
def test_a_redis_url_with_an_at_sign_after_the_network_location_refuses_the_settings_without_showing_it(
    redis_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", redis_url)

    # when
    with caplog.at_level(logging.DEBUG), pytest.raises(ValidationError) as refused:
        Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert f"REDIS_URL\n  Value error, {_REFUSAL}" in str(refused.value)
    for fragment in _CREDENTIAL_FRAGMENTS:
        assert fragment not in str(refused.value)
        assert fragment not in caplog.text


@pytest.mark.parametrize(
    "redis_url",
    [
        f"redis://:{_PASSWORD}@redis.internal:6379/0",
        f"rediss://:{_PASSWORD}@redis.internal:6380/0",
        "redis://:pw@host:6379/0",
        "rediss://user:pw@host:6380",
        "redis://redis.internal:6379/0?password=p%40ss",
        "redis://[fe80::1%25eth0]:6379/0",
        "redis://redis.internal:6379/0?socket_timeout=5&protocol=3&username=u&password=p",
        "rediss://h:6380/0?ssl_cert_reqs=required",
        "rediss://h:6380/0?ssl_ca_certs=/etc/ssl/ca.pem",
        "rediss://h:6380/0?ssl_certfile=/etc/ssl/c.pem&ssl_keyfile=/etc/ssl/k.pem&ssl_min_version=TLSv1_2",
    ],
    ids=[
        "redis",
        "rediss",
        "redis-password",
        "rediss-user-and-password",
        "encoded-at-in-the-query-password",
        "ipv6-literal-with-a-zone",
        "query-keys-redis-py-reads",
        "rediss-certificate-check",
        "rediss-certificate-authority",
        "rediss-client-certificate-and-minimum-version",
    ],
)
def test_a_redis_or_rediss_url_is_accepted(redis_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", redis_url)

    # when
    loaded = Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert redis_url == loaded.REDIS_URL


def test_the_startup_check_refuses_a_unix_socket_url_without_showing_it(tmp_path: Path) -> None:
    # when
    answer = _run_python(tmp_path, "-m", "src.config.startup_check", REDIS_URL=_SOCKET_URL)

    # then
    assert answer.returncode == 1
    assert f"REDIS_URL: Value error, {_REFUSAL}" in answer.stderr
    assert _PASSWORD not in answer.stderr
    assert _PASSWORD not in answer.stdout


def test_the_service_refuses_a_unix_socket_url_before_building_the_rate_limiter(tmp_path: Path) -> None:
    # when
    answer = _run_python(PROJECT_ROOT, "-c", "import src.main", HOME=str(tmp_path), REDIS_URL=_SOCKET_URL)

    # then
    assert answer.returncode == 1
    assert "pydantic_core._pydantic_core.ValidationError" in answer.stderr
    assert _REFUSAL in answer.stderr
    assert "unknown storage scheme" not in answer.stderr
    assert _PASSWORD not in answer.stderr
    assert _PASSWORD not in answer.stdout


@pytest.mark.parametrize(
    "redis_url",
    ["redis://:pa55/word@redis.internal:6379/0", "REDIS://:pa55word@redis.internal:6379/0"],
    ids=["unencoded-slash-in-the-password", "uppercase-scheme"],
)
def test_the_service_refuses_a_url_redis_py_cannot_read_at_settings_load_without_showing_it(
    redis_url: str, tmp_path: Path
) -> None:
    # when
    answer = _run_python(PROJECT_ROOT, "-c", "import src.main", HOME=str(tmp_path), REDIS_URL=redis_url)

    # then
    assert answer.returncode == 1
    assert "pydantic_core._pydantic_core.ValidationError" in answer.stderr
    assert f"Value error, {_REFUSAL}" in answer.stderr
    assert "pa55" not in answer.stderr
    assert "pa55" not in answer.stdout


def test_the_service_refuses_an_at_sign_after_the_network_location_before_building_the_rate_limiter(
    tmp_path: Path,
) -> None:
    # when
    answer = _run_python(
        PROJECT_ROOT,
        "-c",
        "import src.main",
        HOME=str(tmp_path),
        REDIS_URL=_AT_AFTER_THE_NETWORK_LOCATION[0],
    )

    # then
    assert answer.returncode == 1
    assert f"Value error, {_REFUSAL}" in answer.stderr
    for fragment in _CREDENTIAL_FRAGMENTS:
        assert fragment not in answer.stderr
        assert fragment not in answer.stdout


def test_an_empty_redis_url_refuses_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", "")

    # when
    with pytest.raises(ValidationError) as refused:
        Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert f"REDIS_URL\n  Value error, {_MISSING}" in str(refused.value)


def test_the_startup_check_refuses_an_empty_redis_url(tmp_path: Path) -> None:
    # when
    answer = _run_python(tmp_path, "-m", "src.config.startup_check", REDIS_URL="")

    # then
    assert answer.returncode == 1
    assert f"REDIS_URL: Value error, {_MISSING}" in answer.stderr


@pytest.mark.parametrize("redis_url", _ENCODED_SEPARATOR, ids=_ENCODED_SEPARATOR_IDS)
def test_a_redis_url_with_a_percent_encoded_separator_refuses_the_settings_without_showing_it(
    redis_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", redis_url)

    # when
    with caplog.at_level(logging.DEBUG), pytest.raises(ValidationError) as refused:
        Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert f"REDIS_URL\n  Value error, {_REFUSAL}" in str(refused.value)
    for fragment in _ENCODED_FRAGMENTS:
        assert fragment not in str(refused.value)
        assert fragment not in caplog.text


@pytest.mark.parametrize(
    "redis_url",
    ["redis://:6379/0", "redis://redis%2Einternal:6379/0", "redis://redis.internal:6379/0#a%40b"],
    ids=["port-without-a-host", "percent-in-a-host-name", "encoded-at-in-the-fragment"],
)
def test_a_redis_url_with_a_port_and_no_host_or_a_percent_in_the_host_refuses_the_settings(
    redis_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", redis_url)

    # when
    with pytest.raises(ValidationError) as refused:
        Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert f"REDIS_URL\n  Value error, {_REFUSAL}" in str(refused.value)


@pytest.mark.parametrize("redis_url", _UNUSABLE_QUERY, ids=_UNUSABLE_QUERY_IDS)
def test_a_redis_url_whose_query_redis_py_or_the_rate_limiter_cannot_use_refuses_the_settings(
    redis_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", redis_url)

    # when
    with pytest.raises(ValidationError) as refused:
        Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert f"REDIS_URL\n  Value error, {_REFUSAL}" in str(refused.value)


def test_the_service_refuses_a_query_the_rate_limiter_cannot_use_before_building_it(tmp_path: Path) -> None:
    # when
    answer = _run_python(
        PROJECT_ROOT, "-c", "import src.main", HOME=str(tmp_path), REDIS_URL=_UNUSABLE_QUERY[0]
    )

    # then
    assert answer.returncode == 1
    assert "pydantic_core._pydantic_core.ValidationError" in answer.stderr
    assert f"Value error, {_REFUSAL}" in answer.stderr
    assert "must be a positive integer" not in answer.stderr
