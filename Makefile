.PHONY: up down down-v ps sync test dvc-init dvc-add dvc-push dvc-pull dvc-status \
        verify-data repro dag metrics runs-for-data register promote trace \
        validate slices gate baseline baseline-sync data-gate-fail model-gate-fail gate-no-baseline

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

## ── HW2: the two gates ──────────────────────────────────────────────────────

## Check the data against the ingestion contract / print the slice table / the verdict / the baseline
validate:
	uv run python src/main.py validate
slices:
	uv run python src/main.py slices
gate:
	uv run python src/main.py gate
baseline:
	uv run python src/main.py baseline

## Rewrite metrics/baseline.json from the model behind the registry alias (needs `make up`)
baseline-sync:
	uv run python src/main.py baseline-sync

## DATA GATE DEMO: plant an impossible age (250) in row 1, show `dvc repro` stopping at
## `validate` with prepare never running, then restore the data and re-run.
data-gate-fail:
	@mkdir -p .gate-demo && cp $(DATA) .gate-demo/data.bak
	@echo "--- processed data before (timestamps) ---"
	@ls -l --time-style=+%H:%M:%S data/processed/
	@echo
	@echo "--- planting an impossible age (250) in row 1 ---"
	@uv run python -c "import pandas as pd; f = pd.read_csv('$(DATA)'); f.loc[0, 'age'] = 250; f.to_csv('$(DATA)', index=False, lineterminator='\n')"
	@echo
	@echo "--- dvc repro: must STOP at validate ---"
	-$(DVC) repro
	@echo
	@echo "--- processed data after: the same timestamps, prepare never ran ---"
	@ls -l --time-style=+%H:%M:%S data/processed/
	@echo
	@echo "--- restoring the data and re-running ---"
	@mv .gate-demo/data.bak $(DATA)
	$(DVC) repro

## MODEL GATE DEMO: make the model genuinely worse (C = 0.0001), show `dvc repro` stopping at
## `gate`, `register` refusing, and models/model.pkl still existing; then restore C and re-run.
model-gate-fail:
	@mkdir -p .gate-demo && cp params.yaml .gate-demo/params.bak
	@echo "--- setting train.C to 0.0001 (far too strong regularisation) ---"
	@sed -i -E 's/^  C: [0-9.e-]+ /  C: 0.0001 /' params.yaml
	@grep "  C:" params.yaml
	@echo
	@echo "--- dvc repro: must STOP at gate with a NO-GO ---"
	-$(DVC) repro
	@echo
	@echo "--- register: must REFUSE ---"
	-uv run python src/main.py register
	@echo
	@echo "--- the model artifact still exists (the gate does not delete it) ---"
	@ls -l models/model.pkl
	@echo
	@echo "--- restoring train.C and re-running: must end in a GO ---"
	@mv .gate-demo/params.bak params.yaml
	$(DVC) repro

## NO-BASELINE DEMO: with metrics/baseline.json absent, the regression check is SKIPPED, not passed.
gate-no-baseline:
	@mkdir -p .gate-demo && mv metrics/baseline.json .gate-demo/baseline.bak
	-uv run python src/main.py gate
	@mv .gate-demo/baseline.bak metrics/baseline.json
	@echo
	@echo "--- baseline restored; re-running so reports/gate.json is the committed verdict again ---"
	$(DVC) repro
