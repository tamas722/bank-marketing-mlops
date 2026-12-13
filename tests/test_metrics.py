"""The service's Prometheus metrics (HW4 R6): bounded labels, chosen buckets. No server needed."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry

from mlops_project.api import create_app
from mlops_project.records import EXAMPLE_RECORD


@pytest.fixture
def served(synthetic_model):
    registry = CollectorRegistry()
    return TestClient(create_app(registry=registry)), registry


def _value(registry, name, **labels):
    return registry.get_sample_value(name, labels)


def _series(registry, name):
    return [s for metric in registry.collect() for s in metric.samples if s.name == name]


def test_two_unknown_paths_make_one_series_not_two(served):
    """A raw path as a label would give every typo and every scanner its own time series."""
    client, registry = served
    assert client.get("/no-such-page").status_code == 404
    assert client.get("/wp-admin/setup.php").status_code == 404
    unmatched = [s for s in _series(registry, "http_requests_total") if s.labels["status"] == "404"]
    assert len(unmatched) == 1
    assert unmatched[0].labels["route"] == "__unmatched__"
    assert unmatched[0].value == 2


def test_requests_are_counted_by_method_route_template_and_status(served):
    client, registry = served
    client.post("/predict", json=EXAMPLE_RECORD)
    client.post("/predict", json={**EXAMPLE_RECORD, "age": 250})
    client.get("/health")
    assert _value(registry, "http_requests_total", method="POST", route="/predict", status="200") == 1
    assert _value(registry, "http_requests_total", method="POST", route="/predict", status="422") == 1
    assert _value(registry, "http_requests_total", method="GET", route="/health", status="200") == 1


def test_metrics_does_not_count_itself(served):
    client, registry = served
    client.get("/metrics")
    client.get("/metrics")
    assert not [s for s in _series(registry, "http_requests_total") if s.labels["route"] == "/metrics"]


def test_latency_has_the_buckets_i_chose(served):
    """0.3 s is a bucket boundary because release.yaml promises a p95 under 300 ms."""
    client, registry = served
    client.post("/predict", json=EXAMPLE_RECORD)
    bounds = {s.labels["le"] for s in _series(registry, "http_request_duration_seconds_bucket")}
    assert {"0.3", "2.5", "+Inf"} <= bounds
    assert _value(registry, "http_request_duration_seconds_count", method="POST", route="/predict") == 1


def test_contract_violations_are_labelled_by_check_without_the_value(served):
    client, registry = served
    client.post("/predict", json={**EXAMPLE_RECORD, "age": 250})
    assert _value(registry, "model_contract_violations_total", check="age: less_than_or_equal_to") == 1


def test_the_model_identity_and_the_predictions(served):
    client, registry = served
    client.post("/predict", json=EXAMPLE_RECORD)
    assert _value(registry, "model_info", store_version="vtest", model_version="none", gate_verdict="GO") == 1
    outcomes = {s.labels["outcome"]: s.value for s in _series(registry, "model_predictions_total")}
    assert sum(outcomes.values()) == 1
    assert _value(registry, "model_prediction_score_count") == 1


def test_the_metrics_endpoint_speaks_the_prometheus_format(served):
    client, _ = served
    client.post("/predict", json=EXAMPLE_RECORD)
    text = client.get("/metrics").text
    assert 'http_requests_total{method="POST",route="/predict",status="200"} 1.0' in text


def test_the_prediction_log_gets_one_line_per_answer(synthetic_model, tmp_path, monkeypatch):
    log = tmp_path / "predictions" / "log.jsonl"
    monkeypatch.setenv("PREDICTION_LOG", str(log))
    client = TestClient(create_app())
    client.post("/predict", json=EXAMPLE_RECORD)
    client.post("/predict", json={**EXAMPLE_RECORD, "age": 250})  # refused: not logged
    lines = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(lines) == 1
    assert lines[0]["age"] == EXAMPLE_RECORD["age"] and "probability" in lines[0]
