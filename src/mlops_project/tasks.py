"""The flow's tasks, and the plain functions they are made of.

The rule of this module: the WORK lives in plain functions (testable without
Prefect, without Docker, in a millisecond), and the `@task` wrappers at the
bottom only add what Prefect is for: a name in the run history, logs, and a
retry policy.

The retry policy, in one sentence: a task retries only if the SAME call, run
again a few seconds later, might succeed, and is safe to repeat. Here that means
the three calls that cross the network. Everything else is local and
deterministic: if it failed once, it fails again, and a retry only delays the
error message. The full table with a reason per task is in docs/hw3.md.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml
from prefect import get_run_logger, task
from prefect.tasks import exponential_backoff

from .config import Settings

DATA_POINTER = "data/bank_marketing.csv.dvc"


class ParamsNotCommitted(RuntimeError):
    """The scheduled entry point refuses an uncommitted params.yaml."""


class PipelineFailed(RuntimeError):
    """`dvc repro` failed for a reason other than a NO-GO verdict.

    Carries which DVC stages ran, so the failure record can say how far it got.
    """

    def __init__(self, message: str, stages: dict | None = None):
        super().__init__(message)
        self.stages = stages or {}


# ── Plain functions: the logic, testable without Prefect ─────────────────────


def params_yaml_state(project_root: Path) -> str:
    """"committed" if params.yaml has no staged or unstaged changes, else "uncommitted".

    `git status --porcelain` lists a file with either kind of change. If Git
    itself fails, the answer is "uncommitted": not knowing is not a pass.
    """
    result = subprocess.run(
        ["git", "status", "--porcelain", "--", "params.yaml"],
        cwd=project_root, capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:
        return "uncommitted"
    return "committed" if result.stdout.strip() == "" else "uncommitted"


def refusal_message() -> str:
    return (
        "params.yaml has uncommitted changes (staged or unstaged), so this scheduled run "
        "will not train: nobody would know which values built the model.\n"
        "  Fix: commit the change   git add params.yaml && git commit -m \"Change <param>\"\n"
        "   or undo it              git restore --staged --worktree params.yaml\n"
        "  A manual run (`make flow`) may use an uncommitted params.yaml; its record says so."
    )


def dvc_env() -> dict:
    """DVC reads the AWS_* names; this project keeps the Silo keys under S3_* in .env.

    A subprocess inherits the environment, not the Makefile's mapping, so the
    mapping is done again here. Without it `dvc pull` fails to authenticate.
    """
    env = dict(os.environ)
    if "S3_ACCESS_KEY" in env:
        env.setdefault("AWS_ACCESS_KEY_ID", env["S3_ACCESS_KEY"])
    if "S3_SECRET_KEY" in env:
        env.setdefault("AWS_SECRET_ACCESS_KEY", env["S3_SECRET_KEY"])
    env["DVC_PAGER"] = "cat"
    # Lets the train stage tag its MLflow run with the Prefect flow run that started it,
    # so the two histories can be joined (see pipeline.train).
    try:
        from prefect.runtime import flow_run

        if flow_run.name:
            env["MLOPS_PREFECT_FLOW_RUN"] = str(flow_run.name)
    except Exception:  # noqa: BLE001 - outside a run
        pass
    return env


def run_dvc(project_root: Path, *args: str) -> subprocess.CompletedProcess:
    """Run `python -m dvc <args>` with the project's environment."""
    return subprocess.run(
        [sys.executable, "-m", "dvc", *args],
        cwd=project_root, capture_output=True, text=True, check=False, env=dvc_env(),
    )


def _tail(result: subprocess.CompletedProcess, lines: int = 6) -> str:
    text = ((result.stderr or "") + "\n" + (result.stdout or "")).strip()
    return "\n  ".join(text.splitlines()[-lines:]) or "no output"


def stage_lines(output: str) -> dict:
    """Which DVC stages ran and which were skipped, read from `dvc repro`'s output."""
    ran = re.findall(r"Running stage '([\w-]+)'", output)
    skipped = re.findall(r"Stage '([\w-]+)' didn't change", output)
    failed = re.findall(r"failed to reproduce '([\w-]+)'", output)
    return {"ran": ran, "skipped": skipped, "failed": failed[0] if failed else None}


def interpret_repro(returncode: int, output: str, gate_report_path: Path) -> dict:
    """Turn `dvc repro`'s result into a verdict, or an exception.

    Three cases:
      exit 0                    -> the gate said GO (or nothing was stale): read reports/gate.json
      the `gate` stage failed   -> the gate said NO-GO. That is an ANSWER, not a crash:
                                   return the verdict, so the flow can refuse to register
      any other stage failed    -> a real failure (bad data, a bug): raise
    """
    stages = stage_lines(output)
    if returncode != 0 and stages["failed"] != "gate":
        where = stages["failed"] or "an unknown stage"
        raise PipelineFailed(f"dvc repro failed at stage '{where}'", stages)
    if not gate_report_path.exists():
        raise PipelineFailed("dvc repro finished but reports/gate.json is missing")
    report = json.loads(gate_report_path.read_text())
    return {
        "verdict": report.get("verdict"),
        "criteria_version": report.get("criteria_version"),
        "summary": report.get("summary", {}),
        "failed_checks": [c["id"] for c in report.get("checks", []) if c.get("status") == "fail"],
        **stages,
    }


def params_used(lock_path: Path, stage: str = "train") -> dict:
    """The parameter values `stage` used in its last run, as dvc.lock records them.

    The lock, not params.yaml: the record must say what TRAINED the model, not
    what somebody typed afterwards.
    """
    if not lock_path.exists():
        return {}
    lock = yaml.safe_load(lock_path.read_text()) or {}
    recorded = ((lock.get("stages") or {}).get(stage) or {}).get("params") or {}
    return {name: value for values in recorded.values() for name, value in values.items()}


def existing_version_for_run(versions, run_id: str) -> str | None:
    """A registered version already made from `run_id`, if there is one."""
    for version in versions:
        if getattr(version, "run_id", None) == run_id:
            return str(version.version)
    return None


def make_record(**fields) -> dict:
    """One flow run as a flat dict, with a UTC timestamp first. The schema is fixed."""
    keys = ("entry_point", "deployment", "status", "verdict", "failed_task", "error",
            "tasks_completed", "params", "params_yaml", "stages_ran", "stages_skipped",
            "stage_failed", "registered_version", "flow_run")
    record = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    record.update({key: fields.get(key) for key in keys})
    return record


def append_record(path: Path, record: dict) -> None:
    """Append ONE JSON line. A fixed format, so a script (or a person with grep) can read it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        handle.write(json.dumps(record, sort_keys=False) + "\n")


def _log():
    """Prefect's run logger inside a run, a plain logger outside (e.g. `task.fn()` in tests)."""
    try:
        return get_run_logger()
    except Exception:  # noqa: BLE001 - MissingContextError outside a run
        return logging.getLogger(__name__)


# ── The retry policy for the network edges ───────────────────────────────────

NETWORK_RETRIES = {
    "retries": 3,
    # 2 s, 4 s, 8 s: a restarting Silo gets time to come back.
    "retry_delay_seconds": exponential_backoff(backoff_factor=2),
    # Each delay is randomised by up to +-50%, so tasks that failed together
    # do not all retry at the same instant against a service that is recovering.
    "retry_jitter_factor": 0.5,
}


# ── Tasks without retries: local and deterministic ───────────────────────────


@task
def check_params(settings: Settings) -> str:
    """Is params.yaml committed? Git on the local disk: a retry cannot change the answer."""
    state = params_yaml_state(settings.project_root)
    _log().info("params.yaml is %s", state)
    return state


@task
def run_pipeline(settings: Settings) -> dict:
    """`dvc repro`: validate -> prepare -> train -> evaluate -> gate, as ONE task.

    DVC already owns this graph: which stages are stale, in which order, what to
    skip. Five Prefect tasks calling `dvc repro -s <stage>` would put two schedulers
    in charge of one graph. Each DVC line is copied into the task's log, so the
    Prefect UI still shows which stages ran.

    No retries: if `validate` rejected the data, it rejects it again; if the gate
    said NO-GO, it says it again. A retry would only delay the answer.
    """
    logger = _log()
    result = run_dvc(settings.project_root, "repro")
    output = (result.stdout or "") + "\n" + (result.stderr or "")
    for line in output.splitlines():
        if line.strip():
            logger.info(line.rstrip())
    try:
        outcome = interpret_repro(result.returncode, output, settings.gate_report_path)
    except PipelineFailed as error:
        raise PipelineFailed(f"{error}:\n  {_tail(result)}", error.stages) from None
    logger.info("DVC stages ran: %s; skipped: %s", outcome["ran"] or "none", outcome["skipped"] or "none")
    return outcome


@task
def read_params_used(settings: Settings) -> dict:
    """The hyperparameters the train stage used, from dvc.lock. A local file read."""
    return params_used(settings.project_root / "dvc.lock")


@task
def record_run(settings: Settings, record: dict) -> None:
    """Append the run's one-line record to reports/flow_runs.log.

    No retries, and deliberately: appending is NOT idempotent (a retry after a
    half-finished write would add a second line), and it is a local file write
    that does not fail transiently.
    """
    append_record(settings.flow_log_path, record)
    _log().info("record: %s", json.dumps(record))


# ── Tasks with retries: the network edges ────────────────────────────────────


@task(**NETWORK_RETRIES)
def pull_data(settings: Settings) -> str:
    """`dvc pull` of the dataset from Silo.

    RETRIES: a network call. A restarting object store or a dropped connection
    succeeds a few seconds later.
    IDEMPOTENT: the object's name is its md5, so pulling twice writes the same bytes.
    Only the dataset is pulled: the pipeline outputs are rebuilt by `dvc repro`.
    """
    result = run_dvc(settings.project_root, "pull", DATA_POINTER)
    if result.returncode != 0:
        raise RuntimeError(f"dvc pull failed (exit {result.returncode}):\n  {_tail(result, 4)}")
    _log().info("dvc pull: %s", (result.stdout or "").strip().splitlines()[-1:] or "ok")
    return "pulled"


@task(**NETWORK_RETRIES)
def push_data(settings: Settings) -> str:
    """`dvc push` of the cache to Silo. Retries and is idempotent for the same reasons as the pull."""
    result = run_dvc(settings.project_root, "push")
    if result.returncode != 0:
        raise RuntimeError(f"dvc push failed (exit {result.returncode}):\n  {_tail(result, 4)}")
    return "pushed"


@task(retries=2, retry_delay_seconds=exponential_backoff(backoff_factor=2))
def register_model(settings: Settings) -> str:
    """Register the run's model in MLflow. This one is NOT idempotent.

    Every call creates a NEW model version. The failure retries are for is the
    dangerous one here: MLflow commits the version, the RESPONSE is lost, and a
    blind retry registers a second, identical version. So before registering,
    the task looks for a version already made from this run id and returns it.
    That makes a retry safe in practice; the small race left (two runs at the
    same moment) is explained in docs/hw3.md.
    """
    from mlflow.tracking import MlflowClient

    from .pipeline import read_run_id, require_go
    from .registry import register_run

    require_go(settings)  # the gate's verdict, again, right before publishing
    run_id = read_run_id(settings)
    if not run_id:
        raise RuntimeError("no MLflow run recorded: the train stage ran without a tracking server")
    client = MlflowClient(settings.mlflow_tracking_uri)
    found = existing_version_for_run(
        client.search_model_versions(f"name = '{settings.registered_model_name}'"), run_id
    )
    if found:
        _log().info("run %s is already version %s: not registering it again", run_id[:8], found)
        return found
    version = register_run(settings, run_id)
    return str(version.version)
