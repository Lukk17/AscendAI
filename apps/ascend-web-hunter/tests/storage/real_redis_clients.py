"""The real redis-py and limits clients a REDIS_URL builds, past the fakeredis stand-in of the conftest."""

import socket
from unittest.mock import patch

import redis
import redis.asyncio
from limits.storage import RedisStorage
from redis.asyncio.connection import AbstractConnection as AsyncConnection
from redis.connection import AbstractConnection as SyncConnection

from tests.conftest import REAL_ASYNC_REDIS_FROM_URL, REAL_SYNC_REDIS_FROM_URL

_EVERY_ALLOWED_KEY = (
    "rediss://webhunter:pw@redis.internal:6380/0?socket_timeout=5&socket_connect_timeout=2.5"
    "&socket_keepalive=true&health_check_interval=30&max_connections=20&retry_on_timeout=yes"
    "&client_name=webhunter&ssl_cert_reqs=required&ssl_ca_certs=/etc/ssl/ca.pem&ssl_ca_path=/etc/ssl/certs"
    "&ssl_certfile=/etc/ssl/client.pem&ssl_keyfile=/etc/ssl/client.key&ssl_password=k3y&ssl_check_hostname=false"
)
ACCEPTED_REDIS_URLS = (
    "redis://:s3cret@redis.internal:6379/0",
    "rediss://:s3cret@redis.internal:6380/0",
    "redis://:pw@host:6379/0",
    "rediss://user:pw@host:6380",
    "redis://redis.internal",
    "redis://[fe80::1%25eth0]:6379/0",
    "redis://:p%40ss%2Fword@redis.internal:6379/0",
    "rediss://h:6380/0?ssl_cert_reqs=required",
    "rediss://h:6380/0?ssl_cert_reqs=none&ssl_check_hostname=false",
    "rediss://h:6380/0?ssl_cert_reqs=optional",
    "rediss://h:6380/0?ssl_ca_certs=/etc/ssl/ca.pem",
    "rediss://h:6380/0?ssl_ca_path=/etc/ssl/certs",
    "rediss://h:6380/0?ssl_certfile=/c.pem&ssl_keyfile=/k.pem",
    "rediss://h:6380/0?ssl_certfile=/c.pem&ssl_password=k%26y",
    "redis://redis.internal:6379/0?socket_timeout=5",
    "redis://redis.internal:6379/0?socket_timeout=0.5&socket_connect_timeout=86400",
    "redis://redis.internal:6379/0?health_check_interval=0",
    "redis://redis.internal:6379/0?max_connections=1",
    "redis://redis.internal:6379/0?socket_keepalive=TRUE&retry_on_timeout=no",
    "redis://redis.internal:6379/0?client_name=webhunter",
    "redis://redis.internal:6379/0?client_name=a%7Bb%7D~!",
    _EVERY_ALLOWED_KEY,
)
ACCEPTED_REDIS_URL_IDS = (
    "redis",
    "rediss",
    "redis-password",
    "rediss-user-and-password",
    "no-port-and-no-database",
    "ipv6-literal-with-a-zone",
    "encoded-at-and-slash-in-the-password",
    "certificate-required",
    "certificate-not-checked",
    "certificate-optional",
    "certificate-authority-file",
    "certificate-authority-folder",
    "client-certificate-and-key",
    "client-certificate-and-key-password",
    "socket-timeout",
    "decimal-and-longest-timeouts",
    "health-check-off",
    "smallest-pool",
    "flags-in-any-letter-case",
    "client-name",
    "client-name-with-braces-redis-takes",
    "every-allowed-key",
)


def build_real_clients_and_pack_their_commands(redis_url: str) -> None:
    """Build the real asyncio client and the real rate limit storage, and pack AUTH and GET on each.

    Raises:
        AssertionError: when building or packing opened a socket or looked up an address.
    """
    with (
        patch.object(socket, "socket") as opened_socket,
        patch.object(socket, "getaddrinfo") as looked_up_address,
        patch.object(redis.Redis, "from_url", REAL_SYNC_REDIS_FROM_URL),
    ):
        async_client = REAL_ASYNC_REDIS_FROM_URL(redis_url, decode_responses=True)
        rate_limit_storage = RedisStorage(redis_url)
        pools = (async_client.connection_pool, rate_limit_storage.storage.connection_pool)
        connections = [pool.connection_class(**pool.connection_kwargs) for pool in pools]
        for connection in connections:
            _pack_the_first_commands(connection)

    assert isinstance(async_client, redis.asyncio.Redis)
    assert isinstance(rate_limit_storage.storage, redis.Redis)
    assert opened_socket.call_count == 0
    assert looked_up_address.call_count == 0


def _pack_the_first_commands(connection: AsyncConnection | SyncConnection) -> None:
    credentials = [part for part in (connection.username, connection.password) if part]
    if credentials:
        assert connection.pack_command("AUTH", *credentials)
    if connection.client_name:
        assert connection.pack_command("CLIENT", "SETNAME", connection.client_name)
    assert connection.pack_command("GET", "session:example.com:default")
