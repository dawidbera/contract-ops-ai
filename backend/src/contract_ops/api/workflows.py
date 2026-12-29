"""FastAPI endpoints for starting and inspecting agentic legal workflows."""

import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from contract_ops.api.deps import (
    get_mongo_repo,
    get_task_dispatcher,
    require_tenant_resource,
)
from contract_ops.core.errors import ProblemDetailsError
from contract_ops.core.security import TenantContext, get_tenant_context
from contract_ops.db.models import Document, Matter, Playbook, WorkflowJob
from contract_ops.db.mongo import MongoRepository
from contract_ops.db.postgres_repo import record_audit_log
from contract_ops.db.session import get_db_session
from contract_ops.domain.schemas import (
    ApprovalRequest,
    ApprovalResponse,
    WorkflowDetailResponse,
    WorkflowStartRequest,
    WorkflowStartResponse,
)
from contract_ops.workers.dispatcher import TaskDispatcher

router = APIRouter(prefix="/api/v1", tags=["workflows"])


@router.post(
    "/documents/{document_id}/workflows",
    response_model=WorkflowStartResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_workflow(
    document_id: uuid.UUID,
    body: WorkflowStartRequest,
    ctx: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
    dispatcher: TaskDispatcher = Depends(get_task_dispatcher),
) -> WorkflowStartResponse:
    """Create a WorkflowJob and enqueue LangGraph execution via Celery/RabbitMQ.

    Args:
        document_id: Target document UUID.
        body: Workflow execution configuration.
        ctx: Authenticated tenant context.
        session: Injected async database session.
        dispatcher: Injected Celery/RabbitMQ task dispatcher.

    Returns:
        WorkflowStartResponse: Accepted job handle with thread_id and task_id.
    """
    doc = await require_tenant_resource(
        session, model=Document, resource_id=document_id, ctx=ctx, resource_name="Document"
    )
    if body.playbook_id is not None:
        await require_tenant_resource(
            session, model=Playbook, resource_id=body.playbook_id, ctx=ctx, resource_name="Playbook"
        )

    job_id = uuid.uuid4()
    thread_id = f"{ctx.tenant_id}:{job_id}"
    job = WorkflowJob(
        id=job_id,
        tenant_id=ctx.tenant_id,
        matter_id=doc.matter_id,
        document_id=doc.id,
        workflow_type=body.workflow_type,
        status="PENDING",
        current_step="queued",
        thread_id=thread_id,
    )
    session.add(job)
    await session.flush()

    task_id = dispatcher.dispatch_workflow(
        tenant_id=str(ctx.tenant_id),
        job_id=str(job_id),
        playbook_id=str(body.playbook_id) if body.playbook_id else None,
        target_language=body.target_language,
        llm_provider=body.llm_provider,
    )
    job.celery_task_id = task_id
    await record_audit_log(
        session,
        tenant_id=ctx.tenant_id,
        actor_id=ctx.actor_id,
        action="workflow.started",
        resource_type="workflow_job",
        resource_id=job_id,
        metadata={"workflow_type": body.workflow_type, "task_id": task_id},
    )
    await session.commit()
    return WorkflowStartResponse(
        job_id=job_id, status=job.status, thread_id=thread_id, task_id=task_id
    )


@router.get("/workflows/{job_id}", response_model=WorkflowDetailResponse)
async def get_workflow(
    job_id: uuid.UUID,
    ctx: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
    mongo_repo: MongoRepository = Depends(get_mongo_repo),
) -> WorkflowDetailResponse:
    """Fetch workflow status, cost telemetry, and proposed/final redlines.

    Args:
        job_id: Requested WorkflowJob UUID.
        ctx: Authenticated tenant context.
        session: Injected async database session.
        mongo_repo: Injected MongoDB repository.

    Returns:
        WorkflowDetailResponse: Workflow state and MongoDB redline revisions.
    """
    job = await require_tenant_resource(
        session, model=WorkflowJob, resource_id=job_id, ctx=ctx, resource_name="WorkflowJob"
    )
    rev = mongo_repo.get_redline_revision(tenant_id=str(ctx.tenant_id), workflow_job_id=str(job.id))
    redlines = list(rev.get("items", [])) if rev else []
    return WorkflowDetailResponse(
        job_id=job.id,
        tenant_id=job.tenant_id,
        matter_id=job.matter_id,
        document_id=job.document_id,
        workflow_type=job.workflow_type,
        status=job.status,
        current_step=job.current_step,
        thread_id=job.thread_id,
        tokens_used=job.tokens_used,
        estimated_cost_usd=job.estimated_cost_usd,
        error_message=job.error_message,
        redlines=redlines,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


@router.get("/matters/{matter_id}/workflows", response_model=list[WorkflowDetailResponse])
async def list_matter_workflows(
    matter_id: uuid.UUID,
    ctx: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
    mongo_repo: MongoRepository = Depends(get_mongo_repo),
) -> list[WorkflowDetailResponse]:
    """List workflow jobs scoped to a verified matter.

    Args:
        matter_id: Owning matter UUID.
        ctx: Authenticated tenant context.
        session: Injected async database session.
        mongo_repo: Injected MongoDB repository.

    Returns:
        list[WorkflowDetailResponse]: Ordered workflow jobs for the matter.
    """
    await require_tenant_resource(
        session, model=Matter, resource_id=matter_id, ctx=ctx, resource_name="Matter"
    )
    stmt = (
        select(WorkflowJob)
        .where(WorkflowJob.tenant_id == ctx.tenant_id, WorkflowJob.matter_id == matter_id)
        .order_by(WorkflowJob.created_at.desc())
    )
    jobs = list((await session.execute(stmt)).scalars().all())
    results: list[WorkflowDetailResponse] = []
    for job in jobs:
        rev = mongo_repo.get_redline_revision(
            tenant_id=str(ctx.tenant_id), workflow_job_id=str(job.id)
        )
        results.append(
            WorkflowDetailResponse(
                job_id=job.id,
                tenant_id=job.tenant_id,
                matter_id=job.matter_id,
                document_id=job.document_id,
                workflow_type=job.workflow_type,
                status=job.status,
                current_step=job.current_step,
                thread_id=job.thread_id,
                tokens_used=job.tokens_used,
                estimated_cost_usd=job.estimated_cost_usd,
                error_message=job.error_message,
                redlines=list(rev.get("items", [])) if rev else [],
                created_at=job.created_at,
                updated_at=job.updated_at,
            )
        )
    return results


@router.post(
    "/workflows/{job_id}/approve",
    response_model=ApprovalResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def approve_workflow(
    job_id: uuid.UUID,
    body: ApprovalRequest,
    ctx: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
    dispatcher: TaskDispatcher = Depends(get_task_dispatcher),
) -> ApprovalResponse:
    """Submit a human-in-the-loop approval or rejection to resume an interrupted workflow.

    Args:
        job_id: Target WorkflowJob UUID currently in `AWAITING_APPROVAL` status.
        body: Reviewer decision payload.
        ctx: Authenticated tenant context.
        session: Injected async database session.
        dispatcher: Injected Celery/RabbitMQ task dispatcher.

    Returns:
        ApprovalResponse: Resumption confirmation and Celery task ID.
    """
    job = await require_tenant_resource(
        session, model=WorkflowJob, resource_id=job_id, ctx=ctx, resource_name="WorkflowJob"
    )
    if job.status != "AWAITING_APPROVAL":
        raise ProblemDetailsError(
            status_code=409,
            title="Conflict",
            detail=(
                f"Workflow job {job_id} is in status '{job.status}', expected AWAITING_APPROVAL."
            ),
            error_type="workflow-not-awaiting-approval",
        )

    job.status = "RESUMING"
    task_id = dispatcher.dispatch_resume(
        tenant_id=str(ctx.tenant_id),
        job_id=str(job.id),
        decision=body.decision,
        selected_redline_ids=body.selected_redline_ids,
        comment=body.comment,
    )
    job.celery_task_id = task_id
    await record_audit_log(
        session,
        tenant_id=ctx.tenant_id,
        actor_id=ctx.actor_id,
        action="workflow.resumed",
        resource_type="workflow_job",
        resource_id=job.id,
        metadata={
            "decision": body.decision,
            "selected_redline_ids": body.selected_redline_ids,
            "task_id": task_id,
        },
    )
    await session.commit()
    return ApprovalResponse(job_id=job.id, status=job.status, task_id=task_id)
