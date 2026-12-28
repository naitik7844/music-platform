import asyncio
from functools import lru_cache
from typing import Protocol

import boto3
from botocore.client import BaseClient
from botocore.config import Config

from app.core.config import get_settings


class ObjectStorage(Protocol):
    """Storage boundary; services depend on this rather than on boto3 directly."""

    async def put_object(self, *, key: str, body: bytes, content_type: str) -> None: ...

    async def delete_object(self, *, key: str) -> None: ...

    async def presigned_get_url(self, *, key: str, expires_in: int = 300) -> str: ...


class S3ObjectStorage:
    def __init__(self, client: BaseClient, bucket: str) -> None:
        self._client = client
        self._bucket = bucket

    async def put_object(self, *, key: str, body: bytes, content_type: str) -> None:
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self._bucket,
            Key=key,
            Body=body,
            ContentType=content_type,
        )

    async def delete_object(self, *, key: str) -> None:
        await asyncio.to_thread(self._client.delete_object, Bucket=self._bucket, Key=key)

    async def presigned_get_url(self, *, key: str, expires_in: int = 300) -> str:
        if expires_in <= 0 or expires_in > 3600:
            raise ValueError("Presigned URL lifetime must be between 1 and 3600 seconds")

        return await asyncio.to_thread(
            self._client.generate_presigned_url,
            "get_object",
            Params={"Bucket": self._bucket, "Key": key},
            ExpiresIn=expires_in,
        )


@lru_cache
def get_storage() -> ObjectStorage:
    settings = get_settings()
    client = boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
        region_name=settings.s3_region,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )
    return S3ObjectStorage(client=client, bucket=settings.s3_bucket_media)
