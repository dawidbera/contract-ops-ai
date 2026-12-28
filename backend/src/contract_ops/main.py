"""FastAPI application entrypoint for ContractOps AI."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from contract_ops.api.health import router as health_router
from contract_ops.core.config import get_settings


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application instance.

    Returns:
        FastAPI: Configured ASGI application with CORS and health routes.
    """
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description="Multi-tenant agentic legal workflow and document execution API.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health_router)
    return app


app = create_app()
