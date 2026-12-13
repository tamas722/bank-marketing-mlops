"""The drift report (HW4 R8): has the data the service scores moved away from the training data?

    reference  data/processed/train.csv: the rows the model was trained on, named by the DVC
               version of the dataset (the md5 in data/bank_marketing.csv.dvc)
    current    predictions/predictions.jsonl: what the service actually scored (the api container
               writes it, PREDICTION_LOG), so it holds only records the contract accepted
    filter     both windows go through the same PredictionInput contract; rows it rejects are
               dropped from both, so a rejected record can never look like drift

Evidently computes one statistic per feature (PSI for all 19, numbers and categories alike, so
one threshold means the same thing everywhere). Evidently lives in the `drift` dependency group:
the serving image does not install it (`uv sync --no-dev` in serve.Dockerfile), because the
process that scores clients does not need to audit them.

`make replay-batch` produces a current window to look at: it sends the held-out rows from the
end of the data (the model never trained on them, and they are the latest months) through the
running service, one request each.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
import pandera.pandas as pa

from .config import Settings
from .schemas import FEATURE_COLUMNS, PredictionInput

METHOD = "psi"
# PSI rule of thumb: < 0.1 no change, 0.1-0.25 a moderate one, > 0.25 a big one. Measured here
# (docs/hw4.md, R8): a random sample of held-out rows of the same size gives at most ~0.02 on
# any feature, so 0.2 is far above the noise and still catches a moderate shift.
THRESHOLD = 0.2
# Below this many rows the verdict is INSUFFICIENT: PSI on a few hundred rows is mostly noise.
MIN_ROWS = 500
REPORT_JSON = Path("reports/drift.json")
REPORT_HTML = Path("reports/drift.html")


# ── The two windows ──────────────────────────────────────────────────────────


def admissible(frame: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """The rows PredictionInput accepts, in FEATURE_COLUMNS order, and how many were dropped."""
    features = frame[list(FEATURE_COLUMNS)].reset_index(drop=True)
    try:
        return PredictionInput.validate(features, lazy=True), 0
    except pa.errors.SchemaErrors as errors:
        bad = set(errors.failure_cases["index"].dropna().astype(int))
        kept = features.drop(index=list(bad)).reset_index(drop=True)
        return PredictionInput.validate(kept), len(bad)


def load_reference(settings: Settings) -> tuple[pd.DataFrame, dict[str, Any]]:
    from .dvc_meta import pointer_md5

    path = settings.processed_dir / "train.csv"
    if not path.exists():
        raise FileNotFoundError(f"{path} does not exist: it is the prepare stage's output, run `make repro`")
    raw = pd.read_csv(path)
    frame, dropped = admissible(raw)
    return frame, {
        "path": str(path.relative_to(settings.project_root)),
        "dataset": str(settings.data_path.relative_to(settings.project_root)),
        "dataset_md5": pointer_md5(settings.data_path),
        "rows": len(raw),
        "rows_dropped_by_contract": dropped,
    }


def load_current(log_path: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    if not log_path.exists():
        raise FileNotFoundError(f"{log_path} does not exist: start the service (make monitoring-up) and send traffic (make replay-batch)")
    raw = pd.read_json(log_path, lines=True)
    frame, dropped = admissible(raw)
    return frame, {
        "path": str(log_path),
        "rows": len(raw),
        "rows_dropped_by_contract": dropped,
        "store_versions": sorted({str(v) if pd.notna(v) else "baked" for v in raw.get("store_version", pd.Series(dtype=object))}),
        "first": str(raw["time"].min()) if "time" in raw else None,
        "last": str(raw["time"].max()) if "time" in raw else None,
        "share_predicted_yes": round(float(raw["prediction"].mean()), 4) if "prediction" in raw else None,
    }


# ── The statistic ────────────────────────────────────────────────────────────


def feature_drift(reference: pd.DataFrame, current: pd.DataFrame, html_path: Path | None = None) -> dict[str, float]:
    """PSI per feature, from Evidently. Report.run() takes CURRENT first, then reference."""
    from evidently import DataDefinition, Dataset, Report
    from evidently.metrics import ValueDrift

    numeric = [c for c in FEATURE_COLUMNS if pd.api.types.is_numeric_dtype(reference[c])]
    categorical = [c for c in FEATURE_COLUMNS if c not in numeric]
    definition = DataDefinition(numerical_columns=numeric, categorical_columns=categorical)
    report = Report([ValueDrift(column=c, method=METHOD, threshold=THRESHOLD) for c in FEATURE_COLUMNS])
    result = report.run(
        Dataset.from_pandas(current[list(FEATURE_COLUMNS)], data_definition=definition),
        Dataset.from_pandas(reference[list(FEATURE_COLUMNS)], data_definition=definition),
    )
    if html_path is not None:
        html_path.parent.mkdir(parents=True, exist_ok=True)
        result.save_html(str(html_path))
    values = {}
    for entry in result.dict()["metrics"]:
        column = (entry.get("config") or {}).get("column")
        if column in FEATURE_COLUMNS:
            values[column] = float(entry["value"])
    missing = set(FEATURE_COLUMNS) - set(values)
    if missing:  # a monitor that silently stops watching a column reports "no drift" forever
        raise RuntimeError(f"Evidently returned no statistic for {sorted(missing)}")
    return values


def drift_report(settings: Settings, log_path: Path, html_path: Path | None = None) -> dict[str, Any]:
    reference, ref_meta = load_reference(settings)
    current, cur_meta = load_current(log_path)
    if len(current) < MIN_ROWS:
        return {"verdict": "INSUFFICIENT", "reference": ref_meta, "current": cur_meta, "features": {},
                "note": f"{len(current)} rows < {MIN_ROWS}: too few to tell drift from noise; this is not a clean bill of health"}
    values = feature_drift(reference, current, html_path)
    features = {c: {"psi": round(v, 4), "drifted": v > THRESHOLD} for c, v in values.items()}
    drifted = [c for c, f in features.items() if f["drifted"]]
    return {
        "verdict": "DRIFT" if drifted else "NO_DRIFT",
        "method": METHOD,
        "threshold": THRESHOLD,
        "reference": {**ref_meta, "rows_used": len(reference)},
        "current": {**cur_meta, "rows_used": len(current)},
        "drifted": drifted,
        "share_drifted": round(len(drifted) / len(features), 3),
        "features": dict(sorted(features.items(), key=lambda kv: -kv[1]["psi"])),
    }


def format_report(report: dict[str, Any]) -> str:
    ref, cur = report["reference"], report["current"]
    lines = [
        f"reference: {ref['path']}  (dataset {ref['dataset']} md5 {ref['dataset_md5']})",
        f"           {ref.get('rows_used', ref['rows'])} rows used, {ref['rows_dropped_by_contract']} dropped by the contract",
        f"current:   {cur['path']}  ({cur['first']} .. {cur['last']}, store versions {cur['store_versions']})",
        f"           {cur.get('rows_used', cur['rows'])} rows used, {cur['rows_dropped_by_contract']} dropped by the contract, "
        f"predicted yes: {cur['share_predicted_yes']}",
    ]
    if report["verdict"] == "INSUFFICIENT":
        return "\n".join([*lines, f"verdict: INSUFFICIENT - {report['note']}"])
    lines.append(f"method: {report['method']} per feature, drifted if > {report['threshold']}")
    lines.append(f"  {'feature':16} {'psi':>8}  drifted")
    for column, f in report["features"].items():
        lines.append(f"  {column:16} {f['psi']:8.4f}  {'YES' if f['drifted'] else '-'}")
    lines.append(
        f"verdict: {report['verdict']} - {len(report['drifted'])} of {len(report['features'])} features "
        f"({report['share_drifted']:.0%}) above {report['threshold']}"
    )
    return "\n".join(lines)


def write_json(report: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n")


# ── The current window to look at: the latest held-out rows, sent through the service ──


def latest_held_out(settings: Settings, since_row: int) -> pd.DataFrame:
    """The test-split rows at or after `since_row` (the data is in time order), with their labels.

    The same split as the prepare stage (same seed), so the model never trained on these rows.
    """
    from .data import clean_frame, load_dataframe, split_frame

    _, test = split_frame(clean_frame(load_dataframe(settings), settings), settings)
    return test[test.index >= since_row].sort_index()


def replay(client: Any, rows: pd.DataFrame) -> dict[int, int]:
    """POST every row to /predict, one by one. Returns the count of each status code."""
    statuses: dict[int, int] = {}
    for record in rows[list(FEATURE_COLUMNS)].to_dict("records"):
        status = client.post("/predict", json=record).status_code
        statuses[status] = statuses.get(status, 0) + 1
    return statuses


def labelled_quality(settings: Settings, rows: pd.DataFrame) -> dict[str, Any]:
    """Only possible because this is historical data: the served model's ROC-AUC on the window."""
    import joblib
    from sklearn.metrics import roc_auc_score

    model = joblib.load(settings.models_dir / "model.pkl")
    scores = model.predict_proba(rows[list(FEATURE_COLUMNS)])[:, 1]
    return {
        "rows": len(rows),
        "share_actual_yes": round(float(rows[settings.target_column].mean()), 4),
        "share_predicted_yes": round(float((scores >= 0.5).mean()), 4),
        "roc_auc": round(float(roc_auc_score(rows[settings.target_column], scores)), 4),
    }
