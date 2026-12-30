"""Integration tests for LangGraph PostgresSaver interrupt/resume and PII vault."""

import uuid

from httpx import ASGITransport, AsyncClient

from contract_ops.ai.pii import PIITokenVault
from contract_ops.api.deps import get_task_dispatcher
from contract_ops.core.config import Settings
from contract_ops.db.blob import BlobStorageClient
from contract_ops.db.models import WorkflowJob
from contract_ops.db.mongo import MongoRepository
from contract_ops.db.session import get_async_session_factory
from contract_ops.main import create_app
from contract_ops.workers.tasks import (
    ingest_document,
    resume_legal_workflow,
    run_legal_workflow,
)


class _StubDispatcher:
    """In-test dispatcher avoiding race conditions when Docker worker is running."""

    def dispatch_ingestion(self, **_: object) -> str:
        return uuid.uuid4().hex

    def dispatch_workflow(self, **_: object) -> str:
        return uuid.uuid4().hex

    def dispatch_resume(self, **_: object) -> str:
        return uuid.uuid4().hex


async def test_langgraph_workflow_interrupt_and_resume(settings: Settings) -> None:
    """Verify ingestion -> LangGraph workflow -> PostgresSaver interrupt -> resume -> export."""
    app = create_app()
    app.dependency_overrides[get_task_dispatcher] = lambda: _StubDispatcher()
    tenant_id = uuid.uuid4()
    headers = {"X-Tenant-ID": str(tenant_id)}

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        matter_resp = await client.post(
            "/api/v1/matters",
            json={"title": "Vendor MSA", "client_name": "Globex"},
            headers=headers,
        )
        assert matter_resp.status_code == 201
        matter_id = matter_resp.json()["id"]

        pb_resp = await client.post(
            "/api/v1/playbooks",
            json={"name": "12-Month Cap", "rules": {"max_liability_cap_months": 12}},
            headers=headers,
        )
        playbook_id = pb_resp.json()["id"]

        contract_bytes = (
            b"1. CONTACT & NOTICES\n"
            b"Contact: Jane Smith (jane.smith@globex.example) IBAN DE89370400440532013000.\n"
            b"2. LIMITATION OF LIABILITY\n"
            b"Supplier liability under this Agreement shall be uncapped.\n"
        )
        up_resp = await client.post(
            f"/api/v1/matters/{matter_id}/documents",
            files={"file": ("globex_msa.txt", contract_bytes, "text/plain")},
            headers=headers,
        )
        document_id = up_resp.json()["document_id"]

        ingest_document.apply(
            kwargs={
                "tenant_id": str(tenant_id),
                "matter_id": matter_id,
                "document_id": document_id,
            }
        ).get(timeout=15)

        wf_resp = await client.post(
            f"/api/v1/documents/{document_id}/workflows",
            json={"workflow_type": "playbook_review", "playbook_id": playbook_id},
            headers=headers,
        )
        assert wf_resp.status_code == 202
        job_id = wf_resp.json()["job_id"]

    # Run LangGraph workflow -> pauses at human_approval_gate
    run_res = run_legal_workflow.apply(
        kwargs={
            "tenant_id": str(tenant_id),
            "job_id": job_id,
            "playbook_id": playbook_id,
        }
    ).get(timeout=20)
    assert run_res["status"] == "AWAITING_APPROVAL"

    # Verify PII vault persisted masked entities & Mongo traces captured non-zero redactions
    vault = PIITokenVault(settings.redis_url)
    mapping = vault.load_mapping(tenant_id=str(tenant_id), job_id=job_id)
    assert any(v == "Jane Smith" for v in mapping.values())
    assert any(v == "jane.smith@globex.example" for v in mapping.values())

    mongo = MongoRepository(settings.mongodb_uri, settings.mongodb_db)
    try:
        traces = mongo.list_agent_traces(tenant_id=str(tenant_id), workflow_job_id=job_id)
        assert any(t["pii_entities_redacted"] >= 3 for t in traces)
        rev = mongo.get_redline_revision(tenant_id=str(tenant_id), workflow_job_id=job_id)
        assert rev is not None
        assert len(rev["items"]) >= 1
        redline_ids = [item["redline_id"] for item in rev["items"]]
    finally:
        mongo.close()

    # Resume workflow from PostgresSaver checkpoint
    resume_res = resume_legal_workflow.apply(
        kwargs={
            "tenant_id": str(tenant_id),
            "job_id": job_id,
            "decision": "approve",
            "selected_redline_ids": redline_ids,
            "comment": "Approved standard 12-month liability cap.",
        }
    ).get(timeout=20)
    assert resume_res["status"] == "COMPLETED"
    assert resume_res["export_uri"]

    blob_client = BlobStorageClient(settings)
    assert blob_client.blob_exists(resume_res["export_uri"]) is True

    factory = get_async_session_factory(settings)
    async with factory() as session:
        job_row = await session.get(WorkflowJob, uuid.UUID(job_id))
        assert job_row is not None
        assert job_row.status == "COMPLETED"
        assert job_row.tokens_used > 0
