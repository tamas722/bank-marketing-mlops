"""Tests that run WITHOUT the dataset and without Docker, on small synthetic data."""
from __future__ import annotations

import numpy as np
import pandas as pd

from mlops_project.config import Settings
from mlops_project.data import clean_frame, features_and_target, split_frame
from mlops_project.dvc_meta import pointer_md5, remote_object_key
from mlops_project.model import build_model, evaluate_model


def _bank_like(n=200, seed=2) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    df = pd.DataFrame(
        {
            "age": rng.integers(18, 90, size=n),
            "job": rng.choice(["admin.", "technician", "unknown"], size=n),
            "duration": rng.integers(0, 1000, size=n),
        }
    )
    df["y"] = np.where(df["age"] > 50, "yes", "no")
    return df


def test_leaky_column_dropped_and_target_is_binary():
    """`duration` never reaches the model, and "yes"/"no" becomes 1/0."""
    frame = clean_frame(_bank_like(), Settings())
    assert "duration" not in frame.columns
    assert set(frame["y"].unique()) <= {0, 1}


def test_split_keeps_the_share_of_positives():
    settings = Settings(random_seed=0)
    train, test = split_frame(clean_frame(_bank_like(), settings), settings)
    assert abs(train["y"].mean() - test["y"].mean()) < 0.05


def test_pipeline_trains_on_text_and_numbers():
    settings = Settings(random_seed=0)
    train, test = split_frame(clean_frame(_bank_like(), settings), settings)
    model = build_model(settings)
    model.fit(*features_and_target(train, settings))
    metrics = evaluate_model(model, *features_and_target(test, settings))
    assert {"roc_auc", "f1", "precision", "recall", "accuracy"} <= set(metrics)
    assert 0.0 <= metrics["roc_auc"] <= 1.0


def test_class_weight_none_is_accepted():
    model = build_model(Settings(class_weight="none"))
    assert model.named_steps["model"].class_weight is None


def test_pointer_md5_and_remote_key(tmp_path):
    data = tmp_path / "bank_marketing.csv"
    (tmp_path / "bank_marketing.csv.dvc").write_text(
        "outs:\n- md5: 0fe399a38d79b0b1df485dbf411f7c79\n  size: 10\n  hash: md5\n  path: bank_marketing.csv\n"
    )
    md5 = pointer_md5(data)
    assert md5 == "0fe399a38d79b0b1df485dbf411f7c79"
    assert remote_object_key(md5) == "files/md5/0f/e399a38d79b0b1df485dbf411f7c79"
