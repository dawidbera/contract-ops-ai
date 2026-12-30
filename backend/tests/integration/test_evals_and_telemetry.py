"""Evaluation tests verifying PII non-leakage, citation grounding, and tenant invariants."""

import uuid
from typing import Any
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient

from contract_ops.ai.llm_router import LLMRouter, WorkflowAnalysisOutput
from contract_ops.api.deps import get_task_dispatcher
from contract_ops.core.config import Settings
from contract_ops.main import create_app
from contract_ops.workers.tasks import ingest_document, run_legal_workflow


class _StubDispatcher:
    """In-test dispatcher keeping Celery execution in-process for LLM spy evals."""

    def dispatch_ingestion(self, **_: object) -> str:
        return uuid.uuid4().hex

    def dispatch_workflow(self, **_: object) -> str:
        return uuid.uuid4().hex

    def dispatch_resume(self, **_: object) -> str:
        return uuid.uuid4().hex


async def test_eval_pii_non_leakage_and_citation_grounding(settings: Settings) -> None:
    """Evaluate that raw PII never reaches LLMRouter and RAG citations stay strictly grounded."""
    app = create_app()
    app.dependency_overrides[get_task_dispatcher] = lambda: _StubDispatcher()
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    headers_a = {"X-Tenant-ID": str(tenant_a)}
    headers_b = {"X-Tenant-ID": str(tenant_b)}

    secret_email = "secret.counsel@clientcorp.example"
    secret_iban = "DE44500105175407324931"
    secret_person = "Alice Mercer"

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        matter_resp = await client.post(
            "/api/v1/matters",
            json={"title": "PII Non-Leakage Eval", "client_name": "ClientCorp"},
            headers=headers_a,
        )
        matter_id = matter_resp.json()["id"]

        contract = (
            f"1. PARTIES\n"
            f"Signer: {secret_person} ({secret_email}), IBAN {secret_iban}.\n"
            f"2. LIABILITY\n"
            f"Supplier liability shall be uncapped.\n"
        ).encode()
        up_resp = await client.post(
            f"/api/v1/matters/{matter_id}/documents",
            files={"file": ("eval_msa.txt", contract, "text/plain")},
            headers=headers_a,
        )
        doc_id = up_resp.json()["document_id"]

        ingest_document.apply(
            kwargs={"tenant_id": str(tenant_a), "matter_id": matter_id, "document_id": doc_id}
        ).get(timeout=15)

        wf_resp = await client.post(
            f"/api/v1/documents/{doc_id}/workflows",
            json={"workflow_type": "playbook_review"},
            headers=headers_a,
        )
        job_id = wf_resp.json()["job_id"]

        # Intercept clauses passed into LLMRouter.analyze_clauses to verify zero PII leakage
        captured_clauses: list[dict[str, Any]] = []
        original_analyze = LLMRouter.analyze_clauses

        def _spy_analyze(
            self: LLMRouter,
            *,
            workflow_type: str,
            anonymized_clauses: list[dict[str, Any]],
            playbook_rules: dict[str, Any],
            precedents: list[str],
            provider_override: str | None = None,
            target_language: str | None = None,
        ) -> WorkflowAnalysisOutput:
            captured_clauses.extend(anonymized_clauses)
            return original_analyze(
                self,
                workflow_type=workflow_type,
                anonymized_clauses=anonymized_clauses,
                playbook_rules=playbook_rules,
                precedents=precedents,
                provider_override=provider_override,
                target_language=target_language,
            )

        with patch.object(LLMRouter, "analyze_clauses", _spy_analyze):
            run_legal_workflow.apply(kwargs={"tenant_id": str(tenant_a), "job_id": job_id}).get(
                timeout=20
            )

        joined_prompt = " ".join(str(c.get("text", "")) for c in captured_clauses)
        assert secret_email not in joined_prompt
        assert secret_iban not in joined_prompt
        assert secret_person not in joined_prompt
        assert "<EMAIL_1>" in joined_prompt
        assert "<IBAN_1>" in joined_prompt
        assert "<PERSON_1>" in joined_prompt

        # Citation grounding check via RAG SSE
        rag_resp = await client.post(
            f"/api/v1/matters/{matter_id}/query",
            json={"query": "liability uncapped", "top_k": 3},
            headers=headers_a,
        )
        assert rag_resp.status_code == 200
        assert "event: citation" in rag_resp.text
        assert doc_id in rag_resp.text

        # Tenant isolation invariant check on workflow endpoints
        assert (
            await client.get(f"/api/v1/workflows/{job_id}", headers=headers_b)
        ).status_code == 403
        assert (
            await client.post(
                f"/api/v1/workflows/{job_id}/approve",
                json={"decision": "approve", "selected_redline_ids": []},
                headers=headers_b,
            )
        ).status_code == 403

        # Metrics endpoint reflects recorded PII redactions & LLM tokens
        metrics_resp = await client.get("/metrics")
        assert metrics_resp.status_code == 200
        assert "contractops_pii_redactions_total" in metrics_resp.text
        assert "contractops_llm_tokens_total" in metrics_resp.text
