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
import shutil
from datetime import datetime, timezone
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


# ── HW4 R3: the model store ──────────────────────────────────────────────────
#
#     model-store/            (gitignored; the kind node mounts it, KServe copies a version
#       v1/ model.pkl            into the pod's /mnt/models when the pod starts)
#           provenance.json   <- who this model is: run ID, gate verdict, params, metrics, data
#       v2/ ...
#
# Publishing is a file copy, so it is one more way into production, next to `register` and
# `make image`. It asks the same question first: model_record() must say GO.

MODEL_FILE = "model.pkl"
PROVENANCE_FILE = "provenance.json"


class PublishRefused(Exception):
    """The gate did not say GO for this model, and the publish was not forced."""


def store_dir(settings: Settings) -> Path:
    return settings.project_root / "model-store"


def _registry_version(settings: Settings, run_id: str | None) -> str | None:
    """The MLflow registry version made from this run, if the stack is up and there is one."""
    from .tracking import mlflow_available

    if not run_id or not mlflow_available(settings):
        return None
    try:
        from mlflow.tracking import MlflowClient

        client = MlflowClient(settings.mlflow_tracking_uri)
        found = client.search_model_versions(
            f"name='{settings.registered_model_name}' and run_id='{run_id}'"
        )
    except Exception:  # noqa: BLE001 - the registry is a nice-to-have here, not a requirement
        return None
    return str(found[0].version) if found else None


def _data_md5(settings: Settings) -> str | None:
    try:
        from .dvc_meta import pointer_md5

        return pointer_md5(settings.data_path)
    except Exception:  # noqa: BLE001 - no pointer, no answer
        return None


def build_provenance(settings: Settings, version: str, record: dict[str, Any], forced: bool) -> dict[str, Any]:
    return {
        "store_version": version,
        "model_version": record["model_version"],
        "registry_version": _registry_version(settings, record.get("run_id")),
        "run_id": record.get("run_id"),
        "gate_verdict": record["gate_verdict"],
        "criteria_version": record.get("criteria_version"),
        "forced": forced,
        "params": record.get("params"),
        "metrics": _read_json(settings.metrics_path),
        "data_md5": _data_md5(settings),
        "git_commit": record.get("git_commit"),
        "published_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": f"model store {version}",
    }


def publish_version(settings: Settings, version: str, *, force: bool = False) -> Path:
    """Copy models/model.pkl into model-store/<version>/ with its provenance.

    Refuses (before writing anything) unless the gate said GO for exactly this file. `force`
    publishes anyway, and the provenance records the real verdict and `forced: true`, so the
    pod still reports it and the smoke test still fails it.
    """
    record = model_record(settings)
    verdict = record["gate_verdict"]
    if verdict != GO and not force:
        raise PublishRefused(
            f"REFUSING to publish {version}: the gate verdict for models/model.pkl is {verdict}.\n"
            f"  {record.get('reason', '')}\n"
            "  Only a GO model goes into the store. To publish it anyway (for example as the bad\n"
            "  model a smoke test must fail), add FORCE=1."
        )
    if verdict == "MISSING":
        raise PublishRefused(f"REFUSING to publish {version}: {record['reason']}")
    target = store_dir(settings) / version
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    shutil.copy2(settings.models_dir / MODEL_FILE, target / MODEL_FILE)
    provenance = build_provenance(settings, version, record, forced=verdict != GO)
    (target / PROVENANCE_FILE).write_text(json.dumps(provenance, indent=2) + "\n")
    return target


def list_versions(settings: Settings) -> list[dict[str, Any]]:
    root = store_dir(settings)
    if not root.exists():
        return []
    rows = []
    for path in sorted(p for p in root.iterdir() if p.is_dir()):
        prov = _read_json(path / PROVENANCE_FILE)
        rows.append(
            {
                "version": path.name,
                "has_model": (path / MODEL_FILE).exists(),
                "gate_verdict": prov.get("gate_verdict"),
                "forced": prov.get("forced"),
                "C": (prov.get("params") or {}).get("train.C"),
                "roc_auc": (prov.get("metrics") or {}).get("roc_auc"),
                "f1": (prov.get("metrics") or {}).get("f1"),
                "model_version": prov.get("model_version"),
                "run_id": prov.get("run_id"),
            }
        )
    return rows


def format_versions(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "  (the store is empty: make model-publish VERSION=v1)"
    header = f"  {'version':8} {'gate':7} {'forced':6} {'C':>7} {'roc_auc':>7} {'f1':>7}  {'model':18} run"
    lines = [header, "  " + "-" * (len(header) + 10)]
    for r in rows:
        lines.append(
            f"  {r['version']:8} {str(r['gate_verdict']):7} {'yes' if r['forced'] else 'no':6} "
            f"{str(r['C']):>7} {str(r['roc_auc']):>7} {str(r['f1']):>7}  "
            f"{str(r['model_version']) if r['has_model'] else 'MISSING':18} {(r['run_id'] or '-')[:12]}"
        )
    return "\n".join(lines)
