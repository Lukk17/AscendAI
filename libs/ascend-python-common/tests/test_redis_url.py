import pytest
from pydantic import ValidationError

from ascend_python_common.redis_url import (
    MISSING_REDIS_URL_REFUSAL,
    UNREADABLE_REDIS_URL_REFUSAL,
    require_readable_redis_url,
)
from ascend_python_common.settings import CsvTuple, RateLimit, ServiceSettings

PASSWORD = "hunter2"


class _Settings(ServiceSettings):
    API_PORT: int = 9917
    RATE_LIMIT_DEFAULT: RateLimit = "100/minute"
    MCP_ALLOWED_HOST_HEADERS: CsvTuple = ("localhost",)


@pytest.mark.parametrize(
    "url",
    [
        "redis://redis.internal",
        f"redis://:{PASSWORD}@redis.internal:6379/0",
        "redis://:p%40ss%2Fword@redis.internal:6379/15",
        "redis://[fe80::1%25eth0]:6379/0",
        "redis://h?socket_timeout=5&socket_connect_timeout=2.5&socket_keepalive=true"
        "&health_check_interval=30&max_connections=20&retry_on_timeout=no&client_name=memory",
        "rediss://h:6380/0?ssl_cert_reqs=required&ssl_ca_certs=/ca.pem&ssl_ca_path=/certs"
        "&ssl_certfile=/c.pem&ssl_keyfile=/k.pem&ssl_password=k%40y&ssl_check_hostname=false",
    ],
)
def test_a_redis_url_redis_py_reads_whole_is_accepted(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", url)
    # when
    settings = _Settings()
    # then
    assert settings.REDIS_URL.get_secret_value() == url
    assert url not in repr(settings)


@pytest.mark.parametrize(
    "url",
    [
        "memory://",
        f"http://:{PASSWORD}@redis.internal",
        f"redis+unix://:{PASSWORD}@/run/redis.sock",
        f"redis://:{PASSWORD}@redis.internal:port{PASSWORD}/0",
        f"redis://:{PASSWORD}@[::1:6379/0",
        f"redis://:{PASSWORD}@redis.internal:0/0",
        f"redis://:{PASSWORD}@redis.internal:6379/0/extra",
        f"redis://:{PASSWORD}@/0",
        f"redis://user%3A{PASSWORD}%40redis.internal",
        f"redis://:123/{PASSWORD}@redis.internal",
        f"redis://redis.internal/0?password={PASSWORD}",
        "redis://redis.internal/0?client_name=a&client_name=b",
        "redis://redis.internal/0?socket_timeout=0",
        "redis://redis.internal/0?health_check_interval=soon",
        "redis://redis.internal/0?max_connections=0",
        "redis://redis.internal/0?socket_keepalive=off",
        "redis://redis.internal/0?client_name=a%20b",
        "redis://redis.internal/0?ssl_cert_reqs=none",
        "rediss://redis.internal/0?ssl_cert_reqs=NONE",
        "rediss://redis.internal/0?ssl_ca_certs=",
        f"rediss://redis.internal/0?ssl_password={PASSWORD}",
    ],
)
def test_a_redis_url_redis_py_cannot_read_whole_is_refused_without_its_text(
    url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", url)
    # when
    with pytest.raises(ValidationError) as refused:
        _Settings()
    # then
    inner = refused.value.errors()[0]["ctx"]["error"]
    assert str(inner) == UNREADABLE_REDIS_URL_REFUSAL
    assert inner.__cause__ is None
    assert inner.__context__ is None
    assert PASSWORD not in str(refused.value)


def test_an_empty_redis_url_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setenv("REDIS_URL", "")
    # when
    with pytest.raises(ValidationError, match=MISSING_REDIS_URL_REFUSAL) as refused:
        _Settings()
    # then
    assert refused.value.errors()[0]["loc"] == ("REDIS_URL",)


def test_a_service_words_the_refusal_of_an_empty_redis_url() -> None:
    # when
    with pytest.raises(ValueError, match=r"^the crawler needs Redis$") as refused:
        require_readable_redis_url("", "the crawler needs Redis")
    # then
    assert refused.value.__context__ is None
