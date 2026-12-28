import asyncio
from typing import Protocol
from urllib.parse import quote

import boto3
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.core.config import Settings


class StorageError(Exception):
    """Object storage refused a request or the object does not exist."""


class ObjectNotFound(StorageError):
    """The requested object key is not present in the bucket."""


class ObjectStorage(Protocol):
    """Storage boundary; services depend on this rather than on boto3 directly."""

    async def put_object(self, *, key: str, body: bytes, content_type: str) -> None: ...

    async def get_object(self, *, key: str) -> bytes: ...

    async def delete_object(self, *, key: str) -> None: ...

    async def presigned_get_url(self, *, key: str, expires_in: int = 300) -> str: ...


def _validate_expiry(expires_in: int) -> None:
    if expires_in <= 0 or expires_in > 3600:
        raise ValueError("Presigned URL lifetime must be between 1 and 3600 seconds")


class S3ObjectStorage:
    def __init__(self, client: BaseClient, bucket: str) -> None:
        self._client = client
        self._bucket = bucket

    async def put_object(self, *, key: str, body: bytes, content_type: str) -> None:
        try:
            await asyncio.to_thread(
                self._client.put_object,
                Bucket=self._bucket,
                Key=key,
                Body=body,
                ContentType=content_type,
            )
        except (BotoCoreError, ClientError, OSError) as exc:
            raise StorageError("Could not store object") from exc

    async def get_object(self, *, key: str) -> bytes:
        try:
            response = await asyncio.to_thread(
                self._client.get_object, Bucket=self._bucket, Key=key
            )
            body: bytes = await asyncio.to_thread(response["Body"].read)
            return body
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"NoSuchKey", "404", "NotFound"}:
                raise ObjectNotFound(key) from exc
            raise StorageError("Could not read object") from exc
        except (BotoCoreError, OSError) as exc:
            raise StorageError("Could not read object") from exc

    async def delete_object(self, *, key: str) -> None:
        try:
            await asyncio.to_thread(self._client.delete_object, Bucket=self._bucket, Key=key)
        except (BotoCoreError, ClientError, OSError) as exc:
            raise StorageError("Could not delete object") from exc

    async def presigned_get_url(self, *, key: str, expires_in: int = 300) -> str:
        _validate_expiry(expires_in)
        try:
            url: str = await asyncio.to_thread(
                self._client.generate_presigned_url,
                "get_object",
                Params={"Bucket": self._bucket, "Key": key},
                ExpiresIn=expires_in,
            )
            return url
        except (BotoCoreError, ClientError, OSError) as exc:
            raise StorageError("Could not sign object URL") from exc


class MemoryObjectStorage:
    """In-memory storage for tests and local pipeline experiments."""

    def __init__(self) -> None:
        self._objects: dict[str, tuple[bytes, str]] = {}
        self._lock = asyncio.Lock()

    async def put_object(self, *, key: str, body: bytes, content_type: str) -> None:
        async with self._lock:
            self._objects[key] = (bytes(body), content_type)

    async def get_object(self, *, key: str) -> bytes:
        async with self._lock:
            if key not in self._objects:
                raise ObjectNotFound(key)
            return self._objects[key][0]

    async def delete_object(self, *, key: str) -> None:
        async with self._lock:
            self._objects.pop(key, None)

    async def presigned_get_url(self, *, key: str, expires_in: int = 300) -> str:
        _validate_expiry(expires_in)
        return f"https://storage.invalid/{quote(key)}?expires_in={expires_in}"

    def keys(self) -> list[str]:
        return sorted(self._objects)

    def get_stored(self, key: str) -> tuple[bytes, str]:
        return self._objects[key]


def build_s3_client(settings: Settings) -> BaseClient:
    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
        region_name=settings.s3_region,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def ensure_bucket(settings: Settings) -> bool:
    """Create the media bucket if it is missing. Returns True when it was created.

    Intended for local MinIO and test setups; in managed environments the bucket is
    provisioned outside the application (see docs/development.md).
    """
    client = build_s3_client(settings)
    bucket = settings.s3_bucket_media
    try:
        client.head_bucket(Bucket=bucket)
        return False
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if code not in {"404", "NoSuchBucket", "NotFound"} and status != 404:
            raise
    kwargs: dict[str, object] = {"Bucket": bucket}
    if settings.s3_region and settings.s3_region != "us-east-1":
        kwargs["CreateBucketConfiguration"] = {"LocationConstraint": settings.s3_region}
    client.create_bucket(**kwargs)
    return True


def build_storage(settings: Settings) -> S3ObjectStorage:
    return S3ObjectStorage(client=build_s3_client(settings), bucket=settings.s3_bucket_media)
