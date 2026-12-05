from __future__ import annotations

import numpy as np
import pandas as pd

from mlops_project.evaluation import slice_labels, slice_report


def test_bins_are_left_closed():
    frame = pd.DataFrame({"age": [17, 29, 30, 60, 95]})
    spec = {"column": "age", "kind": "bins", "bins": [17, 30, 60, float("inf")], "labels": ["a", "b", "c"]}
    assert list(slice_labels(frame, spec)) == ["a", "a", "b", "c", "c"]


def test_sentinel_flag_splits_the_code_from_real_values():
    frame = pd.DataFrame({"pdays": [999, 3, 999]})
    spec = {"column": "pdays", "kind": "sentinel_flag", "sentinel": 999, "labels": ["never", "before"]}
    assert list(slice_labels(frame, spec)) == ["never", "before", "never"]


def test_every_group_carries_n_and_positives():
    frame = pd.DataFrame({"contact": ["cellular"] * 4 + ["telephone"] * 4})
    y = np.array([1, 0, 1, 0, 0, 0, 1, 0])
    report = slice_report(frame, y, y, y.astype(float), {"contact": {"column": "contact", "kind": "category"}})
    tel = report["slices"]["contact"]["telephone"]
    assert (tel["n"], tel["n_positives"]) == (4, 1)
