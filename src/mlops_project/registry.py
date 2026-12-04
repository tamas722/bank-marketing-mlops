"""The model registry: register a run's model, give it an alias, and walk the chain back."""
from __future__ import annotations

from datetime import datetime, timezone

from .config import Settings


def register_run(settings: Settings, run_id: str):
    """Register the run's model as a new version.

    Registering from `runs:/<run_id>/model` fills in the version's run_id: that is
    the link from the registry back to the run.
    """
    import mlflow

    mlflow.set_tracking_uri(settings.mlflow_tracking_uri)
    return mlflow.register_model(model_uri=f"runs:/{run_id}/model", name=settings.registered_model_name)


def promote(settings: Settings, version: str):
    """Record the evidence on the version as tags, then point the alias at it."""
    from mlflow.tracking import MlflowClient

    client = MlflowClient(settings.mlflow_tracking_uri)
    name = settings.registered_model_name
    run_id = client.get_model_version(name, version).run_id
    metrics = client.get_run(run_id).data.metrics

    client.set_model_version_tag(name, version, "validation_roc_auc", f"{metrics['roc_auc']:.4f}")
    client.set_model_version_tag(name, version, "validation_f1", f"{metrics['f1']:.4f}")
    client.set_model_version_tag(name, version, "promoted_by", settings.model_owner)
    client.set_model_version_tag(
        name, version, "promoted_at", datetime.now(timezone.utc).isoformat(timespec="seconds")
    )
    client.set_registered_model_tag(name, "task", "bank-marketing-binary-classification")
    client.set_registered_model_alias(name, settings.model_alias, version)
    return client.get_model_version_by_alias(name, settings.model_alias)


def latest_version(settings: Settings):
    from mlflow.tracking import MlflowClient

    client = MlflowClient(settings.mlflow_tracking_uri)
    versions = client.search_model_versions(f"name = '{settings.registered_model_name}'")
    if not versions:
        raise RuntimeError(f"No version registered under '{settings.registered_model_name}'. Run `make register`.")
    return max(versions, key=lambda v: int(v.version))


def trace_alias(settings: Settings) -> dict:
    """alias -> model version -> run -> params + metrics -> git commit -> data md5 -> remote URI."""
    from mlflow.tracking import MlflowClient

    client = MlflowClient(settings.mlflow_tracking_uri)
    name, alias = settings.registered_model_name, settings.model_alias
    version = client.get_model_version_by_alias(name, alias)
    if not version.run_id:
        raise RuntimeError(f"Version {version.version} has no run_id: the chain breaks at the registry.")
    run = client.get_run(version.run_id)
    tags = run.data.tags
    return {
        "model_uri": f"models:/{name}@{alias}",
        "version": version.version,
        "run_id": version.run_id,
        "run_name": tags.get("mlflow.runName"),
        "params": run.data.params,
        "metrics": run.data.metrics,
        "git_commit": tags.get("git_commit"),
        "dvc_md5": tags.get("dvc_md5"),
        "dvc_url": tags.get("dvc_url"),
    }
