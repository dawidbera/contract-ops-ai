"""Pydantic v2 API request and response schemas for ContractOps AI."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field


class TokenRequest(BaseModel):
    """Request payload for issuing a local development JWT."""

    tenant_id: uuid.UUID
    actor_id: uuid.UUID | None = None
    role: Literal["admin", "counsel", "paralegal", "viewer"] = "counsel"


class TokenResponse(BaseModel):
    """Signed JWT response for API and WebSocket authentication."""

    access_token: str
    token_type: str = "bearer"
    tenant_id: uuid.UUID
    role: str


class MatterCreate(BaseModel):
    """Request payload to create a new legal matter."""

    title: str = Field(min_length=2, max_length=255)
    client_name: str = Field(min_length=2, max_length=255)


class MatterResponse(BaseModel):
    """Serialized legal matter summary."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    title: str
    client_name: str
    status: str
    created_at: datetime


class MatterListResponse(BaseModel):
    """Paginated list of tenant-scoped matters."""

    items: list[MatterResponse]
    total: int


class DocumentUploadResponse(BaseModel):
    """Response returned when a document is accepted for async ingestion."""

    document_id: uuid.UUID
    matter_id: uuid.UUID
    filename: str
    status: str
    sha256: str
    blob_uri: str
    task_id: str


class DocumentDetailResponse(BaseModel):
    """Detailed document metadata including parsed clause count."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    matter_id: uuid.UUID
    filename: str
    content_type: str
    blob_uri: str
    sha256: str
    status: str
    page_count: int
    clause_count: int
    created_at: datetime


class DocumentListResponse(BaseModel):
    """List of documents under a legal matter."""

    items: list[DocumentDetailResponse]
    total: int


class PlaybookCreate(BaseModel):
    """Request payload to create a contract review playbook."""

    name: str = Field(min_length=2, max_length=255)
    rules: dict[str, Any] = Field(default_factory=dict)


class PlaybookResponse(BaseModel):
    """Serialized contract review playbook."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    name: str
    rules: dict[str, Any]
    created_at: datetime


class PlaybookListResponse(BaseModel):
    """List of tenant-scoped playbooks."""

    items: list[PlaybookResponse]
    total: int


class WorkflowStartRequest(BaseModel):
    """Request payload to launch an agentic LangGraph legal workflow."""

    workflow_type: Literal[
        "playbook_review",
        "anonymize_and_summarize",
        "translate_contract",
        "draft_redlines",
    ] = "playbook_review"
    playbook_id: uuid.UUID | None = None
    target_language: str | None = None
    llm_provider: Literal["mock", "openai", "anthropic", "azure_openai"] | None = None


class WorkflowStartResponse(BaseModel):
    """Accepted workflow execution handle."""

    job_id: uuid.UUID
    status: str
    thread_id: str
    task_id: str


class WorkflowDetailResponse(BaseModel):
    """Detailed workflow job status, proposed redlines, and token/cost telemetry."""

    job_id: uuid.UUID
    tenant_id: uuid.UUID
    matter_id: uuid.UUID
    document_id: uuid.UUID
    workflow_type: str
    status: str
    current_step: str
    thread_id: str
    tokens_used: int
    estimated_cost_usd: Decimal
    error_message: str | None = None
    redlines: list[dict[str, Any]] = Field(default_factory=list)
    summary: str | None = None
    created_at: datetime
    updated_at: datetime


class ApprovalRequest(BaseModel):
    """Human-in-the-loop approval or rejection decision payload."""

    decision: Literal["approve", "reject"]
    selected_redline_ids: list[str] = Field(default_factory=list)
    comment: str | None = None


class ApprovalResponse(BaseModel):
    """Response returned when resuming an interrupted LangGraph workflow."""

    job_id: uuid.UUID
    status: str
    task_id: str


class MatterQueryRequest(BaseModel):
    """Hybrid RAG legal question payload."""

    query: str = Field(min_length=2, max_length=4000)
    top_k: int = Field(default=5, ge=1, le=20)
    stream: bool = True
