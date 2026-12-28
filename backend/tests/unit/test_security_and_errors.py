"""Unit tests for JWT security, tenant isolation checks, and RFC 7807 error responses."""

import uuid

from fastapi.testclient import TestClient

from contract_ops.core.config import Settings
from contract_ops.core.security import create_access_token, decode_access_token
from contract_ops.main import create_app


def test_jwt_create_and_decode_roundtrip() -> None:
    """Verify issued JWT preserves tenant_id, actor_id, and role claims."""
    settings = Settings()
    tenant_id = uuid.uuid4()
    actor_id = uuid.uuid4()
    token = create_access_token(
        tenant_id=tenant_id, actor_id=actor_id, role="admin", settings=settings
    )
    ctx = decode_access_token(token, settings)
    assert ctx.tenant_id == tenant_id
    assert ctx.actor_id == actor_id
    assert ctx.role == "admin"


def test_missing_credentials_returns_rfc7807_401() -> None:
    """Verify unauthenticated requests return RFC 7807 401 Problem Details."""
    app = create_app()
    client = TestClient(app)
    response = client.get("/api/v1/matters")
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["status"] == 401
    assert body["type"] == "https://contractops.local/errors/missing-credentials"
    assert "trace_id" in body


def test_invalid_tenant_header_returns_400() -> None:
    """Verify malformed X-Tenant-ID header returns 400 RFC 7807 payload."""
    app = create_app()
    client = TestClient(app)
    response = client.get("/api/v1/matters", headers={"X-Tenant-ID": "not-a-uuid"})
    assert response.status_code == 400
    assert response.json()["type"] == "https://contractops.local/errors/invalid-tenant-header"


def test_dev_token_endpoint_issues_bearer_jwt() -> None:
    """Verify /api/v1/auth/token issues a valid JWT in local mode."""
    app = create_app()
    client = TestClient(app)
    tenant_id = str(uuid.uuid4())
    response = client.post(
        "/api/v1/auth/token",
        json={"tenant_id": tenant_id, "role": "counsel"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["tenant_id"] == tenant_id
    assert data["token_type"] == "bearer"
    assert len(data["access_token"]) > 20
