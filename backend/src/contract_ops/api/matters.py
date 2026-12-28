"""Multi-tenant REST API endpoints for auth, matters, documents, and playbooks."""

import hashlib
import uuid
from pathlib import PurePosixPath

from fastapi import APIRouter, Depends, File, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from contract_ops.api.deps import (
    get_blob_client,
    get_mongo_repo,
    get_task_dispatcher,
    require_tenant_resource,
)
from contract_ops.core.config import Settings, get_settings
from contract_ops.core.errors import ProblemDetailsError
from contract_ops.core.security import TenantContext, create_access_token, get_tenant_context
from contract_ops.db.blob import BlobStorageClient
from contract_ops.db.models import Document, Matter, Playbook
from contract_ops.db.mongo import MongoRepository
from contract_ops.db.postgres_repo import ensure_tenant, list_tenant_matters, record_audit_log
from contract_ops.db.session import get_db_session
from contract_ops.domain.schemas import (
    DocumentDetailResponse,
    DocumentListResponse,
    DocumentUploadResponse,
    MatterCreate,
    MatterListResponse,
    MatterResponse,
    PlaybookCreate,
    PlaybookListResponse,
    PlaybookResponse,
    TokenRequest,
    TokenResponse,
)
from contract_ops.workers.dispatcher import TaskDispatcher

ALLOWED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md"}

router = APIRouter(prefix="/api/v1", tags=["workspace"])


def _count_clauses(parsed_doc: dict[str, object] | None) -> int:
    """Count total clauses across sections of a parsed MongoDB document."""
    if not parsed_doc:
        return 0
    sections = parsed_doc.get("sections")
    if not isinstance(sections, list):
        return 0
    total = 0
    for section in sections:
        if isinstance(section, dict):
            clauses = section.get("clauses")
            if isinstance(clauses, list):
                total += len(clauses)
    return total


@router.post("/auth/token", response_model=TokenResponse)
async def issue_dev_token(
    body: TokenRequest,
    settings: Settings = Depends(get_settings),
) -> TokenResponse:
    """Issue a scoped HS256 JWT for local development and automated test workflows.

    Args:
        body: Token request specifying tenant_id, optional actor_id, and role.
        settings: Injected application settings.

    Returns:
        TokenResponse: Signed bearer token payload.

    Raises:
        ProblemDetailsError: If called outside `local` or `test` environments.
    """
    if settings.app_env not in ("local", "test"):
        raise ProblemDetailsError(
            status_code=403,
            title="Forbidden",
            detail="Development token issuance is disabled in non-local environments.",
            error_type="dev-auth-disabled",
        )
    token = create_access_token(
        tenant_id=body.tenant_id,
        actor_id=body.actor_id,
        role=body.role,
        settings=settings,
    )
    return TokenResponse(access_token=token, tenant_id=body.tenant_id, role=body.role)


@router.post("/matters", response_model=MatterResponse, status_code=status.HTTP_201_CREATED)
async def create_matter(
    body: MatterCreate,
    ctx: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
) -> MatterResponse:
    """Create a new legal matter scoped to the authenticated tenant.

    Args:
        body: Matter creation request payload.
        ctx: Authenticated tenant context.
        session: Injected async database session.

    Returns:
        MatterResponse: Newly persisted matter.
    """
    await ensure_tenant(session, tenant_id=ctx.tenant_id)
    matter = Matter(
        tenant_id=ctx.tenant_id,
        title=body.title,
        client_name=body.client_name,
        status="OPEN",
    )
    session.add(matter)
    await session.flush()
    await record_audit_log(
        session,
        tenant_id=ctx.tenant_id,
        actor_id=ctx.actor_id,
        action="matter.created",
        resource_type="matter",
        resource_id=matter.id,
        metadata={"title": matter.title},
    )
    await session.commit()
    await session.refresh(matter)
    return MatterResponse(
        id=matter.id,
        tenant_id=matter.tenant_id,
        title=matter.title,
        client_name=matter.client_name,
        status=matter.status,
        created_at=matter.created_at,
    )


@router.get("/matters", response_model=MatterListResponse)
async def list_matters(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    ctx: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
) -> MatterListResponse:
    """List legal matters belonging exclusively to the authenticated tenant.

    Args:
        limit: Maximum items per page.
        offset: Pagination offset.
        ctx: Authenticated tenant context.
        session: Injected async database session.

    Returns:
        MatterListResponse: Paginated tenant matters and total count.
    """
    matters = await list_tenant_matters(
        session, tenant_id=ctx.tenant_id, limit=limit, offset=offset
    )
    total_result = await session.execute(
        select(func.count()).select_from(Matter).where(Matter.tenant_id == ctx.tenant_id)
    )
    total = int(total_result.scalar_one())
    return MatterListResponse(
        items=[
            MatterResponse(
                id=m.id,
                tenant_id=m.tenant_id,
                title=m.title,
                client_name=m.client_name,
                status=m.status,
                created_at=m.created_at,
            )
            for m in matters
        ],
        total=total,
    )


@router.get("/matters/{matter_id}", response_model=MatterResponse)
async def get_matter(
    matter_id: uuid.UUID,
    ctx: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
) -> MatterResponse:
    """Retrieve a single legal matter after verifying tenant ownership.

    Args:
        matter_id: Requested matter UUID.
        ctx: Authenticated tenant context.
        session: Injected async database session.

    Returns:
        MatterResponse: Verified matter record.
    """
    matter = await require_tenant_resource(
        session, model=Matter, resource_id=matter_id, ctx=ctx, resource_name="Matter"
    )
    return MatterResponse(
        id=matter.id,
        tenant_id=matter.tenant_id,
        title=matter.title,
        client_name=matter.client_name,
        status=matter.status,
        created_at=matter.created_at,
    )


@router.post(
    "/matters/{matter_id}/documents",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_document(
    matter_id: uuid.UUID,
    file: UploadFile = File(...),
    ctx: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
    blob_client: BlobStorageClient = Depends(get_blob_client),
    dispatcher: TaskDispatcher = Depends(get_task_dispatcher),
) -> DocumentUploadResponse:
    """Upload a legal document to Azure Blob Storage and enqueue async ingestion.

    Args:
        matter_id: Owning matter UUID.
        file: Uploaded multipart document (`PDF`, `DOCX`, `TXT`, or `MD`).
        ctx: Authenticated tenant context.
        session: Injected async database session.
        settings: Injected application settings.
        blob_client: Injected Azure Blob / Azurite client.
        dispatcher: Injected Celery/RabbitMQ dispatcher.

    Returns:
        DocumentUploadResponse: Accepted document handle and Celery task ID.
    """
    matter = await require_tenant_resource(
        session, model=Matter, resource_id=matter_id, ctx=ctx, resource_name="Matter"
    )
    filename = file.filename or "document.txt"
    ext = PurePosixPath(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ProblemDetailsError(
            status_code=400,
            title="Unsupported File Type",
            detail=f"File extension '{ext}' is not supported. Allowed: PDF, DOCX, TXT, MD.",
            error_type="unsupported-file-type",
        )

    raw_bytes = await file.read()
    if not raw_bytes:
        raise ProblemDetailsError(
            status_code=400,
            title="Empty File",
            detail="Uploaded document must not be empty.",
            error_type="empty-file",
        )
    if len(raw_bytes) > settings.max_upload_bytes:
        raise ProblemDetailsError(
            status_code=413,
            title="Payload Too Large",
            detail=f"Document exceeds limit of {settings.max_upload_bytes} bytes.",
            error_type="file-too-large",
        )

    doc_id = uuid.uuid4()
    sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
    content_type = file.content_type or "application/octet-stream"
    blob_path = blob_client.build_blob_path(
        str(ctx.tenant_id), str(matter.id), str(doc_id), filename
    )
    blob_uri = blob_client.upload_bytes(blob_path, raw_bytes, content_type)

    document = Document(
        id=doc_id,
        tenant_id=ctx.tenant_id,
        matter_id=matter.id,
        filename=filename,
        content_type=content_type,
        blob_uri=blob_uri,
        sha256=sha256_hex,
        status="QUEUED",
        page_count=0,
    )
    session.add(document)
    await session.flush()

    task_id = dispatcher.dispatch_ingestion(
        tenant_id=str(ctx.tenant_id),
        matter_id=str(matter.id),
        document_id=str(doc_id),
    )
    await record_audit_log(
        session,
        tenant_id=ctx.tenant_id,
        actor_id=ctx.actor_id,
        action="document.uploaded",
        resource_type="document",
        resource_id=doc_id,
        metadata={"filename": filename, "sha256": sha256_hex, "task_id": task_id},
    )
    await session.commit()

    return DocumentUploadResponse(
        document_id=doc_id,
        matter_id=matter.id,
        filename=filename,
        status=document.status,
        sha256=sha256_hex,
        blob_uri=blob_uri,
        task_id=task_id,
    )


@router.get("/matters/{matter_id}/documents", response_model=DocumentListResponse)
async def list_matter_documents(
    matter_id: uuid.UUID,
    ctx: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
    mongo_repo: MongoRepository = Depends(get_mongo_repo),
) -> DocumentListResponse:
    """List documents inside a tenant-verified matter.

    Args:
        matter_id: Target matter UUID.
        ctx: Authenticated tenant context.
        session: Injected async database session.
        mongo_repo: Injected MongoDB repository for parsed clause counts.

    Returns:
        DocumentListResponse: Matter documents with parsed clause counts.
    """
    await require_tenant_resource(
        session, model=Matter, resource_id=matter_id, ctx=ctx, resource_name="Matter"
    )
    stmt = (
        select(Document)
        .where(Document.tenant_id == ctx.tenant_id, Document.matter_id == matter_id)
        .order_by(Document.created_at.desc())
    )
    docs = list((await session.execute(stmt)).scalars().all())
    items = []
    for doc in docs:
        parsed = mongo_repo.get_parsed_document(
            tenant_id=str(ctx.tenant_id), document_id=str(doc.id)
        )
        items.append(
            DocumentDetailResponse(
                id=doc.id,
                tenant_id=doc.tenant_id,
                matter_id=doc.matter_id,
                filename=doc.filename,
                content_type=doc.content_type,
                blob_uri=doc.blob_uri,
                sha256=doc.sha256,
                status=doc.status,
                page_count=doc.page_count,
                clause_count=_count_clauses(parsed),
                created_at=doc.created_at,
            )
        )
    return DocumentListResponse(items=items, total=len(items))


@router.get("/documents/{document_id}", response_model=DocumentDetailResponse)
async def get_document(
    document_id: uuid.UUID,
    ctx: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
    mongo_repo: MongoRepository = Depends(get_mongo_repo),
) -> DocumentDetailResponse:
    """Fetch document metadata and parsed clause count for a tenant-owned document.

    Args:
        document_id: Requested document UUID.
        ctx: Authenticated tenant context.
        session: Injected async database session.
        mongo_repo: Injected MongoDB repository.

    Returns:
        DocumentDetailResponse: Document metadata and parsed clause count.
    """
    doc = await require_tenant_resource(
        session, model=Document, resource_id=document_id, ctx=ctx, resource_name="Document"
    )
    parsed = mongo_repo.get_parsed_document(tenant_id=str(ctx.tenant_id), document_id=str(doc.id))
    return DocumentDetailResponse(
        id=doc.id,
        tenant_id=doc.tenant_id,
        matter_id=doc.matter_id,
        filename=doc.filename,
        content_type=doc.content_type,
        blob_uri=doc.blob_uri,
        sha256=doc.sha256,
        status=doc.status,
        page_count=doc.page_count,
        clause_count=_count_clauses(parsed),
        created_at=doc.created_at,
    )


@router.post("/playbooks", response_model=PlaybookResponse, status_code=status.HTTP_201_CREATED)
async def create_playbook(
    body: PlaybookCreate,
    ctx: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
) -> PlaybookResponse:
    """Create a tenant-scoped contract review playbook.

    Args:
        body: Playbook definition containing name and rule dictionary.
        ctx: Authenticated tenant context.
        session: Injected async database session.

    Returns:
        PlaybookResponse: Persisted playbook record.
    """
    await ensure_tenant(session, tenant_id=ctx.tenant_id)
    playbook = Playbook(tenant_id=ctx.tenant_id, name=body.name, rules=body.rules)
    session.add(playbook)
    await session.commit()
    await session.refresh(playbook)
    return PlaybookResponse(
        id=playbook.id,
        tenant_id=playbook.tenant_id,
        name=playbook.name,
        rules=playbook.rules,
        created_at=playbook.created_at,
    )


@router.get("/playbooks", response_model=PlaybookListResponse)
async def list_playbooks(
    ctx: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
) -> PlaybookListResponse:
    """List contract review playbooks belonging to the authenticated tenant.

    Args:
        ctx: Authenticated tenant context.
        session: Injected async database session.

    Returns:
        PlaybookListResponse: Tenant playbooks list.
    """
    stmt = (
        select(Playbook)
        .where(Playbook.tenant_id == ctx.tenant_id)
        .order_by(Playbook.created_at.desc())
    )
    playbooks = list((await session.execute(stmt)).scalars().all())
    return PlaybookListResponse(
        items=[
            PlaybookResponse(
                id=p.id,
                tenant_id=p.tenant_id,
                name=p.name,
                rules=p.rules,
                created_at=p.created_at,
            )
            for p in playbooks
        ],
        total=len(playbooks),
    )
