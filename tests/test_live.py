"""Tests that need the MLflow server. They SKIP (not fail) when Docker is not running."""
from __future__ import annotations

import dataclasses

import pytest

from mlops_project.config import load_settings
from mlops_project.tracking import mlflow_available

pytestmark = pytest.mark.live


@pytest.fixture(scope="module")
def live_settings():
    settings = load_settings()
    if not mlflow_available(settings):
        pytest.skip("MLflow is not reachable: start the services with `make up`.")
    # A separate experiment, so the test does not add runs to your own comparison.
    return dataclasses.replace(settings, mlflow_experiment_name=settings.mlflow_experiment_name + "-tests")


def test_tracking_server_records_a_run(live_settings):
    import mlflow

    from mlops_project.tracking import connect, git_commit

    connect(live_settings)
    with mlflow.start_run(run_name="live-test") as run:
        mlflow.set_tag("git_commit", git_commit())
        mlflow.log_metric("roc_auc", 0.5)
    stored = mlflow.get_run(run.info.run_id)
    assert stored.data.tags["git_commit"]
    assert stored.data.metrics["roc_auc"] == 0.5
