from fastapi.testclient import TestClient

from app import __version__
from app.core.config import Settings
from app.core.runtime import build_runtime
from app.main import create_app


def test_liveness_returns_service_metadata(client: TestClient) -> None:
    response = client.get("/api/v1/health", headers={"X-Request-ID": "test-request-123"})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "test-request-123"
    assert response.json() == {
        "status": "ok",
        "service": "music-platform-api",
        "environment": "test",
        "version": __version__,
    }


def test_root_points_to_docs_and_health(client: TestClient) -> None:
    response = client.get("/")

    assert response.status_code == 200
    assert response.json()["docs"] == "/docs"
    assert response.json()["health"] == "/api/v1/health"


def test_openapi_schema_is_available(client: TestClient) -> None:
    response = client.get("/api/v1/openapi.json")

    assert response.status_code == 200
    schema = response.json()
    assert "/api/v1/health" in schema["paths"]
    assert "/api/v1/health/ready" in schema["paths"]


def test_request_id_is_generated_when_missing_or_invalid(client: TestClient) -> None:
    missing = client.get("/api/v1/health")
    invalid = client.get("/api/v1/health", headers={"X-Request-ID": "not valid!"})

    assert len(missing.headers["X-Request-ID"]) == 32
    assert invalid.headers["X-Request-ID"] != "not valid!"
    assert len(invalid.headers["X-Request-ID"]) == 32


def test_cors_allows_known_client_origins(client: TestClient) -> None:
    response = client.options(
        "/api/v1/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert response.headers["access-control-allow-credentials"] == "true"


def test_cors_rejects_unknown_origins(client: TestClient) -> None:
    response = client.options(
        "/api/v1/health",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "GET",
        },
    )

    assert response.headers.get("access-control-allow-origin") is None


def test_readiness_reports_ready_when_dependencies_respond() -> None:
    async def ok() -> bool:
        return True

    runtime = build_runtime(Settings(environment="test"))
    runtime.check_database = ok  # type: ignore[method-assign]
    runtime.check_redis = ok  # type: ignore[method-assign]

    app = create_app(Settings(environment="test"), runtime=runtime)
    with TestClient(app) as test_client:
        response = test_client.get("/api/v1/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {"database": "ok", "redis": "ok"},
    }


def test_readiness_reports_unavailable_dependencies() -> None:
    async def ok() -> bool:
        return True

    async def down() -> bool:
        return False

    runtime = build_runtime(Settings(environment="test"))
    runtime.check_database = ok  # type: ignore[method-assign]
    runtime.check_redis = down  # type: ignore[method-assign]

    app = create_app(Settings(environment="test"), runtime=runtime)
    with TestClient(app) as test_client:
        response = test_client.get("/api/v1/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {"database": "ok", "redis": "unavailable"},
    }
