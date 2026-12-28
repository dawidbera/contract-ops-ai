"""Shared FastAPI dependencies and fail-closed cross-tenant resource guards."""

import uuid
from collections.abc import Iterator
from typing import Any, cast

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from contract_ops.core.config import Settings, get_settings
from contract_ops.core.errors import ProblemDetailsError
from contract_ops.core.security import TenantContext
from contract_ops.db.blob import BlobStorageClient
from contract_ops.db.models import Base
from contract_ops.db.mongo import MongoRepository
from contract_ops.db.postgres_repo import ensure_tenant, record_audit_log
from contract_ops.workers.dispatcher import CeleryTaskDispatcher, TaskDispatcher


def get_blob_client(settings: Settings = Depends(get_settings)) -> BlobStorageClient:
    """Provide an Azure Blob / Azurite storage client.

    Args:
        settings: Injected application settings.

    Returns:
        BlobStorageClient: Configured storage adapter.
    """
    return BlobStorageClient(settings)


def get_mongo_repo(settings: Settings = Depends(get_settings)) -> Iterator[MongoRepository]:
    """Yield a MongoRepository and ensure the underlying client is closed after request.

    Args:
        settings: Injected application settings.

    Yields:
        MongoRepository: Tenant-scoped MongoDB repository.
    """
    repo = MongoRepository(settings.mongodb_uri, settings.mongodb_db)
    try:
        yield repo
    finally:
        repo.close()


def get_task_dispatcher(settings: Settings = Depends(get_settings)) -> TaskDispatcher:
    """Provide the Celery/RabbitMQ task dispatcher.

    Args:
        settings: Injected application settings.

    Returns:
        TaskDispatcher: Configured Celery dispatcher.
    """
    return CeleryTaskDispatcher(settings)


async def require_tenant_resource[ModelT: Base](
    session: AsyncSession,
    *,
    model: type[ModelT],
    resource_id: uuid.UUID,
    ctx: TenantContext,
    resource_name: str,
) -> ModelT:
    """Load a resource by primary key and enforce strict tenant ownership.

    If the record does not exist at all, raises HTTP 404. If it exists under a
    different `tenant_id`, records an audit log entry and raises HTTP 403.

    Args:
        session: Active async database session.
        model: SQLAlchemy ORM class having `id` and `tenant_id` attributes.
        resource_id: Requested resource UUID.
        ctx: Authenticated TenantContext.
        resource_name: Human-readable resource type for error & audit metadata.

    Returns:
        ModelT: Verified tenant-owned ORM instance.
    """
    record = await session.get(model, resource_id)
    if record is None:
        raise ProblemDetailsError(
            status_code=404,
            title="Not Found",
            detail=f"{resource_name} {resource_id} was not found.",
            error_type="resource-not-found",
        )
    owner_tenant_id = cast(uuid.UUID, cast(Any, record).tenant_id)
    if owner_tenant_id != ctx.tenant_id:
        await ensure_tenant(session, tenant_id=ctx.tenant_id)
        await record_audit_log(
            session,
            tenant_id=ctx.tenant_id,
            actor_id=ctx.actor_id,
            action="auth.cross_tenant_denied",
            resource_type=resource_name.lower(),
            resource_id=resource_id,
            metadata={"owner_tenant_id": str(owner_tenant_id)},
        )
        await session.commit()
        raise ProblemDetailsError(
            status_code=403,
            title="Forbidden",
            detail="Resource does not belong to the authenticated tenant.",
            error_type="tenant-isolation-violation",
        )
    return record
