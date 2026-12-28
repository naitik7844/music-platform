from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core.config import Settings
from app.core.errors import AppError
from app.main import create_app


class EchoPayload(BaseModel):
    name: str


@pytest.fixture
def error_client() -> Iterator[TestClient]:
    app = create_app(Settings(environment="test"))

    @app.get("/api/v1/test/app-error")
    async def app_error_route() -> None:
        raise AppError(
            status_code=409,
            code="already_exists",
            title="Conflict",
            detail="A release with that title already exists.",
        )

    @app.get("/api/v1/test/unexpected")
    async def unexpected_route() -> None:
        raise RuntimeError("database password leaked here")

    @app.post("/api/v1/test/echo")
    async def echo_route(payload: EchoPayload) -> dict[str, str]:
        return {"name": payload.name}

    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def test_unknown_route_returns_problem_json(error_client: TestClient) -> None:
    response = error_client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "not_found"
    assert body["status"] == 404
    assert body["request_id"] == response.headers["X-Request-ID"]


def test_validation_errors_list_fields(error_client: TestClient) -> None:
    response = error_client.post("/api/v1/test/echo", json={})

    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "validation_error"
    assert body["title"] == "Validation failed"
    assert body["field_errors"] == [
        {"field": "name", "message": "Field required", "code": "missing"},
    ]


def test_app_error_maps_to_problem_response(error_client: TestClient) -> None:
    response = error_client.get("/api/v1/test/app-error")

    assert response.status_code == 409
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "already_exists"
    assert body["title"] == "Conflict"
    assert body["detail"] == "A release with that title already exists."
    assert body["request_id"] == response.headers["X-Request-ID"]


def test_unexpected_errors_do_not_leak_internal_details(error_client: TestClient) -> None:
    response = error_client.get("/api/v1/test/unexpected", headers={"X-Request-ID": "trace-me"})

    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.headers["X-Request-ID"] == "trace-me"
    body = response.json()
    assert body["code"] == "internal_error"
    assert body["detail"] == "An unexpected error occurred."
    assert "password" not in response.text.lower()
    assert body["request_id"] == "trace-me"
