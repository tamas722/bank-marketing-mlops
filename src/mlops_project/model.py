from __future__ import annotations

from sklearn.compose import ColumnTransformer, make_column_selector
from sklearn.linear_model import LinearRegression, LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    f1_score,
    mean_absolute_error,
    precision_score,
    r2_score,
    recall_score,
    roc_auc_score,
    root_mean_squared_error,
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
    """A simple, honest baseline. Swap in a stronger estimator as your project grows."""
    if settings.problem_type == "classification":
        estimator = LogisticRegression(max_iter=settings.max_iter, class_weight="balanced")
    else:
        estimator = LinearRegression()
    return Pipeline([("preprocess", build_preprocessor()), ("model", estimator)])


def evaluate_model(model: Pipeline, x_test, y_test, settings: Settings) -> dict:
    predictions = model.predict(x_test)
    if settings.problem_type == "classification":
        scores = model.predict_proba(x_test)[:, 1]
        return {
            "roc_auc": round(float(roc_auc_score(y_test, scores)), 4),
            "f1": round(float(f1_score(y_test, predictions, zero_division=0)), 4),
            "precision": round(float(precision_score(y_test, predictions, zero_division=0)), 4),
            "recall": round(float(recall_score(y_test, predictions, zero_division=0)), 4),
            "accuracy": round(float(accuracy_score(y_test, predictions)), 4),
        }
    return {
        "rmse": round(float(root_mean_squared_error(y_test, predictions)), 4),
        "mae": round(float(mean_absolute_error(y_test, predictions)), 4),
        "r2": round(float(r2_score(y_test, predictions)), 4),
    }