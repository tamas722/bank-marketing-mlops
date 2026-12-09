"""Project configuration.

Two sources, on purpose:
  * params.yaml - everything that changes the model's result (data columns, split,
    hyperparameters). DVC hashes this file, so `dvc.lock` records every value.
  * .env        - wiring only: URIs, bucket names, credentials. Never committed.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv

CLASS_WEIGHTS = ("balanced", "none")


@dataclass(frozen=True)
class Settings:
    # ── From params.yaml ─────────────────────────────────────────────────────
    data_path: Path = Path("data/bank_marketing.csv")
    target_column: str = "y"
    # The target value that counts as the positive class.
    positive_label: str = "yes"
    # Columns removed before training. `duration` is target leakage.
    drop_columns: tuple[str, ...] = ("duration",)
    random_seed: int = 42
    test_size: float = 0.25
    model_c: float = 1.0
    class_weight: str = "balanced"
    max_iter: int = 1000

    # ── Pipeline files (fixed, the same paths dvc.yaml names) ────────────────
    processed_dir: Path = Path("data/processed")
    models_dir: Path = Path("models")
    metrics_path: Path = Path("metrics/metrics.json")
    run_id_path: Path = Path("models/mlflow_run_id.json")
    validation_report_path: Path = Path("reports/validation.json")
    slices_path: Path = Path("metrics/slices.json")
    baseline_path: Path = Path("metrics/baseline.json")
    gate_report_path: Path = Path("reports/gate.json")

    # ── From params.yaml: what we measure (evaluation) and when it passes (acceptance) ──
    evaluation: dict = field(default_factory=dict)
    acceptance: dict = field(default_factory=dict)

    # ── From .env: MLflow ────────────────────────────────────────────────────
    mlflow_tracking_uri: str = "http://127.0.0.1:5500"
    mlflow_experiment_name: str = "bank-marketing"
    registered_model_name: str = "bank-marketing-classifier"
    model_alias: str = "staging"
    model_owner: str = "unknown"

    # ── From .env: DVC remote ────────────────────────────────────────────────
    dvc_bucket: str = "dvc-storage"
    dvc_remote_path: str = "dvcstore"

    # ── From .env: Prefect ───────────────────────────────────────────────────
    prefect_api_url: str = "http://127.0.0.1:5520/api"
    flow_log_path: Path = Path("reports/flow_runs.log")

    project_root: Path = field(default_factory=lambda: Path("."))


def load_params(project_root: Path) -> dict:
    """Read params.yaml. Returns {} if it is absent."""
    params_file = project_root / "params.yaml"
    if not params_file.exists():
        return {}
    return yaml.safe_load(params_file.read_text()) or {}


def load_settings(project_root: Path | None = None) -> Settings:
    base_path = project_root or Path(__file__).resolve().parents[2]
    load_dotenv(base_path / ".env")
    params = load_params(base_path)
    data = params.get("data") or {}
    prepare = params.get("prepare") or {}
    train = params.get("train") or {}

    settings = Settings(
        data_path=base_path / data.get("path", "data/bank_marketing.csv"),
        target_column=str(data.get("target", "y")),
        positive_label=str(data.get("positive_label", "yes")),
        drop_columns=tuple(data.get("drop_columns", ["duration"]) or ()),
        random_seed=int(params.get("random_seed", 42)),
        test_size=float(prepare.get("test_size", 0.25)),
        model_c=float(train.get("C", 1.0)),
        class_weight=str(train.get("class_weight", "balanced")),
        max_iter=int(train.get("max_iter", 1000)),
        processed_dir=base_path / "data/processed",
        models_dir=base_path / "models",
        metrics_path=base_path / "metrics/metrics.json",
        run_id_path=base_path / "models/mlflow_run_id.json",
        validation_report_path=base_path / "reports/validation.json",
        slices_path=base_path / "metrics/slices.json",
        baseline_path=base_path / "metrics/baseline.json",
        gate_report_path=base_path / "reports/gate.json",
        evaluation=params.get("evaluation") or {},
        acceptance=params.get("acceptance") or {},
        mlflow_tracking_uri=os.getenv("MLFLOW_TRACKING_URI", "http://127.0.0.1:5500"),
        mlflow_experiment_name=os.getenv("MLFLOW_EXPERIMENT_NAME", "bank-marketing"),
        registered_model_name=os.getenv("MLFLOW_REGISTERED_MODEL_NAME", "bank-marketing-classifier"),
        model_alias=os.getenv("MLFLOW_MODEL_ALIAS", "staging"),
        model_owner=os.getenv("MLFLOW_MODEL_OWNER", "unknown"),
        dvc_bucket=os.getenv("DVC_BUCKET", "dvc-storage"),
        dvc_remote_path=os.getenv("DVC_REMOTE_PATH", "dvcstore"),
        prefect_api_url=os.getenv("PREFECT_API_URL", "http://127.0.0.1:5520/api"),
        flow_log_path=base_path / "reports/flow_runs.log",
        project_root=base_path,
    )
    _validate(settings)
    return settings


def _validate(settings: Settings) -> None:
    if not 0.0 < settings.test_size < 1.0:
        raise ValueError("prepare.test_size in params.yaml must be between 0 and 1.")
    if settings.model_c <= 0:
        raise ValueError("train.C in params.yaml must be greater than 0.")
    if settings.class_weight not in CLASS_WEIGHTS:
        raise ValueError(f"train.class_weight in params.yaml must be one of {CLASS_WEIGHTS}.")
    if settings.max_iter <= 0:
        raise ValueError("train.max_iter in params.yaml must be greater than 0.")
    if not settings.mlflow_tracking_uri.startswith("http"):
        raise ValueError("MLFLOW_TRACKING_URI must start with http:// or https://")
    if not settings.model_alias or " " in settings.model_alias:
        raise ValueError("MLFLOW_MODEL_ALIAS must be a non-empty name without spaces.")
    # data_path is not checked: on a fresh clone the file only appears after `dvc pull`.
