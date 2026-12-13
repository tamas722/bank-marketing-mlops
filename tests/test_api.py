"""The prediction service, with FastAPI's TestClient: no server, no Docker, no cluster."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mlops_project.api import PredictionRequest, create_app
from mlops_project.records import EXAMPLE_RECORD
from mlops_project.schemas import FEATURE_COLUMNS, PredictionInput


@pytest.fixture
def client(synthetic_model):
    return TestClient(create_app())


def test_the_request_model_lists_the_same_fields_as_the_contract():
    """The field list exists twice (pydantic for FastAPI, Pandera for the rules): keep them equal."""
    assert tuple(PredictionRequest.model_fields) == FEATURE_COLUMNS
    assert tuple(PredictionInput.to_schema().columns) == FEATURE_COLUMNS
    assert "duration" not in FEATURE_COLUMNS and "y" not in FEATURE_COLUMNS


def test_the_example_record_passes_the_contract():
    import pandas as pd

    PredictionInput.validate(pd.DataFrame([EXAMPLE_RECORD]))


def test_health_is_503_until_a_model_is_loaded(tmp_path, monkeypatch):
    monkeypatch.setenv("MODEL_PATH", str(tmp_path / "missing" / "model.pkl"))
    response = TestClient(create_app()).get("/health")
    assert response.status_code == 503
    assert "model not loaded" in response.json()["detail"]


def test_health_names_the_loaded_model(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["store_version"] == "vtest"
    assert body["run_id"] == "run-vtest"
    assert body["gate_verdict"] == "GO"


def test_predict_scores_a_legal_record(client):
    response = client.post("/predict", json=EXAMPLE_RECORD)
    assert response.status_code == 200
    body = response.json()
    assert body["prediction"] in (0, 1)
    assert body["label"] == ("yes" if body["prediction"] else "no")
    assert 0.0 <= body["probability"] <= 1.0
    assert body["store_version"] == "vtest"


@pytest.mark.parametrize(
    ("change", "failed_check"),
    [
        ({"age": 250}, "age: less_than_or_equal_to(110)"),
        ({"job": "astronaut"}, "job: isin("),
        ({"campaign": 0}, "campaign: greater_than_or_equal_to(1)"),
        ({"pdays": 500}, "pdays: pdays_is_days_or_never_code"),
        ({"euribor3m": 48.57}, "euribor3m: less_than_or_equal_to(10)"),
    ],
)
def test_an_illegal_value_gets_a_422_naming_the_failed_check(client, change, failed_check):
    response = client.post("/predict", json={**EXAMPLE_RECORD, **change})
    assert response.status_code == 422
    failures = response.json()["detail"]["failures"]
    assert any(key.startswith(failed_check) for key in failures), failures


def test_duration_is_refused(client):
    """`duration` is known only after the call: a request that carries it is a leak."""
    response = client.post("/predict", json={**EXAMPLE_RECORD, "duration": 261})
    assert response.status_code == 422
    assert "duration" in response.text


def test_a_missing_feature_is_refused(client):
    record = {k: v for k, v in EXAMPLE_RECORD.items() if k != "euribor3m"}
    response = client.post("/predict", json=record)
    assert response.status_code == 422
    assert "euribor3m" in response.text


def test_predict_is_503_without_a_model(tmp_path, monkeypatch):
    monkeypatch.setenv("MODEL_PATH", str(tmp_path / "missing" / "model.pkl"))
    response = TestClient(create_app()).post("/predict", json=EXAMPLE_RECORD)
    assert response.status_code == 503
