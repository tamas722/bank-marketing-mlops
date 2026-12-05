"""The model gate: the acceptance criteria in, a GO / NO-GO verdict out.

`evaluate_gate` is a pure function over plain dicts: no files, no MLflow, no Docker. That is
what makes it testable (tests/test_gates.py) and arguable.

Every check has one of three statuses:
  pass     - evaluated, and it met the criterion
  fail     - evaluated, and it did not
  skipped  - could NOT be evaluated (no baseline, too small a slice, a missing metric).
             A skip is never counted as a pass, and the number of skips is in the headline.
"""
from __future__ import annotations

PASS, FAIL, SKIPPED = "pass", "fail", "skipped"


def _r(value):
    return None if value is None else round(float(value), 4)


def evaluate_gate(metrics: dict, slices: dict, baseline: dict, acceptance: dict) -> dict:
    """Apply every criterion in `acceptance` (params.yaml) and return the verdict.

    metrics   - metrics/metrics.json
    slices    - metrics/slices.json ({} if absent)
    baseline  - metrics/baseline.json as {"metrics": {...}} ({} if absent)
    """
    checks = []
    checks += _minimum_checks(metrics, acceptance.get("minimum") or {})
    regression, deltas = _regression_check(metrics, baseline, acceptance.get("regression") or {})
    checks += regression
    checks += _slice_checks(metrics, slices, acceptance.get("slice_rules") or {})
    checks += _fairness_checks(slices, acceptance.get("fairness") or {})

    summary = {status: sum(c["status"] == status for c in checks) for status in (PASS, FAIL, SKIPPED)}
    return {
        "verdict": "NO-GO" if summary[FAIL] else "GO",
        "criteria_version": str(acceptance.get("criteria_version", "unset")),
        "primary_metric": (acceptance.get("regression") or {}).get("primary_metric"),
        "summary": {"passed": summary[PASS], "failed": summary[FAIL], "skipped": summary[SKIPPED]},
        "deltas": deltas,
        "checks": checks,
    }


def _minimum_checks(metrics: dict, minimum: dict) -> list:
    """Absolute floors: the model must reach these whatever the champion scored."""
    out = []
    for metric in sorted(minimum):
        floor, observed = float(minimum[metric]), metrics.get(metric)
        check = {"id": f"minimum.{metric}", "kind": "minimum", "metric": metric,
                 "required": _r(floor), "observed": _r(observed)}
        if observed is None:
            out.append({**check, "status": SKIPPED, "reason": f"{metric} was not recorded"})
        elif float(observed) >= floor:
            out.append({**check, "status": PASS, "reason": None})
        else:
            out.append({**check, "status": FAIL,
                        "reason": f"{metric} {observed:.4f} is below the floor {floor:.4f}"})
    return out


def _regression_check(metrics: dict, baseline: dict, rules: dict) -> tuple[list, dict]:
    """Is the model worse than the recorded champion on the primary metric, beyond the tolerance?"""
    primary, max_drop = rules.get("primary_metric"), rules.get("max_drop")
    champion = (baseline or {}).get("metrics") or {}

    deltas = {
        m: _r(float(metrics[m]) - float(champion[m]))
        for m in ([primary] if primary else []) + list(rules.get("also_report") or [])
        if m in metrics and m in champion
    }

    check = {"id": f"regression.{primary}", "kind": "regression", "metric": primary}
    if not primary or max_drop is None:
        return [{**check, "status": SKIPPED,
                 "reason": "acceptance.regression has no primary_metric / max_drop"}], deltas
    if not champion:
        return [{**check, "observed": _r(metrics.get(primary)), "baseline": None, "status": SKIPPED,
                 "reason": "no baseline recorded (metrics/baseline.json is absent or empty): "
                           "run `make baseline-sync` once a model is registered"}], deltas
    observed, previous = metrics.get(primary), champion.get(primary)
    if observed is None or previous is None:
        return [{**check, "status": SKIPPED,
                 "reason": f"{primary} is missing from the metrics or the baseline"}], deltas

    delta = float(observed) - float(previous)
    dropped = delta < -float(max_drop)
    return [{**check, "observed": _r(observed), "baseline": _r(previous), "delta": _r(delta),
             "max_drop": _r(max_drop), "status": FAIL if dropped else PASS,
             "reason": f"{primary} fell {abs(delta):.4f} below the champion's {previous:.4f}, "
                       f"more than the tolerated {float(max_drop):.4f}" if dropped else None}], deltas


def _slice_checks(metrics: dict, slices: dict, rules: dict) -> list:
    """One check per group of every slice, on the slice metric (ROC-AUC by default).

    A group with fewer than `min_support` rows or `min_positives` positives is SKIPPED: its
    metric is mostly noise, so neither passing nor failing it would mean anything.
    """
    if not slices or not slices.get("slices"):
        return [{"id": "slice", "kind": "slice", "status": SKIPPED,
                 "reason": "no slice report (metrics/slices.json is absent)"}]
    metric = rules.get("metric", "roc_auc")
    min_support, min_pos = int(rules.get("min_support", 0)), int(rules.get("min_positives", 0))
    floor, max_gap = rules.get("min_value"), rules.get("max_gap")
    aggregate = metrics.get(metric)

    out = []
    for axis, groups in slices["slices"].items():
        for group, m in groups.items():
            check = {"id": f"slice.{axis}.{group}", "kind": "slice", "axis": axis, "group": group,
                     "n": m["n"], "n_positives": m["n_positives"], "metric": metric, "observed": m.get(metric)}
            if m["n"] < min_support:
                out.append({**check, "status": SKIPPED, "reason": f"n {m['n']} < min_support {min_support}"})
                continue
            if m["n_positives"] < min_pos:
                out.append({**check, "status": SKIPPED,
                            "reason": f"positives {m['n_positives']} < min_positives {min_pos}"})
                continue
            if m.get(metric) is None:
                out.append({**check, "status": SKIPPED, "reason": f"{metric} is undefined for this group"})
                continue
            value = float(m[metric])
            gap = _r(float(aggregate) - value) if aggregate is not None else None
            problems = []
            if floor is not None and value < float(floor):
                problems.append(f"{metric} {value:.4f} below the slice floor {float(floor):.4f}")
            if max_gap is not None and gap is not None and gap > float(max_gap):
                problems.append(f"{metric} is {gap:.4f} below the aggregate, more than {float(max_gap):.4f}")
            out.append({**check, "gap_to_aggregate": gap, "status": FAIL if problems else PASS,
                        "reason": "; ".join(problems) or None})
    return out


def _fairness_checks(slices: dict, rules: dict) -> list:
    """Gate the fairness gaps of the axes listed in `acceptance.fairness`. Other axes are only reported."""
    out = []
    for axis in sorted(rules):
        block = ((slices or {}).get("fairness") or {}).get(axis)
        for key in ("selection_rate_gap", "tpr_gap"):
            limit = (rules[axis] or {}).get(f"max_{key}")
            if limit is None:
                continue
            check = {"id": f"fairness.{axis}.{key}", "kind": "fairness", "axis": axis,
                     "metric": key, "limit": _r(limit)}
            observed = None if block is None else block.get(key)
            if observed is None:
                out.append({**check, "observed": None, "status": SKIPPED,
                            "reason": f"{key} could not be measured for {axis!r} (fewer than two comparable groups)"})
            else:
                over = float(observed) > float(limit)
                out.append({**check, "observed": _r(observed), "status": FAIL if over else PASS,
                            "reason": f"{key} {observed:.4f} exceeds {float(limit):.4f}" if over else None})
    return out


def format_gate(report: dict) -> str:
    """Headline (with the SKIPPED count), then the failures, the skips, and every check."""
    s = report["summary"]
    lines = [f"{report['verdict']} - {s['passed']} passed, {s['failed']} failed, "
             f"{s['skipped']} SKIPPED (criteria v{report['criteria_version']})"]
    for status, title in ((FAIL, "FAILED:"), (SKIPPED, "SKIPPED (not checked - read before trusting the verdict):")):
        rows = [c for c in report["checks"] if c["status"] == status]
        if rows:
            lines += ["", f"  {title}"] + [f"    {c['id']:<36} {c.get('reason')}" for c in rows]
    lines += ["", f"  {'check':<36} {'status':<8} observed"]
    for c in report["checks"]:
        lines.append(f"  {c['id']:<36} {c['status']:<8} {c.get('observed', '')}")
    if report.get("deltas"):
        lines += ["", "  versus the recorded champion:"]
        lines += [f"    {m:<10} {d:+.4f}" for m, d in report["deltas"].items()]
    return "\n".join(lines)
