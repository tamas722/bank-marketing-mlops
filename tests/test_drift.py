"""The drift report (HW4 R8) on synthetic windows: no data file, no running service."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from mlops_project.config import load_settings
from mlops_project.drift import MIN_ROWS, THRESHOLD, admissible, drift_report, feature_drift
from tests.conftest import synthetic_frame

ROOT = Path(__file__).resolve().parents[1]
pytest.importorskip("evidently")  # the `drift` group; the grader's `uv sync --all-groups` has it


def _project(tmp_path: Path, current_rows) -> tuple:
    """A project with a training split, a DVC pointer and a prediction log."""
    shutil.copy(ROOT / "params.yaml", tmp_path / "params.yaml")
    (tmp_path / "data" / "processed").mkdir(parents=True)
    synthetic_frame(rows=2000, seed=0).to_csv(tmp_path / "data" / "processed" / "train.csv", index=False)
    (tmp_path / "data" / "bank_marketing.csv.dvc").write_text(
        "outs:\n- md5: 0123456789abcdef0123456789abcdef\n  path: bank_marketing.csv\n"
    )
    log = tmp_path / "predictions.jsonl"
    log.write_text("".join(json.dumps({**r, "prediction": 0, "store_version": "v1",
                                       "time": "2026-12-13T12:00:00+00:00"}) + "\n" for r in current_rows))
    return load_settings(tmp_path), log


def _records(frame):
    return frame.drop(columns=["y"]).to_dict("records")


def test_the_contract_filter_drops_the_same_rows_from_any_window():
    frame = synthetic_frame(rows=50)
    frame.loc[3, "age"] = 250
    frame.loc[7, "job"] = "astronaut"
    kept, dropped = admissible(frame)
    assert dropped == 2 and len(kept) == 48


def test_two_samples_of_the_same_distribution_do_not_drift():
    a, _ = admissible(synthetic_frame(rows=3000, seed=1))
    b, _ = admissible(synthetic_frame(rows=1000, seed=2))
    assert max(feature_drift(a, b).values()) < THRESHOLD


def test_a_shifted_feature_is_found_and_named(tmp_path):
    shifted = synthetic_frame(rows=1000, seed=3)
    shifted["euribor3m"] = shifted["euribor3m"] / 4  # the 2010 rates, against 2008's
    settings, log = _project(tmp_path, _records(shifted))
    report = drift_report(settings, log)
    assert report["verdict"] == "DRIFT"
    assert "euribor3m" in report["drifted"]
    assert report["reference"]["dataset_md5"] == "0123456789abcdef0123456789abcdef"
    assert report["current"]["rows_used"] == 1000


def test_too_few_rows_is_insufficient_not_healthy(tmp_path):
    settings, log = _project(tmp_path, _records(synthetic_frame(rows=MIN_ROWS - 1, seed=4)))
    assert drift_report(settings, log)["verdict"] == "INSUFFICIENT"
