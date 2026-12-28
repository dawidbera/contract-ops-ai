"""RFC 7807 Problem Details exceptions and FastAPI error handlers."""

import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel


class ProblemDetails(BaseModel):
    """RFC 7807 error payload returned by all 4xx/5xx API responses."""

    type: str
    title: str
    status: int
    detail: str
    trace_id: str


class ProblemDetailsError(Exception):
    """Domain or HTTP error rendered as an RFC 7807 Problem Details JSON response."""

    def __init__(
        self,
        *,
        status_code: int,
        title: str,
        detail: str,
        error_type: str,
        trace_id: str | None = None,
    ) -> None:
        """Initialize a structured RFC 7807 error.

        Args:
            status_code: HTTP status code (4xx/5xx).
            title: Short human-readable summary.
            detail: Specific explanation of the error occurrence.
            error_type: URI identifier slug under `https://contractops.local/errors/`.
            trace_id: Optional distributed trace ID; generated if omitted.
        """
        super().__init__(detail)
        self.status_code = status_code
        self.title = title
        self.detail = detail
        self.error_type = (
            error_type
            if error_type.startswith("http")
            else f"https://contractops.local/errors/{error_type}"
        )
        self.trace_id = trace_id or uuid.uuid4().hex


def register_exception_handlers(app: FastAPI) -> None:
    """Attach RFC 7807 exception handlers to the FastAPI application.

    Args:
        app: Target FastAPI instance.
    """

    @app.exception_handler(ProblemDetailsError)
    async def _handle_problem_details(request: Request, exc: ProblemDetailsError) -> JSONResponse:
        """Render domain `ProblemDetailsError` exceptions as RFC 7807 JSON."""
        trace_id = request.headers.get("X-Trace-ID") or exc.trace_id
        payload = ProblemDetails(
            type=exc.error_type,
            title=exc.title,
            status=exc.status_code,
            detail=exc.detail,
            trace_id=trace_id,
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=payload.model_dump(),
            media_type="application/problem+json",
        )

    @app.exception_handler(HTTPException)
    async def _handle_http_exception(request: Request, exc: HTTPException) -> JSONResponse:
        """Render framework `HTTPException` errors using the RFC 7807 envelope."""
        trace_id = request.headers.get("X-Trace-ID") or uuid.uuid4().hex
        payload = ProblemDetails(
            type="https://contractops.local/errors/http-error",
            title=f"HTTP {exc.status_code}",
            status=exc.status_code,
            detail=str(exc.detail),
            trace_id=trace_id,
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=payload.model_dump(),
            media_type="application/problem+json",
        )
