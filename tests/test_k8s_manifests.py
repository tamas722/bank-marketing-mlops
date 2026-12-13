"""The manifests agree with each other and with the rollout plan (HW4 R5). No cluster needed."""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from mlops_project.release import load_release

ROOT = Path(__file__).resolve().parents[1]
K8S = ROOT / "k8s"


def _predictor(name: str) -> dict:
    return yaml.safe_load((K8S / name).read_text())["spec"]["predictor"]


def _env(predictor: dict) -> dict:
    return {e["name"]: e["value"] for e in predictor["containers"][0]["env"]}


def test_the_canary_percentage_is_the_plans():
    assert _predictor("inferenceservice-canary.yaml")["canaryTrafficPercent"] == load_release(
        ROOT / "release.yaml"
    )["canary"]["percent"]


def test_the_base_serves_replaces_and_the_canary_serves_candidate():
    release = load_release(ROOT / "release.yaml")
    base = _env(_predictor("inferenceservice.yaml"))["STORAGE_URI"]
    canary = _env(_predictor("inferenceservice-canary.yaml"))["STORAGE_URI"]
    assert base.endswith("/" + release["model"]["replaces"])
    assert canary.endswith("/" + release["model"]["candidate"])


def test_both_use_the_image_make_image_builds_and_the_same_settings_otherwise():
    image = re.search(r"^IMAGE = (\S+)", (ROOT / "Makefile").read_text(), re.M).group(1)
    base, canary = _predictor("inferenceservice.yaml"), _predictor("inferenceservice-canary.yaml")
    for predictor in (base, canary):
        container = predictor["containers"][0]
        assert container["name"] == "kserve-container"  # KServe mounts the model only here
        assert container["image"] == image
        assert container["readinessProbe"]["httpGet"]["path"] == "/health"
    # the canary differs from the base only in its percentage and its model
    def without_model(container: dict) -> dict:
        return {**container, "env": [e for e in container["env"] if e["name"] != "STORAGE_URI"]}

    assert without_model(canary["containers"][0]) == without_model(base["containers"][0])
    assert set(canary) - set(base) == {"canaryTrafficPercent"}


def test_the_store_volume_is_the_one_the_manifests_name():
    docs = list(yaml.safe_load_all((K8S / "model-store.yaml").read_text()))
    claim = next(d for d in docs if d["kind"] == "PersistentVolumeClaim")["metadata"]["name"]
    assert _env(_predictor("inferenceservice.yaml"))["STORAGE_URI"].startswith(f"pvc://{claim}/")
