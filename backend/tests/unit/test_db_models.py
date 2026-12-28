"""Unit tests for SQLAlchemy models and BlobStorageClient key sanitization."""

import uuid

from contract_ops.core.config import Settings
from contract_ops.db.blob import BlobStorageClient
from contract_ops.db.models import Base


def test_sqlalchemy_metadata_contains_all_core_tables() -> None:
    """Verify Base.metadata defines all nine core ContractOps AI tables."""
    expected = {
        "tenants",
        "users",
        "matters",
        "documents",
        "document_chunks",
        "playbooks",
        "workflow_jobs",
        "approval_decisions",
        "audit_logs",
    }
    assert expected.issubset(set(Base.metadata.tables.keys()))


def test_blob_path_sanitizes_traversal_and_preserves_tenant_prefix() -> None:
    """Ensure uploaded filenames cannot escape tenant/matter blob prefix."""
    tenant_id = str(uuid.uuid4())
    matter_id = str(uuid.uuid4())
    doc_id = str(uuid.uuid4())
    path = BlobStorageClient.build_blob_path(
        tenant_id, matter_id, doc_id, "../../Master NDA (v2).pdf"
    )
    assert path.startswith(f"tenants/{tenant_id}/matters/{matter_id}/{doc_id}/")
    assert ".." not in path
    assert path.endswith("Master_NDA_v2_.pdf") or path.endswith("Master_NDA_v2.pdf")


def test_blob_client_strip_uri_prefix() -> None:
    """Ensure azblob:// URI prefix is stripped to a relative blob key."""
    client = BlobStorageClient(Settings())
    stripped = client.strip_uri_prefix("azblob://contract-documents/tenants/t1/file.pdf")
    assert stripped == "tenants/t1/file.pdf"
