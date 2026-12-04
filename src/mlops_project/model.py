from __future__ import annotations

from sklearn.compose import ColumnTransformer, make_column_selector
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from .config import Settings


def build_preprocessor() -> ColumnTransformer:
    """Numbers are scaled, text categories are one-hot encoded.

    The preprocessing lives inside the model pipeline, so it is fitted on the
    training rows only and is saved together with the model (no skew later).
    `handle_unknown="ignore"` keeps the model working if a new category appears.
    """
    return ColumnTransformer(
        [
            ("numeric", StandardScaler(), make_column_selector(dtype_include="number")),
            (
                "categorical",
                OneHotEncoder(handle_unknown="ignore"),
                make_column_selector(dtype_exclude="number"),
            ),
        ]
    )


def build_model(settings: Settings) -> Pipeline:
    """Preprocessing + LogisticRegression, with the hyperparameters from params.yaml."""
    # class_weight="balanced": only ~11% of clients say yes, so without it the
    # model learns to answer "no" almost always.
    estimator = LogisticRegression(
        C=settings.model_c,
        class_weight=None if settings.class_weight == "none" else settings.class_weight,
        max_iter=settings.max_iter,
    )
    return Pipeline([("preprocess", build_preprocessor()), ("model", estimator)])


def evaluate_model(model: Pipeline, x_test, y_test) -> dict:
    predictions = model.predict(x_test)
    scores = model.predict_proba(x_test)[:, 1]
    return {
        # Primary metric: threshold-free, and it does not move with the share
        # of positives (which changes a lot over time in this dataset).
        "roc_auc": round(float(roc_auc_score(y_test, scores)), 4),
        "f1": round(float(f1_score(y_test, predictions, zero_division=0)), 4),
        "precision": round(float(precision_score(y_test, predictions, zero_division=0)), 4),
        "recall": round(float(recall_score(y_test, predictions, zero_division=0)), 4),
        # Reported for reference only: always answering "no" scores ~0.887.
        "accuracy": round(float(accuracy_score(y_test, predictions)), 4),
    }
