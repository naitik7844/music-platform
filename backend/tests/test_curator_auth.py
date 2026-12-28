from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.catalogue.sources import OPENVERSE
from app.core.config import Settings
from app.main import create_app


def make_client(token: str) -> Iterator[TestClient]:
    settings = Settings(
        environment="test",
        curator_api_token=SecretStr(token),
        # Nothing in these tests reaches Postgres or Redis; point them at an unused port.
        database_url="postgresql+asyncpg://nobody:nothing@127.0.0.1:9/unused",
        redis_url="redis://127.0.0.1:9/0",
    )
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        yield client


@pytest.fixture
def disabled_client() -> Iterator[TestClient]:
    yield from make_client("")


@pytest.fixture
def enabled_client() -> Iterator[TestClient]:
    yield from make_client("curator-secret")


def test_curator_api_is_disabled_when_no_token_is_configured(
    disabled_client: TestClient,
) -> None:
    response = disabled_client.get("/api/v1/curator/sources")

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "curator_disabled"
    assert body["status"] == 503

    # Even a caller presenting a token is refused while the desk is disabled.
    with_token = disabled_client.get(
        "/api/v1/curator/sources", headers={"Authorization": "Bearer anything"}
    )
    assert with_token.status_code == 503
    assert with_token.json()["code"] == "curator_disabled"


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong-token"},
        {"Authorization": "Bearer curator-secre"},
        {"Authorization": "Bearer "},
        {"Authorization": "Basic Y3VyYXRvcjpzZWNyZXQ="},
        {"Authorization": "bearer wrong-token"},
    ],
)
def test_curator_routes_require_the_exact_bearer_token(
    enabled_client: TestClient, headers: dict[str, str]
) -> None:
    response = enabled_client.get("/api/v1/curator/sources", headers=headers)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    body = response.json()
    assert body["code"] == "invalid_curator_token"
    assert body["status"] == 401


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/v1/curator/sources"),
        ("get", "/api/v1/curator/search?q=piano"),
        ("post", "/api/v1/curator/imports"),
        ("get", "/api/v1/curator/tracks"),
        ("get", "/api/v1/curator/tracks/00000000-0000-4000-8000-000000000000"),
        ("post", "/api/v1/curator/tracks/00000000-0000-4000-8000-000000000000/approve"),
        ("post", "/api/v1/curator/tracks/00000000-0000-4000-8000-000000000000/reject"),
        ("post", "/api/v1/curator/tracks/00000000-0000-4000-8000-000000000000/unpublish"),
        ("post", "/api/v1/curator/tracks/00000000-0000-4000-8000-000000000000/retry"),
        ("get", "/api/v1/curator/jobs"),
        ("get", "/api/v1/curator/jobs/00000000-0000-4000-8000-000000000000"),
    ],
)
def test_every_curator_route_is_protected(
    enabled_client: TestClient, method: str, path: str
) -> None:
    response = getattr(enabled_client, method)(path)

    assert response.status_code == 401
    assert response.json()["code"] == "invalid_curator_token"


def test_curator_sources_endpoint_returns_the_reviewed_policy(enabled_client: TestClient) -> None:
    response = enabled_client.get(
        "/api/v1/curator/sources", headers={"Authorization": "Bearer curator-secret"}
    )

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["openverse"]
    source = body["items"][0]
    assert source["terms_url"] == OPENVERSE.terms_url
    assert (
        source["attribution_notice"]
        == "Made using Openverse. Not endorsed or certified by Openverse."
    )
    assert source["licence_search_codes"] == ["cc0", "pdm", "by", "by-sa"]
    assert source["approved_upstreams"] == ["wikimedia_audio"]
    assert source["requires_landing_review"] is True

    upstreams = {item["provider"]: item for item in body["upstreams"]}
    assert set(upstreams) == {"wikimedia_audio"}
    assert upstreams["wikimedia_audio"]["display_name"] == "Wikimedia Commons"
    assert upstreams["wikimedia_audio"]["landing_hosts"] == ["commons.wikimedia.org"]
    assert upstreams["wikimedia_audio"]["media_hosts"] == ["upload.wikimedia.org"]
    assert upstreams["wikimedia_audio"]["download_allowed"] is True
