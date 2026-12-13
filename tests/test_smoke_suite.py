"""The smoke test must PASS a GO model and FAIL the model the gate refuses (HW4 R4).

Runs in-process on synthetic models in a temporary model store: no data, no Docker, no cluster.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pandas as pd
import pytest

from mlops_project.config import load_settings
from mlops_project.schemas import PredictionInput
from mlops_project.smoke import CLEARLY_NO, CLEARLY_YES, smoke_store_version
from tests.conftest import train_synthetic_model

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def store(tmp_path):
    """A project with a store: v1 a GO model, v3 the NO-GO model (C = 0.0001), published by force."""
    shutil.copy(ROOT / "params.yaml", tmp_path / "params.yaml")
    train_synthetic_model(tmp_path / "model-store" / "v1", version="v1", verdict="GO")
    train_synthetic_model(tmp_path / "model-store" / "v3", version="v3", verdict="NO-GO", C=0.0001)
    return load_settings(tmp_path)


def test_the_behaviour_records_are_legal_requests():
    PredictionInput.validate(pd.DataFrame([CLEARLY_YES, CLEARLY_NO]))


def test_a_go_model_passes(store):
    report = smoke_store_version(store, "v1", min_spread=0.8)
    assert report["verdict"] == "PASS", report
    assert report["failed"] == []


def test_the_model_the_gate_refuses_fails_and_says_which_checks(store):
    """It loads, /health is 200, every legal request gets a 200: the smoke test must still fail it."""
    report = smoke_store_version(store, "v3", min_spread=0.8)
    assert report["verdict"] == "FAIL"
    assert "identity.gate" in report["failed"]
    assert "behaviour.spread" in report["failed"]
    passed = {c["name"] for c in report["checks"] if c["passed"]}
    assert {"identity.health", "contract.illegal_rejected", "contract.leak_rejected"} <= passed


def test_the_wrong_version_fails_the_identity_check(store):
    """v1 is in the store, but the release expected another version there."""
    shutil.copytree(store.project_root / "model-store" / "v1", store.project_root / "model-store" / "v2")
    report = smoke_store_version(store, "v2", min_spread=0.8)  # provenance still says v1
    assert report["failed"] == ["identity.version"]


def test_the_smoke_command_exits_non_zero_on_a_failure(store, monkeypatch):
    from types import SimpleNamespace

    from mlops_project import cli

    monkeypatch.setattr(cli, "_min_spread", lambda settings, args=None: 0.8)
    with pytest.raises(SystemExit) as stopped:
        cli.cmd_smoke_local(store, SimpleNamespace(store_version="v3"))
    assert stopped.value.code == 1
