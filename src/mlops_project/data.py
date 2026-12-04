from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd
from sklearn.model_selection import train_test_split

from .config import Settings


def load_dataframe(settings: Settings) -> pd.DataFrame:
    """Load the dataset CSV. It is DVC-tracked, so a fresh clone needs `dvc pull` first."""
    if not settings.data_path.exists():
        raise FileNotFoundError(
            f"Dataset not found: {settings.data_path.name}. It is tracked by DVC, so a "
            "fresh clone does not have it: run `make dvc-pull`."
        )
    return pd.read_csv(settings.data_path)


def clean_frame(frame: pd.DataFrame, settings: Settings) -> pd.DataFrame:
    """Drop the columns the model must never see and turn the target into 1/0."""
    if settings.target_column not in frame.columns:
        raise KeyError(
            f"Target column '{settings.target_column}' not in data "
            f"(columns: {list(frame.columns)}). Check data.target in params.yaml."
        )
    # Leakage guard: drop columns the model must never see (data.drop_columns).
    frame = frame.drop(columns=[c for c in settings.drop_columns if c in frame.columns])
    labels = frame[settings.target_column]
    if labels.dtype == object:
        # "yes"/"no" -> 1/0, so that precision, recall and F1 are about the positive class.
        frame = frame.assign(**{settings.target_column: (labels == settings.positive_label).astype(int)})
    return frame


def split_frame(frame: pd.DataFrame, settings: Settings) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Stratified train/test split: both parts keep the same share of positives."""
    return train_test_split(
        frame,
        test_size=settings.test_size,
        random_state=settings.random_seed,
        stratify=frame[settings.target_column],
    )


def features_and_target(frame: pd.DataFrame, settings: Settings):
    return frame.drop(columns=[settings.target_column]), frame[settings.target_column]


def file_md5(path: Path) -> str:
    """The md5 of a file's bytes: the same value DVC writes into a `.dvc` pointer."""
    return hashlib.md5(Path(path).read_bytes()).hexdigest()
