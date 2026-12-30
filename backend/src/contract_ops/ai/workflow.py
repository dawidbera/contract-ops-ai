"""Stateful LangGraph legal workflow with PostgresSaver checkpointing and HITL."""

import time
import uuid
from decimal import Decimal
from typing import Any, TypedDict

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import select

from contract_ops.ai.embeddings import EmbeddingProvider
from contract_ops.ai.llm_router import LLMRouter
from contract_ops.ai.pii import PIIAnonymizer, PIITokenVault
from contract_ops.core.config import Settings
from contract_ops.core.telemetry import (
    LLM_COST_USD_TOTAL,
    LLM_TOKENS_TOTAL,
    PII_REDACTIONS_TOTAL,
)
from contract_ops.db.blob import BlobStorageClient
from contract_ops.db.models import ApprovalDecision, AuditLog, DocumentChunk, Playbook, WorkflowJob
from contract_ops.db.mongo import MongoRepository
from contract_ops.db.session import sync_session_scope
from contract_ops.workers.events import publish_matter_event


class LegalWorkflowState(TypedDict, total=False):
    """State persisted across LangGraph nodes and PostgreSQL checkpoints."""

    tenant_id: str
    matter_id: str
    document_id: str
    job_id: str
    workflow_type: str
    playbook_id: str | None
    target_language: str | None
    llm_provider: str | None
    playbook_rules: dict[str, Any]
    raw_clauses: list[dict[str, Any]]
    anonymized_clauses: list[dict[str, Any]]
    pii_redacted_count: int
    precedents: list[str]
    summary: str
    redlines: list[dict[str, Any]]
    requires_approval: bool
    approval_decision: dict[str, Any] | None
    export_uri: str | None
    tokens_used: int
    estimated_cost_usd: str


def _psycopg_conn_string(sync_database_url: str) -> str:
    """Convert SQLAlchemy `postgresql+psycopg://` URL into a raw libpq DSN."""
    return sync_database_url.replace("postgresql+psycopg://", "postgresql://", 1)


def _emit_step(
    settings: Settings,
    state: LegalWorkflowState,
    *,
    event: str,
    step: str,
    status: str,
    payload: dict[str, Any] | None = None,
) -> None:
    """Update WorkflowJob step in PostgreSQL and publish a Redis Pub/Sub progress event."""
    job_uuid = uuid.UUID(state["job_id"])
    with sync_session_scope(settings) as session:
        job = session.get(WorkflowJob, job_uuid)
        if job is not None:
            job.current_step = step
            job.status = status
    publish_matter_event(
        settings.redis_url,
        tenant_id=state["tenant_id"],
        matter_id=state["matter_id"],
        job_id=state["job_id"],
        document_id=state["document_id"],
        event=event,
        step=step,
        status=status,
        payload=payload,
    )


def build_legal_graph(settings: Settings, checkpointer: PostgresSaver) -> Any:
    """Compile the ContractOps AI LangGraph StateGraph with PostgreSQL checkpointing.

    Args:
        settings: Active runtime configuration.
        checkpointer: Initialized LangGraph `PostgresSaver` instance.

    Returns:
        CompiledStateGraph: Executable LangGraph workflow with HITL interrupt support.
    """

    def load_context(state: LegalWorkflowState) -> dict[str, Any]:
        """Load parsed MongoDB clauses and tenant playbook rules into graph state."""
        t0 = time.perf_counter()
        _emit_step(
            settings, state, event="workflow.step.started", step="load_context", status="RUNNING"
        )
        mongo = MongoRepository(settings.mongodb_uri, settings.mongodb_db)
        try:
            parsed = mongo.get_parsed_document(
                tenant_id=state["tenant_id"], document_id=state["document_id"]
            )
            clauses: list[dict[str, Any]] = []
            if parsed:
                for section in parsed.get("sections", []):
                    clauses.extend(section.get("clauses", []))

            rules: dict[str, Any] = {"max_liability_cap_months": 12}
            pb_id = state.get("playbook_id")
            if pb_id:
                with sync_session_scope(settings) as session:
                    pb = session.execute(
                        select(Playbook).where(
                            Playbook.id == uuid.UUID(pb_id),
                            Playbook.tenant_id == uuid.UUID(state["tenant_id"]),
                        )
                    ).scalar_one_or_none()
                    if pb is not None:
                        rules = dict(pb.rules)

            mongo.record_agent_trace(
                tenant_id=state["tenant_id"],
                workflow_job_id=state["job_id"],
                step_name="load_context",
                provider="internal",
                model="parser-ast",
                latency_ms=(time.perf_counter() - t0) * 1000,
                input_tokens=0,
                output_tokens=0,
            )
            return {"raw_clauses": clauses, "playbook_rules": rules}
        finally:
            mongo.close()

    def anonymize_pii(state: LegalWorkflowState) -> dict[str, Any]:
        """Mask PII across clauses and persist the reversible map in the Redis vault."""
        t0 = time.perf_counter()
        _emit_step(
            settings, state, event="workflow.step.started", step="anonymize_pii", status="RUNNING"
        )
        anonymizer = PIIAnonymizer()
        vault = PIITokenVault(settings.redis_url)
        mapping: dict[str, str] = {}
        anonymized: list[dict[str, Any]] = []
        redacted_total = 0

        for clause in state.get("raw_clauses", []):
            res = anonymizer.anonymize(str(clause.get("text", "")), existing_mapping=mapping)
            mapping = res.mapping
            redacted_total += res.total_redacted
            for category, count in res.entity_counts.items():
                if count > 0:
                    PII_REDACTIONS_TOTAL.labels(category=category).inc(count)
            anonymized.append({**clause, "text": res.anonymized_text})

        vault.save_mapping(tenant_id=state["tenant_id"], job_id=state["job_id"], mapping=mapping)
        mongo = MongoRepository(settings.mongodb_uri, settings.mongodb_db)
        try:
            mongo.record_agent_trace(
                tenant_id=state["tenant_id"],
                workflow_job_id=state["job_id"],
                step_name="anonymize_pii",
                provider="internal",
                model="pii-vault-v1",
                latency_ms=(time.perf_counter() - t0) * 1000,
                input_tokens=0,
                output_tokens=0,
                pii_entities_redacted=redacted_total,
            )
        finally:
            mongo.close()

        return {"anonymized_clauses": anonymized, "pii_redacted_count": redacted_total}

    def retrieve_precedents(state: LegalWorkflowState) -> dict[str, Any]:
        """Retrieve tenant-scoped precedent chunks from pgvector via cosine similarity."""
        t0 = time.perf_counter()
        _emit_step(
            settings,
            state,
            event="workflow.step.started",
            step="retrieve_precedents",
            status="RUNNING",
        )
        embedder = EmbeddingProvider(settings)
        query_text = (
            " ".join(str(c.get("heading", "")) for c in state.get("anonymized_clauses", [])[:3])
            or "limitation of liability indemnification confidentiality"
        )
        query_vec = embedder.embed_query(query_text)

        tenant_uuid = uuid.UUID(state["tenant_id"])
        precedents: list[str] = []
        with sync_session_scope(settings) as session:
            rows = session.execute(
                select(DocumentChunk.content)
                .where(DocumentChunk.tenant_id == tenant_uuid)
                .order_by(DocumentChunk.embedding.cosine_distance(query_vec))
                .limit(3)
            ).scalars()
            precedents = list(rows)

        mongo = MongoRepository(settings.mongodb_uri, settings.mongodb_db)
        try:
            mongo.record_agent_trace(
                tenant_id=state["tenant_id"],
                workflow_job_id=state["job_id"],
                step_name="retrieve_precedents",
                provider="pgvector",
                model="cosine-384",
                latency_ms=(time.perf_counter() - t0) * 1000,
                input_tokens=0,
                output_tokens=0,
            )
        finally:
            mongo.close()
        return {"precedents": precedents}

    def analyze_and_draft(state: LegalWorkflowState) -> dict[str, Any]:
        """Invoke LLMRouter on anonymized clauses and store redlines plus cost metrics."""
        t0 = time.perf_counter()
        _emit_step(
            settings,
            state,
            event="workflow.step.started",
            step="analyze_and_draft",
            status="RUNNING",
        )
        router = LLMRouter(settings)
        output = router.analyze_clauses(
            workflow_type=state.get("workflow_type", "playbook_review"),
            anonymized_clauses=state.get("anonymized_clauses", []),
            playbook_rules=state.get("playbook_rules", {}),
            precedents=state.get("precedents", []),
            provider_override=state.get("llm_provider"),
            target_language=state.get("target_language"),
        )
        redlines_dicts = [r.model_dump() for r in output.redlines]
        requires_approval = any(r.get("severity") in ("HIGH", "MEDIUM") for r in redlines_dicts)
        tokens_used = output.input_tokens + output.output_tokens
        LLM_TOKENS_TOTAL.labels(provider=output.provider, direction="input").inc(
            output.input_tokens
        )
        LLM_TOKENS_TOTAL.labels(provider=output.provider, direction="output").inc(
            output.output_tokens
        )
        LLM_COST_USD_TOTAL.labels(provider=output.provider).inc(float(output.estimated_cost_usd))

        mongo = MongoRepository(settings.mongodb_uri, settings.mongodb_db)
        try:
            mongo.save_redline_revision(
                tenant_id=state["tenant_id"],
                workflow_job_id=state["job_id"],
                document_id=state["document_id"],
                items=redlines_dicts,
            )
            mongo.record_agent_trace(
                tenant_id=state["tenant_id"],
                workflow_job_id=state["job_id"],
                step_name="analyze_and_draft",
                provider=output.provider,
                model=output.model,
                latency_ms=(time.perf_counter() - t0) * 1000,
                input_tokens=output.input_tokens,
                output_tokens=output.output_tokens,
            )
        finally:
            mongo.close()

        with sync_session_scope(settings) as session:
            job = session.get(WorkflowJob, uuid.UUID(state["job_id"]))
            if job is not None:
                job.tokens_used = tokens_used
                job.estimated_cost_usd = output.estimated_cost_usd

        return {
            "summary": output.summary,
            "redlines": redlines_dicts,
            "requires_approval": requires_approval,
            "tokens_used": tokens_used,
            "estimated_cost_usd": str(output.estimated_cost_usd),
        }

    def human_approval_gate(state: LegalWorkflowState) -> dict[str, Any]:
        """Pause graph execution via LangGraph interrupt when risky redlines exist."""
        if not state.get("requires_approval", False):
            return {"approval_decision": {"decision": "approve", "selected_redline_ids": []}}

        _emit_step(
            settings,
            state,
            event="workflow.awaiting_approval",
            step="human_approval_gate",
            status="AWAITING_APPROVAL",
            payload={"redline_count": len(state.get("redlines", []))},
        )
        # Persists graph state in PostgresSaver until /approve supplies Command(resume=...).
        decision_payload = interrupt(
            {
                "job_id": state["job_id"],
                "redlines": state.get("redlines", []),
            }
        )
        return {"approval_decision": dict(decision_payload)}

    def finalize_export(state: LegalWorkflowState) -> dict[str, Any]:
        """Deanonymize approved outputs, export report to Blob, and mark COMPLETED."""
        _emit_step(
            settings, state, event="workflow.step.started", step="finalize_export", status="RUNNING"
        )
        decision_info = state.get("approval_decision") or {"decision": "approve"}
        decision = str(decision_info.get("decision", "approve"))
        selected_ids = set(decision_info.get("selected_redline_ids") or [])

        vault = PIITokenVault(settings.redis_url)
        mapping = vault.load_mapping(tenant_id=state["tenant_id"], job_id=state["job_id"])

        updated_redlines: list[dict[str, Any]] = []
        for item in state.get("redlines", []):
            new_item = dict(item)
            rid = str(item.get("redline_id", ""))
            if decision == "approve" and (not selected_ids or rid in selected_ids):
                new_item["status"] = "APPROVED"
            else:
                new_item["status"] = "REJECTED"
            new_item["proposed_text"] = PIIAnonymizer.deanonymize(
                str(new_item.get("proposed_text", "")), mapping
            )
            new_item["original_text"] = PIIAnonymizer.deanonymize(
                str(new_item.get("original_text", "")), mapping
            )
            updated_redlines.append(new_item)

        summary_clean = PIIAnonymizer.deanonymize(state.get("summary", ""), mapping)

        mongo = MongoRepository(settings.mongodb_uri, settings.mongodb_db)
        try:
            mongo.save_redline_revision(
                tenant_id=state["tenant_id"],
                workflow_job_id=state["job_id"],
                document_id=state["document_id"],
                items=updated_redlines,
            )
        finally:
            mongo.close()

        export_lines = [
            f"# ContractOps AI Workflow Report ({state['job_id']})",
            "",
            f"Decision: {decision}",
            f"Summary: {summary_clean}",
            "",
            "## Redlines",
        ]
        for rl in updated_redlines:
            export_lines.append(
                f"- [{rl['status']}] ({rl['severity']}) Clause {rl['clause_ref']}: "
                f"{rl['proposed_text']}"
            )
        blob_client = BlobStorageClient(settings)
        export_path = (
            f"tenants/{state['tenant_id']}/matters/{state['matter_id']}/"
            f"exports/{state['job_id']}.md"
        )
        export_uri = blob_client.upload_bytes(
            export_path, "\n".join(export_lines).encode("utf-8"), "text/markdown"
        )

        with sync_session_scope(settings) as session:
            job = session.get(WorkflowJob, uuid.UUID(state["job_id"]))
            if job is not None:
                job.status = "COMPLETED"
                job.current_step = "completed"
                if state.get("estimated_cost_usd"):
                    job.estimated_cost_usd = Decimal(str(state["estimated_cost_usd"]))
            session.add(
                ApprovalDecision(
                    workflow_job_id=uuid.UUID(state["job_id"]),
                    decision=decision,
                    selected_redline_ids=list(selected_ids),
                    comment=decision_info.get("comment"),
                )
            )
            session.add(
                AuditLog(
                    tenant_id=uuid.UUID(state["tenant_id"]),
                    action="workflow.completed",
                    resource_type="workflow_job",
                    resource_id=uuid.UUID(state["job_id"]),
                    event_metadata={"decision": decision, "export_uri": export_uri},
                )
            )

        publish_matter_event(
            settings.redis_url,
            tenant_id=state["tenant_id"],
            matter_id=state["matter_id"],
            job_id=state["job_id"],
            document_id=state["document_id"],
            event="workflow.completed",
            step="completed",
            status="COMPLETED",
            payload={"decision": decision, "export_uri": export_uri},
        )
        return {"redlines": updated_redlines, "export_uri": export_uri, "summary": summary_clean}

    builder: StateGraph[LegalWorkflowState] = StateGraph(LegalWorkflowState)
    builder.add_node("load_context", load_context)
    builder.add_node("anonymize_pii", anonymize_pii)
    builder.add_node("retrieve_precedents", retrieve_precedents)
    builder.add_node("analyze_and_draft", analyze_and_draft)
    builder.add_node("human_approval_gate", human_approval_gate)
    builder.add_node("finalize_export", finalize_export)

    builder.add_edge(START, "load_context")
    builder.add_edge("load_context", "anonymize_pii")
    builder.add_edge("anonymize_pii", "retrieve_precedents")
    builder.add_edge("retrieve_precedents", "analyze_and_draft")
    builder.add_edge("analyze_and_draft", "human_approval_gate")
    builder.add_edge("human_approval_gate", "finalize_export")
    builder.add_edge("finalize_export", END)

    return builder.compile(checkpointer=checkpointer)


def execute_legal_workflow(
    settings: Settings,
    *,
    tenant_id: str,
    matter_id: str,
    document_id: str,
    job_id: str,
    thread_id: str,
    workflow_type: str,
    playbook_id: str | None = None,
    target_language: str | None = None,
    llm_provider: str | None = None,
) -> dict[str, Any]:
    """Start a LangGraph legal workflow until completion or human approval interrupt."""
    dsn = _psycopg_conn_string(settings.sync_database_url)
    with PostgresSaver.from_conn_string(dsn) as checkpointer:
        checkpointer.setup()
        graph = build_legal_graph(settings, checkpointer)
        config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
        initial_state: LegalWorkflowState = {
            "tenant_id": tenant_id,
            "matter_id": matter_id,
            "document_id": document_id,
            "job_id": job_id,
            "workflow_type": workflow_type,
            "playbook_id": playbook_id,
            "target_language": target_language,
            "llm_provider": llm_provider,
        }
        result = graph.invoke(initial_state, config=config)
        snapshot = graph.get_state(config)
        if snapshot.next:
            return {"status": "AWAITING_APPROVAL", "job_id": job_id, "thread_id": thread_id}
        return {
            "status": "COMPLETED",
            "job_id": job_id,
            "thread_id": thread_id,
            "export_uri": result.get("export_uri"),
        }


def resume_legal_workflow_graph(
    settings: Settings,
    *,
    thread_id: str,
    job_id: str,
    decision: str,
    selected_redline_ids: list[str],
    comment: str | None = None,
) -> dict[str, Any]:
    """Resume a checkpointed LangGraph workflow from its PostgreSQL interrupt."""
    dsn = _psycopg_conn_string(settings.sync_database_url)
    with PostgresSaver.from_conn_string(dsn) as checkpointer:
        checkpointer.setup()
        graph = build_legal_graph(settings, checkpointer)
        config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
        resume_payload = {
            "decision": decision,
            "selected_redline_ids": selected_redline_ids,
            "comment": comment,
        }
        result = graph.invoke(Command(resume=resume_payload), config=config)
        return {
            "status": "COMPLETED",
            "job_id": job_id,
            "thread_id": thread_id,
            "export_uri": result.get("export_uri"),
        }
