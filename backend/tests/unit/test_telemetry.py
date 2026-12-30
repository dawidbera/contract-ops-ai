"""Unit tests for Prometheus metrics and OpenTelemetry setup."""

from fastapi.testclient import TestClient

from contract_ops.main import create_app


def test_metrics_endpoint_exposes_contractops_series() -> None:
    """Verify GET /metrics exports Prometheus counters, histograms, and queue gauges."""
    app = create_app()
    client = TestClient(app)
    resp = client.get("/metrics")
    assert resp.status_code == 200
    body = resp.text
    assert "contractops_celery_task_duration_seconds" in body
    assert "contractops_queue_depth" in body
    assert "contractops_llm_tokens_total" in body
    assert "contractops_pii_redactions_total" in body
