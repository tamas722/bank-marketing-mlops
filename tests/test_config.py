from pathlib import Path

import pytest

from mlops_project.config import Settings, _validate, load_settings

ROOT = Path(__file__).resolve().parents[1]


def test_defaults():
    s = Settings()
    assert s.target_column == "y"
    assert "duration" in s.drop_columns
    assert 0.0 < s.test_size < 1.0


def test_params_yaml_is_the_source_of_hyperparameters():
    """The values come from params.yaml (which DVC hashes), not from .env."""
    s = load_settings(ROOT)
    assert s.data_path.name == "bank_marketing.csv"
    assert s.drop_columns == ("duration",)
    assert s.class_weight in ("balanced", "none")


def test_invalid_test_size_rejected():
    with pytest.raises(ValueError):
        _validate(Settings(test_size=1.5))


def test_invalid_class_weight_rejected():
    with pytest.raises(ValueError):
        _validate(Settings(class_weight="heavy"))


def test_invalid_c_rejected():
    with pytest.raises(ValueError):
        _validate(Settings(model_c=0))
