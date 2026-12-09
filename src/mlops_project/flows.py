"""The training flow, and the entry point the schedule runs.

DVC and Prefect answer different questions, so neither replaces the other:

    dvc repro    "what is out of date?"   (a graph of CONTENT)
    Prefect      "did it run, when, how many times, and what then?"  (a graph of EXECUTION)

The flow calls `dvc repro` as one task, and owns what DVC knows nothing about:
the network edges with their retries, what a run is allowed to do, the schedule,
and a record of every run, failed ones included.

A flow's signature is public: the UI, the schedule and `run_deployment` call it,
and Prefect validates the parameters with pydantic. So it takes only booleans
and strings, never a Settings object.
"""
from __future__ import annotations

from prefect import flow, get_run_logger

from .config import load_settings
from .tasks import (
    ParamsNotCommitted,
    check_params,
    make_record,
    pull_data,
    push_data,
    read_params_used,
    record_run,
    refusal_message,
    register_model,
    run_pipeline,
)


def _flow_run_name() -> str | None:
    try:
        from prefect.runtime import flow_run

        return flow_run.name
    except Exception:  # noqa: BLE001
        return None


def _deployment_name() -> str | None:
    """The deployment that started this run, or None for a run started from the terminal."""
    try:
        from prefect.runtime import deployment

        return deployment.name
    except Exception:  # noqa: BLE001
        return None


@flow(name="bank-marketing-training", log_prints=True)
def training_flow(
    pull: bool = False,
    push: bool = False,
    register_model_version: bool = False,
    require_committed_params: bool = False,
    entry_point: str = "manual",
) -> dict:
    """validate -> prepare -> train -> evaluate -> gate, plus what a run is allowed to do.

    The parameters choose WHAT this run does (fetch data, upload results,
    register the model, insist on committed params). None of them changes HOW
    the model is built: that is params.yaml's job, and it changes with a commit.
    """
    settings = load_settings()
    logger = get_run_logger()
    # Filled in as the run goes, and written out on BOTH paths below.
    fields: dict = {"entry_point": entry_point, "deployment": _deployment_name(),
                    "flow_run": _flow_run_name()}
    completed: list[str] = []
    fields["tasks_completed"] = completed
    current = "check_params"
    try:
        state = check_params(settings)
        completed.append(current)
        fields["params_yaml"] = state
        if require_committed_params and state != "committed":
            raise ParamsNotCommitted(refusal_message())

        if pull:
            current = "pull_data"
            pull_data(settings)
            completed.append(current)

        current = "run_pipeline"
        outcome = run_pipeline(settings)
        completed.append(current)
        fields.update(verdict=outcome["verdict"], stages_ran=outcome["ran"],
                      stages_skipped=outcome["skipped"])

        current = "read_params_used"
        fields["params"] = read_params_used(settings)
        completed.append(current)

        if push:
            current = "push_data"
            push_data(settings)
            completed.append(current)

        if register_model_version and outcome["verdict"] == "GO":
            current = "register_model"
            fields["registered_version"] = register_model(settings)
            completed.append(current)
            logger.info("registered version %s", fields["registered_version"])
        elif register_model_version:
            # The gate is the last thing between this run and the registry.
            logger.warning("verdict is %s (%s): NOT registering",
                           outcome["verdict"], ", ".join(outcome["failed_checks"]))

        current = "record_run"
        record_run(settings, make_record(status="completed", **fields))
        return outcome

    except Exception as error:
        # The failure path reports too: a record that exists only for successes
        # tells nobody about the night it broke.
        stages = getattr(error, "stages", {}) or {}
        if stages:
            fields.update(stages_ran=stages.get("ran"), stages_skipped=stages.get("skipped"),
                          stage_failed=stages.get("failed"))
        message = " | ".join(line.strip() for line in str(error).splitlines() if line.strip())
        record_run(settings, make_record(status="failed", failed_task=current,
                                         error=message[:400], **fields))
        raise


@flow(name="bank-marketing-scheduled", log_prints=True)
def scheduled_flow() -> dict:
    """What the schedule runs. The command `make flow-scheduled` runs exactly this.

    Differs from a manual run in three ways:
      * it refuses an uncommitted params.yaml (nobody is there to say which values built the model);
      * it pulls the data first (a scheduled run cannot assume the workspace is current);
      * it pushes the results afterwards.
    It does NOT register: a GO from the gate is necessary for a release, not
    sufficient. A person decides that, with `make register` / `make promote`.
    """
    return training_flow(
        pull=True,
        push=True,
        register_model_version=False,
        require_committed_params=True,
        entry_point="scheduled",
    )
