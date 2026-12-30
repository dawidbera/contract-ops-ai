"""OpenTelemetry tracing and Prometheus metrics instrumentation for ContractOps AI."""

import pika
from fastapi import APIRouter, FastAPI, Response
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

from contract_ops.core.config import get_settings

CELERY_TASK_DURATION_SECONDS = Histogram(
    "contractops_celery_task_duration_seconds",
    "Execution duration of Celery background tasks in seconds",
    labelnames=("task_name", "status"),
)

LLM_TOKENS_TOTAL = Counter(
    "contractops_llm_tokens_total",
    "Cumulative LLM tokens consumed across workflows",
    labelnames=("provider", "direction"),
)

LLM_COST_USD_TOTAL = Counter(
    "contractops_llm_cost_usd_total",
    "Cumulative estimated LLM spend in USD",
    labelnames=("provider",),
)

PII_REDACTIONS_TOTAL = Counter(
    "contractops_pii_redactions_total",
    "Total PII entities masked prior to external LLM invocation",
    labelnames=("category",),
)

QUEUE_DEPTH_GAUGE = Gauge(
    "contractops_queue_depth",
    "Current message count in RabbitMQ Celery queues",
    labelnames=("queue_name",),
)

_TELEMETRY_INITIALIZED = False

metrics_router = APIRouter(tags=["observability"])


def setup_telemetry(app: FastAPI) -> None:
    """Configure OpenTelemetry TracerProvider and instrument FastAPI once.

    Args:
        app: FastAPI application instance to instrument.
    """
    global _TELEMETRY_INITIALIZED
    if not _TELEMETRY_INITIALIZED:
        provider = TracerProvider(resource=Resource.create({"service.name": "contract-ops-ai"}))
        trace.set_tracer_provider(provider)
        _TELEMETRY_INITIALIZED = True
    FastAPIInstrumentor.instrument_app(app)


def refresh_queue_depth_metrics() -> dict[str, int]:
    """Query RabbitMQ passive queue message counts and update Prometheus gauges.

    Returns:
        dict[str, int]: Map of queue name to ready message count (0 when unreachable).
    """
    settings = get_settings()
    depths: dict[str, int] = {"ingestion": 0, "llm_workflows": 0, "dlq": 0}
    try:
        params = pika.URLParameters(settings.rabbitmq_url)
        if not params.virtual_host:
            params.virtual_host = "/"
        params.socket_timeout = 1.0
        conn = pika.BlockingConnection(params)
        try:
            channel = conn.channel()
            for qname in depths:
                try:
                    res = channel.queue_declare(queue=qname, passive=True)
                    depths[qname] = int(res.method.message_count or 0)
                except Exception:
                    depths[qname] = 0
        finally:
            conn.close()
    except Exception:
        pass

    for qname, count in depths.items():
        QUEUE_DEPTH_GAUGE.labels(queue_name=qname).set(count)
    return depths


@metrics_router.get("/metrics")
async def prometheus_metrics() -> Response:
    """Expose Prometheus metrics including live RabbitMQ queue depth gauges.

    Returns:
        Response: OpenMetrics/Prometheus text exposition payload.
    """
    refresh_queue_depth_metrics()
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
