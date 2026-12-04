"""The three stages that dvc.yaml declares: prepare -> train -> evaluate.

Each stage reads files and writes files, and each can be run by hand:
    uv run python src/main.py prepare | train | evaluate
"""
from __future__ import annotations

import json

import joblib
import pandas as pd

from .config import Settings
from .data import clean_frame, features_and_target, load_dataframe, split_frame
from .model import build_model, evaluate_model


def prepare(settings: Settings) -> dict:
    """Stage 1: drop the leaky column, turn the target into 1/0, split into train/test CSVs."""
    frame = clean_frame(load_dataframe(settings), settings)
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
                {"git_commit": git_commit(), "git_dirty": str(git_dirty()), **data_version_tags(settings)}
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
    x_test, y_test = features_and_target(_read_processed(settings, "test.csv"), settings)
    metrics = evaluate_model(model, x_test, y_test)

    settings.metrics_path.parent.mkdir(parents=True, exist_ok=True)
    settings.metrics_path.write_text(json.dumps(metrics, indent=2) + "\n")

    run_id = read_run_id(settings)
    if run_id:
        from .tracking import mlflow_available

        if mlflow_available(settings):
            from mlflow.tracking import MlflowClient

            client = MlflowClient(settings.mlflow_tracking_uri)
            for key, value in metrics.items():
                client.log_metric(run_id, key, value)
    return {"metrics": metrics, "run_id": run_id}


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
