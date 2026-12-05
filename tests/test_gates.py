"""The gate is a pure function over plain dicts, so these tests need no files and no Docker."""
from __future__ import annotations

from mlops_project.gates import evaluate_gate

ACCEPTANCE = {
    "criteria_version": "test",
    "minimum": {"roc_auc": 0.78, "f1": 0.42},
    "regression": {"primary_metric": "roc_auc", "max_drop": 0.005, "also_report": ["f1"]},
    "slice_rules": {"metric": "roc_auc", "min_support": 100, "min_positives": 30,
                    "min_value": 0.65, "max_gap": 0.15},
    "fairness": {},
}
GOOD = {"roc_auc": 0.80, "f1": 0.47, "recall": 0.64}
BASELINE = {"metrics": {"roc_auc": 0.80, "f1": 0.47}}
SLICES = {"slices": {"contact": {
    "cellular": {"n": 6000, "n_positives": 900, "roc_auc": 0.80},
    "telephone": {"n": 3000, "n_positives": 180, "roc_auc": 0.70},
}}, "fairness": {}}


def _status(report, check_id):
    return next(c["status"] for c in report["checks"] if c["id"] == check_id)


def test_a_good_model_is_a_go():
    report = evaluate_gate(GOOD, SLICES, BASELINE, ACCEPTANCE)
    assert report["verdict"] == "GO"
    assert report["summary"] == {"passed": 5, "failed": 0, "skipped": 0}


def test_a_floor_failure_is_a_no_go():
    report = evaluate_gate({**GOOD, "f1": 0.38}, SLICES, BASELINE, ACCEPTANCE)
    assert report["verdict"] == "NO-GO"
    assert _status(report, "minimum.f1") == "fail"


def test_a_drop_against_the_champion_is_a_no_go():
    report = evaluate_gate({**GOOD, "roc_auc": 0.789}, SLICES, BASELINE, ACCEPTANCE)
    assert _status(report, "regression.roc_auc") == "fail"
    assert report["deltas"]["roc_auc"] == -0.011


def test_no_baseline_is_skipped_not_passed():
    """A missing champion must never be silently upgraded to a pass."""
    report = evaluate_gate(GOOD, SLICES, {}, ACCEPTANCE)
    assert _status(report, "regression.roc_auc") == "skipped"
    assert report["summary"]["skipped"] == 1
    assert report["summary"]["passed"] == 4


def test_a_small_slice_is_skipped_with_a_reason():
    slices = {"slices": {"age_band": {"60+": {"n": 40, "n_positives": 15, "roc_auc": 0.50}}}}
    report = evaluate_gate(GOOD, slices, BASELINE, ACCEPTANCE)
    check = next(c for c in report["checks"] if c["id"] == "slice.age_band.60+")
    assert check["status"] == "skipped"
    assert "min_support" in check["reason"]
    assert report["verdict"] == "GO"


def test_a_slice_far_below_the_aggregate_fails():
    slices = {"slices": {"contact": {"telephone": {"n": 3000, "n_positives": 180, "roc_auc": 0.62}}}}
    report = evaluate_gate(GOOD, slices, BASELINE, ACCEPTANCE)
    assert _status(report, "slice.contact.telephone") == "fail"


def test_the_verdict_is_deterministic():
    """Same inputs, same verdict, byte for byte: reports/gate.json must not churn in Git."""
    a = evaluate_gate(GOOD, SLICES, BASELINE, ACCEPTANCE)
    b = evaluate_gate(GOOD, SLICES, BASELINE, ACCEPTANCE)
    assert a == b
    assert "timestamp" not in str(a)
