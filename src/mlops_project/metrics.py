"""Request and model metrics for Prometheus (HW4 R6), and a JSON access log.

A label value creates a new time series, so every label comes from a short list I can write
down:

    method   GET, POST                      (the methods the routes accept, plus the odd HEAD)
    route    /health, /predict, /metrics?   the route TEMPLATE, never the raw path
             __unmatched__                  every 404, whatever path was asked for
    status   200, 422, 404, 503, 500, ...   the HTTP status codes the service can return
    check    "<column>: <check name>"       19 columns x a handful of Pandera checks
    outcome  yes, no

Anything unbounded (the full path, the request id, the record itself) goes into the log line,
not into a label. One uvicorn worker per container: each worker keeps its own counters.
"""
from __future__ import annotations

import json
import logging
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

# Latency buckets, in seconds. 0.3 is a boundary on purpose: release.yaml promises a p95 under
# 300 ms, so "the share of requests under 300 ms" is exact, not interpolated. The service answers
# in a few milliseconds on a laptop, so the low end is fine-grained; 2.5 s catches a stuck pod.
LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.3, 0.5, 1.0, 2.5)

# The predicted probability, in tenths: its histogram is a cheap drift signal on the output.
SCORE_BUCKETS = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0)

# Prometheus scrapes /metrics every few seconds forever; counting it would drown the rest.
EXCLUDED_PATHS = frozenset({"/metrics"})
UNMATCHED_ROUTE = "__unmatched__"


def build_metrics(registry: CollectorRegistry) -> dict[str, Any]:
    return {
        "requests": Counter(
            "http_requests_total",
            "HTTP requests, by method, route template and status code.",
            ["method", "route", "status"],
            registry=registry,
        ),
        "latency": Histogram(
            "http_request_duration_seconds",
            "HTTP request latency in seconds, by method and route template.",
            ["method", "route"],
            buckets=LATENCY_BUCKETS,
            registry=registry,
        ),
        "in_flight": Gauge("http_requests_in_flight", "Requests being served right now.", registry=registry),
        "predictions": Counter(
            "model_predictions_total", "Predictions returned, by predicted label.", ["outcome"], registry=registry
        ),
        "score": Histogram(
            "model_prediction_score", "Predicted probability of a yes.", buckets=SCORE_BUCKETS, registry=registry
        ),
        # A 422 is the caller's mistake and does not count against the SLO, but a jump in one
        # check means a caller (or the data behind it) changed.
        "violations": Counter(
            "model_contract_violations_total",
            "Records rejected by the prediction contract, by column and check.",
            ["check"],
            registry=registry,
        ),
        # Always 1; the labels say which model is loaded. Putting the version on
        # http_requests_total instead would multiply every series by the number of versions.
        "info": Gauge(
            "model_info",
            "Always 1. The labels are the identity of the loaded model.",
            ["store_version", "model_version", "gate_verdict"],
            registry=registry,
        ),
    }


def route_label(request: Any) -> str:
    """The route TEMPLATE the request matched (/predict), never the raw path; 404s share one value."""
    path = getattr(request.scope.get("route"), "path", None)
    return str(path) if path else UNMATCHED_ROUTE


def check_label(failure_key: str) -> str:
    """'age: less_than_or_equal_to(110)' -> 'age: less_than_or_equal_to' (no values in labels)."""
    return failure_key.split("(", 1)[0]


def build_logger(name: str = "bank_marketing.access") -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def make_middleware(metrics: dict[str, Any], logger: logging.Logger) -> Callable[..., Awaitable[Any]]:
    """Count and time every request, and write one JSON log line for it."""

    async def instrument(request: Any, call_next: Callable[[Any], Awaitable[Any]]) -> Any:
        if request.url.path in EXCLUDED_PATHS:
            return await call_next(request)
        request_id = str(uuid.uuid4())
        metrics["in_flight"].inc()
        started = time.perf_counter()
        status = 500  # what is counted if the handler raises
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            elapsed = time.perf_counter() - started
            metrics["in_flight"].dec()
            route = route_label(request)  # read AFTER routing: Starlette sets scope["route"] then
            metrics["requests"].labels(method=request.method, route=route, status=str(status)).inc()
            metrics["latency"].labels(method=request.method, route=route).observe(elapsed)
            logger.info(
                json.dumps(
                    {
                        "event": "http_request",
                        "request_id": request_id,
                        "method": request.method,
                        "route": route,
                        "path": request.url.path,
                        "status": status,
                        "duration_ms": round(elapsed * 1000, 3),
                    },
                    sort_keys=True,
                )
            )

    return instrument


def set_model_info(metrics: dict[str, Any], provenance: dict[str, Any]) -> None:
    metrics["info"].labels(
        store_version=str(provenance.get("store_version") or "none"),
        model_version=str(provenance.get("model_version") or "none"),
        gate_verdict=str(provenance.get("gate_verdict") or "none"),
    ).set(1)
