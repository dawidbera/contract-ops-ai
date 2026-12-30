"""Celery task definitions for asynchronous document ingestion and agentic workflows."""

import time
import uuid
from typing import Any

from celery import Task
from sqlalchemy import delete, select

from contract_ops.ai.embeddings import EmbeddingProvider
from contract_ops.ai.parser import parse_document_bytes
from contract_ops.ai.workflow import execute_legal_workflow, resume_legal_workflow_graph
from contract_ops.core.config import get_settings
from contract_ops.core.telemetry import CELERY_TASK_DURATION_SECONDS
from contract_ops.db.blob import BlobStorageClient
from contract_ops.db.models import AuditLog, Document, DocumentChunk, WorkflowJob
from contract_ops.db.mongo import MongoRepository
from contract_ops.db.session import sync_session_scope
from contract_ops.workers.celery_app import celery_app
from contract_ops.workers.events import publish_matter_event, redis_distributed_lock


@celery_app.task(  # type: ignore[untyped-decorator]
    bind=True,
    name="contract_ops.workers.tasks.ingest_document",
    max_retries=3,
)
def ingest_document(
    self: Task[[str, str, str], dict[str, Any]],
    *,
    tenant_id: str,
    matter_id: str,
    document_id: str,
) -> dict[str, Any]:
    """Download an uploaded document, parse clauses, store Mongo AST, and index pgvector chunks.

    Enforces idempotency via a Redis distributed lock and status guard, and retries
    transient failures with exponential backoff before routing to the DLQ.

    Args:
        self: Bound Celery task instance.
        tenant_id: Owning tenant UUID string.
        matter_id: Owning matter UUID string.
        document_id: Document UUID string.

    Returns:
        dict[str, Any]: Ingestion outcome summary (`status`, `page_count`, `chunk_count`).
    """
    settings = get_settings()
    doc_uuid = uuid.UUID(document_id)
    tenant_uuid = uuid.UUID(tenant_id)
    matter_uuid = uuid.UUID(matter_id)
    started = time.perf_counter()

    with redis_distributed_lock(settings.redis_url, f"lock:ingest:{document_id}") as acquired:
        if not acquired:
            return {"status": "SKIPPED_LOCKED", "document_id": document_id}

        try:
            # Commit PARSING in a short transaction so UI/API sees progress without holding
            # DB locks across Blob, MongoDB, and embedding I/O.
            with sync_session_scope(settings) as session:
                doc = session.execute(
                    select(Document).where(
                        Document.id == doc_uuid,
                        Document.tenant_id == tenant_uuid,
                    )
                ).scalar_one_or_none()
                if doc is None:
                    return {"status": "NOT_FOUND", "document_id": document_id}
                if doc.status == "READY":
                    return {"status": "ALREADY_READY", "document_id": document_id}
                doc.status = "PARSING"
                blob_uri = doc.blob_uri
                filename = doc.filename

            publish_matter_event(
                settings.redis_url,
                tenant_id=tenant_id,
                matter_id=matter_id,
                document_id=document_id,
                event="document.parsing",
                step="parse_clauses",
                status="PARSING",
                payload={"filename": filename},
            )

            blob_client = BlobStorageClient(settings)
            raw_bytes = blob_client.download_bytes(blob_uri)
            parsed = parse_document_bytes(raw_bytes, filename)

            mongo = MongoRepository(settings.mongodb_uri, settings.mongodb_db)
            try:
                mongo.ensure_indexes()
                mongo.save_parsed_document(
                    tenant_id=tenant_id,
                    matter_id=matter_id,
                    document_id=document_id,
                    sections=parsed.sections,
                )
            finally:
                mongo.close()

            publish_matter_event(
                settings.redis_url,
                tenant_id=tenant_id,
                matter_id=matter_id,
                document_id=document_id,
                event="document.embedding",
                step="embed_chunks",
                status="EMBEDDING",
                payload={"chunk_count": len(parsed.chunks)},
            )

            embedder = EmbeddingProvider(settings)
            vectors = embedder.embed_texts([c.content for c in parsed.chunks])

            with sync_session_scope(settings) as session:
                # Clear prior chunks so retries after partial failures remain idempotent.
                session.execute(
                    delete(DocumentChunk).where(
                        DocumentChunk.document_id == doc_uuid,
                        DocumentChunk.tenant_id == tenant_uuid,
                    )
                )
                for chunk, vec in zip(parsed.chunks, vectors, strict=True):
                    session.add(
                        DocumentChunk(
                            tenant_id=tenant_uuid,
                            matter_id=matter_uuid,
                            document_id=doc_uuid,
                            chunk_index=chunk.chunk_index,
                            page_number=chunk.page_number,
                            clause_ref=chunk.clause_ref,
                            content=chunk.content,
                            embedding=vec,
                        )
                    )
                doc_row = session.get(Document, doc_uuid)
                if doc_row is not None:
                    doc_row.status = "READY"
                    doc_row.page_count = parsed.page_count
                session.add(
                    AuditLog(
                        tenant_id=tenant_uuid,
                        action="document.ingested",
                        resource_type="document",
                        resource_id=doc_uuid,
                        event_metadata={
                            "page_count": parsed.page_count,
                            "chunk_count": len(parsed.chunks),
                        },
                    )
                )

            publish_matter_event(
                settings.redis_url,
                tenant_id=tenant_id,
                matter_id=matter_id,
                document_id=document_id,
                event="document.ready",
                step="completed",
                status="READY",
                payload={
                    "page_count": parsed.page_count,
                    "chunk_count": len(parsed.chunks),
                },
            )
            CELERY_TASK_DURATION_SECONDS.labels(
                task_name="ingest_document", status="success"
            ).observe(time.perf_counter() - started)
            return {
                "status": "READY",
                "document_id": document_id,
                "page_count": parsed.page_count,
                "chunk_count": len(parsed.chunks),
            }
        except Exception as exc:
            CELERY_TASK_DURATION_SECONDS.labels(
                task_name="ingest_document", status="error"
            ).observe(time.perf_counter() - started)
            retries = self.request.retries
            if retries < self.max_retries:
                raise self.retry(exc=exc, countdown=min(60, 2 ** (retries + 1))) from exc

            # Surface FAILED only after retries are exhausted; re-raising routes to DLQ.
            with sync_session_scope(settings) as session:
                doc_row = session.get(Document, doc_uuid)
                if doc_row is not None:
                    doc_row.status = "FAILED"
            publish_matter_event(
                settings.redis_url,
                tenant_id=tenant_id,
                matter_id=matter_id,
                document_id=document_id,
                event="document.failed",
                step="failed",
                status="FAILED",
                payload={"error": str(exc)},
            )
            raise


@celery_app.task(  # type: ignore[untyped-decorator]
    bind=True,
    name="contract_ops.workers.tasks.run_legal_workflow",
    max_retries=2,
)
def run_legal_workflow(
    self: Task[[str, str, str | None, str | None, str | None], dict[str, Any]],
    *,
    tenant_id: str,
    job_id: str,
    playbook_id: str | None = None,
    target_language: str | None = None,
    llm_provider: str | None = None,
) -> dict[str, Any]:
    """Execute a LangGraph legal workflow asynchronously in Celery.

    Args:
        self: Bound Celery task instance.
        tenant_id: Owning tenant UUID string.
        job_id: WorkflowJob UUID string.
        playbook_id: Optional Playbook UUID string.
        target_language: Optional translation language.
        llm_provider: Optional LLM provider override.

    Returns:
        dict[str, Any]: Workflow status (`AWAITING_APPROVAL` or `COMPLETED`).
    """
    settings = get_settings()
    job_uuid = uuid.UUID(job_id)
    tenant_uuid = uuid.UUID(tenant_id)

    with redis_distributed_lock(settings.redis_url, f"lock:workflow:{job_id}") as acquired:
        if not acquired:
            return {"status": "SKIPPED_LOCKED", "job_id": job_id}

        # Persist RUNNING first so callers see progress without holding DB locks during LLM calls.
        with sync_session_scope(settings) as session:
            job = session.execute(
                select(WorkflowJob).where(
                    WorkflowJob.id == job_uuid,
                    WorkflowJob.tenant_id == tenant_uuid,
                )
            ).scalar_one_or_none()
            if job is None:
                return {"status": "NOT_FOUND", "job_id": job_id}
            matter_id = str(job.matter_id)
            document_id = str(job.document_id)
            thread_id = job.thread_id
            workflow_type = job.workflow_type
            job.status = "RUNNING"

        try:
            return execute_legal_workflow(
                settings,
                tenant_id=tenant_id,
                matter_id=matter_id,
                document_id=document_id,
                job_id=job_id,
                thread_id=thread_id,
                workflow_type=workflow_type,
                playbook_id=playbook_id,
                target_language=target_language,
                llm_provider=llm_provider,
            )
        except Exception as exc:
            retries = self.request.retries
            if retries < self.max_retries:
                raise self.retry(exc=exc, countdown=min(30, 2 ** (retries + 1))) from exc
            # Surface FAILED only on the final attempt; re-raising routes the message to DLQ.
            with sync_session_scope(settings) as session:
                job = session.get(WorkflowJob, job_uuid)
                if job is not None:
                    job.status = "FAILED"
                    job.error_message = str(exc)
            publish_matter_event(
                settings.redis_url,
                tenant_id=tenant_id,
                matter_id=matter_id,
                job_id=job_id,
                document_id=document_id,
                event="workflow.failed",
                step="failed",
                status="FAILED",
                payload={"error": str(exc)},
            )
            raise


@celery_app.task(  # type: ignore[untyped-decorator]
    bind=True,
    name="contract_ops.workers.tasks.resume_legal_workflow",
    max_retries=2,
)
def resume_legal_workflow(
    self: Task[[str, str, str, list[str], str | None], dict[str, Any]],
    *,
    tenant_id: str,
    job_id: str,
    decision: str,
    selected_redline_ids: list[str],
    comment: str | None = None,
) -> dict[str, Any]:
    """Resume an interrupted LangGraph workflow after human approval or rejection.

    Args:
        self: Bound Celery task instance.
        tenant_id: Owning tenant UUID string.
        job_id: WorkflowJob UUID string.
        decision: Reviewer decision (`approve` or `reject`).
        selected_redline_ids: Approved redline IDs.
        comment: Optional reviewer rationale.

    Returns:
        dict[str, Any]: Final workflow completion payload.
    """
    settings = get_settings()
    job_uuid = uuid.UUID(job_id)
    tenant_uuid = uuid.UUID(tenant_id)

    # API /approve gates duplicate calls via AWAITING_APPROVAL -> RESUMING; load thread_id first.
    with sync_session_scope(settings) as session:
        job = session.execute(
            select(WorkflowJob).where(
                WorkflowJob.id == job_uuid,
                WorkflowJob.tenant_id == tenant_uuid,
            )
        ).scalar_one_or_none()
        if job is None:
            return {"status": "NOT_FOUND", "job_id": job_id}
        thread_id = job.thread_id
        matter_id = str(job.matter_id)
        document_id = str(job.document_id)

    try:
        return resume_legal_workflow_graph(
            settings,
            thread_id=thread_id,
            job_id=job_id,
            decision=decision,
            selected_redline_ids=selected_redline_ids,
            comment=comment,
        )
    except Exception as exc:
        retries = self.request.retries
        if retries < self.max_retries:
            raise self.retry(exc=exc, countdown=min(30, 2 ** (retries + 1))) from exc
        # Surface FAILED only once retries are exhausted; re-raising routes the message to DLQ.
        with sync_session_scope(settings) as session:
            job = session.get(WorkflowJob, job_uuid)
            if job is not None:
                job.status = "FAILED"
                job.error_message = str(exc)
        publish_matter_event(
            settings.redis_url,
            tenant_id=tenant_id,
            matter_id=matter_id,
            job_id=job_id,
            document_id=document_id,
            event="workflow.failed",
            step="failed",
            status="FAILED",
            payload={"error": str(exc)},
        )
        raise
