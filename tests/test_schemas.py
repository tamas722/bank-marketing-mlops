"""The two contracts on a handful of bank-like rows."""
from __future__ import annotations

import pandas as pd

from mlops_project.config import Settings
from mlops_project.data import clean_frame
from mlops_project.schemas import Ingestion, ModelInput
from mlops_project.validation import validate_frame

ROW = {
    "age": 56, "job": "housemaid", "marital": "married", "education": "basic.4y",
    "default": "no", "housing": "no", "loan": "no", "contact": "telephone", "month": "may",
    "day_of_week": "mon", "duration": 261, "campaign": 1, "pdays": 999, "previous": 0,
    "poutcome": "nonexistent", "emp_var_rate": 1.1, "cons_price_idx": 93.994,
    "cons_conf_idx": -36.4, "euribor3m": 4.857, "nr_employed": 5191.0, "y": "no",
}


def _frame(**changes):
    return pd.DataFrame([ROW, {**ROW, "age": 41, "y": "yes", **changes}])


def test_real_looking_rows_pass_ingestion():
    assert validate_frame(_frame(), Ingestion)["passed"]


def test_an_impossible_age_fails_ingestion():
    report = validate_frame(_frame(age=250), Ingestion)
    assert not report["passed"]
    assert report["failure_cases"][0]["column"] == "age"


def test_pdays_between_a_year_and_the_999_code_fails():
    assert not validate_frame(_frame(pdays=500), Ingestion)["passed"]


def test_an_unknown_category_fails():
    assert not validate_frame(_frame(job="pilot"), Ingestion)["passed"]


def test_model_input_refuses_the_leaky_column():
    """`duration` passes ingestion but must never reach the model."""
    with_duration = _frame().assign(y=[0, 1])
    assert not validate_frame(with_duration, ModelInput)["passed"]
    assert validate_frame(clean_frame(_frame(), Settings()), ModelInput)["passed"]
