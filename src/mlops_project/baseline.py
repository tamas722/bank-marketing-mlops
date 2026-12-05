"""The recorded champion: what "worse than what we have" is measured against.

The gate reads `metrics/baseline.json`. `make baseline-sync` loads the model behind the
registry alias, scores it on today's test split and rewrites the file. Raising the bar is
therefore a deliberate act that shows up in a commit, never a side effect of a pipeline run.
"""
from __future__ import annotations

import json
from pathlib import Path

from .config import Settings

# No timestamp: the file is a DVC dependency of `gate`, so it must not change on every write.
BASELINE_KEYS = ("source", "model_name", "model_version", "run_id", "metrics")


def read_baseline(path: Path) -> dict:
    """The recorded champion, or {} when there is none (the regression check is then SKIPPED)."""
    if not path.exists():
        return {}
    payload = json.loads(path.read_text() or "{}")
    return payload if payload.get("metrics") else {}


def write_baseline(payload: dict, path: Path) -> None:
    ordered = {key: payload.get(key) for key in BASELINE_KEYS}
    ordered["metrics"] = {k: round(float(v), 4) for k, v in sorted((payload.get("metrics") or {}).items())}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ordered, indent=2) + "\n")


def baseline_from_registry(settings: Settings) -> dict:
    """Load the model behind the alias (not a version number) and score it on today's test split."""
    import mlflow
    import mlflow.sklearn
    import pandas as pd
    from mlflow.tracking import MlflowClient

    from .data import features_and_target
    from .model import evaluate_model

    test_path = settings.processed_dir / "test.csv"
    if not test_path.exists():
        raise FileNotFoundError("data/processed/test.csv is missing: run `make repro` first.")

    name, alias = settings.registered_model_name, settings.model_alias
    client = MlflowClient(settings.mlflow_tracking_uri)
    version = client.get_model_version_by_alias(name, alias)
    mlflow.set_tracking_uri(settings.mlflow_tracking_uri)
    model = mlflow.sklearn.load_model(f"models:/{name}@{alias}")

    x_test, y_test = features_and_target(pd.read_csv(test_path), settings)
    return {
        "source": f"models:/{name}@{alias}",
        "model_name": name,
        "model_version": str(version.version),
        "run_id": version.run_id,
        "metrics": evaluate_model(model, x_test, y_test),
    }


def format_baseline(baseline: dict) -> str:
    if not baseline:
        return ("No baseline recorded: the regression check will be SKIPPED, which is not the same\n"
                "as passing it. Run `make baseline-sync` once a model is registered.")
    lines = [f"baseline: {baseline['source']}  (version {baseline['model_version']}, run {baseline['run_id']})"]
    lines += [f"  {k:<10} {v:.4f}" for k, v in baseline["metrics"].items()]
    return "\n".join(lines)
