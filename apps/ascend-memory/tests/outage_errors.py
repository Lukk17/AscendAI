import logging

import httpx
import httpx2
import openai
from _pytest.logging import LogCaptureFixture
from qdrant_client.http.exceptions import ResponseHandlingException

CONNECTION_REFUSED = "[Errno 111] Connection refused"


def embedding_api_connection_error() -> openai.APIConnectionError:
    request = httpx2.Request("POST", "http://lmstudio.invalid:1234/v1/embeddings")
    try:
        raise httpx2.ConnectError(CONNECTION_REFUSED, request=request)
    except httpx2.ConnectError as cause:
        error = openai.APIConnectionError(request=request)
        error.__cause__ = cause
        return error


def embedding_api_timeout_error() -> openai.APITimeoutError:
    request = httpx2.Request("POST", "http://lmstudio.invalid:1234/v1/embeddings")
    try:
        raise httpx2.ReadTimeout("", request=request)
    except httpx2.ReadTimeout as cause:
        error = openai.APITimeoutError(request=request)
        error.__cause__ = cause
        return error


def qdrant_connection_error() -> ResponseHandlingException:
    try:
        raise httpx.ConnectError(CONNECTION_REFUSED)
    except httpx.ConnectError as transport_error:
        try:
            raise ResponseHandlingException(transport_error)
        except ResponseHandlingException as error:
            return error


def capture_every_logger(caplog: LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    root = logging.getLogger()
    if caplog.handler not in root.handlers:
        root.addHandler(caplog.handler)


def records_with_traceback(caplog: LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.exc_info]


def records_at_or_above(caplog: LogCaptureFixture, level: int) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.levelno >= level]
