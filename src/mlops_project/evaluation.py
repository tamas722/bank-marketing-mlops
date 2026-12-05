"""Slice evaluation: score the test set group by group, and measure the gaps between groups.

Slices are cut on the RAW values of the test rows. This pipeline imputes nothing: `unknown`
is kept as its own category and `pdays = 999` is kept as the code it is. So "raw" and "what
the model was given" are the same rows, and a slice is never moved by imputation.

Everything here only measures and returns plain dicts. `gates.py` decides.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.metrics import f1_score, precision_score, recall_score, roc_auc_score

# A group smaller than this is reported, but left out of the fairness gaps.
MIN_GROUP_FOR_GAP = 30


def slice_labels(frame: pd.DataFrame, spec: dict) -> pd.Series:
    """Turn one slice definition from params.yaml into a column of group labels.

    kinds:
      bins          cut a numeric column; bins are left-closed: [30, 45) is 30..44
      category      every value of a text column is its own group
      sentinel_flag a code value (e.g. pdays = 999) against everything else
    """
    column, kind = spec["column"], spec.get("kind", "bins")
    if column not in frame.columns:
        raise KeyError(f"slice column {column!r} is not in the test data")
    values = frame[column]

    if kind == "category":
        return values.astype(str)
    if kind == "sentinel_flag":
        code_label, other_label = spec["labels"]
        is_code = pd.to_numeric(values, errors="coerce") == float(spec["sentinel"])
        return pd.Series(np.where(is_code, code_label, other_label), index=frame.index)
    if kind == "bins":
        edges = [float(e) for e in spec["bins"]]
        if len(spec["labels"]) != len(edges) - 1:
            raise ValueError(f"slice on {column!r}: {len(edges) - 1} bins but {len(spec['labels'])} labels")
        banded = pd.cut(pd.to_numeric(values), bins=edges, labels=spec["labels"], right=False)
        return banded.astype(object).where(banded.notna(), "out_of_range").astype(str)
    raise ValueError(f"unknown slice kind {kind!r} (bins | category | sentinel_flag)")


def _r(value):
    return None if value is None or pd.isna(value) else round(float(value), 4)


def group_metrics(y_true: np.ndarray, y_pred: np.ndarray, y_score: np.ndarray) -> dict:
    """Metrics for one group. Always with `n` and `n_positives`: a metric without them is unreadable."""
    n, positives = int(len(y_true)), int(y_true.sum())
    both_classes = 0 < positives < n
    return {
        "n": n,
        "n_positives": positives,
        # ROC-AUC needs both classes; otherwise it is undefined (None), never 0 or 1.
        "roc_auc": _r(roc_auc_score(y_true, y_score)) if both_classes else None,
        "f1": _r(f1_score(y_true, y_pred, zero_division=0)),
        "precision": _r(precision_score(y_true, y_pred, zero_division=0)),
        "recall": _r(recall_score(y_true, y_pred, zero_division=0)) if positives else None,
        # share of the group the model would call (predicts "yes")
        "selection_rate": _r(y_pred.mean()) if n else None,
    }


def fairness_gaps(groups: dict) -> dict:
    """Largest minus smallest rate across the groups big enough to compare.

    selection_rate_gap  - how differently often each group would be called (demographic parity)
    tpr_gap             - how differently often each group's real "yes" clients are found
                          (equal opportunity; the TPR is the recall)
    """
    comparable = {
        g: m for g, m in groups.items()
        if m["n"] >= MIN_GROUP_FOR_GAP and m["recall"] is not None
    }
    if len(comparable) < 2:
        return {"selection_rate_gap": None, "tpr_gap": None, "compared_groups": sorted(comparable)}
    sel = [m["selection_rate"] for m in comparable.values()]
    tpr = [m["recall"] for m in comparable.values()]
    return {
        "selection_rate_gap": _r(max(sel) - min(sel)),
        "tpr_gap": _r(max(tpr) - min(tpr)),
        "compared_groups": sorted(comparable),
    }


def slice_report(raw_test: pd.DataFrame, y_true, y_pred, y_score, slice_specs: dict) -> dict:
    """Score every declared slice and every group in it. Deterministic, plain values only."""
    y_true = np.asarray(y_true).astype(int)
    y_pred = np.asarray(y_pred).astype(int)
    y_score = np.asarray(y_score, dtype=float)
    report = {
        "n_rows": int(len(y_true)),
        "n_positives": int(y_true.sum()),
        "slices": {},
        "fairness": {},
    }
    for name, spec in slice_specs.items():
        labels = slice_labels(raw_test, spec).to_numpy()
        order = [g for g in spec.get("labels", []) if g in set(labels)]
        order += sorted(set(labels) - set(order))
        groups = {g: group_metrics(y_true[labels == g], y_pred[labels == g], y_score[labels == g]) for g in order}
        report["slices"][name] = groups
        report["fairness"][name] = fairness_gaps(groups)
    return report


def format_slices(report: dict) -> str:
    """The slice table as text: one row per group, n and positives always visible."""
    def cell(v):
        return "    -  " if v is None else f"{v:7.4f}"

    lines = [f"{report['n_rows']} test rows, {report['n_positives']} positive"]
    for name, groups in report["slices"].items():
        lines += ["", f"  slice: {name}",
                  f"  {'group':<18} {'n':>6} {'pos':>5} {'roc_auc':>7} {'f1':>7} {'recall':>7} {'sel':>7}"]
        for g, m in groups.items():
            lines.append(f"  {g:<18} {m['n']:>6} {m['n_positives']:>5} {cell(m['roc_auc'])} "
                         f"{cell(m['f1'])} {cell(m['recall'])} {cell(m['selection_rate'])}")
        fair = report["fairness"][name]
        lines.append(f"    selection-rate gap {cell(fair['selection_rate_gap']).strip()}   "
                     f"TPR gap {cell(fair['tpr_gap']).strip()}")
    return "\n".join(lines)
