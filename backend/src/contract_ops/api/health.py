"""Health and dependency readiness probes."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Literal

import pika
import redis.asyncio as aioredis
from azure.storage.blob import BlobServiceClient
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from pymongo import MongoClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from contract_ops.core.config import Settings, get_settings

DependencyStatus = Literal["ok", "unavailable"]


class HealthResponse(BaseModel):
    """Structured liveness and dependency readiness response."""

    status: Literal["ok", "degraded"]
    service: str
    environment: str
    dependencies: dict[str, DependencyStatus]


async def _probe_postgres(settings: Settings) -> DependencyStatus:
    """Check PostgreSQL connectivity with a lightweight SELECT 1 query.

    Args:
        settings: Runtime configuration containing database DSN.

    Returns:
        DependencyStatus: 'ok' if reachable, otherwise 'unavailable'.
    """
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    try:
        async with asyncio.timeout(settings.probe_timeout_seconds):
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        return "ok"
    except Exception:
        return "unavailable"
    finally:
        await engine.dispose()


async def _probe_mongodb(settings: Settings) -> DependencyStatus:
    """Check MongoDB reachability via admin ping command.

    Args:
        settings: Runtime configuration containing MongoDB URI.

    Returns:
        DependencyStatus: 'ok' if reachable, otherwise 'unavailable'.
    """

    def _ping() -> DependencyStatus:
        client: MongoClient[dict[str, object]] = MongoClient(
            settings.mongodb_uri,
            serverSelectionTimeoutMS=int(settings.probe_timeout_seconds * 1000),
        )
        try:
            client.admin.command("ping")
            return "ok"
        except Exception:
            return "unavailable"
        finally:
            client.close()

    return await asyncio.to_thread(_ping)


async def _probe_rabbitmq(settings: Settings) -> DependencyStatus:
    """Check RabbitMQ broker connectivity using a blocking AMQP handshake.

    Args:
        settings: Runtime configuration containing RabbitMQ AMQP URL.

    Returns:
        DependencyStatus: 'ok' if reachable, otherwise 'unavailable'.
    """

    def _ping() -> DependencyStatus:
        try:
            params = pika.URLParameters(settings.rabbitmq_url)
            if not params.virtual_host:
                params.virtual_host = "/"
            params.socket_timeout = settings.probe_timeout_seconds
            params.blocked_connection_timeout = settings.probe_timeout_seconds
            connection = pika.BlockingConnection(params)
            connection.close()
            return "ok"
        except Exception:
            return "unavailable"

    return await asyncio.to_thread(_ping)


async def _probe_redis(settings: Settings) -> DependencyStatus:
    """Check Redis connectivity using PING.

    Args:
        settings: Runtime configuration containing Redis URL.

    Returns:
        DependencyStatus: 'ok' if reachable, otherwise 'unavailable'.
    """
    client = aioredis.from_url(
        settings.redis_url,
        socket_connect_timeout=settings.probe_timeout_seconds,
        socket_timeout=settings.probe_timeout_seconds,
    )
    try:
        async with asyncio.timeout(settings.probe_timeout_seconds):
            await client.ping()
        return "ok"
    except Exception:
        return "unavailable"
    finally:
        await client.aclose()


async def _probe_blob(settings: Settings) -> DependencyStatus:
    """Check Azure Blob / Azurite reachability by listing service properties.

    Args:
        settings: Runtime configuration containing Azure Storage credentials.

    Returns:
        DependencyStatus: 'ok' if reachable, otherwise 'unavailable'.
    """

    def _ping() -> DependencyStatus:
        try:
            if settings.azure_storage_connection_string:
                client = BlobServiceClient.from_connection_string(
                    settings.azure_storage_connection_string,
                    connection_timeout=settings.probe_timeout_seconds,
                )
            else:
                return "unavailable"
            client.get_service_properties(timeout=int(max(1, settings.probe_timeout_seconds)))
            return "ok"
        except Exception:
            return "unavailable"

    return await asyncio.to_thread(_ping)


ProbeCallable = Callable[[Settings], Awaitable[DependencyStatus]]


async def run_dependency_probes(
    settings: Settings,
    probes: dict[str, ProbeCallable] | None = None,
) -> dict[str, DependencyStatus]:
    """Execute all infrastructure dependency probes concurrently.

    Args:
        settings: Active application settings.
        probes: Optional mapping of dependency names to probe coroutines for testing.

    Returns:
        dict[str, DependencyStatus]: Map of dependency name to readiness status.
    """
    active_probes = probes or {
        "postgres": _probe_postgres,
        "mongodb": _probe_mongodb,
        "rabbitmq": _probe_rabbitmq,
        "redis": _probe_redis,
        "blob": _probe_blob,
    }
    names = list(active_probes.keys())
    results = await asyncio.gather(*(active_probes[name](settings) for name in names))
    return dict(zip(names, results, strict=True))


def get_probe_runner() -> Callable[[Settings], Awaitable[dict[str, DependencyStatus]]]:
    """Return the default dependency probe runner for FastAPI dependency injection.

    Returns:
        Callable: Async function returning dependency probe statuses.
    """
    return run_dependency_probes


router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health_check(
    settings: Settings = Depends(get_settings),
    probe_runner: Callable[[Settings], Awaitable[dict[str, DependencyStatus]]] = Depends(
        get_probe_runner
    ),
) -> HealthResponse:
    """Return service liveness and downstream dependency readiness.

    Args:
        settings: Injected application settings.
        probe_runner: Injected async probe runner.

    Returns:
        HealthResponse: Overall health status and per-dependency readiness map.
    """
    dependencies = await probe_runner(settings)
    overall: Literal["ok", "degraded"] = (
        "ok" if all(state == "ok" for state in dependencies.values()) else "degraded"
    )
    return HealthResponse(
        status=overall,
        service=settings.app_name,
        environment=settings.app_env,
        dependencies=dependencies,
    )
