"""Tenant-scoped PostgreSQL repository helpers."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from contract_ops.db.models import AuditLog, Document, Matter, Playbook, Tenant, WorkflowJob


async def ensure_tenant(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    slug: str | None = None,
    name: str | None = None,
) -> Tenant:
    """Return an existing tenant or create a new one cleanly for local/multi-tenant flows.

    Args:
        session: Active async SQLAlchemy session.
        tenant_id: Tenant UUID.
        slug: Optional slug used when provisioning a new tenant.
        name: Optional display name used when provisioning a new tenant.

    Returns:
        Tenant: Persistent Tenant ORM instance.
    """
    existing = await session.get(Tenant, tenant_id)
    if existing is not None:
        return existing
    tenant = Tenant(
        id=tenant_id,
        slug=slug or f"tenant-{str(tenant_id)[:8]}",
        name=name or f"Tenant {str(tenant_id)[:8]}",
    )
    session.add(tenant)
    await session.flush()
    return tenant


async def record_audit_log(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    action: str,
    resource_type: str,
    resource_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    metadata: dict[str, Any] | None = None,
) -> AuditLog:
    """Insert a tenant-scoped audit log record.

    Args:
        session: Active async SQLAlchemy session.
        tenant_id: Tenant UUID owning the audited event.
        action: Action name (e.g. `matter.created`, `auth.cross_tenant_denied`).
        resource_type: Resource domain type.
        resource_id: Optional resource UUID.
        actor_id: Optional acting user UUID.
        metadata: Optional structured JSON metadata.

    Returns:
        AuditLog: Created AuditLog ORM instance.
    """
    entry = AuditLog(
        tenant_id=tenant_id,
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        event_metadata=metadata or {},
    )
    session.add(entry)
    await session.flush()
    return entry


async def list_tenant_matters(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    limit: int = 20,
    offset: int = 0,
) -> list[Matter]:
    """List matters belonging strictly to the given tenant.

    Args:
        session: Active async SQLAlchemy session.
        tenant_id: Owning tenant UUID.
        limit: Maximum number of matters to return.
        offset: Pagination offset.

    Returns:
        list[Matter]: Ordered list of tenant matters.
    """
    stmt = (
        select(Matter)
        .where(Matter.tenant_id == tenant_id)
        .order_by(Matter.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_tenant_matter(
    session: AsyncSession, *, tenant_id: uuid.UUID, matter_id: uuid.UUID
) -> Matter | None:
    """Fetch a matter only if it belongs to `tenant_id`.

    Args:
        session: Active async SQLAlchemy session.
        tenant_id: Authenticated tenant UUID.
        matter_id: Requested matter UUID.

    Returns:
        Matter | None: Matching matter or None.
    """
    stmt = select(Matter).where(Matter.id == matter_id, Matter.tenant_id == tenant_id)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_tenant_document(
    session: AsyncSession, *, tenant_id: uuid.UUID, document_id: uuid.UUID
) -> Document | None:
    """Fetch a document only if it belongs to `tenant_id`.

    Args:
        session: Active async SQLAlchemy session.
        tenant_id: Authenticated tenant UUID.
        document_id: Requested document UUID.

    Returns:
        Document | None: Matching document or None.
    """
    stmt = select(Document).where(Document.id == document_id, Document.tenant_id == tenant_id)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_tenant_playbook(
    session: AsyncSession, *, tenant_id: uuid.UUID, playbook_id: uuid.UUID
) -> Playbook | None:
    """Fetch a playbook only if it belongs to `tenant_id`.

    Args:
        session: Active async SQLAlchemy session.
        tenant_id: Authenticated tenant UUID.
        playbook_id: Requested playbook UUID.

    Returns:
        Playbook | None: Matching playbook or None.
    """
    stmt = select(Playbook).where(Playbook.id == playbook_id, Playbook.tenant_id == tenant_id)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_tenant_workflow_job(
    session: AsyncSession, *, tenant_id: uuid.UUID, job_id: uuid.UUID
) -> WorkflowJob | None:
    """Fetch a workflow job only if it belongs to `tenant_id`.

    Args:
        session: Active async SQLAlchemy session.
        tenant_id: Authenticated tenant UUID.
        job_id: Requested workflow job UUID.

    Returns:
        WorkflowJob | None: Matching workflow job or None.
    """
    stmt = select(WorkflowJob).where(WorkflowJob.id == job_id, WorkflowJob.tenant_id == tenant_id)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()
