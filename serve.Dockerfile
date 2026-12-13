# The serving image (HW4 R2). Built by `make image`, which refuses to build unless the
# recorded gate verdict for models/model.pkl is GO: an image is a release.
#
# The model is baked in, so the container needs nothing at runtime: no MLflow, no Silo, no
# DVC. On KServe (R5) the same image serves other versions too: the model store's copy is
# mounted at /mnt/models and MODEL_PATH points there, so a new model needs no new image.
FROM python:3.12-slim

# Provenance, from `make image`. Recorded twice: as image labels (for `docker inspect`) and as
# models/baked.json (for whoever calls /health).
ARG MODEL_VERSION="unknown"
ARG RUN_ID="unknown"
ARG GATE_VERDICT="unknown"
ARG GIT_COMMIT="unknown"

LABEL org.opencontainers.image.title="bank-marketing-api" \
      org.opencontainers.image.revision="${GIT_COMMIT}" \
      hu.bme.mlops.model-version="${MODEL_VERSION}" \
      hu.bme.mlops.run-id="${RUN_ID}" \
      hu.bme.mlops.gate-verdict="${GATE_VERDICT}"

WORKDIR /app

# The same lock file as everywhere else; --locked refuses a lock that does not match pyproject.
COPY --from=ghcr.io/astral-sh/uv:0.9.25 /uv /usr/local/bin/uv
# README.md: pyproject.toml names it as the package readme, and the build fails without it.
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --locked --no-dev

# params.yaml is read by the settings at import time.
COPY params.yaml ./params.yaml
COPY models/model.pkl ./models/model.pkl
RUN printf '{"store_version": null, "model_version": "%s", "run_id": "%s", "gate_verdict": "%s", "git_commit": "%s", "source": "baked into the image"}\n' \
      "${MODEL_VERSION}" "${RUN_ID}" "${GATE_VERDICT}" "${GIT_COMMIT}" > ./models/baked.json

ENV MODEL_PATH=/app/models/model.pkl \
    PYTHONUNBUFFERED=1

EXPOSE 8000

# The virtualenv's uvicorn directly: `uv run` would try to re-sync at every start, and a pod
# in the cluster has no package index to sync from.
CMD [".venv/bin/uvicorn", "mlops_project.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
