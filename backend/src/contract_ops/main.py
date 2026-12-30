"""FastAPI application entrypoint for ContractOps AI."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from contract_ops.api.health import router as health_router
from contract_ops.api.matters import router as workspace_router
from contract_ops.api.realtime import router as realtime_router
from contract_ops.api.workflows import router as workflows_router
from contract_ops.core.config import get_settings
from contract_ops.core.errors import register_exception_handlers
from contract_ops.core.telemetry import metrics_router, setup_telemetry


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application instance.

    Returns:
        FastAPI: Configured ASGI application with CORS, OTel, Prometheus, and API routes.
    """
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description="Multi-tenant agentic legal workflow and document execution API.",
    )
    register_exception_handlers(app)
    setup_telemetry(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health_router)
    app.include_router(metrics_router)
    app.include_router(workspace_router)
    app.include_router(workflows_router)
    app.include_router(realtime_router)
    return app


app = create_app()
