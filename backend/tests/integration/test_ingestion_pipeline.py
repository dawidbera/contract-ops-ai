"""Integration tests for Celery + RabbitMQ + Redis + Azurite + Mongo + pgvector ingestion."""

import json
import threading
import uuid

import redis
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from contract_ops.api.deps import get_task_dispatcher
from contract_ops.core.config import Settings
from contract_ops.db.models import Document, DocumentChunk
from contract_ops.db.mongo import MongoRepository
from contract_ops.db.session import get_async_session_factory
from contract_ops.main import create_app
from contract_ops.workers.celery_app import celery_app
from contract_ops.workers.events import matter_channel, redis_distributed_lock
from contract_ops.workers.tasks import ingest_document


class _StubDispatcher:
    """In-test dispatcher preventing external worker races during synchronous apply()."""

    def dispatch_ingestion(self, **_: object) -> str:
        return uuid.uuid4().hex

    def dispatch_workflow(self, **_: object) -> str:
        return uuid.uuid4().hex

    def dispatch_resume(self, **_: object) -> str:
        return uuid.uuid4().hex


def test_celery_queues_and_distributed_lock(settings: Settings) -> None:
    """Verify Celery queue topology (ingestion, llm_workflows, dlq) and Redis NX lock."""
    queue_names = {q.name for q in celery_app.conf.task_queues}
    assert {"ingestion", "llm_workflows", "dlq"}.issubset(queue_names)

    lock_key = f"lock:test:{uuid.uuid4()}"
    with redis_distributed_lock(settings.redis_url, lock_key, ttl_seconds=10) as first:
        assert first is True
        with redis_distributed_lock(settings.redis_url, lock_key, ttl_seconds=10) as second:
            assert second is False


async def test_ingest_document_pipeline_end_to_end(settings: Settings) -> None:
    """Verify upload -> Azurite -> ingest_document -> Mongo AST + pgvector + Redis Pub/Sub."""
    app = create_app()
    app.dependency_overrides[get_task_dispatcher] = lambda: _StubDispatcher()
    tenant_id = uuid.uuid4()
    headers = {"X-Tenant-ID": str(tenant_id)}

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        matter_resp = await client.post(
            "/api/v1/matters",
            json={"title": "DPA Review", "client_name": "Northstar GmbH"},
            headers=headers,
        )
        assert matter_resp.status_code == 201
        matter_id = matter_resp.json()["id"]

        contract_bytes = (
            b"1. DATA PROCESSING\n"
            b"Processor shall anonymize personal data of John Doe (john@northstar.example).\n"
            b"2. INDEMNIFICATION\n"
            b"Vendor indemnifies Customer against third-party IP claims.\n"
        )
        up_resp = await client.post(
            f"/api/v1/matters/{matter_id}/documents",
            files={"file": ("dpa.txt", contract_bytes, "text/plain")},
            headers=headers,
        )
        assert up_resp.status_code == 202
        document_id = up_resp.json()["document_id"]

    # Listen on Redis Pub/Sub while executing ingest_document
    received_events: list[str] = []
    ready_event = threading.Event()
    channel = matter_channel(str(tenant_id), matter_id)

    def _listen() -> None:
        r = redis.from_url(settings.redis_url, decode_responses=True)
        pubsub = r.pubsub()
        pubsub.subscribe(channel)
        ready_event.set()
        for msg in pubsub.listen():
            if msg["type"] == "message":
                data = json.loads(str(msg["data"]))
                received_events.append(data["event"])
                if data["event"] == "document.ready":
                    break
        pubsub.close()
        r.close()

    listener = threading.Thread(target=_listen, daemon=True)
    listener.start()
    assert ready_event.wait(timeout=3)

    result = ingest_document.apply(
        kwargs={
            "tenant_id": str(tenant_id),
            "matter_id": matter_id,
            "document_id": document_id,
        }
    ).get(timeout=15)
    listener.join(timeout=5)

    assert result["status"] == "READY"
    assert result["chunk_count"] >= 2
    assert "document.parsing" in received_events
    assert "document.ready" in received_events

    # Verify PostgreSQL READY status & pgvector chunks
    factory = get_async_session_factory(settings)
    async with factory() as session:
        doc_row = await session.get(Document, uuid.UUID(document_id))
        assert doc_row is not None
        assert doc_row.status == "READY"
        chunks = (
            (
                await session.execute(
                    select(DocumentChunk).where(DocumentChunk.document_id == uuid.UUID(document_id))
                )
            )
            .scalars()
            .all()
        )
        assert len(chunks) == result["chunk_count"]

    # Verify MongoDB parsed_documents AST
    mongo = MongoRepository(settings.mongodb_uri, settings.mongodb_db)
    try:
        parsed = mongo.get_parsed_document(tenant_id=str(tenant_id), document_id=document_id)
        assert parsed is not None
        assert len(parsed["sections"]) >= 1
    finally:
        mongo.close()
