"""The five stages that dvc.yaml declares:

    validate -> prepare -> train -> evaluate -> gate

`validate` and `gate` are the two gates: one refuses bad data at the entrance, the other
refuses a bad model at the exit. Each stage reads files and writes files, and each can be run
by hand: uv run python src/main.py validate | prepare | train | evaluate | gate
"""
from __future__ import annotations

import json
import os

import joblib
import pandas as pd

from .baseline import read_baseline
from .config import Settings
from .data import clean_frame, features_and_target, load_dataframe, split_frame
from .evaluation import slice_report
from .gates import evaluate_gate
from .model import build_model, evaluate_model
from .schemas import Ingestion, ModelInput
from .validation import format_report, validate_frame, write_report


class GateFailed(RuntimeError):
    """A gate said no. The CLI turns it into a non-zero exit, so `dvc repro` stops."""


def validate(settings: Settings) -> dict:
    """Stage 0: check the arriving file against the ingestion contract.

    The verdict is written to reports/validation.json EVEN when it fails, so the reason is on
    disk; then the stage exits non-zero. `prepare` depends on that file: that edge is the gate.
    """
    report = validate_frame(load_dataframe(settings), Ingestion, source=settings.data_path.name)
    write_report(report, settings.validation_report_path)
    if not report["passed"]:
        raise GateFailed(
            f"the data broke the ingestion contract ({report['n_failure_cases']} failure case(s)):\n"
            + format_report(report)
        )
    return report


def prepare(settings: Settings) -> dict:
    """Stage 1: drop the leaky column, turn the target into 1/0, split into train/test CSVs.

    The cleaned frame must satisfy the model-input contract (no `duration`, target 1/0)
    before anything is written.
    """
    frame = clean_frame(load_dataframe(settings), settings)
    report = validate_frame(frame, ModelInput, source="cleaned frame")
    if not report["passed"]:
        raise GateFailed("the cleaned data broke the model-input contract:\n" + format_report(report))
    train_frame, test_frame = split_frame(frame, settings)

    settings.processed_dir.mkdir(parents=True, exist_ok=True)
    train_frame.to_csv(settings.processed_dir / "train.csv", index=False, lineterminator="\n")
    test_frame.to_csv(settings.processed_dir / "test.csv", index=False, lineterminator="\n")
    return {"rows_in": len(frame), "rows_train": len(train_frame), "rows_test": len(test_frame)}


def train(settings: Settings) -> dict:
    """Stage 2: fit the model, save it, and record the run in MLflow if the server is up.

    Without a tracking server the stage still writes the model, and writes
    {"run_id": null}, so the pipeline also runs on a laptop without Docker.
    """
    frame = _read_processed(settings, "train.csv")
    x_train, y_train = features_and_target(frame, settings)
    model = build_model(settings)
    model.fit(x_train, y_train)

    settings.models_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, settings.models_dir / "model.pkl")

    run_id = None
    from .tracking import mlflow_available

    if mlflow_available(settings):
        import mlflow

        from .tracking import connect, data_version_tags, git_commit, git_dirty, require_data_added

        require_data_added(settings)
        connect(settings)
        run_name = f"logreg-C{settings.model_c:g}-{settings.class_weight}"
        with mlflow.start_run(run_name=run_name) as run:
            run_id = run.info.run_id
            mlflow.log_params(
                {
                    "model": "LogisticRegression",
                    "C": settings.model_c,
                    "class_weight": settings.class_weight,
                    "max_iter": settings.max_iter,
                    "random_seed": settings.random_seed,
                    "test_size": settings.test_size,
                    "drop_columns": ",".join(settings.drop_columns),
                    "n_rows_train": len(frame),
                }
            )
            # Which code and which data: the two links of the traceability chain.
            mlflow.set_tags(
                {"git_commit": git_commit(), "git_dirty": str(git_dirty()), **data_version_tags(settings),
                 # the Prefect flow run that started this training, or "none" for `dvc repro` by hand
                 "prefect_flow_run": os.getenv("MLOPS_PREFECT_FLOW_RUN", "none")}
            )
            mlflow.sklearn.log_model(model, name="model", input_example=x_train.head(3))

    settings.run_id_path.parent.mkdir(parents=True, exist_ok=True)
    settings.run_id_path.write_text(json.dumps({"run_id": run_id}, indent=2) + "\n")
    return {"run_id": run_id}


def evaluate(settings: Settings) -> dict:
    """Stage 3: score the model on the test set, write metrics/metrics.json, log it to the run."""
    model_path = settings.models_dir / "model.pkl"
    if not model_path.exists():
        raise FileNotFoundError("models/model.pkl is missing: run the train stage first.")
    model = joblib.load(model_path)
    test_frame = _read_processed(settings, "test.csv")
    x_test, y_test = features_and_target(test_frame, settings)
    metrics = evaluate_model(model, x_test, y_test)

    settings.metrics_path.parent.mkdir(parents=True, exist_ok=True)
    settings.metrics_path.write_text(json.dumps(metrics, indent=2) + "\n")

    # Per-slice metrics, cut on the raw test rows (nothing is imputed in this pipeline).
    slices = slice_report(
        test_frame,
        y_test,
        model.predict(x_test),
        model.predict_proba(x_test)[:, 1],
        (settings.evaluation or {}).get("slices") or {},
    )
    settings.slices_path.write_text(json.dumps(slices, indent=2) + "\n")

    run_id = read_run_id(settings)
    if run_id:
        from .tracking import mlflow_available

        if mlflow_available(settings):
            from mlflow.tracking import MlflowClient

            client = MlflowClient(settings.mlflow_tracking_uri)
            for key, value in metrics.items():
                client.log_metric(run_id, key, value)
    return {"metrics": metrics, "slices": slices, "run_id": run_id}


def gate(settings: Settings) -> dict:
    """Stage 4: apply the acceptance criteria. Writes reports/gate.json, raises on a NO-GO.

    The model file is NOT deleted on a NO-GO: you need it to find out why it failed. The
    gate's teeth are in `require_go`, which every publishing command calls.
    """
    if not settings.metrics_path.exists():
        raise FileNotFoundError("metrics/metrics.json is missing: run `make repro`.")
    metrics = json.loads(settings.metrics_path.read_text())
    slices = json.loads(settings.slices_path.read_text()) if settings.slices_path.exists() else {}
    baseline = read_baseline(settings.baseline_path)

    report = evaluate_gate(metrics, slices, baseline, settings.acceptance)
    settings.gate_report_path.parent.mkdir(parents=True, exist_ok=True)
    settings.gate_report_path.write_text(json.dumps(report, indent=2) + "\n")
    _tag_run_with_verdict(settings, report)

    if report["verdict"] != "GO":
        failed = [c["id"] for c in report["checks"] if c["status"] == "fail"]
        raise GateFailed(f"NO-GO: {', '.join(failed)}. The model is kept in models/model.pkl; "
                         "see reports/gate.json.")
    return report


def require_go(settings: Settings) -> dict:
    """The recorded GO verdict, or a refusal. `register` and `promote` both call it."""
    path = settings.gate_report_path
    if not path.exists():
        raise GateFailed("reports/gate.json is missing: the gate never ran for this model. Run `make repro`.")
    report = json.loads(path.read_text())
    if report.get("verdict") != "GO":
        failed = [c["id"] for c in report.get("checks", []) if c["status"] == "fail"]
        raise GateFailed(f"the recorded verdict is {report.get('verdict')} "
                         f"(criteria v{report.get('criteria_version')}): {', '.join(failed)}. "
                         "Refusing to publish this model.")
    return report


def _tag_run_with_verdict(settings: Settings, report: dict) -> None:
    """Put the verdict on the MLflow run as tags, if there is a run and a server."""
    run_id = read_run_id(settings)
    if not run_id:
        return
    from .tracking import mlflow_available

    if not mlflow_available(settings):
        return
    from mlflow.tracking import MlflowClient

    client = MlflowClient(settings.mlflow_tracking_uri)
    client.set_tag(run_id, "gate_verdict", report["verdict"])
    client.set_tag(run_id, "criteria_version", report["criteria_version"])
    client.set_tag(run_id, "gate_skipped", str(report["summary"]["skipped"]))


def read_run_id(settings: Settings) -> str | None:
    """The MLflow run id the train stage recorded, if any."""
    if not settings.run_id_path.exists():
        return None
    return json.loads(settings.run_id_path.read_text() or "{}").get("run_id")


def _read_processed(settings: Settings, name: str) -> pd.DataFrame:
    path = settings.processed_dir / name
    if not path.exists():
        raise FileNotFoundError(f"{name} is missing: run the prepare stage first (`make repro`).")
    return pd.read_csv(path)
