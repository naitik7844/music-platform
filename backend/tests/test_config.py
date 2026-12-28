import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import DEFAULT_CORS_ORIGINS, Settings


def test_defaults_are_safe_for_local_development() -> None:
    settings = Settings(environment="test")

    assert settings.api_v1_prefix == "/api/v1"
    assert settings.cors_origins == DEFAULT_CORS_ORIGINS
    assert settings.is_production is False
    assert "postgresql+asyncpg://" in settings.database_url


def test_secret_values_are_not_exposed_by_repr() -> None:
    settings = Settings(environment="test", s3_secret_key=SecretStr("super-secret-value"))

    assert "super-secret-value" not in repr(settings)
    assert "super-secret-value" not in str(settings)
    assert settings.s3_secret_key.get_secret_value() == "super-secret-value"


@pytest.mark.parametrize("prefix", ["api/v1", "/api/v1/", ""])
def test_invalid_api_prefix_is_rejected(prefix: str) -> None:
    with pytest.raises(ValidationError):
        Settings(environment="test", api_v1_prefix=prefix)


def test_log_level_is_normalised_and_validated() -> None:
    assert Settings(environment="test", log_level="debug").log_level == "DEBUG"

    with pytest.raises(ValidationError):
        Settings(environment="test", log_level="verbose")
