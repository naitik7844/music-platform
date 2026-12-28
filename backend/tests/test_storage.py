import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from app.core.config import Settings
from app.core.storage import (
    MemoryObjectStorage,
    ObjectNotFound,
    S3ObjectStorage,
    StorageError,
    build_s3_client,
    build_storage,
    ensure_bucket,
)


@pytest.mark.anyio
async def test_memory_storage_roundtrip() -> None:
    storage = MemoryObjectStorage()
    await storage.put_object(key="tracks/1/original.ogg", body=b"abc", content_type="audio/ogg")

    assert storage.keys() == ["tracks/1/original.ogg"]
    assert await storage.get_object(key="tracks/1/original.ogg") == b"abc"
    assert storage.get_stored("tracks/1/original.ogg") == (b"abc", "audio/ogg")

    url = await storage.presigned_get_url(key="tracks/1/original.ogg", expires_in=60)
    assert url.startswith("https://storage.invalid/tracks/1/original.ogg?")
    assert "expires_in=60" in url

    await storage.delete_object(key="tracks/1/original.ogg")
    assert storage.keys() == []
    with pytest.raises(ObjectNotFound):
        await storage.get_object(key="tracks/1/original.ogg")

    with pytest.raises(ValueError):
        await storage.presigned_get_url(key="x", expires_in=0)
    with pytest.raises(ValueError):
        await storage.presigned_get_url(key="x", expires_in=3601)


def s3_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "environment": "test",
        "s3_endpoint_url": None,
        "s3_access_key": "testing",
        "s3_secret_key": "testing",
        "s3_bucket_media": "music-platform-test-media",
        "s3_region": "us-east-1",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def test_blank_s3_endpoint_is_treated_as_none() -> None:
    settings = Settings(environment="test", s3_endpoint_url="  ")
    assert settings.s3_endpoint_url is None


@mock_aws
def test_ensure_bucket_creates_missing_bucket_once() -> None:
    settings = s3_settings()
    client = build_s3_client(settings)

    with pytest.raises(ClientError):
        client.head_bucket(Bucket=settings.s3_bucket_media)

    assert ensure_bucket(settings) is True
    assert ensure_bucket(settings) is False
    client.head_bucket(Bucket=settings.s3_bucket_media)


@mock_aws
def test_ensure_bucket_uses_location_constraint_for_other_regions() -> None:
    settings = s3_settings(s3_region="eu-west-1", s3_bucket_media="music-platform-eu-media")

    assert ensure_bucket(settings) is True
    response = build_s3_client(settings).get_bucket_location(Bucket=settings.s3_bucket_media)
    assert response["LocationConstraint"] == "eu-west-1"


@pytest.mark.anyio
async def test_s3_storage_roundtrip_and_presigning() -> None:
    with mock_aws():
        settings = s3_settings()
        ensure_bucket(settings)
        storage = build_storage(settings)
        assert isinstance(storage, S3ObjectStorage)

        await storage.put_object(
            key="tracks/1/original.ogg", body=b"audio-bytes", content_type="audio/ogg"
        )
        assert await storage.get_object(key="tracks/1/original.ogg") == b"audio-bytes"

        response = build_s3_client(settings).head_object(
            Bucket=settings.s3_bucket_media, Key="tracks/1/original.ogg"
        )
        assert response["ContentType"] == "audio/ogg"

        url = await storage.presigned_get_url(key="tracks/1/original.ogg", expires_in=120)
        assert "tracks/1/original.ogg" in url
        assert "X-Amz-Signature=" in url
        assert "X-Amz-Expires=120" in url

        await storage.delete_object(key="tracks/1/original.ogg")
        with pytest.raises(ObjectNotFound):
            await storage.get_object(key="tracks/1/original.ogg")

        with pytest.raises(ValueError):
            await storage.presigned_get_url(key="x", expires_in=5000)


@pytest.mark.anyio
async def test_s3_storage_reports_storage_errors_when_bucket_is_missing() -> None:
    with mock_aws():
        settings = s3_settings(s3_bucket_media="bucket-that-does-not-exist")
        storage = build_storage(settings)

        with pytest.raises(StorageError) as excinfo:
            await storage.put_object(key="a", body=b"b", content_type="text/plain")
        assert not isinstance(excinfo.value, ObjectNotFound)

        with pytest.raises(StorageError):
            await storage.get_object(key="a")

        with pytest.raises(StorageError):
            await storage.delete_object(key="a")
