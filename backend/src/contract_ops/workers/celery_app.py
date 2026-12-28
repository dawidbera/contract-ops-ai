"""Celery application and RabbitMQ queue/DLQ topology configuration."""

from celery import Celery
from kombu.entity import Exchange, Queue

from contract_ops.core.config import get_settings

settings = get_settings()

dlx_exchange = Exchange("contractops.dlx", type="direct", durable=True)  # type: ignore[no-untyped-call]
default_exchange = Exchange("contractops.tasks", type="direct", durable=True)  # type: ignore[no-untyped-call]

celery_app = Celery(
    "contract_ops",
    broker=settings.rabbitmq_url,
    backend=settings.redis_url,
    include=["contract_ops.workers.tasks"],
)

celery_app.conf.update(
    task_default_exchange="contractops.tasks",
    task_default_exchange_type="direct",
    task_default_routing_key="ingestion",
    task_queues=(
        Queue(  # type: ignore[no-untyped-call]
            "ingestion",
            exchange=default_exchange,
            routing_key="ingestion",
            durable=True,
            queue_arguments={
                "x-dead-letter-exchange": "contractops.dlx",
                "x-dead-letter-routing-key": "dlq",
            },
        ),
        Queue(  # type: ignore[no-untyped-call]
            "llm_workflows",
            exchange=default_exchange,
            routing_key="llm_workflows",
            durable=True,
            queue_arguments={
                "x-dead-letter-exchange": "contractops.dlx",
                "x-dead-letter-routing-key": "dlq",
            },
        ),
        Queue(  # type: ignore[no-untyped-call]
            "dlq",
            exchange=dlx_exchange,
            routing_key="dlq",
            durable=True,
        ),
    ),
    task_routes={
        "contract_ops.workers.tasks.ingest_document": {
            "queue": "ingestion",
            "routing_key": "ingestion",
        },
        "contract_ops.workers.tasks.run_legal_workflow": {
            "queue": "llm_workflows",
            "routing_key": "llm_workflows",
        },
        "contract_ops.workers.tasks.resume_legal_workflow": {
            "queue": "llm_workflows",
            "routing_key": "llm_workflows",
        },
    },
    # Acknowledge after execution and prefetch=1 so slow LLM/ingestion tasks aren't hoarded or lost.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
)
