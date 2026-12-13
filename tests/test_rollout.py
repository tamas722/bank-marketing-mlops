"""Every path to production checks the gate first: the image (R2) and the model store (R3)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml

from mlops_project.config import load_settings
from mlops_project.data import file_md5
from mlops_project.release import load_release, problems
from mlops_project.rollout import (
    PublishRefused,
    list_versions,
    model_record,
    publish_version,
    shell_assignments,
)

ROOT = Path(__file__).resolve().parents[1]


def _project(tmp_path: Path, *, verdict: str = "GO", lock_matches: bool = True) -> Path:
    """A minimal project: params.yaml, a model, a dvc.lock that records it, a gate report."""
    shutil.copy(ROOT / "params.yaml", tmp_path / "params.yaml")
    (tmp_path / "models").mkdir()
    (tmp_path / "reports").mkdir()
    model = tmp_path / "models" / "model.pkl"
    model.write_bytes(b"a model")
    md5 = file_md5(model) if lock_matches else "0" * 32
    lock = {"stages": {"train": {
        "params": {"params.yaml": {"train.C": 1.0}},
        "outs": [{"path": "models/model.pkl", "md5": md5}],
    }}}
    (tmp_path / "dvc.lock").write_text(yaml.safe_dump(lock))
    (tmp_path / "models" / "mlflow_run_id.json").write_text(json.dumps({"run_id": "abc123"}))
    checks = [{"id": "minimum.f1", "status": "pass" if verdict == "GO" else "fail"}]
    (tmp_path / "reports" / "gate.json").write_text(json.dumps({"verdict": verdict, "checks": checks}))
    return tmp_path


def test_a_go_model_may_be_released(tmp_path):
    record = model_record(load_settings(_project(tmp_path)))
    assert record["gate_verdict"] == "GO"
    assert record["run_id"] == "abc123"
    assert record["model_version"].startswith("md5-")
    assert record["params"] == {"train.C": 1.0}


def test_a_no_go_model_is_refused_and_the_reason_names_the_failed_check(tmp_path):
    record = model_record(load_settings(_project(tmp_path, verdict="NO-GO")))
    assert record["gate_verdict"] == "NO-GO"
    assert "minimum.f1" in record["reason"]


def test_a_model_the_gate_never_saw_is_stale(tmp_path):
    """A GO in reports/gate.json does not vouch for a model.pkl that dvc.lock did not record."""
    record = model_record(load_settings(_project(tmp_path, lock_matches=False)))
    assert record["gate_verdict"] == "STALE"
    assert "make repro" in record["reason"]


def test_no_model_at_all(tmp_path):
    project = _project(tmp_path)
    (project / "models" / "model.pkl").unlink()
    assert model_record(load_settings(project))["gate_verdict"] == "MISSING"


@pytest.mark.parametrize("verdict", ["GO", "NO-GO"])
def test_the_shell_assignments_carry_the_verdict(tmp_path, verdict):
    text = shell_assignments(model_record(load_settings(_project(tmp_path, verdict=verdict))))
    assert f"GATE_VERDICT='{verdict}'" in text


# ── R3: the model store ──────────────────────────────────────────────────────


def test_publishing_a_go_model_writes_the_model_and_its_provenance(tmp_path):
    settings = load_settings(_project(tmp_path))
    target = publish_version(settings, "v1")
    provenance = json.loads((target / "provenance.json").read_text())
    assert (target / "model.pkl").read_bytes() == b"a model"
    assert provenance["store_version"] == "v1"
    assert provenance["gate_verdict"] == "GO"
    assert provenance["run_id"] == "abc123"
    assert provenance["forced"] is False


def test_publishing_a_no_go_model_is_refused_before_anything_is_written(tmp_path):
    settings = load_settings(_project(tmp_path, verdict="NO-GO"))
    with pytest.raises(PublishRefused, match="REFUSING to publish v3"):
        publish_version(settings, "v3")
    assert not (tmp_path / "model-store" / "v3").exists()


def test_a_stale_model_is_refused_too(tmp_path):
    settings = load_settings(_project(tmp_path, lock_matches=False))
    with pytest.raises(PublishRefused, match="STALE"):
        publish_version(settings, "v2")


def test_a_forced_publish_records_the_real_verdict(tmp_path):
    """The bad model for the smoke test: in the store, but it still says NO-GO about itself."""
    settings = load_settings(_project(tmp_path, verdict="NO-GO"))
    target = publish_version(settings, "v3", force=True)
    provenance = json.loads((target / "provenance.json").read_text())
    assert provenance["gate_verdict"] == "NO-GO"
    assert provenance["forced"] is True
    assert [row["version"] for row in list_versions(settings)] == ["v3"]


def test_the_rollout_plan_is_complete():
    release = load_release(ROOT / "release.yaml")
    assert problems(release) == []
    assert release["model"]["candidate"] != release["model"]["replaces"]
