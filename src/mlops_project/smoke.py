"""The smoke test (HW4 R4): is this the model we meant to release, and does it behave?

A pod can be Ready and answer every request with HTTP 200 while it serves the wrong model, so
the smoke test checks the model itself, once per release, before the new version gets traffic.

  identity   /health answers, names the expected store version, and its gate verdict is GO
  contract   a record the contract forbids gets a 422 naming the failed check
  behaviour  the two clients at the ends of the data get the answers every good model gives

Every check takes a client with `.get()` and `.post()`, so the same suite runs in-process
(FastAPI's TestClient on a store version, `make smoke-local`) and against a deployed endpoint
(httpx, `make smoke`).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

# ── The behaviour records: the two ends of the data ──────────────────────────
#
# Real rows of data/bank_marketing.csv (without `duration` and `y`): the "yes" and the "no"
# with the highest and the lowest score of all 41 188 rows under v1. Each one is at the end of
# every strong signal at once, so any model that learned the main pattern answers them the
# same way, far from the 0.5 threshold:
#
#   CLEARLY_YES (row 40373): August 2010, euribor 0.90 % and 4 992 employed (the crisis
#     years, when clients said yes most often), reached on a mobile phone, and the PREVIOUS
#     campaign was a success six days ago. True answer: yes.
#   CLEARLY_NO (row 4107): May 2008, euribor 4.86 % (the boom, when almost everyone said no),
#     a landline, never contacted before, and already called 56 times in this campaign.
#     True answer: no.
#
# v1, v2 and even the NO-GO v3 put them on the right side (v1: 0.987 vs 0.023). If a new
# model flips either, it has lost the signal the whole model rests on, whatever its metrics say.
CLEARLY_YES: dict[str, Any] = {
    "age": 18, "job": "student", "marital": "single", "education": "unknown",
    "default": "no", "housing": "yes", "loan": "no",
    "contact": "cellular", "month": "aug", "day_of_week": "wed",
    "campaign": 2, "pdays": 6, "previous": 1, "poutcome": "success",
    "emp_var_rate": -1.7, "cons_price_idx": 94.027, "cons_conf_idx": -38.3,
    "euribor3m": 0.9, "nr_employed": 4991.6,
}
CLEARLY_NO: dict[str, Any] = {
    "age": 32, "job": "admin.", "marital": "married", "education": "university.degree",
    "default": "unknown", "housing": "unknown", "loan": "unknown",
    "contact": "telephone", "month": "may", "day_of_week": "mon",
    "campaign": 56, "pdays": 999, "previous": 0, "poutcome": "nonexistent",
    "emp_var_rate": 1.1, "cons_price_idx": 93.994, "cons_conf_idx": -36.4,
    "euribor3m": 4.858, "nr_employed": 5191.0,
}

# The contract check: an impossible age must be refused, by name.
ILLEGAL = {**CLEARLY_YES, "age": 250}
ILLEGAL_CHECK = "age: less_than_or_equal_to(110)"
# `duration` is only known after the call: a request that carries it is a leak.
LEAKING = {**CLEARLY_NO, "duration": 261}

# Used when no rollout plan is given.
DEFAULT_MIN_SPREAD = 0.8


class Caller(Protocol):
    """What TestClient and httpx.Client have in common."""

    def get(self, url: str, **kwargs: Any) -> Any: ...
    def post(self, url: str, **kwargs: Any) -> Any: ...


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    detail: str


def check_identity(client: Caller, *, expect_version: str | None = None) -> list[Check]:
    response = client.get("/health")
    if response.status_code != 200:
        return [
            Check("identity.health", False, f"/health returned {response.status_code}"),
            Check("identity.gate", False, "not checked: /health did not answer"),
        ]
    body = response.json()
    checks = [
        Check(
            "identity.health",
            body.get("status") == "ok",
            f"status={body.get('status')} store_version={body.get('store_version')} "
            f"model={body.get('model_version')} revision={body.get('revision') or '-'}",
        )
    ]
    if expect_version is not None:
        checks.append(
            Check(
                "identity.version",
                body.get("store_version") == expect_version,
                f"expected {expect_version}, serving {body.get('store_version')}",
            )
        )
    verdict = body.get("gate_verdict")
    checks.append(Check("identity.gate", verdict == "GO", f"gate_verdict={verdict} (a release needs GO)"))
    return checks


def check_contract(client: Caller) -> list[Check]:
    checks = []
    response = client.post("/predict", json=ILLEGAL)
    detail = response.json().get("detail", {}) if response.status_code == 422 else {}
    failures = detail.get("failures", {}) if isinstance(detail, dict) else {}
    checks.append(
        Check(
            "contract.illegal_rejected",
            response.status_code == 422 and ILLEGAL_CHECK in failures,
            f"age=250 -> {response.status_code} naming {sorted(failures) or 'nothing'}",
        )
    )
    response = client.post("/predict", json=LEAKING)
    checks.append(
        Check(
            "contract.leak_rejected",
            response.status_code == 422 and "duration" in response.text,
            f"a request carrying `duration` -> {response.status_code}",
        )
    )
    return checks


def check_behaviour(client: Caller, *, min_spread: float = DEFAULT_MIN_SPREAD) -> list[Check]:
    answers: dict[str, dict[str, Any]] = {}
    for name, record in (("yes", CLEARLY_YES), ("no", CLEARLY_NO)):
        response = client.post("/predict", json=record)
        if response.status_code != 200:
            return [Check(f"behaviour.clearly_{name}", False, f"a legal record returned {response.status_code}")]
        answers[name] = response.json()
    yes, no = answers["yes"], answers["no"]
    spread = yes["probability"] - no["probability"]
    return [
        Check("behaviour.clearly_yes_is_yes", yes["prediction"] == 1, f"p={yes['probability']} -> {yes['label']}"),
        Check("behaviour.clearly_no_is_no", no["prediction"] == 0, f"p={no['probability']} -> {no['label']}"),
        Check(
            "behaviour.spread",
            spread >= min_spread,
            f"p(yes) - p(no) = {spread:.4f} (minimum {min_spread}, release.yaml smoke.min_probability_spread)",
        ),
    ]


def run_smoke(client: Caller, *, expect_version: str | None = None, min_spread: float = DEFAULT_MIN_SPREAD) -> dict[str, Any]:
    """Every check, without stopping at the first failure."""
    checks = [
        *check_identity(client, expect_version=expect_version),
        *check_contract(client),
        *check_behaviour(client, min_spread=min_spread),
    ]
    failed = [c.name for c in checks if not c.passed]
    return {
        "verdict": "FAIL" if failed else "PASS",
        "passed": len(checks) - len(failed),
        "failed": failed,
        "checks": [{"name": c.name, "passed": c.passed, "detail": c.detail} for c in checks],
    }


def format_smoke(report: dict[str, Any], target: str) -> str:
    lines = [f"smoke test against {target}"]
    for check in report["checks"]:
        mark = "pass" if check["passed"] else "FAIL"
        lines.append(f"  {mark:4}  {check['name']:30} {check['detail']}")
    failed = report["failed"]
    lines.append(
        f"{report['verdict']} - {report['passed']} passed, {len(failed)} failed"
        + (f": {', '.join(failed)}" if failed else "")
    )
    return "\n".join(lines)


# ── The two ways to run it ───────────────────────────────────────────────────


def smoke_store_version(settings, version: str, *, min_spread: float) -> dict[str, Any]:
    """In-process: the service with model-store/<version>/model.pkl, through TestClient."""
    import os
    import warnings

    with warnings.catch_warnings():  # Starlette's notice about httpx: not about this project
        warnings.simplefilter("ignore", DeprecationWarning)
        from fastapi.testclient import TestClient

    from .api import create_app
    from .rollout import MODEL_FILE, store_dir

    path = store_dir(settings) / version / MODEL_FILE
    if not path.exists():
        raise FileNotFoundError(f"{path} does not exist: run `make model-publish VERSION={version}` first")
    previous = os.environ.get("MODEL_PATH")
    os.environ["MODEL_PATH"] = str(path)
    try:
        client = TestClient(create_app(settings))
    finally:
        if previous is None:
            os.environ.pop("MODEL_PATH", None)
        else:
            os.environ["MODEL_PATH"] = previous
    return run_smoke(client, expect_version=version, min_spread=min_spread)


def smoke_endpoint(url: str, *, host: str | None, version: str | None, min_spread: float) -> dict[str, Any]:
    """Against a deployed service. `host` is the Host header the KServe gateway routes on."""
    import httpx

    headers = {"Host": host} if host else {}
    with httpx.Client(base_url=url, headers=headers, timeout=10.0) as client:
        return run_smoke(client, expect_version=version, min_spread=min_spread)
