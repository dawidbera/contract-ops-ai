"""SQLAlchemy async and sync engine/session factories."""

from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session, sessionmaker

from contract_ops.core.config import Settings, get_settings

_async_engine: AsyncEngine | None = None
_async_session_factory: async_sessionmaker[AsyncSession] | None = None
_sync_engine: Engine | None = None
_sync_session_factory: sessionmaker[Session] | None = None


def get_async_engine(settings: Settings | None = None) -> AsyncEngine:
    """Return or initialize the singleton async SQLAlchemy engine.

    Args:
        settings: Optional settings override; defaults to cached Settings.

    Returns:
        AsyncEngine: Configured async engine for FastAPI handlers.
    """
    global _async_engine
    if _async_engine is None:
        cfg = settings or get_settings()
        _async_engine = create_async_engine(cfg.database_url, pool_pre_ping=True)
    return _async_engine


def get_async_session_factory(
    settings: Settings | None = None,
) -> async_sessionmaker[AsyncSession]:
    """Return or initialize the async session factory.

    Args:
        settings: Optional settings override.

    Returns:
        async_sessionmaker[AsyncSession]: Sessionmaker bound to the async engine.
    """
    global _async_session_factory
    if _async_session_factory is None:
        _async_session_factory = async_sessionmaker(
            get_async_engine(settings),
            expire_on_commit=False,
        )
    return _async_session_factory


def get_sync_engine(settings: Settings | None = None) -> Engine:
    """Return or initialize the singleton sync SQLAlchemy engine for workers and Alembic.

    Args:
        settings: Optional settings override.

    Returns:
        Engine: Configured sync SQLAlchemy engine.
    """
    global _sync_engine
    if _sync_engine is None:
        cfg = settings or get_settings()
        _sync_engine = create_engine(cfg.sync_database_url, pool_pre_ping=True)
    return _sync_engine


def get_sync_session_factory(settings: Settings | None = None) -> sessionmaker[Session]:
    """Return or initialize the sync session factory.

    Args:
        settings: Optional settings override.

    Returns:
        sessionmaker[Session]: Sync sessionmaker bound to the sync engine.
    """
    global _sync_session_factory
    if _sync_session_factory is None:
        _sync_session_factory = sessionmaker(
            get_sync_engine(settings),
            expire_on_commit=False,
        )
    return _sync_session_factory


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding an async database session.

    Yields:
        AsyncSession: Managed async SQLAlchemy session.
    """
    factory = get_async_session_factory()
    async with factory() as session:
        yield session


@contextmanager
def sync_session_scope(settings: Settings | None = None) -> Iterator[Session]:
    """Context manager providing a transactional sync session for Celery workers.

    Args:
        settings: Optional settings override.

    Yields:
        Session: Committed on clean exit, rolled back on exception.
    """
    factory = get_sync_session_factory(settings)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


async def dispose_engines() -> None:
    """Dispose cached async and sync engines during shutdown or test teardown."""
    global _async_engine, _async_session_factory, _sync_engine, _sync_session_factory
    if _async_engine is not None:
        await _async_engine.dispose()
        _async_engine = None
        _async_session_factory = None
    if _sync_engine is not None:
        _sync_engine.dispose()
        _sync_engine = None
        _sync_session_factory = None
