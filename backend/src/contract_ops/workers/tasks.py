"""Celery task definitions for asynchronous document ingestion and agentic workflows."""

import uuid
from typing import Any

from celery import Task
from sqlalchemy import delete, select

from contract_ops.ai.embeddings import EmbeddingProvider
from contract_ops.ai.parser import parse_document_bytes
from contract_ops.core.config import get_settings
from contract_ops.db.blob import BlobStorageClient
from contract_ops.db.models import AuditLog, Document, DocumentChunk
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
            return {
                "status": "READY",
                "document_id": document_id,
                "page_count": parsed.page_count,
                "chunk_count": len(parsed.chunks),
            }
        except Exception as exc:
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
