"""Multi-tenant JWT authentication and RBAC context extraction."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from fastapi import Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from contract_ops.core.config import Settings, get_settings
from contract_ops.core.errors import ProblemDetailsError
from contract_ops.db.postgres_repo import ensure_tenant, record_audit_log
from contract_ops.db.session import get_db_session


@dataclass(frozen=True, slots=True)
class TenantContext:
    """Authenticated tenant and actor context attached to each API/WS request."""

    tenant_id: uuid.UUID
    actor_id: uuid.UUID | None
    role: str


def create_access_token(
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID | None = None,
    role: str = "counsel",
    settings: Settings | None = None,
    expires_minutes: int = 120,
) -> str:
    """Create a signed HS256 JWT containing tenant_id and RBAC role claims.

    Args:
        tenant_id: Tenant UUID bound to the token.
        actor_id: Optional user UUID.
        role: RBAC role (`admin`, `counsel`, `paralegal`, `viewer`).
        settings: Optional settings override.
        expires_minutes: Token lifetime in minutes.

    Returns:
        str: Encoded JWT string.
    """
    cfg = settings or get_settings()
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "tenant_id": str(tenant_id),
        "sub": str(actor_id) if actor_id else str(tenant_id),
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=expires_minutes)).timestamp()),
    }
    return jwt.encode(payload, cfg.jwt_secret, algorithm=cfg.jwt_algorithm)


def decode_access_token(token: str, settings: Settings) -> TenantContext:
    """Decode and validate a bearer JWT into a TenantContext.

    Args:
        token: Raw JWT string without `Bearer ` prefix.
        settings: Runtime settings holding JWT secret and algorithm.

    Returns:
        TenantContext: Validated tenant, actor, and role.

    Raises:
        ProblemDetailsError: With HTTP 401 if token is expired, malformed, or lacks tenant_id.
    """
    try:
        claims = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        tenant_raw = claims.get("tenant_id")
        if not isinstance(tenant_raw, str):
            raise ValueError("Missing tenant_id claim")
        tenant_id = uuid.UUID(tenant_raw)
        sub_raw = claims.get("sub")
        actor_id = uuid.UUID(sub_raw) if isinstance(sub_raw, str) else None
        role = str(claims.get("role", "counsel"))
        return TenantContext(tenant_id=tenant_id, actor_id=actor_id, role=role)
    except Exception as exc:
        raise ProblemDetailsError(
            status_code=401,
            title="Unauthorized",
            detail="Invalid or expired authentication token.",
            error_type="invalid-token",
        ) from exc


async def get_tenant_context(
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-ID"),
    x_user_role: str = Header(default="counsel", alias="X-User-Role"),
    settings: Settings = Depends(get_settings),
    session: AsyncSession = Depends(get_db_session),
) -> TenantContext:
    """Resolve and enforce tenant context from JWT and/or `X-Tenant-ID` headers.

    In `local` and `test` environments, `X-Tenant-ID` alone is accepted for rapid
    workspace usage. When both a JWT and `X-Tenant-ID` are supplied, any mismatch
    raises HTTP 403 and writes a cross-tenant audit log entry.

    Args:
        authorization: Optional `Bearer <token>` header.
        x_tenant_id: Optional `X-Tenant-ID` UUID header.
        x_user_role: Optional dev role header when authenticating via `X-Tenant-ID` only.
        settings: Injected application settings.
        session: Injected async database session for audit logging.

    Returns:
        TenantContext: Verified tenant identity and role.
    """
    header_tenant_uuid: uuid.UUID | None = None
    if x_tenant_id is not None:
        try:
            header_tenant_uuid = uuid.UUID(x_tenant_id)
        except ValueError as exc:
            raise ProblemDetailsError(
                status_code=400,
                title="Bad Request",
                detail="X-Tenant-ID must be a valid UUID.",
                error_type="invalid-tenant-header",
            ) from exc

    if authorization is not None:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise ProblemDetailsError(
                status_code=401,
                title="Unauthorized",
                detail="Authorization header must use Bearer token scheme.",
                error_type="invalid-auth-header",
            )
        ctx = decode_access_token(token.strip(), settings)
        if header_tenant_uuid is not None and header_tenant_uuid != ctx.tenant_id:
            await ensure_tenant(session, tenant_id=ctx.tenant_id)
            await record_audit_log(
                session,
                tenant_id=ctx.tenant_id,
                actor_id=ctx.actor_id,
                action="auth.cross_tenant_header_denied",
                resource_type="tenant",
                resource_id=header_tenant_uuid,
                metadata={"header_tenant_id": str(header_tenant_uuid)},
            )
            await session.commit()
            raise ProblemDetailsError(
                status_code=403,
                title="Forbidden",
                detail="X-Tenant-ID header does not match authenticated token tenant.",
                error_type="tenant-isolation-violation",
            )
        return ctx

    if settings.app_env in ("local", "test") and header_tenant_uuid is not None:
        return TenantContext(tenant_id=header_tenant_uuid, actor_id=None, role=x_user_role)

    raise ProblemDetailsError(
        status_code=401,
        title="Unauthorized",
        detail="Authentication credentials or X-Tenant-ID header required.",
        error_type="missing-credentials",
    )
