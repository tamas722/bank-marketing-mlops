"""Run a contract and turn its failures into a plain, deterministic report.

The report is a dict of plain values (no timestamp), so the same data always gives the same
file: it can go into Git, into a test and into `dvc.lock` without churning.
"""
from __future__ import annotations

import json
import warnings
from pathlib import Path

import pandas as pd
import pandera.pandas as pa

from .schemas import SCHEMA_VERSION

# A pandas warning raised inside Pandera's report code; it says nothing about our data.
warnings.filterwarnings("ignore", category=FutureWarning, module=r"pandera\..*")

# The report keeps the first 50 failure cases; `n_failure_cases` is the true total.
MAX_REPORTED_CASES = 50


def validate_frame(frame: pd.DataFrame, schema, source: str = "") -> dict:
    """Check `frame` against `schema` and return a report. A failure is a report, not an exception."""
    report: dict = {
        "source": source,
        "schema": schema.Config.name,
        "schema_version": SCHEMA_VERSION,
        "rows": int(len(frame)),
        "columns": int(frame.shape[1]),
        "passed": True,
        "n_failure_cases": 0,
        "by_check": {},
        "failure_cases": [],
    }
    try:
        schema.validate(frame, lazy=True)  # lazy: collect every failure, not just the first
        return report
    except pa.errors.SchemaErrors as errors:
        cases = errors.failure_cases

    report["passed"] = False
    report["n_failure_cases"] = int(len(cases))
    report["by_check"] = {
        f"{'(frame)' if pd.isna(col) else col}: {check}": int(n)
        for (col, check), n in cases.groupby(["column", "check"], dropna=False).size().items()
    }
    report["failure_cases"] = [
        {
            "row": None if pd.isna(row["index"]) else int(row["index"]),
            "column": None if pd.isna(row["column"]) else str(row["column"]),
            "check": str(row["check"]),
            "value": None if pd.isna(row["failure_case"]) else str(row["failure_case"]),
        }
        for _, row in cases.head(MAX_REPORTED_CASES).iterrows()
    ]
    return report


def write_report(report: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n")


def format_report(report: dict, limit: int = 15) -> str:
    """The report as text, for the command line."""
    verdict = "PASS" if report["passed"] else "FAIL"
    lines = [
        f"[{verdict}] {report['schema']} v{report['schema_version']} on {report['source']}"
        f" - {report['rows']} rows, {report['columns']} columns"
    ]
    if report["passed"]:
        return "\n".join(lines)
    lines.append(f"  {report['n_failure_cases']} failure case(s):")
    for case in report["failure_cases"][:limit]:
        row = "-" if case["row"] is None else case["row"]
        lines.append(f"    row {row:>6}  {case['column'] or '(frame)':<14} {case['check'][:40]:<40} {case['value']}")
    if report["n_failure_cases"] > limit:
        lines.append(f"    ... and {report['n_failure_cases'] - limit} more (see the JSON report)")
    return "\n".join(lines)
