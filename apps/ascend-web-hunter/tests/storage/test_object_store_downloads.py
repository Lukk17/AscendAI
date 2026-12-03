import secrets
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import boto3
import pytest
from botocore.stub import Stubber
from pydantic import SecretStr

from src.config.config import settings
from src.crawl.result_store import RESULT_EXPIRY_RULE_ID
from src.storage.object_store import ObjectStore, build_signing_client

_DOWNLOAD_RULE = "ascend-web-hunter-download-expiry"


def _client() -> Any:
    return boto3.client(
        "s3",
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key=secrets.token_hex(8),
    )


@pytest.fixture(autouse=True)
def store_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "OBJECT_STORE_S3_ACCESS_KEY", SecretStr("test"))
    monkeypatch.setattr(settings, "OBJECT_STORE_S3_SECRET_KEY", SecretStr(secrets.token_hex(8)))


def _store() -> tuple[ObjectStore, Stubber]:
    client = _client()
    stubber = Stubber(client)
    stubber.activate()

    return ObjectStore(client), stubber


async def test_a_self_copy_rewrites_the_object_with_its_content_type() -> None:
    # given
    store, stubber = _store()
    stubber.add_response(
        "copy_object",
        {},
        {
            "Bucket": "downloads",
            "Key": "tenant/default/downloads/a/content",
            "CopySource": {"Bucket": "downloads", "Key": "tenant/default/downloads/a/content"},
            "MetadataDirective": "REPLACE",
            "ContentType": "application/pdf",
        },
    )

    # when
    await store.copy_onto_itself("downloads", "tenant/default/downloads/a/content", "application/pdf")

    # then
    stubber.assert_no_pending_responses()


async def test_a_copy_between_buckets_names_the_source_and_the_destination() -> None:
    # given
    store, stubber = _store()
    stubber.add_response(
        "copy_object",
        {},
        {
            "Bucket": "files",
            "Key": "tenant/default/files/a/content",
            "CopySource": {"Bucket": "downloads", "Key": "tenant/default/downloads/a/content"},
        },
    )

    # when
    await store.copy_between_buckets(
        "downloads", "tenant/default/downloads/a/content", "files", "tenant/default/files/a/content"
    )

    # then
    stubber.assert_no_pending_responses()


async def test_common_prefixes_are_listed_over_every_page() -> None:
    # given
    store, stubber = _store()
    stubber.add_response(
        "list_objects_v2",
        {
            "CommonPrefixes": [{"Prefix": "tenant/acme/"}],
            "NextContinuationToken": "next",
            "IsTruncated": True,
        },
        {"Bucket": "downloads", "Prefix": "tenant/", "Delimiter": "/"},
    )
    stubber.add_response(
        "list_objects_v2",
        {"CommonPrefixes": [{"Prefix": "tenant/default/"}]},
        {"Bucket": "downloads", "Prefix": "tenant/", "Delimiter": "/", "ContinuationToken": "next"},
    )

    # when
    prefixes = await store.list_common_prefixes("downloads", "tenant/")

    # then
    assert prefixes == ["tenant/acme/", "tenant/default/"]


async def test_an_upload_with_a_content_type_sets_it(tmp_path: Path) -> None:
    # given
    calls: list[dict[str, Any]] = []

    class _Recorder:
        def upload_file(self, path: str, bucket: str, key: str, **kwargs: Any) -> None:
            calls.append({"path": path, "bucket": bucket, "key": key, **kwargs})

    recorder: Any = _Recorder()
    store = ObjectStore(recorder)

    # when
    await store.upload_file(str(tmp_path / "a"), "downloads", "k", content_type="application/pdf")
    await store.upload_file(str(tmp_path / "b"), "crawls", "k2")

    # then
    assert calls == [
        {
            "path": str(tmp_path / "a"),
            "bucket": "downloads",
            "key": "k",
            "ExtraArgs": {"ContentType": "application/pdf"},
        },
        {"path": str(tmp_path / "b"), "bucket": "crawls", "key": "k2"},
    ]


def test_a_signed_link_is_a_version_4_link_for_the_public_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(settings, "OBJECT_STORE_S3_ENDPOINT", "http://host.docker.internal:4566")
    monkeypatch.setattr(settings, "OBJECT_STORE_S3_PUBLIC_ENDPOINT", "http://files.public.test:4566")
    store = ObjectStore(_client())

    # when
    url = store.presign_get(
        "downloads",
        "tenant/default/downloads/a/content",
        900,
        content_disposition="attachment; filename*=UTF-8''LM317%20%C5%BC.pdf",
        content_type="application/pdf",
    )

    # then
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    assert parts.netloc == "files.public.test:4566"
    assert parts.path == "/downloads/tenant/default/downloads/a/content"
    assert query["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"]
    assert query["X-Amz-Expires"] == ["900"]
    assert query["response-content-disposition"] == ["attachment; filename*=UTF-8''LM317%20%C5%BC.pdf"]
    assert query["response-content-type"] == ["application/pdf"]


def test_the_signing_client_makes_no_network_call(monkeypatch: pytest.MonkeyPatch) -> None:
    # given
    monkeypatch.setattr(settings, "OBJECT_STORE_S3_PUBLIC_ENDPOINT", "http://files.public.test:4566")
    signing = build_signing_client()
    stubber = Stubber(signing)
    stubber.activate()
    store = ObjectStore(_client(), signing)

    # when
    url = store.presign_get("downloads", "k", 60)

    # then
    stubber.assert_no_pending_responses()
    assert url.startswith("http://files.public.test:4566/downloads/k?")


async def test_the_download_rule_and_the_crawl_rule_live_side_by_side() -> None:
    # given
    store, stubber = _store()
    crawl_rule = {
        "ID": RESULT_EXPIRY_RULE_ID,
        "Status": "Enabled",
        "Filter": {"Prefix": "tenant/"},
        "Expiration": {"Days": 7},
    }
    download_rule = {
        "ID": _DOWNLOAD_RULE,
        "Status": "Enabled",
        "Filter": {"Prefix": "tenant/"},
        "Expiration": {"Days": 2},
    }
    for _ in range(2):
        stubber.add_response("get_bucket_lifecycle_configuration", {"Rules": [crawl_rule]}, {"Bucket": "b"})
        stubber.add_response(
            "put_bucket_lifecycle_configuration",
            {},
            {"Bucket": "b", "LifecycleConfiguration": {"Rules": [crawl_rule, download_rule]}},
        )

    # when
    await store.set_expiry("b", "tenant/", 2, _DOWNLOAD_RULE)
    await store.set_expiry("b", "tenant/", 2, _DOWNLOAD_RULE)

    # then
    stubber.assert_no_pending_responses()
