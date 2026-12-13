.PHONY: up down down-v ps sync test dvc-init dvc-add dvc-push dvc-pull dvc-status \
        verify-data repro dag metrics runs-for-data register promote trace \
        validate slices gate baseline baseline-sync data-gate-fail model-gate-fail gate-no-baseline \
        data flow flow-register flow-scheduled serve versions flow-log prefect-ui \
        flow-fail-demo flow-gate-demo retry-demo restore-outputs history \
        serve-api predict-example predict-bad image run-image image-refusal-demo \
        model-publish model-publish-variant store-list release-check smoke-local smoke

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

## ── HW3: the Prefect flow ───────────────────────────────────────────────────

## Fresh clone, empty Silo: download the public UCI archive, rebuild the CSV (same md5 as the
## pointer), put it in the DVC cache and push it to Silo. `ZIP=path` uses a local archive.
data:
	uv run python scripts/fetch_data.py $(if $(ZIP),--zip "$(ZIP)",)
	$(DVC) add $(DATA)
	$(DVC) push $(DATA).dvc

## A manual run: may use an uncommitted params.yaml (the record says so). Needs `make up`.
flow:
	uv run python src/main.py flow
## The same, and register the model if (and only if) the gate says GO.
flow-register:
	uv run python src/main.py flow --register
## Exactly what the schedule runs, started now: refuses an uncommitted params.yaml,
## pulls the data first, pushes the results afterwards, never registers.
flow-scheduled:
	uv run python src/main.py flow-scheduled

## Create the deployment with its cron schedule AND run the process that executes it.
## Default: every night at 03:00. For the evidence run: make serve CRON="*/2 * * * *"
serve:
	uv run python src/main.py serve --cron "$(or $(CRON),0 3 * * *)"

## R7: what the Prefect server has recorded (flow runs, task runs, retries, deployments)
history:
	uv run python src/main.py history

## Registered versions and aliases / the last flow-run records / the Prefect UI address
versions:
	uv run python src/main.py versions
flow-log:
	uv run python src/main.py flow-log --last $(or $(LAST),5)
prefect-ui:
	@echo "http://127.0.0.1:$${PREFECT_PORT:-5520}"

## R5 DEMO: a failure INSIDE the flow. Plants an impossible age, runs the flow (it fails at
## run_pipeline, in DVC's validate stage), shows the record, then restores everything.
flow-fail-demo:
	@mkdir -p .gate-demo && cp $(DATA) .gate-demo/data.bak
	@echo "--- planting an impossible age (250) in row 1 ---"
	@uv run python -c "import pandas as pd; f = pd.read_csv('$(DATA)'); f.loc[0, 'age'] = 250; f.to_csv('$(DATA)', index=False, lineterminator='\n')"
	@echo
	@echo "--- the flow: must FAIL inside run_pipeline ---"
	-uv run python src/main.py flow
	@echo
	@echo "--- the failure record (reports/flow_runs.log) ---"
	@uv run python src/main.py flow-log --last 1
	@echo
	@echo "--- restoring: the data, the validation report, and the DVC pointer that"
	@echo "    dvc repro rewrote for the changed data source ---"
	@mv .gate-demo/data.bak $(DATA)
	git restore --staged --worktree reports/validation.json $(DATA).dvc
	$(DVC) status
	git status --short

## R6 DEMO: a worse model (uncommitted C = 0.0001) through the flow WITH --register.
## The gate says NO-GO, the flow does not register: compare the version lists. Then restores.
flow-gate-demo:
	@mkdir -p .gate-demo && cp params.yaml .gate-demo/params.bak
	@echo "--- registered versions BEFORE ---"
	@uv run python src/main.py versions
	@echo
	@sed -i -E 's/^  C: [0-9.e-]+ /  C: 0.0001 /' params.yaml
	@echo "--- train.C set to 0.0001 (uncommitted); flow with --register ---"
	-uv run python src/main.py flow --register
	@echo
	@echo "--- registered versions AFTER (must be the same) ---"
	@uv run python src/main.py versions
	@echo
	@uv run python src/main.py flow-log --last 1
	@echo
	@echo "--- restoring params.yaml and every file the run changed ---"
	@mv .gate-demo/params.bak params.yaml
	git restore --staged --worktree dvc.lock metrics/ reports/ models/mlflow_run_id.json
	$(DVC) checkout
	$(DVC) status
	git status --short

## After the R3 demonstration: put every file a run changed back to the last commit
## (dvc.lock is STAGED by DVC's autostage, hence --staged) and restore the outputs.
restore-outputs:
	git restore --staged --worktree dvc.lock metrics/ reports/ models/mlflow_run_id.json
	$(DVC) checkout
	git status --short

## R7 DEMO: a task that really retries. Stops Silo, restarts it 8 s later in the background,
## and runs the flow with --push: push_data cannot reach Silo, backs off, and succeeds on a
## later attempt. (--push, not --pull: `dvc pull` does not touch the network when the data
## is already in the local cache, so it would never fail.)
## AWS_MAX_ATTEMPTS=1 switches off the S3 client's OWN retries (botocore retries a refused
## connection for ~14 s by itself). Without it a short outage is absorbed inside one
## `dvc push` and the Prefect retry never shows: that is fine in production, but this demo
## is about the outer layer, so the inner one is turned off here.
retry-demo:
	docker compose stop s3
	(sleep 8 && docker compose start s3 > /dev/null 2>&1) &
	AWS_MAX_ATTEMPTS=1 uv run python src/main.py flow --push

# ── HW4: serving ─────────────────────────────────────────────────────────────

## R1: the prediction service on this machine, on port 5540 (docs at /docs).
serve-api:
	uv run python src/main.py serve-api --port $(or $(PORT),5540)

## Send the example record (the first row of the data) to a running service.
predict-example:
	@uv run python -c "import json; from mlops_project.records import EXAMPLE_RECORD as r; print(json.dumps(r))" \
	  | curl -s -X POST -H 'Content-Type: application/json' --data-binary @- \
	    http://127.0.0.1:$(or $(PORT),5540)/predict; echo

## The same record with an impossible age and an unknown job: the answer is a 422 naming both checks.
predict-bad:
	@uv run python -c "import json; from mlops_project.records import EXAMPLE_RECORD as r; print(json.dumps({**r, 'age': 250, 'job': 'astronaut'}))" \
	  | curl -s -X POST -H 'Content-Type: application/json' --data-binary @- -w '\nHTTP %{http_code}\n' \
	    http://127.0.0.1:$(or $(PORT),5540)/predict

# ── HW4 R2: the serving image ────────────────────────────────────────────────

IMAGE = bank-marketing-api:local

## Build the serving image, but only for a model whose recorded gate verdict is GO.
## `bake-info` checks that models/model.pkl is the model dvc.lock recorded (else STALE) and
## reads the verdict from reports/gate.json.
image:
	@set -e; \
	  eval "$$(uv run python src/main.py bake-info)"; \
	  echo "model: version=$$MODEL_VERSION run=$$RUN_ID gate=$$GATE_VERDICT commit=$$GIT_COMMIT"; \
	  test "$$GATE_VERDICT" = "GO" || { echo; \
	    echo "REFUSING to build $(IMAGE): the recorded gate verdict is $$GATE_VERDICT."; \
	    echo "  $$REASON"; \
	    echo "An image is a release, and only a model with a GO verdict may be released."; \
	    exit 1; }; \
	  docker build -f serve.Dockerfile -t $(IMAGE) \
	    --build-arg MODEL_VERSION="$$MODEL_VERSION" --build-arg RUN_ID="$$RUN_ID" \
	    --build-arg GATE_VERDICT="$$GATE_VERDICT" --build-arg GIT_COMMIT="$$GIT_COMMIT" .
	@docker image inspect $(IMAGE) --format '{{json .Config.Labels}}'

## Run the image on its own, on port 5542 (Ctrl-C stops it).
run-image:
	docker run --rm -p $(or $(PORT),5542):8000 --name bank-marketing-api $(IMAGE)

## R2 DEMO: train the model the gate refuses (C = 0.0001), and show that `make image` refuses
## it. Then put everything back.
image-refusal-demo:
	@mkdir -p .gate-demo && cp params.yaml .gate-demo/params.bak
	@sed -i -E 's/^  C: [0-9.e-]+ /  C: 0.0001 /' params.yaml
	@echo "--- train.C = 0.0001 (uncommitted); dvc repro must end in a NO-GO ---"
	-@$(DVC) repro 2>&1 | grep -E "Running stage|GO -|FAILED|below|fell|failed to reproduce" || true
	@echo
	@echo "--- make image: must REFUSE ---"
	-@$(MAKE) --no-print-directory image
	@echo
	@echo "--- restoring params.yaml, the run's outputs and the GO model ---"
	@mv .gate-demo/params.bak params.yaml
	git restore --staged --worktree dvc.lock metrics/ reports/ models/mlflow_run_id.json
	$(DVC) checkout
	$(DVC) status

# ── HW4 R3: the model store and the rollout plan ─────────────────────────────

## Publish models/model.pkl as VERSION (default v1). Refuses unless the gate said GO for exactly
## this file; FORCE=1 publishes anyway and the provenance says so.
model-publish:
	uv run python src/main.py model-publish --store-version $(or $(VERSION),v1) $(if $(FORCE),--force,)

## Train with another C, publish the result as VERSION, then put everything back
## (params.yaml, dvc.lock, the metrics and reports, and the committed model).
##   make model-publish-variant VERSION=v2 C=0.5
##   make model-publish-variant VERSION=v3 C=0.0001 FORCE=1     (the NO-GO model, on purpose)
model-publish-variant:
	@test -n "$(VERSION)" && test -n "$(C)" || { echo "usage: make model-publish-variant VERSION=v2 C=0.5 [FORCE=1]"; exit 2; }
	@git diff --quiet HEAD -- params.yaml dvc.lock || { echo "params.yaml or dvc.lock has uncommitted changes: commit or restore them first."; exit 1; }
	@mkdir -p .gate-demo && cp params.yaml .gate-demo/params.bak
	@sed -i -E 's/^  C: [0-9.e-]+ /  C: $(C) /' params.yaml
	@echo "--- train.C = $(C) (temporary); dvc repro ---"
	-@$(DVC) repro 2>&1 | grep -E "Running stage|GO -|FAILED|below|fell|failed to reproduce" || true
	@set +e; $(MAKE) --no-print-directory model-publish VERSION=$(VERSION) FORCE=$(FORCE); rc=$$?; \
	  echo "--- restoring params.yaml, the run's outputs and the committed model ---"; \
	  mv .gate-demo/params.bak params.yaml; \
	  git restore --staged --worktree dvc.lock metrics/ reports/ models/mlflow_run_id.json; \
	  $(DVC) checkout -q; \
	  exit $$rc

## The store's versions, with their gate verdicts.
store-list:
	@uv run python src/main.py store-list

## Is release.yaml complete?
release-check:
	@uv run python src/main.py release-check

# ── HW4 R4: the smoke test ───────────────────────────────────────────────────

## In-process, against a store version: make smoke-local VERSION=v1 (exits 1 on FAIL)
smoke-local:
	uv run python src/main.py smoke-local --store-version $(or $(VERSION),v1)

## Against a deployed endpoint: make smoke URL=http://127.0.0.1:5550 HOST=<host header> VERSION=v2
smoke:
	uv run python src/main.py smoke --url $(or $(URL),http://127.0.0.1:5542) \
	  $(if $(HOST),--host $(HOST),) $(if $(VERSION),--store-version $(VERSION),)
