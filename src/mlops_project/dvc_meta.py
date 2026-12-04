"""Read a DVC pointer file (`.dvc`) without running DVC.

A pointer is a small YAML file that Git stores in place of the data:

    outs:
    - md5: 0fe399a38d...
      size: 4912041
      hash: md5
      path: bank_marketing.csv

The md5 is the content hash of the file, and also its address in the remote:
`<remote>/files/md5/<first 2 chars>/<other 30 chars>`.
"""
from __future__ import annotations

from pathlib import Path

import yaml


def pointer_path(data_path: Path) -> Path:
    """`data/bank_marketing.csv` -> `data/bank_marketing.csv.dvc`."""
    return Path(str(data_path) + ".dvc")


def read_pointer(data_path: Path) -> dict:
    """The single `outs` entry of the pointer file."""
    path = pointer_path(data_path)
    if not path.exists():
        raise FileNotFoundError(f"No DVC pointer at {path.name}. Run `make dvc-add` first.")
    outs = (yaml.safe_load(path.read_text()) or {}).get("outs") or []
    if not outs:
        raise ValueError(f"{path.name} has no `outs` entry: is it a valid .dvc file?")
    return outs[0]


def pointer_md5(data_path: Path) -> str:
    return str(read_pointer(data_path)["md5"])


def remote_object_key(md5: str) -> str:
    """Where DVC stores an object, relative to the remote root."""
    return f"files/md5/{md5[:2]}/{md5[2:]}"


def remote_object_uri(settings, md5: str) -> str:
    """The full s3:// URI of the data object in the Silo remote."""
    return f"s3://{settings.dvc_bucket}/{settings.dvc_remote_path}/{remote_object_key(md5)}"
