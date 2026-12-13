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
    uv run python src/main.py flow [--pull --push --register --require-committed]   # manual flow run
    uv run python src/main.py flow-scheduled       # the scheduled entry point, run now
    uv run python src/main.py serve --cron "0 3 * * *"   # the deployment + the process that runs it
    uv run python src/main.py versions             # registered versions and aliases
    uv run python src/main.py flow-log             # the last flow-run records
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


def _need_prefect(settings: Settings) -> None:
    """Refuse without a Prefect server: an unset or dead PREFECT_API_URL would make
    Prefect start a temporary server and throw the run history away."""
    import os
    import urllib.error
    import urllib.request

    os.environ.setdefault("PREFECT_API_URL", settings.prefect_api_url)
    try:
        urllib.request.urlopen(settings.prefect_api_url.rstrip("/") + "/health", timeout=3)
    except (urllib.error.URLError, OSError):
        raise RuntimeError(
            f"No Prefect server at {settings.prefect_api_url}: start the services with `make up`."
        ) from None


def cmd_flow(settings: Settings, args) -> None:
    from .flows import training_flow

    _need_prefect(settings)
    outcome = training_flow(
        pull=args.pull,
        push=args.push,
        register_model_version=args.register,
        require_committed_params=args.require_committed,
    )
    print(f"\nflow finished: verdict {outcome.get('verdict')}")


def cmd_flow_scheduled(settings: Settings, args) -> None:
    from .flows import scheduled_flow

    _need_prefect(settings)
    outcome = scheduled_flow()
    print(f"\nscheduled entry point finished: verdict {outcome.get('verdict')}")


def cmd_serve(settings: Settings, args) -> None:
    """Create (or update) the deployment with its cron schedule, and run the process that executes it.

    `.serve()` both registers the deployment on the server and keeps this process
    alive to run it. Ctrl-C stops it gracefully, and Prefect then PAUSES the
    deployment: no more runs are created, silently. If the process dies instead
    (crash, kill -9, reboot), the schedule keeps creating runs that nobody
    executes: they stay Scheduled, then Late. Running `make serve` again resumes it.
    """
    from prefect.schedules import Cron

    from .flows import scheduled_flow

    _need_prefect(settings)
    print(f"Deployment `bank-marketing-scheduled/{args.name}` on cron `{args.cron}` (Europe/Budapest).")
    print(f"Prefect UI: {settings.prefect_api_url.removesuffix('/api')}. Ctrl-C stops the process.")
    scheduled_flow.serve(name=args.name, schedules=[Cron(args.cron, timezone="Europe/Budapest")])


def cmd_versions(settings: Settings, args) -> None:
    from mlflow.tracking import MlflowClient

    _need_mlflow(settings)
    client = MlflowClient(settings.mlflow_tracking_uri)
    name = settings.registered_model_name
    versions = sorted(client.search_model_versions(f"name = '{name}'"), key=lambda v: int(v.version))
    aliases = {}
    try:
        for alias, version in client.get_registered_model(name).aliases.items():
            aliases.setdefault(str(version), []).append(alias)
    except Exception:  # noqa: BLE001 - no registered model yet
        pass
    print(f"{name}: {len(versions)} version(s)")
    for v in versions:
        tags = ", ".join("@" + a for a in aliases.get(str(v.version), []))
        print(f"  version {v.version:>3}  run {v.run_id}  {tags}")


def cmd_history(settings: Settings, args) -> None:
    """R7: count flow runs and task runs by state, list the tasks that retried, and the deployments."""
    from collections import Counter

    from prefect.client.orchestration import get_client

    _need_prefect(settings)
    with get_client(sync_client=True) as client:
        flow_runs = client.read_flow_runs(limit=200)
        task_runs = client.read_task_runs(limit=200)
        deployments = client.read_deployments()

    print(f"flow runs: {len(flow_runs)}  " + ", ".join(
        f"{state}: {n}" for state, n in Counter(r.state_name for r in flow_runs).most_common()))
    print(f"task runs: {len(task_runs)}  " + ", ".join(
        f"{state}: {n}" for state, n in Counter(r.state_name for r in task_runs).most_common()))
    print("\ntask runs that RETRIED (run_count > 1):")
    retried = [r for r in task_runs if (r.run_count or 0) > 1]
    for r in retried:
        print(f"  {r.name:<24} attempts {r.run_count}  final state {r.state_name}  "
              f"started {r.start_time.astimezone():%Y-%m-%d %H:%M:%S}")
    if not retried:
        print("  none yet: run `make retry-demo`")
    print("\ndeployments:")
    for d in deployments:
        crons = [getattr(s.schedule, "cron", None) for s in (d.schedules or [])]
        state = "PAUSED" if d.paused else "active"
        print(f"  {d.name}  {state}  schedules: {crons or 'none'}  (flow id {d.flow_id})")
    print("\nscheduled flow runs (started by a deployment):")
    scheduled = sorted((r for r in flow_runs if r.deployment_id),
                       key=lambda r: r.start_time or r.expected_start_time, reverse=True)
    for r in scheduled[:10]:
        start = f"{r.start_time.astimezone():%Y-%m-%d %H:%M:%S}" if r.start_time else "not started"
        print(f"  {r.name:<24} state {r.state_name:<10} start {start}")
    if not scheduled:
        print("  none yet: run `make serve CRON=\"*/2 * * * *\"` and wait for a run")


def cmd_flow_log(settings: Settings, args) -> None:
    path = settings.flow_log_path
    if not path.exists():
        print("no flow runs recorded yet (reports/flow_runs.log is absent)")
        return
    lines = path.read_text().splitlines()[-args.last:]
    for line in lines:
        print(line)


def cmd_serve_api(settings: Settings, args) -> None:
    """HW4 R1: run the prediction service on this machine (the model in models/, or MODEL_PATH)."""
    import uvicorn

    port = args.port or 5540
    print(f"Serving on http://127.0.0.1:{port}  (docs at /docs, Ctrl-C stops it)")
    uvicorn.run("mlops_project.api:app", host="127.0.0.1", port=port, log_level="info")


def cmd_bake_info(settings: Settings, args) -> None:
    """HW4 R2: the model's identity and gate verdict, as shell assignments for `make image`."""
    from .rollout import model_record, shell_assignments

    print(shell_assignments(model_record(settings)))


def cmd_model_publish(settings: Settings, args) -> None:
    """HW4 R3: copy models/model.pkl into model-store/<version>/, only if the gate said GO."""
    from .rollout import PublishRefused, publish_version

    version = args.store_version or "v1"
    try:
        target = publish_version(settings, version, force=args.force)
    except PublishRefused as refused:
        print(f"\n{refused}\n")
        raise SystemExit(1) from None
    provenance = json.loads((target / "provenance.json").read_text())
    print(f"published {version} -> {target}")
    print(json.dumps({k: provenance[k] for k in
                      ("store_version", "model_version", "run_id", "gate_verdict", "forced", "params")}, indent=2))


def cmd_store_list(settings: Settings, args) -> None:
    """HW4 R3: the model store's versions and their gate verdicts."""
    from .rollout import format_versions, list_versions

    print(format_versions(list_versions(settings)))


def cmd_release_check(settings: Settings, args) -> None:
    """HW4 R3: is release.yaml complete?"""
    from .release import load_release, problems

    found = problems(load_release(settings.project_root / "release.yaml"))
    if found:
        print("release.yaml is not ready:")
        for problem in found:
            print(f"  - {problem}")
        raise SystemExit(1)
    print("release.yaml is complete.")


def cmd_release_value(settings: Settings, args) -> None:
    """One value of release.yaml, for the Makefile (for example canary.percent)."""
    from .release import load_release, value

    print(value(load_release(settings.project_root / "release.yaml"), args.key))


def _min_spread(settings: Settings, args=None) -> float:
    """--min-spread if given (a Job in the cluster has no release.yaml), else release.yaml."""
    if args is not None and getattr(args, "min_spread", None) is not None:
        return float(args.min_spread)
    from .release import load_release, value

    return float(value(load_release(settings.project_root / "release.yaml"), "smoke.min_probability_spread"))


def _smoke_exit(report: dict, target: str) -> None:
    from .smoke import format_smoke

    print(format_smoke(report, target))
    if report["verdict"] != "PASS":
        raise SystemExit(1)


def cmd_smoke_local(settings: Settings, args) -> None:
    """HW4 R4: the smoke test in-process, against model-store/<version>."""
    from .smoke import smoke_store_version

    version = args.store_version or "v1"
    report = smoke_store_version(settings, version, min_spread=_min_spread(settings, args))
    _smoke_exit(report, f"model-store/{version} (in-process)")


def cmd_smoke(settings: Settings, args) -> None:
    """HW4 R4: the smoke test against a deployed endpoint (--url, and --host for the gateway)."""
    from .smoke import smoke_endpoint

    if not args.url:
        raise ValueError("give the endpoint with --url (make smoke URL=...)")
    report = smoke_endpoint(args.url, host=args.host, version=args.store_version, min_spread=_min_spread(settings, args))
    _smoke_exit(report, f"{args.url}" + (f" (Host: {args.host})" if args.host else ""))


def cmd_split_measure(settings: Settings, args) -> None:
    """HW4 R5: send N requests and count which store version and revision answered each."""
    import httpx

    from .traffic import format_split, measure_split

    if not args.url:
        raise ValueError("give the endpoint with --url")
    headers = {"Host": args.host} if args.host else {}
    with httpx.Client(base_url=args.url, headers=headers, timeout=10.0) as client:
        summary = measure_split(client, args.requests)
    print(format_split(summary, declared=args.declared))


def cmd_replay_batch(settings: Settings, args) -> None:
    """HW4 R8: send the latest held-out rows through the running service (it logs each answer)."""
    import httpx

    from .drift import latest_held_out, replay

    rows = latest_held_out(settings, args.since_row)
    url = args.url or "http://127.0.0.1:5541"
    print(f"sending {len(rows)} held-out rows (data rows {rows.index.min()}..{rows.index.max()}, "
          f"the latest months; the model never trained on them) to {url}/predict ...")
    with httpx.Client(base_url=url, timeout=10.0) as client:
        statuses = replay(client, rows)
    print(f"statuses: {statuses}")


def cmd_drift_report(settings: Settings, args) -> None:
    """HW4 R8: Evidently PSI per feature, training data vs the prediction log."""
    from pathlib import Path

    from .drift import REPORT_HTML, REPORT_JSON, drift_report, format_report, labelled_quality, latest_held_out, write_json

    log = Path(args.log or "predictions/predictions.jsonl")
    report = drift_report(settings, log, settings.project_root / REPORT_HTML)
    if args.since_row is not None:
        # Historical data, so the labels of the replayed rows are known. In production they
        # arrive weeks later (did the client subscribe?), so this line would not exist.
        report["labelled_quality"] = labelled_quality(settings, latest_held_out(settings, args.since_row))
    write_json(report, settings.project_root / REPORT_JSON)
    print(format_report(report))
    if "labelled_quality" in report:
        q = report["labelled_quality"]
        print(f"labels (historical data only): {q['rows']} rows, actual yes {q['share_actual_yes']}, "
              f"predicted yes {q['share_predicted_yes']}, ROC-AUC {q['roc_auc']} (test split overall: see metrics/metrics.json)")
    print(f"written: {REPORT_JSON} and {REPORT_HTML}")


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
    "flow": cmd_flow,
    "flow-scheduled": cmd_flow_scheduled,
    "serve": cmd_serve,
    "versions": cmd_versions,
    "flow-log": cmd_flow_log,
    "history": cmd_history,
    # HW4
    "serve-api": cmd_serve_api,
    "bake-info": cmd_bake_info,
    "model-publish": cmd_model_publish,
    "store-list": cmd_store_list,
    "release-check": cmd_release_check,
    "release-value": cmd_release_value,
    "smoke-local": cmd_smoke_local,
    "smoke": cmd_smoke,
    "split-measure": cmd_split_measure,
    "replay-batch": cmd_replay_batch,
    "drift-report": cmd_drift_report,
}


def main() -> None:
    parser = argparse.ArgumentParser(prog="mlops-project", description="Bank Marketing MLOps project.")
    parser.add_argument("command", choices=sorted(COMMANDS))
    parser.add_argument("--md5", help="runs-for-data: the data md5 to look for")
    parser.add_argument("--run-id", help="register: the run to register (default: the last run)")
    parser.add_argument("--version", help="promote: the version to alias (default: the newest)")
    parser.add_argument("--pull", action="store_true", help="flow: dvc pull the dataset first")
    parser.add_argument("--push", action="store_true", help="flow: dvc push the results afterwards")
    parser.add_argument("--register", action="store_true", help="flow: register the model if the gate says GO")
    parser.add_argument("--require-committed", action="store_true",
                        help="flow: refuse to train if params.yaml has uncommitted changes")
    parser.add_argument("--cron", default="0 3 * * *", help="serve: the cron schedule")
    parser.add_argument("--name", default="nightly-retrain", help="serve: the deployment name")
    parser.add_argument("--last", type=int, default=5, help="flow-log: how many records to show")
    parser.add_argument("--port", type=int, help="serve-api: the port (default 5540)")
    parser.add_argument("--store-version", help="model-publish: the store version, such as v1")
    parser.add_argument("--force", action="store_true", help="model-publish: publish even without a GO")
    parser.add_argument("--key", help="release-value: a dotted key of release.yaml, such as canary.percent")
    parser.add_argument("--url", help="smoke: the endpoint's base URL")
    parser.add_argument("--host", help="smoke, split-measure: the Host header (the KServe gateway routes on it)")
    parser.add_argument("--min-spread", type=float, help="smoke: override release.yaml smoke.min_probability_spread")
    parser.add_argument("--requests", type=int, default=200, help="split-measure: how many requests")
    parser.add_argument("--declared", type=int, help="split-measure: the canary percentage, to print next to the counts")
    parser.add_argument("--since-row", type=int, help="replay-batch, drift-report: the first data row of the held-out window")
    parser.add_argument("--log", help="drift-report: the prediction log (default predictions/predictions.jsonl)")
    args = parser.parse_args()

    settings = load_settings()
    try:
        COMMANDS[args.command](settings, args)
    except (FileNotFoundError, KeyError, RuntimeError, ValueError) as error:
        # Exit non-zero, so that `dvc repro` stops when a stage fails.
        print(f"\nCannot run `{args.command}`: {error}\n")
        raise SystemExit(1)
