.PHONY: up down down-v ps sync test dvc-init dvc-add dvc-push dvc-pull dvc-status \
        verify-data repro dag metrics runs-for-data register promote trace

# DVC reads the Silo keys from AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY, so every
# dvc call gets them from .env here. No key is ever written into .dvc/config.
# (make runs these lines with /bin/sh, whatever shell you use.)
DOTENV = set -a && . ./.env && set +a
DVC    = $(DOTENV) && AWS_ACCESS_KEY_ID="$$S3_ACCESS_KEY" \
                      AWS_SECRET_ACCESS_KEY="$$S3_SECRET_KEY" \
                      DVC_PAGER=cat uv run dvc
DATA   = data/bank_marketing.csv

## Services: start and wait until healthy / stop / stop and wipe / status
up:
	docker compose up -d --wait
down:
	docker compose down
down-v:
	docker compose down -v
ps:
	docker compose ps

## Python environment and tests (the tests need no Docker)
sync:
	uv sync --all-groups
test:
	uv run pytest -q

## DVC: initialise and point the default remote at the Silo bucket
dvc-init:
	uv run dvc init
	uv run dvc config core.autostage true
	uv run dvc config core.analytics false
	$(DOTENV) && uv run dvc remote add -d $$DVC_REMOTE_NAME s3://$$DVC_BUCKET/$$DVC_REMOTE_PATH
	$(DOTENV) && uv run dvc remote modify $$DVC_REMOTE_NAME endpointurl http://127.0.0.1:$$S3_API_PORT
	@echo "--- .dvc/config (no credentials in here) ---"
	@cat .dvc/config

## DVC: track the dataset / upload it / download it / compare workspace, cache, remote
dvc-add:
	$(DVC) add $(DATA)
	@cat $(DATA).dvc
dvc-push:
	$(DVC) push
dvc-pull:
	$(DVC) pull
dvc-status:
	$(DVC) status
	$(DVC) status --cloud

## What is on disk versus what the pointer names
verify-data:
	uv run python src/main.py verify-data

## Pipeline: run the stale stages / show the graph / show the metrics
repro:
	$(DVC) repro
dag:
	$(DVC) dag
metrics:
	$(DVC) metrics show

## MLflow: runs trained on the current data / register / alias / walk the chain
runs-for-data:
	uv run python src/main.py runs-for-data
register:
	uv run python src/main.py register
promote:
	uv run python src/main.py promote
trace:
	uv run python src/main.py trace
