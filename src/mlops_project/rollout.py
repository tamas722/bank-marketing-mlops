"""Which model is about to be released, and may it be?

Every path to production asks the same question first: the serving image (`make image`, R2)
and the model store (`make model-publish`, R3). Both call `model_record()` and refuse when the
answer is not GO.

    models/model.pkl  --md5-->  the same md5 that dvc.lock recorded for the train stage?
                                     no  -> STALE  (the gate never saw this file)
                                     yes -> reports/gate.json says GO or NO-GO

The md5 check matters: reports/gate.json is a file like any other. If someone retrains by hand
(`python src/main.py train`) or copies a model in, the old GO would still be sitting there and
would vouch for a model the gate never evaluated.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from .config import Settings
from .data import file_md5
from .tracking import git_commit

GO = "GO"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def locked_model_md5(settings: Settings) -> str | None:
    """The md5 that `dvc repro` recorded for models/model.pkl in dvc.lock (None if absent)."""
    lock = settings.project_root / "dvc.lock"
    try:
        stages = yaml.safe_load(lock.read_text())["stages"]
        outs = stages["train"]["outs"]
    except (OSError, KeyError, TypeError, yaml.YAMLError):
        return None
    for out in outs:
        if out.get("path") == "models/model.pkl":
            return out.get("md5")
    return None


def model_record(settings: Settings) -> dict[str, Any]:
    """The identity and the gate verdict of models/model.pkl, as a release would record them."""
    model = settings.models_dir / "model.pkl"
    if not model.exists():
        return {"gate_verdict": "MISSING", "reason": f"{model} does not exist: run `make repro`"}
    md5 = file_md5(model)
    locked = locked_model_md5(settings)
    gate = _read_json(settings.gate_report_path)
    verdict = gate.get("verdict", "MISSING")
    reason = ""
    if locked != md5:
        verdict = "STALE"
        reason = (
            f"models/model.pkl (md5 {md5[:12]}) is not the model dvc.lock recorded "
            f"({(locked or 'none')[:12]}), so reports/gate.json does not speak for it: run `make repro`"
        )
    elif verdict != GO:
        failed = [c["id"] for c in gate.get("checks", []) if c.get("status") == "fail"]
        reason = f"the gate said {verdict}" + (f" (failed: {', '.join(failed)})" if failed else "")
    return {
        "model_version": f"md5-{md5[:12]}",
        "model_md5": md5,
        "run_id": _read_json(settings.run_id_path).get("run_id"),
        "gate_verdict": verdict,
        "criteria_version": gate.get("criteria_version"),
        "git_commit": git_commit(),
        "params": _train_params(settings),
        "reason": reason,
    }


def _train_params(settings: Settings) -> dict[str, Any]:
    lock = settings.project_root / "dvc.lock"
    try:
        stages = yaml.safe_load(lock.read_text())["stages"]
        return dict(stages["train"]["params"]["params.yaml"])
    except (OSError, KeyError, TypeError, yaml.YAMLError):
        return {}


def shell_assignments(record: dict[str, Any]) -> str:
    """`KEY='value'` lines for `eval` in the Makefile (the image's build arguments)."""
    keys = {
        "MODEL_VERSION": "model_version",
        "RUN_ID": "run_id",
        "GATE_VERDICT": "gate_verdict",
        "GIT_COMMIT": "git_commit",
        "REASON": "reason",
    }
    lines = []
    for var, key in keys.items():
        default = "" if key == "reason" else "unknown"
        value = str(record.get(key) or default).replace("'", "")
        lines.append(f"{var}='{value}'")
    return "\n".join(lines)
