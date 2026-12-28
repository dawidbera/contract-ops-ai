"""Redis Pub/Sub real-time event emitter and distributed lock helpers."""

import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import redis


def matter_channel(tenant_id: str, matter_id: str) -> str:
    """Build the tenant-scoped Redis Pub/Sub channel for a matter.

    Args:
        tenant_id: Owning tenant UUID string.
        matter_id: Matter UUID string.

    Returns:
        str: Channel name `matter_events:{tenant_id}:{matter_id}`.
    """
    return f"matter_events:{tenant_id}:{matter_id}"


def publish_matter_event(
    redis_url: str,
    *,
    tenant_id: str,
    matter_id: str,
    event: str,
    status: str,
    step: str = "",
    job_id: str | None = None,
    document_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    """Publish a JSON workflow or ingestion progress event to Redis Pub/Sub.

    Args:
        redis_url: Redis connection URL.
        tenant_id: Owning tenant UUID string.
        matter_id: Matter UUID string.
        event: Event type name (e.g. `document.ready`, `workflow.step.started`).
        status: Lifecycle status string.
        step: Current pipeline or LangGraph node name.
        job_id: Optional WorkflowJob UUID string.
        document_id: Optional Document UUID string.
        payload: Optional structured event payload.
    """
    envelope: dict[str, Any] = {
        "event": event,
        "tenant_id": tenant_id,
        "matter_id": matter_id,
        "job_id": job_id,
        "document_id": document_id,
        "step": step,
        "status": status,
        "payload": payload or {},
        "timestamp": datetime.now(UTC).isoformat(),
    }
    client = redis.from_url(redis_url, decode_responses=True)
    try:
        client.publish(matter_channel(tenant_id, matter_id), json.dumps(envelope))
    finally:
        client.close()


@contextmanager
def redis_distributed_lock(
    redis_url: str,
    lock_key: str,
    ttl_seconds: int = 120,
) -> Iterator[bool]:
    """Acquire a best-effort Redis NX distributed lock and release safely if owned.

    Args:
        redis_url: Redis connection URL.
        lock_key: Unique lock key name.
        ttl_seconds: Automatic expiration TTL in seconds.

    Yields:
        bool: True if lock was acquired, False if already held by another worker.
    """
    client = redis.from_url(redis_url, decode_responses=True)
    token = uuid.uuid4().hex
    acquired = bool(client.set(lock_key, token, nx=True, ex=ttl_seconds))
    try:
        yield acquired
    finally:
        if acquired:
            # Verify ownership token before deleting so an expired lock isn't stolen away.
            current = client.get(lock_key)
            if current == token:
                client.delete(lock_key)
        client.close()
