"""SSE hybrid RAG query endpoint and WebSocket real-time matter progress hub."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from contract_ops.ai.rag import generate_grounded_tokens, hybrid_search_matter_chunks
from contract_ops.api.deps import require_tenant_resource
from contract_ops.core.config import Settings, get_settings
from contract_ops.core.security import (
    TenantContext,
    decode_access_token,
    get_tenant_context,
)
from contract_ops.db.models import Matter
from contract_ops.db.postgres_repo import ensure_tenant, get_tenant_matter, record_audit_log
from contract_ops.db.session import get_async_session_factory, get_db_session
from contract_ops.domain.schemas import MatterQueryRequest
from contract_ops.workers.events import matter_channel

router = APIRouter(tags=["realtime-rag"])


def _sse_event(event: str, data: dict[str, object]) -> str:
    """Format a Server-Sent Event frame."""
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@router.post("/api/v1/matters/{matter_id}/query")
async def query_matter_rag(
    matter_id: uuid.UUID,
    body: MatterQueryRequest,
    ctx: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> StreamingResponse:
    """Execute tenant-scoped hybrid RAG search and stream citations + answer over SSE.

    Args:
        matter_id: Target matter UUID.
        body: Query payload containing search question and `top_k`.
        ctx: Authenticated tenant context.
        session: Injected async database session.
        settings: Injected runtime settings.

    Returns:
        StreamingResponse: `text/event-stream` yielding `citation`, `token`, and `done` events.
    """
    await require_tenant_resource(
        session, model=Matter, resource_id=matter_id, ctx=ctx, resource_name="Matter"
    )
    citations = await hybrid_search_matter_chunks(
        session,
        settings,
        tenant_id=ctx.tenant_id,
        matter_id=matter_id,
        query=body.query,
        top_k=body.top_k,
    )

    async def _event_stream() -> AsyncIterator[str]:
        """Yield citation, token delta, and completion frames over SSE."""
        for cit in citations:
            yield _sse_event(
                "citation",
                {
                    "chunk_id": cit.chunk_id,
                    "document_id": cit.document_id,
                    "clause_ref": cit.clause_ref,
                    "page_number": cit.page_number,
                    "excerpt": cit.excerpt,
                    "score": cit.score,
                },
            )
        tokens_count = 0
        for delta in generate_grounded_tokens(body.query, citations):
            tokens_count += 1
            yield _sse_event("token", {"delta": delta})
            # Yield control between tokens so Starlette flushes SSE frames incrementally.
            await asyncio.sleep(0)
        yield _sse_event(
            "done",
            {
                "citation_count": len(citations),
                "tokens_used": tokens_count,
                "provider": settings.llm_provider,
            },
        )

    # X-Accel-Buffering: no disables proxy response buffering for real-time SSE delivery.
    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.websocket("/ws/matters/{matter_id}")
async def matter_progress_ws(
    websocket: WebSocket,
    matter_id: uuid.UUID,
    token: str | None = Query(default=None),
    tenant_id: str | None = Query(default=None),
) -> None:
    """Stream real-time Celery and LangGraph progress events for a tenant-owned matter.

    Validates bearer JWT (`?token=`) or dev `tenant_id` (`?tenant_id=` / `X-Tenant-ID`)
    and enforces tenant ownership before subscribing to Redis Pub/Sub.

    Args:
        websocket: Incoming FastAPI WebSocket connection.
        matter_id: Target matter UUID.
        token: Optional bearer JWT passed as query parameter.
        tenant_id: Optional tenant UUID passed in local/test mode.
    """
    settings = get_settings()
    resolved_ctx: TenantContext | None = None

    # Use HTTP-aligned 44xx WebSocket close codes (4400/4401/4403/4404) for auth/access errors.
    if token:
        try:
            resolved_ctx = decode_access_token(token, settings)
        except Exception:
            await websocket.close(code=4401)
            return
    elif settings.app_env in ("local", "test"):
        raw_tid = tenant_id or websocket.headers.get("x-tenant-id")
        if raw_tid:
            try:
                resolved_ctx = TenantContext(
                    tenant_id=uuid.UUID(raw_tid), actor_id=None, role="counsel"
                )
            except ValueError:
                await websocket.close(code=4400)
                return

    if resolved_ctx is None:
        await websocket.close(code=4401)
        return

    factory = get_async_session_factory(settings)
    async with factory() as session:
        matter = await session.get(Matter, matter_id)
        if matter is None:
            await websocket.close(code=4404)
            return
        owned = await get_tenant_matter(
            session, tenant_id=resolved_ctx.tenant_id, matter_id=matter_id
        )
        if owned is None:
            await ensure_tenant(session, tenant_id=resolved_ctx.tenant_id)
            await record_audit_log(
                session,
                tenant_id=resolved_ctx.tenant_id,
                actor_id=resolved_ctx.actor_id,
                action="auth.ws_cross_tenant_denied",
                resource_type="matter",
                resource_id=matter_id,
            )
            await session.commit()
            await websocket.close(code=4403)
            return

    await websocket.accept()
    channel_name = matter_channel(str(resolved_ctx.tenant_id), str(matter_id))
    redis_client = aioredis.from_url(settings.redis_url, decode_responses=True)
    pubsub = redis_client.pubsub()
    await pubsub.subscribe(channel_name)

    await websocket.send_json(
        {
            "event": "ws.connected",
            "tenant_id": str(resolved_ctx.tenant_id),
            "matter_id": str(matter_id),
            "channel": channel_name,
        }
    )

    async def _forward_redis() -> None:
        """Forward Redis Pub/Sub matter events to the connected WebSocket client."""
        async for message in pubsub.listen():
            if message.get("type") == "message":
                data = json.loads(str(message["data"]))
                await websocket.send_json(data)

    # Keep receive_text() running alongside the Pub/Sub forwarder to detect client disconnects.
    forward_task = asyncio.create_task(_forward_redis())
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        forward_task.cancel()
        await pubsub.unsubscribe(channel_name)
        await pubsub.aclose()
        await redis_client.aclose()
