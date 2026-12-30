"""Integration tests for WebSocket hub, SSE hybrid RAG streaming, and workflow approval."""

import json
import uuid

from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from starlette.websockets import WebSocketDisconnect

from contract_ops.api.deps import get_task_dispatcher
from contract_ops.core.config import Settings
from contract_ops.main import create_app
from contract_ops.workers.events import publish_matter_event
from contract_ops.workers.tasks import ingest_document, run_legal_workflow


class _StubDispatcher:
    """In-test dispatcher preventing external worker races during deterministic SSE/HITL tests."""

    def dispatch_ingestion(self, **_: object) -> str:
        return uuid.uuid4().hex

    def dispatch_workflow(self, **_: object) -> str:
        return uuid.uuid4().hex

    def dispatch_resume(self, **_: object) -> str:
        return uuid.uuid4().hex


async def test_hybrid_rag_sse_and_approve_endpoint(settings: Settings) -> None:
    """Verify hybrid RAG SSE stream (`citation`, `token`, `done`) and POST /approve."""
    app = create_app()
    app.dependency_overrides[get_task_dispatcher] = lambda: _StubDispatcher()
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    headers_a = {"X-Tenant-ID": str(tenant_a)}
    headers_b = {"X-Tenant-ID": str(tenant_b)}

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        matter_resp = await client.post(
            "/api/v1/matters",
            json={"title": "SaaS Agreement", "client_name": "Initech"},
            headers=headers_a,
        )
        matter_id = matter_resp.json()["id"]

        contract = (
            b"1. LIABILITY CAP\n"
            b"Aggregate liability shall be uncapped unless modified by Schedule A.\n"
            b"2. TERMINATION\n"
            b"Either party may terminate for material breach with thirty days written notice.\n"
        )
        up_resp = await client.post(
            f"/api/v1/matters/{matter_id}/documents",
            files={"file": ("initech.txt", contract, "text/plain")},
            headers=headers_a,
        )
        doc_id = up_resp.json()["document_id"]

        ingest_document.apply(
            kwargs={"tenant_id": str(tenant_a), "matter_id": matter_id, "document_id": doc_id}
        ).get(timeout=15)

        # Hybrid RAG SSE query
        rag_resp = await client.post(
            f"/api/v1/matters/{matter_id}/query",
            json={"query": "What is the termination notice period?", "top_k": 3},
            headers=headers_a,
        )
        assert rag_resp.status_code == 200
        assert rag_resp.headers["content-type"].startswith("text/event-stream")
        raw_sse = rag_resp.text
        assert "event: citation" in raw_sse
        assert "event: token" in raw_sse
        assert "event: done" in raw_sse
        assert "thirty days" in raw_sse

        # Cross-tenant RAG blocked with 403
        cross_rag = await client.post(
            f"/api/v1/matters/{matter_id}/query",
            json={"query": "termination", "top_k": 2},
            headers=headers_b,
        )
        assert cross_rag.status_code == 403

        # Start workflow -> run to interrupt -> call /approve endpoint
        wf_resp = await client.post(
            f"/api/v1/documents/{doc_id}/workflows",
            json={"workflow_type": "playbook_review"},
            headers=headers_a,
        )
        job_id = wf_resp.json()["job_id"]
        run_legal_workflow.apply(kwargs={"tenant_id": str(tenant_a), "job_id": job_id}).get(
            timeout=20
        )

        approve_resp = await client.post(
            f"/api/v1/workflows/{job_id}/approve",
            json={"decision": "approve", "selected_redline_ids": ["rl-1"], "comment": "LGTM"},
            headers=headers_a,
        )
        assert approve_resp.status_code == 202
        assert approve_resp.json()["status"] == "RESUMING"

        # Second approve call while RESUMING -> 409 Conflict
        conflict_resp = await client.post(
            f"/api/v1/workflows/{job_id}/approve",
            json={"decision": "approve", "selected_redline_ids": []},
            headers=headers_a,
        )
        assert conflict_resp.status_code == 409


def test_websocket_matter_progress_and_cross_tenant_rejection(settings: Settings) -> None:
    """Verify WS /ws/matters/{id} forwards Redis Pub/Sub events and blocks other tenants."""
    app = create_app()
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()

    with TestClient(app) as client:
        matter_resp = client.post(
            "/api/v1/matters",
            json={"title": "WS Test Matter", "client_name": "Wayne Enterprises"},
            headers={"X-Tenant-ID": str(tenant_a)},
        )
        assert matter_resp.status_code == 201
        matter_id = matter_resp.json()["id"]

        # Cross-tenant WS connection must fail closed
        try:
            with client.websocket_connect(
                f"/ws/matters/{matter_id}?tenant_id={tenant_b}"
            ) as ws_forbidden:
                ws_forbidden.receive_json()
                raise AssertionError("Cross-tenant WebSocket should have closed")
        except WebSocketDisconnect:
            pass

        # Authorized WS connection receives connected ack + Redis Pub/Sub event
        with client.websocket_connect(f"/ws/matters/{matter_id}?tenant_id={tenant_a}") as ws:
            ack = ws.receive_json()
            assert ack["event"] == "ws.connected"

            publish_matter_event(
                settings.redis_url,
                tenant_id=str(tenant_a),
                matter_id=matter_id,
                event="workflow.step.started",
                step="anonymize_pii",
                status="RUNNING",
                payload={"test": True},
            )
            forwarded = json.loads(json.dumps(ws.receive_json()))
            assert forwarded["event"] == "workflow.step.started"
            assert forwarded["step"] == "anonymize_pii"
