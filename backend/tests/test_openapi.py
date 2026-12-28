"""The Phase 2 catalogue, media and curator endpoints are published in the OpenAPI schema."""

from __future__ import annotations

from fastapi.testclient import TestClient

PUBLIC_ENDPOINTS: dict[str, set[str]] = {
    "/api/v1/health": {"get"},
    "/api/v1/health/ready": {"get"},
    "/api/v1/tracks": {"get"},
    "/api/v1/tracks/{track_id}": {"get"},
    "/api/v1/tracks/{track_id}/download": {"get"},
    "/api/v1/artists": {"get"},
    "/api/v1/artists/{artist_id}": {"get"},
    "/api/v1/releases": {"get"},
    "/api/v1/releases/{release_id}": {"get"},
    "/api/v1/licences": {"get"},
    "/api/v1/licences/{licence_id}": {"get"},
    "/api/v1/media/tracks/{track_id}/hls/{file_path}": {"get"},
    "/api/v1/media/tracks/{track_id}/waveform.json": {"get"},
    "/api/v1/media/tracks/{track_id}/attribution.txt": {"get"},
}

CURATOR_ENDPOINTS: dict[str, set[str]] = {
    "/api/v1/curator/sources": {"get"},
    "/api/v1/curator/search": {"get"},
    "/api/v1/curator/imports": {"post"},
    "/api/v1/curator/tracks": {"get"},
    "/api/v1/curator/tracks/{track_id}": {"get"},
    "/api/v1/curator/tracks/{track_id}/approve": {"post"},
    "/api/v1/curator/tracks/{track_id}/reject": {"post"},
    "/api/v1/curator/tracks/{track_id}/unpublish": {"post"},
    "/api/v1/curator/tracks/{track_id}/retry": {"post"},
    "/api/v1/curator/jobs": {"get"},
    "/api/v1/curator/jobs/{job_id}": {"get"},
}


def _schema(client: TestClient) -> dict:
    response = client.get("/api/v1/openapi.json")
    assert response.status_code == 200, response.text
    data: dict = response.json()
    return data


def test_public_catalogue_and_media_paths_are_in_openapi(client: TestClient) -> None:
    paths = _schema(client)["paths"]

    for path, methods in PUBLIC_ENDPOINTS.items():
        assert path in paths, f"missing OpenAPI path {path}"
        for method in methods:
            assert method in paths[path], f"missing {method.upper()} {path}"
            operation = paths[path][method]
            assert operation.get("summary"), f"{method.upper()} {path} has no summary"
            assert "200" in operation["responses"], f"{method.upper()} {path} documents no 200"

    # Public endpoints do not declare bearer security.
    for path in PUBLIC_ENDPOINTS:
        assert "/api/v1/curator/" not in path
        for method in paths[path]:
            assert "security" not in paths[path][method], f"{method} {path}"

    # Documented error responses for the gate-sensitive public endpoints.
    assert "404" in paths["/api/v1/tracks/{track_id}"]["get"]["responses"]
    assert "403" in paths["/api/v1/tracks/{track_id}/download"]["get"]["responses"]
    assert "404" in paths["/api/v1/tracks/{track_id}/download"]["get"]["responses"]
    assert "302" in paths["/api/v1/media/tracks/{track_id}/hls/{file_path}"]["get"]["responses"]


def test_curator_paths_are_in_openapi_and_require_bearer_auth(client: TestClient) -> None:
    schema = _schema(client)
    paths = schema["paths"]

    for path, methods in CURATOR_ENDPOINTS.items():
        assert path in paths, f"missing OpenAPI path {path}"
        for method in methods:
            operation = paths[path][method]
            assert operation.get("summary"), f"{method.upper()} {path} has no summary"
            security = operation.get("security")
            assert security == [{"HTTPBearer": []}], f"{method.upper()} {path}: {security}"

    schemes = schema["components"]["securitySchemes"]
    assert schemes["HTTPBearer"]["type"] == "http"
    assert schemes["HTTPBearer"]["scheme"] == "bearer"


def test_openapi_schemas_expose_licence_evidence_and_attribution_fields(client: TestClient) -> None:
    schemas = _schema(client)["components"]["schemas"]

    summary = schemas["TrackSummary"]["properties"]
    for field in (
        "id",
        "title",
        "artist",
        "release",
        "licence",
        "attribution_text",
        "stream_url",
        "waveform_url",
        "download_url",
        "download_allowed",
    ):
        assert field in summary, field

    detail = schemas["TrackDetail"]["properties"]
    assert "provenance" in detail and "evidence" in detail
    assert "changes_notice" in detail and "download_notice" in detail
    provenance = schemas["TrackProvenance"]["properties"]
    for field in (
        "source",
        "source_name",
        "upstream_provider",
        "upstream_provider_name",
        "provider_record_id",
        "landing_url",
    ):
        assert field in provenance, field
    evidence = schemas["TrackEvidence"]["properties"]
    for field in (
        "decision",
        "gate_version",
        "licence_url",
        "attribution_text",
        "snapshot_sha256",
        "evidence_snapshot",
        "approved_by",
        "approved_at",
    ):
        assert field in evidence, field

    licence = schemas["LicenceDetail"]["properties"]
    for field in (
        "id",
        "name",
        "url",
        "spdx_id",
        "allows_streaming",
        "allows_download",
        "attribution_required",
        "share_alike",
    ):
        assert field in licence, field

    manifest = schemas["DownloadManifest"]["properties"]
    for field in (
        "track_id",
        "title",
        "artist",
        "licence",
        "attribution_text",
        "changes_notice",
        "source_url",
        "source_name",
        "attribution_notice",
        "audio",
        "attribution_file",
    ):
        assert field in manifest, field

    curator_detail = schemas["CuratorTrackDetail"]["properties"]
    for field in ("evidence", "media_assets", "jobs", "audit_events", "source_record"):
        assert field in curator_detail, field
    search_item = schemas["CuratorSearchItem"]["properties"]
    for field in ("provider_record_id", "importable", "reasons", "already_imported", "raw_sha256"):
        assert field in search_item, field

    # Gate-sensitive operations document their refusal responses.
    approve = _schema(client)["paths"]["/api/v1/curator/tracks/{track_id}/approve"]["post"]
    assert "409" in approve["responses"]
    imports = _schema(client)["paths"]["/api/v1/curator/imports"]["post"]
    assert "201" in imports["responses"]


def test_openapi_documents_exactly_the_phase_2_api(client: TestClient) -> None:
    """No Phase 2 operation is missing from the schema, and nothing unexpected is published."""
    paths = _schema(client)["paths"]
    documented = {
        (method.upper(), path) for path, operations in paths.items() for method in operations
    }
    expected = {
        (method.upper(), path)
        for table in (PUBLIC_ENDPOINTS, CURATOR_ENDPOINTS)
        for path, methods in table.items()
        for method in methods
    }
    assert documented == expected
    assert len(PUBLIC_ENDPOINTS) + len(CURATOR_ENDPOINTS) == len(paths)
