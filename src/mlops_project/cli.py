"""Command-line entry point.

    uv run python src/main.py validate             # DVC stage 0: the data gate
    uv run python src/main.py prepare              # DVC stage 1
    uv run python src/main.py train                # DVC stage 2 (+ MLflow run)
    uv run python src/main.py evaluate             # DVC stage 3 (+ slices)
    uv run python src/main.py gate                 # DVC stage 4: the model gate
    uv run python src/main.py slices               # print the slice table
    uv run python src/main.py baseline             # print the recorded champion
    uv run python src/main.py baseline-sync        # rewrite it from the registry alias
    uv run python src/main.py verify-data          # what is on disk vs what the pointer says
    uv run python src/main.py runs-for-data [MD5]  # runs trained on a data version
    uv run python src/main.py register             # register the last run's model (needs a GO)
    uv run python src/main.py promote              # point the alias at the newest version (needs a GO)
    uv run python src/main.py trace                # walk the traceability chain
"""
from __future__ import annotations

import argparse
import json

from . import pipeline
from .config import Settings, load_settings
from .data import file_md5
from .dvc_meta import pointer_md5, pointer_path, read_pointer, remote_object_key


def _need_mlflow(settings: Settings) -> None:
    from .tracking import mlflow_available

    if not mlflow_available(settings):
        raise RuntimeError("MLflow is not reachable: start the services with `make up`.")


def cmd_validate(settings: Settings, args) -> None:
    from .validation import format_report

    print(format_report(pipeline.validate(settings)))


def cmd_prepare(settings: Settings, args) -> None:
    r = pipeline.prepare(settings)
    print(f"prepare: {r['rows_in']} rows -> {r['rows_train']} train / {r['rows_test']} test")


def cmd_train(settings: Settings, args) -> None:
    r = pipeline.train(settings)
    print("train: wrote models/model.pkl")
    if r["run_id"]:
        print(f"  MLflow run : {r['run_id']}")
        print(f"  data md5   : {pointer_md5(settings.data_path)}")
    else:
        print("  MLflow not reachable: model written, no run recorded.")


def cmd_evaluate(settings: Settings, args) -> None:
    r = pipeline.evaluate(settings)
    print("evaluate:")
    print(json.dumps(r["metrics"], indent=2))


def cmd_gate(settings: Settings, args) -> None:
    from .gates import format_gate

    try:
        report = pipeline.gate(settings)
    except pipeline.GateFailed:
        print(format_gate(json.loads(settings.gate_report_path.read_text())))
        raise
    print(format_gate(report))


def cmd_slices(settings: Settings, args) -> None:
    from .evaluation import format_slices

    if not settings.slices_path.exists():
        raise FileNotFoundError("metrics/slices.json is missing: run `make repro`.")
    print(format_slices(json.loads(settings.slices_path.read_text())))


def cmd_baseline(settings: Settings, args) -> None:
    from .baseline import format_baseline, read_baseline

    print(format_baseline(read_baseline(settings.baseline_path)))


def cmd_baseline_sync(settings: Settings, args) -> None:
    from .baseline import baseline_from_registry, format_baseline, write_baseline

    _need_mlflow(settings)
    payload = baseline_from_registry(settings)
    write_baseline(payload, settings.baseline_path)
    print(format_baseline(payload))
    print("Wrote metrics/baseline.json. Commit it: raising the bar is a decision, not a side effect.")


def cmd_verify_data(settings: Settings, args) -> None:
    path = settings.data_path
    if path.exists():
        rows = sum(1 for _ in path.open()) - 1
        print(f"workspace : {path.name}  {rows} rows  md5 {file_md5(path)}")
    else:
        print(f"workspace : {path.name} ABSENT (run `make dvc-pull`)")
    out = read_pointer(path)
    print(f"pointer   : {pointer_path(path).name}  md5 {out['md5']}  {out['size']} bytes")
    print(f"remote key: {remote_object_key(out['md5'])}")
    if path.exists():
        print(f"workspace matches pointer: {file_md5(path) == out['md5']}")


def cmd_runs_for_data(settings: Settings, args) -> None:
    """Which runs trained on this data version? Default: the version checked out now."""
    from .tracking import search_runs_by_data_version

    _need_mlflow(settings)
    md5 = args.md5 or pointer_md5(settings.data_path)
    print(f"Runs with tags.dvc_md5 = '{md5}'")
    frame = search_runs_by_data_version(settings, md5)
    if frame.empty:
        print("  none")
        return
    columns = [
        c for c in ["run_id", "tags.mlflow.runName", "params.C", "params.class_weight",
                    "metrics.roc_auc", "metrics.f1", "tags.git_commit"]
        if c in frame.columns
    ]
    print(frame[columns].to_string(index=False))
    print(f"  {len(frame)} run(s)")


def cmd_register(settings: Settings, args) -> None:
    from .registry import register_run

    pipeline.require_go(settings)
    _need_mlflow(settings)
    run_id = args.run_id or pipeline.read_run_id(settings)
    if not run_id:
        raise RuntimeError("No MLflow run recorded yet: run `make repro` with the services up.")
    version = register_run(settings, run_id)
    print(f"Registered {version.name} version {version.version} (run_id {version.run_id})")


def cmd_promote(settings: Settings, args) -> None:
    from .registry import latest_version, promote

    pipeline.require_go(settings)
    _need_mlflow(settings)
    version = args.version or latest_version(settings).version
    promoted = promote(settings, str(version))
    print(f"{settings.registered_model_name} version {promoted.version} -> alias '{settings.model_alias}'")


def cmd_trace(settings: Settings, args) -> None:
    from .registry import trace_alias

    _need_mlflow(settings)
    c = trace_alias(settings)
    print(f"alias       : {c['model_uri']}")
    print(f"version     : {c['version']}")
    print(f"run id      : {c['run_id']}  ({c['run_name']})")
    print(f"params      : {json.dumps(c['params'], sort_keys=True)}")
    print(f"metrics     : {json.dumps(c['metrics'], sort_keys=True)}")
    print(f"git commit  : {c['git_commit']}")
    print(f"data md5    : {c['dvc_md5']}")
    print(f"remote URI  : {c['dvc_url']}")


COMMANDS = {
    "validate": cmd_validate,
    "prepare": cmd_prepare,
    "train": cmd_train,
    "evaluate": cmd_evaluate,
    "gate": cmd_gate,
    "slices": cmd_slices,
    "baseline": cmd_baseline,
    "baseline-sync": cmd_baseline_sync,
    "verify-data": cmd_verify_data,
    "runs-for-data": cmd_runs_for_data,
    "register": cmd_register,
    "promote": cmd_promote,
    "trace": cmd_trace,
}


def main() -> None:
    parser = argparse.ArgumentParser(prog="mlops-project", description="Bank Marketing MLOps project.")
    parser.add_argument("command", choices=sorted(COMMANDS))
    parser.add_argument("--md5", help="runs-for-data: the data md5 to look for")
    parser.add_argument("--run-id", help="register: the run to register (default: the last run)")
    parser.add_argument("--version", help="promote: the version to alias (default: the newest)")
    args = parser.parse_args()

    settings = load_settings()
    try:
        COMMANDS[args.command](settings, args)
    except (FileNotFoundError, KeyError, RuntimeError, ValueError) as error:
        # Exit non-zero, so that `dvc repro` stops when a stage fails.
        print(f"\nCannot run `{args.command}`: {error}\n")
        raise SystemExit(1)
