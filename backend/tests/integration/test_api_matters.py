"""Integration tests for multi-tenant matters, playbooks, document upload, and RBAC/audit."""

import uuid

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from contract_ops.core.config import Settings
from contract_ops.db.blob import BlobStorageClient
from contract_ops.db.models import AuditLog, Document
from contract_ops.db.session import get_async_session_factory
from contract_ops.main import create_app


async def test_matters_playbooks_upload_and_cross_tenant_403(settings: Settings) -> None:
    """Verify end-to-end matter creation, upload to Azurite/RabbitMQ, and cross-tenant 403."""
    app = create_app()
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Obtain JWT for tenant A
        tok_resp = await client.post(
            "/api/v1/auth/token",
            json={"tenant_id": str(tenant_a), "role": "counsel"},
        )
        assert tok_resp.status_code == 200
        headers_a = {"Authorization": f"Bearer {tok_resp.json()['access_token']}"}
        headers_b = {"X-Tenant-ID": str(tenant_b)}

        # Mismatched JWT + X-Tenant-ID header -> 403
        mismatch_resp = await client.get(
            "/api/v1/matters",
            headers={**headers_a, "X-Tenant-ID": str(tenant_b)},
        )
        assert mismatch_resp.status_code == 403
        assert (
            mismatch_resp.json()["type"]
            == "https://contractops.local/errors/tenant-isolation-violation"
        )

        # Create matter under tenant A
        create_resp = await client.post(
            "/api/v1/matters",
            json={"title": "Enterprise MSA 2026", "client_name": "Acme Corp"},
            headers=headers_a,
        )
        assert create_resp.status_code == 201
        matter_id = create_resp.json()["id"]

        # List matters under tenant A vs tenant B
        list_a = await client.get("/api/v1/matters", headers=headers_a)
        assert list_a.status_code == 200
        assert any(m["id"] == matter_id for m in list_a.json()["items"])

        list_b = await client.get("/api/v1/matters", headers=headers_b)
        assert list_b.status_code == 200
        assert all(m["id"] != matter_id for m in list_b.json()["items"])

        # Cross-tenant GET matter -> 403 + AuditLog
        cross_resp = await client.get(f"/api/v1/matters/{matter_id}", headers=headers_b)
        assert cross_resp.status_code == 403
        assert cross_resp.json()["status"] == 403

        # Create playbook
        pb_resp = await client.post(
            "/api/v1/playbooks",
            json={
                "name": "Standard SaaS MSA Playbook",
                "rules": {"max_liability_cap_months": 12, "require_dpa": True},
            },
            headers=headers_a,
        )
        assert pb_resp.status_code == 201
        pb_list = await client.get("/api/v1/playbooks", headers=headers_a)
        assert pb_list.status_code == 200
        assert pb_list.json()["total"] >= 1

        # Upload unsupported extension -> 400 RFC 7807
        bad_upload = await client.post(
            f"/api/v1/matters/{matter_id}/documents",
            files={"file": ("malware.exe", b"MZ...", "application/octet-stream")},
            headers=headers_a,
        )
        assert bad_upload.status_code == 400

        # Upload valid TXT contract -> 202 QUEUED, stored in Azurite, dispatched to RabbitMQ
        sample_contract = (
            b"1. CONFIDENTIALITY\nReceiving Party shall protect Confidential Information.\n"
            b"2. LIMITATION OF LIABILITY\nLiability shall be uncapped.\n"
        )
        up_resp = await client.post(
            f"/api/v1/matters/{matter_id}/documents",
            files={"file": ("msa.txt", sample_contract, "text/plain")},
            headers=headers_a,
        )
        assert up_resp.status_code == 202
        up_data = up_resp.json()
        assert up_data["status"] == "QUEUED"
        assert up_data["task_id"]
        doc_id = up_data["document_id"]

        # Verify document metadata endpoint and cross-tenant isolation
        doc_resp = await client.get(f"/api/v1/documents/{doc_id}", headers=headers_a)
        assert doc_resp.status_code == 200
        assert doc_resp.json()["filename"] == "msa.txt"

        doc_cross = await client.get(f"/api/v1/documents/{doc_id}", headers=headers_b)
        assert doc_cross.status_code == 403

    # Verify Azurite blob & PostgreSQL audit log
    blob_client = BlobStorageClient(settings)
    assert blob_client.blob_exists(up_data["blob_uri"]) is True

    factory = get_async_session_factory(settings)
    async with factory() as session:
        doc_row = await session.get(Document, uuid.UUID(doc_id))
        assert doc_row is not None
        audits = (
            (
                await session.execute(
                    select(AuditLog).where(
                        AuditLog.tenant_id == tenant_b,
                        AuditLog.action == "auth.cross_tenant_denied",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(audits) >= 1
