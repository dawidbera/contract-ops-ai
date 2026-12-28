"""Unit tests for configuration and /health endpoint."""

from fastapi.testclient import TestClient

from contract_ops.api.health import DependencyStatus, get_probe_runner
from contract_ops.core.config import Settings, get_settings
from contract_ops.main import create_app


def test_settings_defaults_to_zero_cost_mock_mode() -> None:
    """Ensure default Settings values use mock LLM provider and local emulators."""
    get_settings.cache_clear()
    settings = Settings()
    assert settings.app_name == "ContractOps AI"
    assert settings.llm_provider == "mock"
    assert settings.embedding_dim == 384
    assert "devstoreaccount1" in settings.azure_storage_connection_string


def test_health_endpoint_ok_when_all_probes_pass() -> None:
    """Verify GET /health returns status='ok' when every dependency reports 'ok'."""
    app = create_app()

    async def fake_probes(_: Settings) -> dict[str, DependencyStatus]:
        return {
            "postgres": "ok",
            "mongodb": "ok",
            "rabbitmq": "ok",
            "redis": "ok",
            "blob": "ok",
        }

    app.dependency_overrides[get_probe_runner] = lambda: fake_probes
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["service"] == "ContractOps AI"
    assert payload["dependencies"] == {
        "postgres": "ok",
        "mongodb": "ok",
        "rabbitmq": "ok",
        "redis": "ok",
        "blob": "ok",
    }


def test_health_endpoint_degraded_when_dependency_unavailable() -> None:
    """Verify GET /health degrades gracefully if any dependency probe fails."""
    app = create_app()

    async def fake_probes(_: Settings) -> dict[str, DependencyStatus]:
        return {
            "postgres": "ok",
            "mongodb": "unavailable",
            "rabbitmq": "ok",
            "redis": "ok",
            "blob": "ok",
        }

    app.dependency_overrides[get_probe_runner] = lambda: fake_probes
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "degraded"
    assert payload["dependencies"]["mongodb"] == "unavailable"
