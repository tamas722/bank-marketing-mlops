"""The flow logic, the retry policy, and the record. No Docker, no project Prefect server."""
from __future__ import annotations

import dataclasses
import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from mlops_project import flows, tasks
from mlops_project.config import Settings

# ── The retry policy is an architectural claim, so it gets assertions ────────


def test_only_the_network_tasks_retry():
    retrying = {name for name in dir(tasks)
                if getattr(getattr(tasks, name), "retries", 0)}
    assert retrying == {"pull_data", "push_data", "register_model"}


def test_the_data_transfers_use_backoff_and_jitter():
    for network_task in (tasks.pull_data, tasks.push_data):
        delays = network_task.retry_delay_seconds
        assert isinstance(delays, list) and len(delays) == network_task.retries
        assert all(a < b for a, b in zip(delays, delays[1:])), f"delays do not grow: {delays}"
        assert network_task.retry_jitter_factor > 0


def test_a_flaky_pull_is_retried_and_succeeds(prefect_harness, monkeypatch, tmp_path):
    """A REAL task run: Prefect retries pull_data, and the third attempt succeeds."""
    attempts = {"n": 0}

    def flaky_dvc(project_root, *args):
        attempts["n"] += 1
        code = 1 if attempts["n"] < 3 else 0
        return subprocess.CompletedProcess(args, code, stdout="", stderr="connection refused")

    monkeypatch.setattr(tasks, "run_dvc", flaky_dvc)
    fast_pull = tasks.pull_data.with_options(retry_delay_seconds=0, retry_jitter_factor=0)

    from prefect import flow

    @flow
    def wrapper() -> str:
        return fast_pull(Settings(project_root=tmp_path))

    assert wrapper() == "pulled"
    assert attempts["n"] == 3, "pull_data should have run 3 times (1 + 2 retries)"


def test_a_permanent_pull_failure_still_fails_after_its_retries(prefect_harness, monkeypatch, tmp_path):
    attempts = {"n": 0}

    def broken_dvc(project_root, *args):
        attempts["n"] += 1
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="403 Forbidden")

    monkeypatch.setattr(tasks, "run_dvc", broken_dvc)
    fast_pull = tasks.pull_data.with_options(retry_delay_seconds=0, retry_jitter_factor=0)

    from prefect import flow

    @flow
    def wrapper() -> str:
        return fast_pull(Settings(project_root=tmp_path))

    with pytest.raises(RuntimeError, match="dvc pull failed"):
        wrapper()
    assert attempts["n"] == 1 + tasks.NETWORK_RETRIES["retries"]


# ── Reading DVC's result ─────────────────────────────────────────────────────


def _gate(path: Path, verdict: str, failed: tuple = ()) -> Path:
    checks = [{"id": c, "status": "fail"} for c in failed] + [{"id": "minimum.roc_auc", "status": "pass"}]
    path.write_text(json.dumps({"verdict": verdict, "criteria_version": "1.0.0", "checks": checks,
                                "summary": {"passed": 1, "failed": len(failed), "skipped": 0}}))
    return path


def test_a_no_go_is_an_answer_not_a_crash(tmp_path):
    out = "Running stage 'train':\nRunning stage 'gate':\nERROR: failed to reproduce 'gate': exited with 1"
    outcome = tasks.interpret_repro(1, out, _gate(tmp_path / "gate.json", "NO-GO", ("minimum.f1",)))
    assert outcome["verdict"] == "NO-GO"
    assert outcome["failed_checks"] == ["minimum.f1"]
    assert outcome["ran"] == ["train", "gate"]


def test_a_failure_before_the_gate_raises_and_names_the_stage(tmp_path):
    out = "Running stage 'validate':\nERROR: failed to reproduce 'validate': exited with 1"
    with pytest.raises(tasks.PipelineFailed, match="validate"):
        tasks.interpret_repro(1, out, _gate(tmp_path / "gate.json", "GO"))


def test_params_used_comes_from_dvc_lock_not_params_yaml(tmp_path):
    (tmp_path / "dvc.lock").write_text(yaml.safe_dump({"stages": {
        "train": {"params": {"params.yaml": {"train.C": 1.0, "train.class_weight": "balanced"}}},
        "prepare": {"params": {"params.yaml": {"random_seed": 42}}},
    }}))
    (tmp_path / "params.yaml").write_text("train:\n  C: 0.5\n")
    assert tasks.params_used(tmp_path / "dvc.lock") == {"train.C": 1.0, "train.class_weight": "balanced"}


def test_params_yaml_state_sees_an_uncommitted_change(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git is not installed")

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                       cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "params.yaml").write_text("train:\n  C: 1.0\n")
    git("add", "params.yaml")
    git("commit", "-q", "-m", "params")
    assert tasks.params_yaml_state(tmp_path) == "committed"
    (tmp_path / "params.yaml").write_text("train:\n  C: 0.5\n")
    assert tasks.params_yaml_state(tmp_path) == "uncommitted"
    git("add", "params.yaml")  # staged counts too
    assert tasks.params_yaml_state(tmp_path) == "uncommitted"


def test_a_registration_retry_does_not_create_a_second_version():
    class V:
        def __init__(self, version, run_id):
            self.version, self.run_id = version, run_id

    versions = [V(1, "aaa"), V(2, "bbb")]
    assert tasks.existing_version_for_run(versions, "bbb") == "2"
    assert tasks.existing_version_for_run(versions, "ccc") is None


# ── The flow, with its tasks replaced by stubs ───────────────────────────────


def _stub(monkeypatch, tmp_path, *, state="committed", verdict="GO", pipeline_error=None):
    settings = Settings(project_root=tmp_path, flow_log_path=tmp_path / "flow_runs.log")
    calls: list[str] = []

    def make(name, result=None, error=None):
        def stub(*args, **kwargs):
            calls.append(name)
            if error:
                raise error
            return result
        return stub

    outcome = {"verdict": verdict, "failed_checks": [] if verdict == "GO" else ["minimum.f1"],
               "ran": ["train", "evaluate", "gate"], "skipped": []}
    monkeypatch.setattr(flows, "load_settings", lambda: settings)
    monkeypatch.setattr(flows, "check_params", make("check_params", state))
    monkeypatch.setattr(flows, "pull_data", make("pull_data", "pulled"))
    monkeypatch.setattr(flows, "run_pipeline", make("run_pipeline", outcome, pipeline_error))
    monkeypatch.setattr(flows, "read_params_used", make("read_params_used", {"train.C": 1.0}))
    monkeypatch.setattr(flows, "push_data", make("push_data", "pushed"))
    monkeypatch.setattr(flows, "register_model", make("register_model", "7"))
    monkeypatch.setattr(flows, "record_run", lambda s, record: tasks.append_record(s.flow_log_path, record))
    return calls, settings


def _records(settings):
    return [json.loads(line) for line in settings.flow_log_path.read_text().splitlines()]


def test_the_scheduled_entry_point_refuses_uncommitted_params_before_training(
        prefect_harness, monkeypatch, tmp_path):
    calls, settings = _stub(monkeypatch, tmp_path, state="uncommitted")
    with pytest.raises(tasks.ParamsNotCommitted, match="git add params.yaml"):
        flows.scheduled_flow()
    assert "run_pipeline" not in calls and "pull_data" not in calls
    record = _records(settings)[-1]
    assert (record["status"], record["failed_task"], record["params_yaml"]) == ("failed", "check_params", "uncommitted")


def test_a_manual_run_may_use_uncommitted_params_and_says_so(prefect_harness, monkeypatch, tmp_path):
    calls, settings = _stub(monkeypatch, tmp_path, state="uncommitted")
    flows.training_flow()
    record = _records(settings)[-1]
    assert record["status"] == "completed" and record["params_yaml"] == "uncommitted"
    assert record["params"] == {"train.C": 1.0}


def test_a_no_go_is_never_registered(prefect_harness, monkeypatch, tmp_path):
    calls, settings = _stub(monkeypatch, tmp_path, verdict="NO-GO")
    flows.training_flow(register_model_version=True)
    assert "register_model" not in calls
    assert _records(settings)[-1]["verdict"] == "NO-GO"


def test_a_failure_inside_the_flow_is_recorded_and_re_raised(prefect_harness, monkeypatch, tmp_path):
    calls, settings = _stub(monkeypatch, tmp_path,
                            pipeline_error=tasks.PipelineFailed("dvc repro failed at stage 'validate'"))
    with pytest.raises(tasks.PipelineFailed):
        flows.training_flow(push=True)
    assert "push_data" not in calls  # never started
    record = _records(settings)[-1]
    assert (record["status"], record["failed_task"]) == ("failed", "run_pipeline")
    assert "validate" in record["error"]
    assert record["tasks_completed"] == ["check_params"]
