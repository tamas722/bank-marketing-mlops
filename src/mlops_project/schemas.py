"""The two data contracts.

    data/bank_marketing.csv --> [Ingestion] --> clean_frame --> [ModelInput] --> model
                                 (validate stage)                (prepare stage)

`Ingestion` says what an arriving file may look like. `ModelInput` says what the model may
see. They differ, because the data changes between the two boundaries: the leaky column is
dropped and the target becomes 1/0.

The bounds are sanity bands, not business rules: each one is wider than anything in the real
data (see docs/DATA_DICTIONARY.md), so the real data passes, and a corrupted value (a unit
mix-up, a column shifted by one, a typo) fails.
"""
from __future__ import annotations

import pandera.pandas as pa
from pandera.typing.pandas import Series

# Bump whenever a rule changes. It is written into reports/validation.json.
SCHEMA_VERSION = "1.0.0"

# ── Allowed categories (every value seen in the data; `unknown` = missing) ────
JOBS = [
    "admin.", "blue-collar", "entrepreneur", "housemaid", "management", "retired",
    "self-employed", "services", "student", "technician", "unemployed", "unknown",
]
MARITAL = ["divorced", "married", "single", "unknown"]
EDUCATION = [
    "basic.4y", "basic.6y", "basic.9y", "high.school", "illiterate",
    "professional.course", "university.degree", "unknown",
]
YES_NO_UNKNOWN = ["no", "yes", "unknown"]
CONTACT = ["cellular", "telephone"]
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
WEEKDAYS = ["mon", "tue", "wed", "thu", "fri"]
POUTCOME = ["failure", "nonexistent", "success"]

# `pdays = 999` is the code for "never contacted before". Real values are 0-27 days.
PDAYS_NEVER = 999
MAX_REAL_PDAYS = 365  # a previous campaign more than a year ago is not "recent contact"


class _ClientAndCampaign(pa.DataFrameModel):
    """The 19 columns that both contracts share (everything except `duration` and `y`)."""

    # Client
    age: Series[int] = pa.Field(ge=17, le=110, description="adult clients; 17 is the youngest seen")
    job: Series[str] = pa.Field(isin=JOBS)
    marital: Series[str] = pa.Field(isin=MARITAL)
    education: Series[str] = pa.Field(isin=EDUCATION)
    default: Series[str] = pa.Field(isin=YES_NO_UNKNOWN)
    housing: Series[str] = pa.Field(isin=YES_NO_UNKNOWN)
    loan: Series[str] = pa.Field(isin=YES_NO_UNKNOWN)
    # Last contact
    contact: Series[str] = pa.Field(isin=CONTACT)
    month: Series[str] = pa.Field(isin=MONTHS)
    day_of_week: Series[str] = pa.Field(isin=WEEKDAYS)
    # Campaign history
    campaign: Series[int] = pa.Field(ge=1, le=100, description="the last call counts, so at least 1")
    pdays: Series[int] = pa.Field(ge=0, le=PDAYS_NEVER)
    previous: Series[int] = pa.Field(ge=0, le=50)
    poutcome: Series[str] = pa.Field(isin=POUTCOME)
    # National indicators (Banco de Portugal); wide bands around the 2008-2010 values
    emp_var_rate: Series[float] = pa.Field(ge=-10, le=10, description="quarterly %, -3.4..1.4 seen")
    cons_price_idx: Series[float] = pa.Field(ge=50, le=150, description="index, 92.2..94.8 seen")
    cons_conf_idx: Series[float] = pa.Field(ge=-100, le=100, description="index, -50.8..-26.9 seen")
    euribor3m: Series[float] = pa.Field(ge=-1, le=10, description="%, 0.63..5.05 seen; negative after 2014")
    nr_employed: Series[float] = pa.Field(ge=4000, le=6000, description="quarterly, 4963.6..5228.1 seen")

    @pa.check("pdays", name="pdays_is_days_or_never_code")
    def pdays_is_days_or_never_code(cls, pdays: Series[int]) -> Series[bool]:
        """`pdays` is either the 999 code or a real number of days, never something in between."""
        return (pdays == PDAYS_NEVER) | (pdays <= MAX_REAL_PDAYS)


class Ingestion(_ClientAndCampaign):
    """What an arriving file may look like: the 21 columns of the UCI export, nothing else."""

    duration: Series[int] = pa.Field(ge=0, le=4 * 3600, description="seconds; 4 hours is no phone sale")
    y: Series[str] = pa.Field(isin=["yes", "no"])

    class Config:
        name = "Ingestion"
        strict = True      # an extra or a missing column fails
        coerce = True      # "56" becomes 56; "abc" in a number column fails
        unique_column_names = True


class ModelInput(_ClientAndCampaign):
    """What the model may see. Stricter than `Ingestion` where it matters for this data:

    # `duration` is not declared, so with strict=True its presence FAILS: it is only known
    # after the call, and a model that sees it cheats (ROC-AUC 0.94 instead of 0.80).
    The target is already 1/0, not "yes"/"no".
    """

    y: Series[int] = pa.Field(isin=[0, 1])

    class Config:
        name = "ModelInput"
        strict = True
        coerce = True




class PredictionInput(_ClientAndCampaign):
    """What one prediction request may contain: the model's 19 features, no `duration`, no `y`.

    It inherits the rules of `_ClientAndCampaign`, so training and serving check a record with
    the same object: a rule changed for training is changed for serving too.
    """

    class Config:
        name = "PredictionInput"
        strict = True  # a missing feature, or an extra one such as `duration`, fails
        coerce = True


# The model's input columns, in the order it was fitted with (the CSV order without `duration`).
FEATURE_COLUMNS: tuple[str, ...] = tuple(PredictionInput.to_schema().columns)
