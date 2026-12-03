"""One shared S3 client of the service.

Every feature that writes objects shares this client and its connection
settings ``OBJECT_STORE_S3_ENDPOINT``, ``OBJECT_STORE_S3_ACCESS_KEY`` and
``OBJECT_STORE_S3_SECRET_KEY``. No other module of the service creates an
S3 client. Blocking boto3 calls run in a thread through ``asyncio.to_thread``
so the worker loop never stalls. An empty key reaches boto3 as ``None``, so
it takes the role-based credential chain, and the settings refuse to load
while an AWS key variable sits in the environment boto3 would read it from.

Presigned links are signed by a second client built with
``OBJECT_STORE_S3_PUBLIC_ENDPOINT`` and signature version 4, because the
signature covers the host the owner's browser reaches. That client only signs
and never makes a network call.

The readiness check builds its own client with the same connection settings,
the readiness timeout and one attempt per call.
"""

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

from src.config.config import settings

logger = logging.getLogger(__name__)

SIGNATURE_VERSION = "s3v4"
_PREFIX_DELIMITER = "/"
_BUCKET_ALREADY_THERE = ("BucketAlreadyOwnedByYou", "BucketAlreadyExists")


def build_client(config: Config | None = None) -> "S3Client":
    return boto3.client(
        "s3",
        endpoint_url=settings.OBJECT_STORE_S3_ENDPOINT,
        aws_access_key_id=settings.OBJECT_STORE_S3_ACCESS_KEY.get_secret_value() or None,
        aws_secret_access_key=settings.OBJECT_STORE_S3_SECRET_KEY.get_secret_value() or None,
        config=config,
    )


def build_probe_client() -> "S3Client":
    timeout = settings.READINESS_PROBE_TIMEOUT_SECONDS
    return build_client(
        Config(connect_timeout=timeout, read_timeout=timeout, retries={"total_max_attempts": 1})
    )


def build_signing_client() -> "S3Client":
    return boto3.client(
        "s3",
        endpoint_url=settings.OBJECT_STORE_S3_PUBLIC_ENDPOINT or None,
        aws_access_key_id=settings.OBJECT_STORE_S3_ACCESS_KEY.get_secret_value() or None,
        aws_secret_access_key=settings.OBJECT_STORE_S3_SECRET_KEY.get_secret_value() or None,
        config=Config(signature_version=SIGNATURE_VERSION),
    )


class ObjectStore:
    """Thin async wrapper over one S3-compatible bucket namespace."""

    def __init__(self, client: "S3Client | None" = None, signing_client: "S3Client | None" = None) -> None:
        self._client = client if client is not None else build_client()
        self._signing_client = signing_client

    async def upload_file(self, path: str, bucket: str, key: str, content_type: str | None = None) -> None:
        """Upload a local file, using multipart for large files (boto3 default)."""
        if content_type is None:
            await asyncio.to_thread(self._client.upload_file, path, bucket, key)
            return
        await asyncio.to_thread(
            self._client.upload_file, path, bucket, key, ExtraArgs={"ContentType": content_type}
        )

    async def put_json(self, bucket: str, key: str, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        await asyncio.to_thread(self._client.put_object, Bucket=bucket, Key=key, Body=body)

    async def put_text(self, bucket: str, key: str, text: str) -> None:
        await asyncio.to_thread(self._client.put_object, Bucket=bucket, Key=key, Body=text.encode("utf-8"))

    async def put_bytes(self, bucket: str, key: str, body: bytes) -> None:
        await asyncio.to_thread(self._client.put_object, Bucket=bucket, Key=key, Body=body)

    async def get_text(self, bucket: str, key: str) -> str | None:
        try:
            response = await asyncio.to_thread(self._client.get_object, Bucket=bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return None
            raise
        raw: bytes = await asyncio.to_thread(response["Body"].read)
        return raw.decode("utf-8")

    async def get_json(self, bucket: str, key: str) -> dict[str, Any]:
        response = await asyncio.to_thread(self._client.get_object, Bucket=bucket, Key=key)
        raw: bytes = await asyncio.to_thread(response["Body"].read)
        loaded: dict[str, Any] = json.loads(raw.decode("utf-8"))
        return loaded

    async def head(self, bucket: str, key: str) -> bool:
        try:
            await asyncio.to_thread(self._client.head_object, Bucket=bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return False
            raise
        return True

    async def delete(self, bucket: str, key: str) -> None:
        await asyncio.to_thread(self._client.delete_object, Bucket=bucket, Key=key)

    async def copy_inside_bucket(self, bucket: str, source_key: str, dest_key: str) -> None:
        """Server-side copy of one object, so bytes never pass the service."""
        await asyncio.to_thread(
            self._client.copy_object,
            Bucket=bucket,
            Key=dest_key,
            CopySource={"Bucket": bucket, "Key": source_key},
        )

    async def copy_onto_itself(self, bucket: str, key: str, content_type: str) -> None:
        """Server-side copy of one object onto itself, which rewrites its write time and keeps its bytes."""
        await asyncio.to_thread(
            self._client.copy_object,
            Bucket=bucket,
            Key=key,
            CopySource={"Bucket": bucket, "Key": key},
            MetadataDirective="REPLACE",
            ContentType=content_type,
        )

    async def copy_between_buckets(
        self, source_bucket: str, source_key: str, dest_bucket: str, dest_key: str
    ) -> None:
        """Server-side copy of one object into another bucket, so bytes never pass the service."""
        await asyncio.to_thread(
            self._client.copy_object,
            Bucket=dest_bucket,
            Key=dest_key,
            CopySource={"Bucket": source_bucket, "Key": source_key},
        )

    async def list_common_prefixes(self, bucket: str, prefix: str) -> list[str]:
        """Every common prefix one level under *prefix*, over all pages of the listing."""
        prefixes: list[str] = []
        kwargs: dict[str, Any] = {"Bucket": bucket, "Prefix": prefix, "Delimiter": _PREFIX_DELIMITER}
        while True:
            response = await asyncio.to_thread(self._client.list_objects_v2, **kwargs)
            prefixes.extend(item["Prefix"] for item in response.get("CommonPrefixes", []))
            token = response.get("NextContinuationToken")
            if not token:
                return prefixes
            kwargs["ContinuationToken"] = token

    async def list_prefix(
        self, bucket: str, prefix: str, continuation: str | None = None
    ) -> tuple[list[str], str | None]:
        kwargs: dict[str, Any] = {"Bucket": bucket, "Prefix": prefix}
        if continuation is not None:
            kwargs["ContinuationToken"] = continuation
        response = await asyncio.to_thread(self._client.list_objects_v2, **kwargs)
        keys = [item["Key"] for item in response.get("Contents", [])]
        token = response.get("NextContinuationToken")
        return keys, token

    async def head_bucket(self, bucket: str) -> None:
        await asyncio.to_thread(self._client.head_bucket, Bucket=bucket)

    async def ensure_bucket(self, bucket: str) -> None:
        try:
            await asyncio.to_thread(self._client.head_bucket, Bucket=bucket)
        except ClientError as exc:
            error = exc.response.get("Error", {})
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if error.get("Code") not in ("404", "NoSuchBucket", "NotFound") and status != 404:
                raise
            try:
                await asyncio.to_thread(self._client.create_bucket, Bucket=bucket)
            except ClientError as creating:
                if creating.response.get("Error", {}).get("Code") not in _BUCKET_ALREADY_THERE:
                    raise
                logger.info("object store: bucket %s was created by another instance first", bucket)
                return
            logger.info("object store: created bucket %s", bucket)

    async def set_expiry(self, bucket: str, prefix: str, days: int, rule_id: str) -> None:
        """Expire every object under *prefix* *days* after it was written, through a bucket lifecycle rule.

        The rule is merged into the bucket's lifecycle configuration by *rule_id*, so
        every other rule and bucket setting stays as it was.

        Raises:
            ClientError: when the store refuses to read or write the configuration.
        """
        current = await self._lifecycle_configuration(bucket)
        rules: list[Any] = [rule for rule in current.get("Rules", []) if rule.get("ID") != rule_id]
        rules.append(
            {
                "ID": rule_id,
                "Status": "Enabled",
                "Filter": {"Prefix": prefix},
                "Expiration": {"Days": days},
            }
        )
        kwargs: dict[str, Any] = {"Bucket": bucket, "LifecycleConfiguration": {"Rules": rules}}
        if "TransitionDefaultMinimumObjectSize" in current:
            kwargs["TransitionDefaultMinimumObjectSize"] = current["TransitionDefaultMinimumObjectSize"]
        await asyncio.to_thread(self._client.put_bucket_lifecycle_configuration, **kwargs)

    async def _lifecycle_configuration(self, bucket: str) -> dict[str, Any]:
        try:
            response = await asyncio.to_thread(self._client.get_bucket_lifecycle_configuration, Bucket=bucket)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "NoSuchLifecycleConfiguration":
                return {}
            raise
        return dict(response)

    def presign_get(
        self,
        bucket: str,
        key: str,
        expires_seconds: int,
        *,
        content_disposition: str | None = None,
        content_type: str | None = None,
    ) -> str:
        """Sign a GET of *key* for the public endpoint, without any network call."""
        if self._signing_client is None:
            self._signing_client = build_signing_client()
        params: dict[str, Any] = {"Bucket": bucket, "Key": key}
        if content_disposition is not None:
            params["ResponseContentDisposition"] = content_disposition
        if content_type is not None:
            params["ResponseContentType"] = content_type
        url: str = self._signing_client.generate_presigned_url(
            "get_object", Params=params, ExpiresIn=expires_seconds
        )
        return url
