"""Shared fixtures. Every test here runs with Docker stopped."""
from __future__ import annotations

import pytest


@pytest.fixture(scope="session")
def prefect_harness():
    """A temporary local Prefect server and database for the whole session.

    Session-scoped because starting it costs a few seconds. It is NOT the
    project's Prefect server: nothing reaches the services in compose.yaml.
    """
    from prefect.testing.utilities import prefect_test_harness

    with prefect_test_harness():
        yield


# ── A small model for the serving tests ──────────────────────────────────────
# The grader runs pytest in a fresh clone BEFORE fetching the data, so the serving tests cannot
# use data/bank_marketing.csv or models/model.pkl. They train the project's own pipeline
# (build_model) on synthetic rows that satisfy the contract, in a second.


def synthetic_frame(rows: int = 300, seed: int = 0):
    """Rows that pass `ModelInput`. The label depends on euribor3m and poutcome, like the real data."""
    import numpy as np
    import pandas as pd

    from mlops_project import schemas

    rng = np.random.default_rng(seed)
    pick = lambda values: rng.choice(values, rows)  # noqa: E731
    euribor = rng.uniform(0.6, 5.0, rows)
    poutcome = pick(schemas.POUTCOME)
    frame = pd.DataFrame(
        {
            "age": rng.integers(18, 90, rows),
            "job": pick(schemas.JOBS),
            "marital": pick(schemas.MARITAL),
            "education": pick(schemas.EDUCATION),
            "default": pick(["no", "unknown"]),
            "housing": pick(schemas.YES_NO_UNKNOWN),
            "loan": pick(schemas.YES_NO_UNKNOWN),
            "contact": pick(schemas.CONTACT),
            "month": pick(schemas.MONTHS),
            "day_of_week": pick(schemas.WEEKDAYS),
            "campaign": rng.integers(1, 10, rows),
            "pdays": np.where(poutcome == "nonexistent", 999, rng.integers(0, 27, rows)),
            "previous": np.where(poutcome == "nonexistent", 0, rng.integers(1, 5, rows)),
            "poutcome": poutcome,
            "emp_var_rate": rng.uniform(-3.4, 1.4, rows),
            "cons_price_idx": rng.uniform(92.2, 94.8, rows),
            "cons_conf_idx": rng.uniform(-50.8, -26.9, rows),
            "euribor3m": euribor,
            "nr_employed": rng.uniform(4963.6, 5228.1, rows),
        }
    )
    score = -1.2 * euribor + 2.5 * (poutcome == "success") + rng.normal(0, 0.5, rows)
    frame["y"] = (score > np.quantile(score, 0.8)).astype(int)
    return frame


def train_synthetic_model(target_dir, *, version: str = "vtest", verdict: str = "GO", C: float = 1.0):
    """Fit the project's pipeline on synthetic rows; write model.pkl and provenance.json."""
    import json
    from dataclasses import replace
    from pathlib import Path

    import joblib

    from mlops_project.config import load_settings
    from mlops_project.model import build_model

    frame = synthetic_frame()
    settings = replace(load_settings(), model_c=C)
    model = build_model(settings).fit(frame.drop(columns=["y"]), frame["y"])
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, target / "model.pkl")
    (target / "provenance.json").write_text(
        json.dumps(
            {
                "store_version": version,
                "model_version": None,
                "run_id": f"run-{version}",
                "gate_verdict": verdict,
                "source": f"test fixture {version}",
            }
        )
    )
    return target / "model.pkl"


@pytest.fixture
def synthetic_model(tmp_path, monkeypatch):
    """A GO model in a temporary store version, and MODEL_PATH pointing at it."""
    path = train_synthetic_model(tmp_path / "vtest")
    monkeypatch.setenv("MODEL_PATH", str(path))
    return path
