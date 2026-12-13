"""The prediction service: `POST /predict` and `GET /health`.

    request --> [pydantic: types, presence] --> [Pandera PredictionInput: the HW2 rules] --> model
                 422 from FastAPI                 422 naming the failed check

Two layers, on purpose. The pydantic model gives FastAPI its types and its generated docs
(/docs). The rules about what the model may see (ranges, allowed categories, the pdays code)
stay in ONE place, the Pandera contract that the pipeline's validate stage uses too. A
test checks that the two field lists agree (tests/test_api.py).

Which model, and who says what it is:

    1. MODEL_PATH, if set                 (KServe: /mnt/models/model.pkl, copied from the store)
    2. models/model.pkl                   (the image, or the working tree)

and its identity, from the first file that exists:

    1. provenance.json next to the model  (written by `make model-publish`, travels with it)
    2. models/baked.json                  (written by `make image` at build time)
    3. models/mlflow_run_id.json + reports/gate.json (the working tree, after `dvc repro`)

`model_version` is the model file's md5 (`md5-<12 hex>`), the same fingerprint dvc.lock
records, so a version can be traced back to the commit that produced it.

Nothing is read from MLflow at runtime: the service must start with the stack down, and two
identical pods must give the same answer to "which model are you".
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal

import joblib
import pandas as pd
import pandera.pandas as pa
from fastapi import FastAPI, HTTPException, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, generate_latest
from pydantic import BaseModel, ConfigDict, Field

from .config import Settings, load_settings
from .data import file_md5
from .metrics import build_logger, build_metrics, check_label, make_middleware, set_model_info
from .schemas import FEATURE_COLUMNS, SCHEMA_VERSION, PredictionInput
from .validation import validate_frame

# A probability at or above this is a "yes". The model is trained with class_weight=balanced,
# so 0.5 is the threshold the gate's F1 and recall were measured at.
THRESHOLD = 0.5

PROVENANCE_FILE = "provenance.json"
BAKED_FILE = "baked.json"


# ── The request and the responses ────────────────────────────────────────────


class PredictionRequest(BaseModel):
    """One client and the call being planned: the 19 features of `PredictionInput`.

    Types and presence only. The ranges and the allowed categories are checked by the Pandera
    contract, so "what the model may see" is written down once.
    """

    model_config = ConfigDict(extra="forbid")  # `duration` or a typo is a 422, like strict=True

    age: int = Field(..., description="years")
    job: str
    marital: str
    education: str
    default: str = Field(..., description="has credit in default: no / yes / unknown")
    housing: str
    loan: str
    contact: str = Field(..., description="cellular / telephone")
    month: str = Field(..., description="month of the last contact, jan..dec")
    day_of_week: str = Field(..., description="mon..fri")
    campaign: int = Field(..., description="contacts in this campaign, including the last one")
    pdays: int = Field(..., description="days since the previous campaign; 999 = never contacted")
    previous: int
    poutcome: str
    emp_var_rate: float
    cons_price_idx: float
    cons_conf_idx: float
    euribor3m: float
    nr_employed: float


class PredictionResponse(BaseModel):
    prediction: int
    label: Literal["yes", "no"]
    probability: float
    store_version: str | None
    model_version: str | None
    run_id: str | None
    revision: str | None
    schema_version: str


class HealthResponse(BaseModel):
    status: str
    store_version: str | None
    model_version: str | None
    run_id: str | None
    gate_verdict: str | None
    schema_version: str
    model_path: str
    provenance_source: str
    revision: str | None


# ── Where the model is, and who it is ────────────────────────────────────────


def model_path(settings: Settings) -> Path:
    explicit = os.getenv("MODEL_PATH")
    return Path(explicit) if explicit else settings.models_dir / "model.pkl"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def read_provenance(path: Path, settings: Settings) -> dict[str, Any]:
    """The loaded model's identity, from the most specific record that exists."""
    beside = path.parent / PROVENANCE_FILE
    if beside.exists():
        return {**_read_json(beside), "provenance_source": f"{beside}"}
    baked = settings.models_dir / BAKED_FILE
    if baked.exists():
        return {**_read_json(baked), "provenance_source": f"{baked} (baked into the image)"}
    return {
        "store_version": None,
        # The model file's own fingerprint: the same md5 dvc.lock records for it.
        "model_version": f"md5-{file_md5(path)[:12]}" if path.exists() else None,
        "run_id": _read_json(settings.run_id_path).get("run_id"),
        "gate_verdict": _read_json(settings.gate_report_path).get("verdict"),
        "provenance_source": "working tree (models/mlflow_run_id.json, reports/gate.json)",
    }


# ── The app ──────────────────────────────────────────────────────────────────


def validation_error(frame: pd.DataFrame) -> dict[str, Any]:
    """The 422 body: which checks failed, on which column, with which value."""
    report = validate_frame(frame, PredictionInput, source="request")
    return {
        "message": "the request broke the prediction contract",
        "schema": report["schema"],
        "schema_version": SCHEMA_VERSION,
        "failures": report["by_check"],  # e.g. {"age: less_than_or_equal_to(110)": 1}
        "cases": [
            {"column": c["column"], "check": c["check"], "value": c["value"]}
            for c in report["failure_cases"]
        ],
    }


def append_prediction(log_path: Path, record: dict[str, Any], response: "PredictionResponse") -> None:
    """One JSON line per answered request (HW4 R8 reads these as the drift report's current window).

    Only when PREDICTION_LOG is set. The records are client data, so the file is gitignored.
    """
    from datetime import datetime, timezone

    log_path.parent.mkdir(parents=True, exist_ok=True)
    line = {
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        **record,
        "probability": response.probability,
        "prediction": response.prediction,
        "store_version": response.store_version,
        "model_version": response.model_version,
    }
    with log_path.open("a") as handle:
        handle.write(json.dumps(line) + "\n")


def create_app(settings: Settings | None = None, registry: CollectorRegistry | None = None) -> FastAPI:
    """The app. Each app gets its own metrics registry (tests and the in-process smoke test create
    several apps in one process; the global registry would refuse the second set of metrics)."""
    settings = settings or load_settings()
    registry = registry if registry is not None else CollectorRegistry()
    prediction_log = Path(os.environ["PREDICTION_LOG"]) if os.getenv("PREDICTION_LOG") else None
    path = model_path(settings)
    provenance = read_provenance(path, settings)
    # Knative sets K_REVISION in every pod, so an answer can say which revision gave it.
    # Outside a cluster it is None.
    revision = os.getenv("K_REVISION")

    app = FastAPI(
        title="Bank marketing: will the client subscribe?",
        version=SCHEMA_VERSION,
        description="Scores one planned call. The request contract is the training contract "
        "without `duration` (known only after the call) and without the label.",
    )
    # Loaded once at startup. A missing model is not a crash: /health says 503 until it exists,
    # which is what a readiness probe needs.
    app.state.model = joblib.load(path) if path.exists() else None

    # HW4 R6: metrics. The middleware is the outermost layer, so it also counts FastAPI's own
    # 422s (a missing field) and any 500.
    metrics = build_metrics(registry)
    set_model_info(metrics, provenance)
    app.state.metrics = metrics
    app.middleware("http")(make_middleware(metrics, build_logger()))

    @app.get("/metrics", include_in_schema=False)
    def metrics_endpoint() -> Response:
        return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        if app.state.model is None:
            raise HTTPException(status_code=503, detail=f"model not loaded from {path}")
        return HealthResponse(
            status="ok",
            store_version=provenance.get("store_version"),
            model_version=provenance.get("model_version"),
            run_id=provenance.get("run_id"),
            gate_verdict=provenance.get("gate_verdict"),
            schema_version=SCHEMA_VERSION,
            model_path=str(path),
            provenance_source=provenance["provenance_source"],
            revision=revision,
        )

    @app.post("/predict", response_model=PredictionResponse)
    def predict(request: PredictionRequest) -> PredictionResponse:
        if app.state.model is None:
            raise HTTPException(status_code=503, detail=f"model not loaded from {path}")
        frame = pd.DataFrame([request.model_dump()])[list(FEATURE_COLUMNS)]
        try:
            frame = PredictionInput.validate(frame, lazy=True)
        except pa.errors.SchemaErrors:
            detail = validation_error(frame)
            for key, count in detail["failures"].items():
                metrics["violations"].labels(check=check_label(key)).inc(count)
            raise HTTPException(status_code=422, detail=detail) from None
        probability = float(app.state.model.predict_proba(frame)[0, 1])
        prediction = int(probability >= THRESHOLD)
        metrics["predictions"].labels(outcome="yes" if prediction else "no").inc()
        metrics["score"].observe(probability)
        response = PredictionResponse(
            prediction=prediction,
            label="yes" if prediction else "no",
            probability=round(probability, 4),
            store_version=provenance.get("store_version"),
            model_version=provenance.get("model_version"),
            run_id=provenance.get("run_id"),
            revision=revision,
            schema_version=SCHEMA_VERSION,
        )
        if prediction_log is not None:
            append_prediction(prediction_log, request.model_dump(), response)
        return response

    return app


app = create_app()
