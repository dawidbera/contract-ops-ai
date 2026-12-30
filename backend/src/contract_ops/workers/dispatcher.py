"""Celery/RabbitMQ task dispatcher abstraction for FastAPI endpoints."""

from typing import Protocol

from celery import Celery

from contract_ops.core.config import Settings
from contract_ops.workers.celery_app import celery_app as configured_celery_app


class TaskDispatcher(Protocol):
    """Protocol for enqueuing asynchronous ingestion and workflow tasks."""

    def dispatch_ingestion(self, *, tenant_id: str, matter_id: str, document_id: str) -> str:
        """Enqueue a document ingestion job and return its task ID."""
        ...

    def dispatch_workflow(
        self,
        *,
        tenant_id: str,
        job_id: str,
        playbook_id: str | None,
        target_language: str | None,
        llm_provider: str | None,
    ) -> str:
        """Enqueue a LangGraph legal workflow job and return its task ID."""
        ...

    def dispatch_resume(
        self,
        *,
        tenant_id: str,
        job_id: str,
        decision: str,
        selected_redline_ids: list[str],
        comment: str | None,
    ) -> str:
        """Enqueue a workflow resumption job after human approval."""
        ...


class CeleryTaskDispatcher:
    """Dispatches tasks onto RabbitMQ queues via Celery `send_task`."""

    def __init__(self, settings: Settings) -> None:
        """Initialize a lightweight Celery client configured for RabbitMQ.

        Args:
            settings: Application settings containing RabbitMQ and Redis URLs.
        """
        self._app = Celery(
            "contract_ops",
            broker=settings.rabbitmq_url,
            backend=settings.redis_url,
        )
        self._app.conf.task_default_exchange = configured_celery_app.conf.task_default_exchange
        self._app.conf.task_default_exchange_type = (
            configured_celery_app.conf.task_default_exchange_type
        )
        self._app.conf.task_default_routing_key = (
            configured_celery_app.conf.task_default_routing_key
        )
        self._app.conf.task_queues = configured_celery_app.conf.task_queues
        self._app.conf.task_routes = configured_celery_app.conf.task_routes

    def dispatch_ingestion(self, *, tenant_id: str, matter_id: str, document_id: str) -> str:
        """Send an `ingest_document` message to the `ingestion` queue.

        Args:
            tenant_id: Tenant UUID string.
            matter_id: Matter UUID string.
            document_id: Document UUID string.

        Returns:
            str: Dispatched Celery task identifier.
        """
        result = self._app.send_task(
            "contract_ops.workers.tasks.ingest_document",
            kwargs={
                "tenant_id": tenant_id,
                "matter_id": matter_id,
                "document_id": document_id,
            },
            queue="ingestion",
        )
        return str(result.id)

    def dispatch_workflow(
        self,
        *,
        tenant_id: str,
        job_id: str,
        playbook_id: str | None,
        target_language: str | None,
        llm_provider: str | None,
    ) -> str:
        """Send a `run_legal_workflow` message to the `llm_workflows` queue.

        Args:
            tenant_id: Tenant UUID string.
            job_id: WorkflowJob UUID string.
            playbook_id: Optional Playbook UUID string.
            target_language: Optional translation target language.
            llm_provider: Optional LLM provider override.

        Returns:
            str: Dispatched Celery task identifier.
        """
        result = self._app.send_task(
            "contract_ops.workers.tasks.run_legal_workflow",
            kwargs={
                "tenant_id": tenant_id,
                "job_id": job_id,
                "playbook_id": playbook_id,
                "target_language": target_language,
                "llm_provider": llm_provider,
            },
            queue="llm_workflows",
        )
        return str(result.id)

    def dispatch_resume(
        self,
        *,
        tenant_id: str,
        job_id: str,
        decision: str,
        selected_redline_ids: list[str],
        comment: str | None,
    ) -> str:
        """Send a `resume_legal_workflow` message to the `llm_workflows` queue.

        Args:
            tenant_id: Tenant UUID string.
            job_id: WorkflowJob UUID string.
            decision: Approval decision (`approve` or `reject`).
            selected_redline_ids: Selected redline identifiers.
            comment: Optional reviewer comment.

        Returns:
            str: Dispatched Celery task identifier.
        """
        result = self._app.send_task(
            "contract_ops.workers.tasks.resume_legal_workflow",
            kwargs={
                "tenant_id": tenant_id,
                "job_id": job_id,
                "decision": decision,
                "selected_redline_ids": selected_redline_ids,
                "comment": comment,
            },
            queue="llm_workflows",
        )
        return str(result.id)
