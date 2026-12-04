"""MLflow helpers: connect, check the server, and record which code and data a run used."""
from __future__ import annotations

import subprocess
import urllib.error
import urllib.request

from .config import Settings
from .data import file_md5
from .dvc_meta import pointer_md5, remote_object_uri


def mlflow_available(settings: Settings, timeout: float = 2.0) -> bool:
    """True if the tracking server answers its health check."""
    try:
        urllib.request.urlopen(settings.mlflow_tracking_uri + "/health", timeout=timeout)
        return True
    except (urllib.error.URLError, OSError):
        return False


def connect(settings: Settings) -> None:
    import mlflow

    mlflow.set_tracking_uri(settings.mlflow_tracking_uri)
    mlflow.set_experiment(settings.mlflow_experiment_name)


def git_commit() -> str:
    """The current commit (short form), or "unknown" outside a Git checkout."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=5, check=True,
        )
        return result.stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return "unknown"


CODE_PATHS = ["src", "params.yaml", "dvc.yaml", "pyproject.toml", "uv.lock"]


def git_dirty() -> bool:
    """True if the code or params differ from the commit: then `git_commit` is not the whole story.

    dvc.lock is left out on purpose: `dvc repro` rewrites it between stages.
    """
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no", "--", *CODE_PATHS],
            capture_output=True, text=True, timeout=5, check=True,
        )
        return bool(result.stdout.strip())
    except (subprocess.SubprocessError, OSError):
        return False


def require_data_added(settings: Settings) -> str:
    """Refuse to tag a run with a data version that is not the data on disk.

    If the CSV changed after the last `dvc add`, the pointer's md5 names other
    bytes than the ones we train on, and the tag would be a lie.
    """
    on_disk = file_md5(settings.data_path)
    named = pointer_md5(settings.data_path)
    if on_disk != named:
        raise RuntimeError(
            f"{settings.data_path.name} changed since the last `dvc add` "
            f"(md5 on disk {on_disk}, pointer {named}). Run `make dvc-add` and commit "
            "the pointer, or restore the file with `dvc checkout --force`."
        )
    return on_disk


def data_version_tags(settings: Settings) -> dict:
    """The tags that say which data a run trained on."""
    md5 = pointer_md5(settings.data_path)
    return {
        "dvc_md5": md5,
        "dvc_url": remote_object_uri(settings, md5),
        "dvc_remote": f"s3://{settings.dvc_bucket}/{settings.dvc_remote_path}",
        "data_file": settings.data_path.name,
    }


def search_runs_by_data_version(settings: Settings, md5: str):
    """Every run in the experiment tagged with this `dvc_md5`, newest first."""
    import mlflow

    mlflow.set_tracking_uri(settings.mlflow_tracking_uri)
    return mlflow.search_runs(
        experiment_names=[settings.mlflow_experiment_name],
        filter_string=f"tags.dvc_md5 = '{md5}'",
        order_by=["attributes.start_time DESC"],
        output_format="pandas",
    )
