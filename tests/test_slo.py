"""The SLO, the alert and the Prometheus config agree with each other (HW4 R7). No Prometheus needed;
`make alerts-test` runs the rule itself with promtool."""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _yaml(path: str) -> dict:
    return yaml.safe_load((ROOT / path).read_text())


def test_the_error_budget_is_the_arithmetic():
    slo = _yaml("slo.yaml")["availability"]
    minutes = (1 - slo["target"]) * slo["window_days"] * 24 * 60
    assert round(minutes) == slo["error_budget_minutes"] == 216


def test_a_422_is_neither_good_nor_valid():
    slo = _yaml("slo.yaml")["availability"]
    assert 'status!~"4.."' in slo["valid"]
    assert 'status!~"[45].."' in slo["good"]
    assert 'route="/predict"' in slo["valid"] and 'route="/predict"' in slo["good"]


def test_the_alert_watches_the_job_prometheus_scrapes():
    jobs = {c["job_name"]: c for c in _yaml("prometheus/prometheus.yml")["scrape_configs"]}
    assert jobs["bank-marketing-api"]["static_configs"][0]["targets"] == ["api:8000"]  # the Compose service name
    rules = [r for g in _yaml("prometheus/rules/service.yml")["groups"] for r in g["rules"]]
    assert [r["alert"] for r in rules] == ["ServiceDown"]
    assert 'job="bank-marketing-api"' in rules[0]["expr"]
    assert rules[0]["labels"]["severity"] in {"page", "ticket"}


def test_compose_runs_the_image_make_image_builds_and_prometheus_mounts_the_rules():
    import re

    services = _yaml("compose.yaml")["services"]
    image = re.search(r"^IMAGE = (\S+)", (ROOT / "Makefile").read_text(), re.M).group(1)
    assert services["api"]["image"] == image
    assert any(v.startswith("./prometheus:/etc/prometheus") for v in services["prometheus"]["volumes"])
    # both only with the profile: `make up` (HW1-3) does not need the serving image
    assert services["api"]["profiles"] == services["prometheus"]["profiles"] == ["monitoring"]
