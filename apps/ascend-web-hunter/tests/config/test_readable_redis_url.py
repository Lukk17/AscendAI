"""A REDIS_URL that is not a redis:// or rediss:// URL redis-py can read refuses the settings before the rate
limiter or any Redis client is built, and neither the refusal, a log line nor the startup output shows any
part of the address."""

import inspect
import logging
import os
import socket
import subprocess
import sys
import threading
from collections.abc import Iterator, Mapping
from pathlib import Path
from unittest.mock import patch

import pytest
import redis
import redis.asyncio
from ascend_python_common.redis_url import (
    PLAIN_QUERY_KEYS,
    TLS_QUERY_KEYS,
    require_readable_redis_url,
)
from pydantic import ValidationError
from redis.asyncio.connection import URL_QUERY_ARGUMENT_PARSERS as ASYNC_QUERY_PARSERS
from redis.connection import URL_QUERY_ARGUMENT_PARSERS as SYNC_QUERY_PARSERS

from src.config.config import Settings
from tests.storage.real_redis_clients import (
    ACCEPTED_REDIS_URL_IDS,
    ACCEPTED_REDIS_URLS,
    build_real_clients_and_pack_their_commands,
)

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
    "redis://redis.internal:6379/0?foo=bar",
    "redis://redis.internal:6379/0?ssl_cert_reqs=required",
    "rediss://redis.internal:6380/0?ssl_validate_ocsp=false",
    "redis://redis.internal:6379/0?encoder_class=x",
    "redis://redis.internal:6379/0?parser_class=x",
    "redis://redis.internal:6379/0?credential_provider=x",
    "redis://redis.internal:6379/0?retry=x",
    "redis://redis.internal:6379/0?redis_connect_func=x",
    "redis://redis.internal:6379/0?event_dispatcher=x",
    "rediss://redis.internal:6380/0?ssl_min_version=TLSv1_2",
    "rediss://redis.internal:6380/0?ssl_include_verify_flags=VERIFY_X509_STRICT",
    "redis://h:6379/0?ssl_check_hostname=true",
    "rediss://redis.internal:6380/0?ssl_cert_reqs=bogus",
    "rediss://redis.internal:6380/0?ssl_cert_reqs=REQUIRED",
    "redis://redis.internal:6379/0?client_name=a%20b",
    "redis://redis.internal:6379/0?client_name=a%01b",
    "redis://redis.internal:6379/0?client_name=caf%C3%A9",
    "redis://redis.internal:6379/0?client_name=a%2520b",
    "redis://redis.internal:6379/0?client_name=",
    "redis://redis.internal:6379/0?socket_timeout=5&socket_timeout=-1",
    "redis://redis.internal:6379/0?socket_keepalive",
)
_UNUSABLE_QUERY_IDS = (
    "negative-pool-size",
    "cache",
    "unknown-key",
    "tls-key-on-a-plain-url",
    "key-only-the-sync-package-takes",
    "encoder-needs-a-class",
    "parser-class-needs-a-class",
    "credential-provider-needs-an-object",
    "retry-needs-an-object",
    "connect-callback-needs-a-function",
    "event-dispatcher-needs-an-object",
    "minimum-tls-version-needs-a-tls-version",
    "tls-verify-flags",
    "tls-hostname-check-on-a-plain-url",
    "unknown-certificate-requirement",
    "uppercase-certificate-requirement",
    "space-in-the-client-name",
    "control-character-in-the-client-name",
    "non-ascii-client-name",
    "space-in-a-twice-encoded-client-name",
    "empty-client-name",
    "key-given-twice",
    "key-with-no-value",
)
_REFUSED_KEYS = (
    "encoding=utf-8",
    "encoding_errors=strict",
    "protocol=3",
    "legacy_responses=false",
    "lib_name=redis-py",
    "lib_version=8.0.0",
    "socket_read_size=65536",
    "timeout=5",
    "retry_on_error=ConnectionError",
    "username=u",
    "password=p",
    "host=other.example",
    "port=7000",
    "path=/run/redis.sock",
    "db=3",
)
_VALUE_OUT_OF_RANGE = (
    "socket_timeout=0",
    "socket_timeout=-1",
    "socket_timeout=inf",
    "socket_timeout=nan",
    "socket_timeout=1e3",
    "socket_timeout=86400.5",
    "socket_timeout=1" + "0" * 400,
    "socket_timeout=",
    "socket_timeout=%E0%A5%AB",
    "socket_connect_timeout=0",
    "socket_connect_timeout=-0.5",
    "health_check_interval=-1",
    "health_check_interval=1.5",
    "health_check_interval=86401",
    "max_connections=0",
    "max_connections=%2B5",
    "max_connections=5_0",
    "socket_keepalive=off",
    "socket_keepalive=on",
    "socket_keepalive=disabled",
    "retry_on_timeout=2",
    "retry_on_timeout=true%20",
)
_FLAG_SPELLINGS = {
    "true": True,
    "True": True,
    "TRUE": True,
    "yes": True,
    "Yes": True,
    "1": True,
    "false": False,
    "False": False,
    "FALSE": False,
    "no": False,
    "NO": False,
    "0": False,
}
_FLAG_KEYS = ("socket_keepalive", "retry_on_timeout", "ssl_check_hostname")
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


@pytest.mark.parametrize("redis_url", ACCEPTED_REDIS_URLS, ids=ACCEPTED_REDIS_URL_IDS)
def test_a_redis_or_rediss_url_is_accepted_and_builds_the_real_clients(
    redis_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", redis_url)

    # when
    loaded = Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert redis_url == loaded.REDIS_URL.get_secret_value()
    build_real_clients_and_pack_their_commands(loaded.REDIS_URL.get_secret_value())


def test_the_rule_builds_its_pools_and_connections_without_a_socket_or_a_thread() -> None:
    # given
    redis_url = "rediss://:pw@redis.internal:6380/0?ssl_ca_certs=/etc/ssl/ca.pem&client_name=webhunter"

    # when
    with (
        patch.object(socket, "socket") as opened_socket,
        patch.object(socket, "getaddrinfo") as looked_up_address,
        patch.object(threading.Thread, "start", autospec=True) as started_thread,
    ):
        require_readable_redis_url(redis_url)

    # then
    assert opened_socket.call_count == 0
    assert looked_up_address.call_count == 0
    assert started_thread.call_count == 0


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


def _refused_settings(redis_url: str, monkeypatch: pytest.MonkeyPatch) -> ValidationError:
    monkeypatch.setenv("REDIS_URL", redis_url)
    with pytest.raises(ValidationError) as refused:
        Settings(_env_file=None)  # type: ignore[call-arg]

    return refused.value


@pytest.mark.parametrize("scheme_and_port", ["redis://h:6379", "rediss://h:6380"], ids=["redis", "rediss"])
@pytest.mark.parametrize("query", _REFUSED_KEYS)
def test_a_query_key_outside_the_allowed_set_refuses_the_settings(
    scheme_and_port: str, query: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # when
    refused = _refused_settings(f"{scheme_and_port}/0?{query}", monkeypatch)

    # then
    assert f"REDIS_URL\n  Value error, {_REFUSAL}" in str(refused)


@pytest.mark.parametrize("scheme_and_port", ["redis://h:6379", "rediss://h:6380"], ids=["redis", "rediss"])
@pytest.mark.parametrize("query", _VALUE_OUT_OF_RANGE)
def test_an_allowed_key_with_a_value_out_of_range_refuses_the_settings(
    scheme_and_port: str, query: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # when
    refused = _refused_settings(f"{scheme_and_port}/0?{query}", monkeypatch)

    # then
    assert f"REDIS_URL\n  Value error, {_REFUSAL}" in str(refused)


@pytest.mark.parametrize(
    "query",
    [
        "ssl_check_hostname=off",
        "ssl_ca_certs=",
        "ssl_ca_path=",
        "ssl_certfile=%00/c.pem",
        "ssl_certfile=/c.pem%0A",
        "ssl_keyfile=/k.pem",
        "ssl_password=k3y",
        "ssl_certfile=/c.pem&ssl_password=",
        "ssl_certfile=/c.pem&ssl_password=k\udcff",
    ],
    ids=[
        "hostname-check-read-as-true-by-redis-py",
        "empty-certificate-authority-file",
        "empty-certificate-authority-folder",
        "null-byte-in-a-file-name",
        "line-break-in-a-file-name",
        "key-without-a-certificate",
        "key-password-without-a-certificate",
        "empty-key-password",
        "key-password-that-is-no-utf-8",
    ],
)
def test_a_tls_key_with_a_value_redis_py_cannot_use_refuses_the_settings(
    query: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # when
    refused = _refused_settings(f"rediss://h:6380/0?{query}", monkeypatch)

    # then
    assert f"REDIS_URL\n  Value error, {_REFUSAL}" in str(refused)


def test_the_allowed_query_keys_are_exactly_the_keys_a_deployment_needs() -> None:
    # then
    assert (
        frozenset(
            {
                "socket_timeout",
                "socket_connect_timeout",
                "socket_keepalive",
                "health_check_interval",
                "max_connections",
                "retry_on_timeout",
                "client_name",
            }
        )
        == PLAIN_QUERY_KEYS
    )
    assert (
        PLAIN_QUERY_KEYS
        | frozenset(
            {
                "ssl_cert_reqs",
                "ssl_ca_certs",
                "ssl_ca_path",
                "ssl_certfile",
                "ssl_keyfile",
                "ssl_password",
                "ssl_check_hostname",
            }
        )
        == TLS_QUERY_KEYS
    )


def _named_parameters(owner: type) -> set[str]:
    return {
        name
        for base in owner.__mro__
        if "__init__" in vars(base)
        for name in inspect.signature(vars(base)["__init__"]).parameters
    }


def _pool_and_connection_parameters(redis_url: str) -> Iterator[set[str]]:
    for pool_class in (redis.ConnectionPool, redis.asyncio.ConnectionPool):
        connection_class = pool_class.from_url(redis_url).connection_class
        yield _named_parameters(pool_class) | _named_parameters(connection_class)


@pytest.mark.parametrize(
    ("redis_url", "keys"),
    [("redis://h:6379/0", PLAIN_QUERY_KEYS), ("rediss://h:6380/0", TLS_QUERY_KEYS)],
    ids=["redis", "rediss"],
)
def test_every_allowed_key_is_still_taken_by_the_pool_or_connection_classes_of_both_packages(
    redis_url: str, keys: frozenset[str]
) -> None:
    # when
    taken = list(_pool_and_connection_parameters(redis_url))

    # then
    assert len(taken) == 2
    for parameters in taken:
        assert keys <= parameters


def _parsed(parsers: Mapping[str, object], key: str, text: str) -> object:
    parser = parsers[key]
    assert callable(parser)

    return parser(text)


@pytest.mark.parametrize("key", _FLAG_KEYS)
@pytest.mark.parametrize(("spelling", "meaning"), list(_FLAG_SPELLINGS.items()))
def test_every_accepted_flag_spelling_means_the_same_in_both_packages(
    key: str, spelling: str, meaning: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", f"rediss://h:6380/0?{key}={spelling}")

    # when
    loaded = Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert loaded.REDIS_URL.get_secret_value().endswith(spelling)
    assert _parsed(SYNC_QUERY_PARSERS, key, spelling) is meaning
    assert _parsed(ASYNC_QUERY_PARSERS, key, spelling) is meaning


@pytest.mark.parametrize("spelling", ["off", "disabled", "nein"])
def test_a_refused_flag_spelling_is_one_redis_py_reads_as_true(spelling: str) -> None:
    # then
    for key in _FLAG_KEYS:
        assert _parsed(SYNC_QUERY_PARSERS, key, spelling) is True
        assert _parsed(ASYNC_QUERY_PARSERS, key, spelling) is True


@pytest.mark.parametrize(
    "redis_url",
    ["redis://", "redis:///0", "redis://:pw@/0", "rediss://user:pw@/0", "redis://?socket_timeout=5"],
    ids=["nothing", "database-only", "password-only", "tls-user-and-password-only", "query-only"],
)
def test_a_redis_url_with_no_host_refuses_the_settings(
    redis_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # when
    refused = _refused_settings(redis_url, monkeypatch)

    # then
    assert f"REDIS_URL\n  Value error, {_REFUSAL}" in str(refused)


@pytest.mark.parametrize(
    "redis_url",
    [
        "redis://:pa55\udcffword@redis.internal:6379/0",
        "redis://pa55\udcffuser:pw@redis.internal:6379/0",
    ],
    ids=["password", "user-name"],
)
def test_a_credential_that_is_no_utf_8_refuses_the_settings_without_showing_it(
    redis_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # when
    with caplog.at_level(logging.DEBUG):
        refused = _refused_settings(redis_url, monkeypatch)

    # then
    assert f"REDIS_URL\n  Value error, {_REFUSAL}" in str(refused)
    assert "pa55" not in str(refused)
    assert "pa55" not in caplog.text


_VALUES_A_PARSER_ECHOES = (
    f"redis://:{_PASSWORD}@redis\uff03internal:6379/0",
    f"redis://:{_PASSWORD}@redis.internal:99999999/0",
    f"redis://:{_PASSWORD}@redis.internal:port{_PASSWORD}/0",
    f"redis://:{_PASSWORD}@[::1:6379/0",
    f"redis://:{_PASSWORD}\udcff@redis.internal:6379/0",
    f"rediss://h:6380/0?ssl_cert_reqs={_PASSWORD}",
)
_VALUES_A_PARSER_ECHOES_IDS = (
    "netloc-refused-by-the-normalization-check",
    "port-out-of-range",
    "port-that-is-no-number",
    "unparsable",
    "password-that-is-no-utf-8",
    "certificate-requirement-redis-py-names",
)


@pytest.mark.parametrize("redis_url", _VALUES_A_PARSER_ECHOES, ids=_VALUES_A_PARSER_ECHOES_IDS)
def test_the_refusal_carries_no_inner_exception(redis_url: str) -> None:
    # when
    with pytest.raises(ValueError, match=_REFUSAL) as refused:
        require_readable_redis_url(redis_url)

    # then
    assert refused.value.__context__ is None
    assert refused.value.__cause__ is None


@pytest.mark.parametrize("redis_url", _VALUES_A_PARSER_ECHOES, ids=_VALUES_A_PARSER_ECHOES_IDS)
def test_the_settings_refusal_carries_no_inner_exception_and_no_part_of_the_value(
    redis_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # when
    refused = _refused_settings(redis_url, monkeypatch)

    # then
    (error,) = refused.errors()
    inner = error["ctx"]["error"]
    assert str(inner) == _REFUSAL
    assert inner.__context__ is None
    assert inner.__cause__ is None
    assert refused.__context__ is None
    assert refused.__cause__ is None
    assert _PASSWORD not in str(refused)
    assert _PASSWORD not in str(refused.errors(include_input=False))


@pytest.mark.parametrize(
    ("redis_url", "database"),
    [
        ("redis://redis.internal:6379", 0),
        ("redis://redis.internal:6379/", 0),
        ("redis://redis.internal:6379/0", 0),
        ("redis://redis.internal:6379/15", 15),
        ("rediss://redis.internal:6380/12345", 12345),
    ],
    ids=["no-path", "slash-only", "database-0", "database-15", "five-digits"],
)
def test_a_redis_url_whose_path_is_empty_or_one_database_number_is_accepted(
    redis_url: str, database: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", redis_url)

    # when
    loaded = Settings(_env_file=None)  # type: ignore[call-arg]

    # then
    assert redis.asyncio.ConnectionPool.from_url(redis_url).connection_kwargs.get("db", 0) == database
    assert loaded.REDIS_URL.get_secret_value() == redis_url


@pytest.mark.parametrize(
    "path",
    ["/1/5", "/sessions", "/-1", "/123456", "/%31", "/1%2F5", "//0", "/0/", "/+1", f"/{chr(0x0661)}"],
    ids=[
        "two-segments",
        "a-name",
        "negative",
        "six-digits",
        "encoded-digit",
        "encoded-slash",
        "double-slash",
        "trailing-slash",
        "plus-sign",
        "non-ascii-digit",
    ],
)
def test_a_redis_url_whose_path_is_not_one_database_number_refuses_the_settings(
    path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # when
    refused = _refused_settings(f"redis://:{_PASSWORD}@redis.internal:6379{path}", monkeypatch)

    # then
    assert f"REDIS_URL\n  Value error, {_REFUSAL}" in str(refused)
    assert _PASSWORD not in str(refused)


@pytest.mark.parametrize(
    "redis_url",
    [f"redis://:{_PASSWORD}@redis.internal:0/0", f"rediss://:{_PASSWORD}@redis.internal:00/0"],
    ids=["port-0", "port-00"],
)
def test_a_redis_url_with_port_0_refuses_the_settings(
    redis_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # when
    refused = _refused_settings(redis_url, monkeypatch)

    # then
    assert f"REDIS_URL\n  Value error, {_REFUSAL}" in str(refused)
    assert _PASSWORD not in str(refused)


@pytest.mark.parametrize(
    "redis_url",
    [
        "redis://:redis+unixpw@redis.internal:6379/0",
        "redis://redis+unix:pw@redis.internal:6379/0",
        "rediss://h:6380/0?ssl_password=xredis+unixy&ssl_certfile=/c.pem",
        "redis://redis.internal:6379/0#redis+unix",
    ],
    ids=["in-the-password", "in-the-user-name", "in-the-key-password", "in-the-fragment"],
)
def test_a_redis_url_holding_redis_plus_unix_anywhere_refuses_the_settings(
    redis_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # when
    refused = _refused_settings(redis_url, monkeypatch)

    # then
    assert f"REDIS_URL\n  Value error, {_REFUSAL}" in str(refused)
    assert "redis+unix" not in str(refused)
