"""Shared integration test fixtures (Alembic migrations, DB cleanup, settings)."""

import subprocess
from pathlib import Path

import pytest

from contract_ops.core.config import Settings, get_settings
from contract_ops.db.session import dispose_engines


@pytest.fixture(scope="session", autouse=True)
def apply_alembic_migrations() -> None:
    """Run Alembic upgrade head once before executing integration tests."""
    backend_dir = Path(__file__).resolve().parents[2]
    alembic_bin = backend_dir / ".venv" / "bin" / "alembic"
    executable = str(alembic_bin) if alembic_bin.exists() else "alembic"
    subprocess.run([executable, "upgrade", "head"], cwd=backend_dir, check=True)


@pytest.fixture
def settings() -> Settings:
    """Return fresh application settings for integration tests."""
    get_settings.cache_clear()
    return get_settings()


@pytest.fixture(autouse=True)
async def _cleanup_db_engines() -> object:
    """Ensure async/sync SQLAlchemy pools are cleanly disposed around each test."""
    yield
    await dispose_engines()
