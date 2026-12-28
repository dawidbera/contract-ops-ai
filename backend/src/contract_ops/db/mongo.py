"""MongoDB repository for parsed clause ASTs, redlines, and agent traces."""

from datetime import UTC, datetime
from typing import Any

from pymongo import ASCENDING, MongoClient
from pymongo.collection import Collection
from pymongo.database import Database


class MongoRepository:
    """Tenant-scoped MongoDB repository for flexible legal document artifacts.

    Manages `parsed_documents`, `redline_revisions`, and `agent_execution_traces`
    with explicit `tenant_id` filtering on every query and mutation.
    """

    def __init__(self, uri: str, db_name: str) -> None:
        """Initialize MongoClient and target database handle.

        Args:
            uri: MongoDB connection URI.
            db_name: Target MongoDB database name.
        """
        self._client: MongoClient[dict[str, Any]] = MongoClient(uri, serverSelectionTimeoutMS=5000)
        self._db: Database[dict[str, Any]] = self._client[db_name]

    @property
    def parsed_documents(self) -> Collection[dict[str, Any]]:
        """Return the parsed_documents collection."""
        return self._db["parsed_documents"]

    @property
    def redline_revisions(self) -> Collection[dict[str, Any]]:
        """Return the redline_revisions collection."""
        return self._db["redline_revisions"]

    @property
    def agent_execution_traces(self) -> Collection[dict[str, Any]]:
        """Return the agent_execution_traces collection."""
        return self._db["agent_execution_traces"]

    def ensure_indexes(self) -> None:
        """Create tenant-scoped indexes across all MongoDB collections."""
        self.parsed_documents.create_index(
            [("tenant_id", ASCENDING), ("document_id", ASCENDING)],
            unique=True,
        )
        self.redline_revisions.create_index(
            [("tenant_id", ASCENDING), ("workflow_job_id", ASCENDING)],
        )
        self.agent_execution_traces.create_index(
            [("tenant_id", ASCENDING), ("workflow_job_id", ASCENDING), ("timestamp", ASCENDING)],
        )

    def save_parsed_document(
        self,
        *,
        tenant_id: str,
        matter_id: str,
        document_id: str,
        sections: list[dict[str, Any]],
        parser_version: str = "1.0.0",
    ) -> dict[str, Any]:
        """Upsert a structured parsed clause tree for a document.

        Args:
            tenant_id: Owning tenant UUID string.
            matter_id: Owning matter UUID string.
            document_id: Document UUID string.
            sections: Parsed sections and nested clauses.
            parser_version: Parser semantic version.

        Returns:
            dict[str, Any]: Stored parsed document payload.
        """
        doc: dict[str, Any] = {
            "tenant_id": tenant_id,
            "matter_id": matter_id,
            "document_id": document_id,
            "parser_version": parser_version,
            "sections": sections,
            "extracted_at": datetime.now(UTC).isoformat(),
        }
        self.parsed_documents.replace_one(
            {"tenant_id": tenant_id, "document_id": document_id},
            doc,
            upsert=True,
        )
        return doc

    def get_parsed_document(self, *, tenant_id: str, document_id: str) -> dict[str, Any] | None:
        """Fetch parsed document AST scoped to a tenant.

        Args:
            tenant_id: Owning tenant UUID string.
            document_id: Target document UUID string.

        Returns:
            dict[str, Any] | None: Parsed document payload or None when absent.
        """
        doc = self.parsed_documents.find_one(
            {"tenant_id": tenant_id, "document_id": document_id},
            {"_id": 0},
        )
        return dict(doc) if doc is not None else None

    def save_redline_revision(
        self,
        *,
        tenant_id: str,
        workflow_job_id: str,
        document_id: str,
        items: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Persist proposed or finalized redline items for a workflow job.

        Args:
            tenant_id: Owning tenant UUID string.
            workflow_job_id: Workflow job UUID string.
            document_id: Document UUID string.
            items: List of redline dictionaries.

        Returns:
            dict[str, Any]: Stored redline revision record.
        """
        record: dict[str, Any] = {
            "tenant_id": tenant_id,
            "workflow_job_id": workflow_job_id,
            "document_id": document_id,
            "items": items,
            "created_at": datetime.now(UTC).isoformat(),
        }
        self.redline_revisions.replace_one(
            {"tenant_id": tenant_id, "workflow_job_id": workflow_job_id},
            record,
            upsert=True,
        )
        return record

    def get_redline_revision(
        self, *, tenant_id: str, workflow_job_id: str
    ) -> dict[str, Any] | None:
        """Fetch redline revision items for a tenant-scoped workflow job.

        Args:
            tenant_id: Owning tenant UUID string.
            workflow_job_id: Workflow job UUID string.

        Returns:
            dict[str, Any] | None: Redline revision record or None.
        """
        doc = self.redline_revisions.find_one(
            {"tenant_id": tenant_id, "workflow_job_id": workflow_job_id},
            {"_id": 0},
        )
        return dict(doc) if doc is not None else None

    def record_agent_trace(
        self,
        *,
        tenant_id: str,
        workflow_job_id: str,
        step_name: str,
        provider: str,
        model: str,
        latency_ms: float,
        input_tokens: int,
        output_tokens: int,
        pii_entities_redacted: int = 0,
    ) -> None:
        """Append an agent execution step trace for observability and auditing.

        Args:
            tenant_id: Owning tenant UUID string.
            workflow_job_id: Workflow job UUID string.
            step_name: LangGraph node name.
            provider: LLM provider identifier.
            model: Model identifier.
            latency_ms: Step execution duration in milliseconds.
            input_tokens: Prompt tokens consumed.
            output_tokens: Completion tokens generated.
            pii_entities_redacted: Count of PII entities masked in this step.
        """
        self.agent_execution_traces.insert_one(
            {
                "tenant_id": tenant_id,
                "workflow_job_id": workflow_job_id,
                "step_name": step_name,
                "provider": provider,
                "model": model,
                "latency_ms": latency_ms,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "pii_entities_redacted": pii_entities_redacted,
                "timestamp": datetime.now(UTC).isoformat(),
            }
        )

    def list_agent_traces(self, *, tenant_id: str, workflow_job_id: str) -> list[dict[str, Any]]:
        """List chronological execution traces for a tenant-scoped workflow job.

        Args:
            tenant_id: Owning tenant UUID string.
            workflow_job_id: Workflow job UUID string.

        Returns:
            list[dict[str, Any]]: Ordered trace documents without internal _id.
        """
        cursor = self.agent_execution_traces.find(
            {"tenant_id": tenant_id, "workflow_job_id": workflow_job_id},
            {"_id": 0},
        ).sort("timestamp", ASCENDING)
        return [dict(item) for item in cursor]

    def close(self) -> None:
        """Close the underlying MongoClient connection pool."""
        self._client.close()
