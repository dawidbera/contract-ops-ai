"""Integration tests for PostgreSQL + pgvector, MongoDB, and Azurite Blob Storage."""

import hashlib
import uuid

from sqlalchemy import select, text

from contract_ops.core.config import Settings
from contract_ops.db.blob import BlobStorageClient
from contract_ops.db.models import Document, DocumentChunk, Matter, Tenant
from contract_ops.db.mongo import MongoRepository
from contract_ops.db.postgres_repo import get_tenant_matter
from contract_ops.db.session import get_async_session_factory


async def test_postgres_pgvector_roundtrip_and_tenant_isolation(settings: Settings) -> None:
    """Verify PostgreSQL models, pgvector similarity query, and tenant scoping."""
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    factory = get_async_session_factory(settings)

    async with factory() as session:
        session.add_all(
            [
                Tenant(id=tenant_a, slug=f"a-{str(tenant_a)[:8]}", name="Acme Legal"),
                Tenant(id=tenant_b, slug=f"b-{str(tenant_b)[:8]}", name="Beta Corp"),
            ]
        )
        matter_a = Matter(tenant_id=tenant_a, title="MSA Review", client_name="Acme")
        session.add(matter_a)
        await session.flush()

        doc_a = Document(
            tenant_id=tenant_a,
            matter_id=matter_a.id,
            filename="msa.pdf",
            content_type="application/pdf",
            blob_uri=f"azblob://contract-documents/tenants/{tenant_a}/msa.pdf",
            sha256="a" * 64,
            status="READY",
            page_count=3,
        )
        session.add(doc_a)
        await session.flush()

        vec = [0.01] * 384
        vec[0] = 0.99
        chunk = DocumentChunk(
            tenant_id=tenant_a,
            matter_id=matter_a.id,
            document_id=doc_a.id,
            chunk_index=0,
            page_number=1,
            clause_ref="1.1",
            content="Limitation of liability shall not exceed twelve months of fees.",
            embedding=vec,
        )
        session.add(chunk)
        await session.commit()

        # Tenant isolation check
        assert (
            await get_tenant_matter(session, tenant_id=tenant_a, matter_id=matter_a.id) is not None
        )
        assert await get_tenant_matter(session, tenant_id=tenant_b, matter_id=matter_a.id) is None

        # Vector distance check via pgvector
        nearest = await session.execute(
            select(DocumentChunk.id)
            .where(DocumentChunk.tenant_id == tenant_a)
            .order_by(DocumentChunk.embedding.cosine_distance(vec))
            .limit(1)
        )
        assert nearest.scalar_one() == chunk.id

        ext = await session.execute(
            text("SELECT extname FROM pg_extension WHERE extname = 'vector'")
        )
        assert ext.scalar_one() == "vector"


def test_mongo_repository_roundtrip_and_isolation(settings: Settings) -> None:
    """Verify MongoDB parsed_documents, redlines, and trace isolation per tenant."""
    repo = MongoRepository(settings.mongodb_uri, settings.mongodb_db)
    try:
        repo.ensure_indexes()
        tenant_a = str(uuid.uuid4())
        tenant_b = str(uuid.uuid4())
        matter_id = str(uuid.uuid4())
        doc_id = str(uuid.uuid4())
        job_id = str(uuid.uuid4())

        repo.save_parsed_document(
            tenant_id=tenant_a,
            matter_id=matter_id,
            document_id=doc_id,
            sections=[{"section_id": "1", "title": "Liability", "clauses": []}],
        )
        assert repo.get_parsed_document(tenant_id=tenant_a, document_id=doc_id) is not None
        assert repo.get_parsed_document(tenant_id=tenant_b, document_id=doc_id) is None

        repo.save_redline_revision(
            tenant_id=tenant_a,
            workflow_job_id=job_id,
            document_id=doc_id,
            items=[{"redline_id": "r1", "severity": "HIGH", "status": "PROPOSED"}],
        )
        assert repo.get_redline_revision(tenant_id=tenant_a, workflow_job_id=job_id) is not None
        assert repo.get_redline_revision(tenant_id=tenant_b, workflow_job_id=job_id) is None

        repo.record_agent_trace(
            tenant_id=tenant_a,
            workflow_job_id=job_id,
            step_name="anonymize_pii",
            provider="mock",
            model="mock-v1",
            latency_ms=12.4,
            input_tokens=100,
            output_tokens=20,
            pii_entities_redacted=3,
        )
        traces = repo.list_agent_traces(tenant_id=tenant_a, workflow_job_id=job_id)
        assert len(traces) == 1
        assert traces[0]["pii_entities_redacted"] == 3
    finally:
        repo.close()


def test_azurite_blob_upload_and_download(settings: Settings) -> None:
    """Verify Azure Blob Storage upload/download roundtrip against local Azurite."""
    client = BlobStorageClient(settings)
    tenant_id = str(uuid.uuid4())
    matter_id = str(uuid.uuid4())
    doc_id = str(uuid.uuid4())
    payload = b"ContractOps AI Confidentiality Agreement Sample"
    blob_path = client.build_blob_path(tenant_id, matter_id, doc_id, "nda.txt")

    uri = client.upload_bytes(blob_path, payload, "text/plain")
    assert uri.startswith(f"azblob://{settings.azure_storage_container}/tenants/{tenant_id}/")
    assert client.blob_exists(uri) is True

    downloaded = client.download_bytes(uri)
    assert hashlib.sha256(downloaded).hexdigest() == hashlib.sha256(payload).hexdigest()
