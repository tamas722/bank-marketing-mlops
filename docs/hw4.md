# HW4 – Kiszolgálás, rollout és monitorozás

A modell most HTTP-n válaszol, egy új verzió kis forgalommal (canary) indul, és vissza lehet
vonni. A futó szolgáltatás mérhető: számolja a kéréseit, le van írva, mit ígér, riaszt, ha
leáll, és meg tudom nézni, elmozdult-e az adat, amit pontoz.

```text
models/model.pkl --(GO?)--> make image ----------> bank-marketing-api:local (egy image minden verzióhoz)
                 --(GO?)--> make model-publish --> model-store/v1, v2, v3 (+ provenance.json)
                                                        |
kind + KServe:  InferenceService  STORAGE_URI=pvc://bank-marketing-models/v1  -> 90 %
                (canary)          STORAGE_URI=pvc://bank-marketing-models/v2  -> 10 %
Compose:        api (/predict, /health, /metrics, predikciós napló) <-- Prometheus (ServiceDown)
                predictions/predictions.jsonl --> make drift-report (Evidently, PSI)
```

Minden kimenet alább a saját gépemről van (Fedora, 14 GB RAM), 2026. december 13-án futtatva.

## Futtatás egy friss klónban (a javító parancsai)

```bash
uv sync --locked --all-groups
uv run --frozen pytest -q                       # Docker, klaszter és adat nélkül (MLflow nélkül 1 teszt kihagyva)
cp .env.example .env
uv run python scripts/fetch_data.py             # az adat az UCI-ról (sha256-tal ellenőrizve), Silo nem kell
make repro                                      # a pipeline: a végén GO (MLflow nélkül is fut)
make image                                      # GO után épít, NO-GO után nem (make image-refusal-demo)
make model-publish VERSION=v1                   # a modell a modelltárba (szintén csak GO-ra)
make smoke-local VERSION=v1                     # a smoke test folyamaton belül: PASS
```

A `fetch_data.py` ugyanazt a fájlt állítja elő bájtra pontosan (az md5 a commitolt
`data/bank_marketing.csv.dvc`-ben lévő `43806afb…`), ezt a HW3 végén a saját gépemen ki is
próbáltam. A `make data` ugyanezt csinálja, csak utána feltölti a Silóba is, ahhoz kell a stack.

Portok: API 5541 (Compose) / 5540 (`make serve-api`) / 5542 (`make run-image`), KServe gateway
5550, Prometheus 5560, MLflow 5500, Silo 5510/5511, Prefect 5520.

---

# A rész – kiszolgálás és rollout

## R1 – A predikciós szolgáltatás (`src/mlops_project/api.py`)

- `POST /predict`: egy ügyfél 19 jellemzője (a `duration` és az `y` nélkül), a válasz a
  valószínűség, a döntés (0,5-ös küszöb, ahol a gate is mért) és a modell azonosítója.
- Két rétegben ellenőriz. A Pydantic-modell (`PredictionRequest`) csak a típust és a mezők
  meglétét nézi (ebből lesz a `/docs` is), a szabályok a HW2-es Pandera-szerződésben vannak:
  `PredictionInput` (`src/mlops_project/schemas.py`) ugyanazokat a szabályokat örökli, mint a
  tanításnál használt `ModelInput`, csak `y` nélkül. Így egy szabály egy helyen van leírva.
- A 19 mező kétszer szerepel (Pydantic és Pandera), ezért egy teszt ellenőrzi, hogy a két lista
  egyezik: `tests/test_api.py::test_the_request_model_lists_the_same_fields_as_the_contract`.
- A szabályt sértő kérés 422-t kap, és a válasz megnevezi a megbukott ellenőrzést.
- `GET /health`: 503, amíg nincs betöltve modell (erre épít a readiness probe), utána 200 a
  verzióval (`model_version`: a modellfájl md5-je, ugyanaz, amit a `dvc.lock` rögzít), a run
  ID-vel és a gate verdikttel. Ezeket a modell mellett utazó fájlból olvassa
  (`provenance.json` a tárban, `baked.json` az image-ben), futás közben nem kérdezi az MLflow-t.
- Tesztek: `tests/test_api.py`, FastAPI `TestClient`-tel, egy szintetikus modellen, amit a
  `tests/conftest.py` tanít be egy másodperc alatt, így adat és Docker nélkül futnak.

```text
$ curl -s http://127.0.0.1:5540/health
{"status":"ok","store_version":null,"model_version":null,"run_id":"b9c37ea8ceeb4751923c8968156d812d","gate_verdict":"GO","schema_version":"1.0.0","model_path":".../models/model.pkl","provenance_source":"working tree (models/mlflow_run_id.json, reports/gate.json)","revision":null}

$ make predict-example
{"prediction":0,"label":"no","probability":0.1878,...,"run_id":"b9c37ea8ceeb4751923c8968156d812d",...}

$ make predict-bad          # 250 éves, "astronaut" foglalkozású ügyfél
{"detail":{"message":"the request broke the prediction contract","schema":"PredictionInput","schema_version":"1.0.0",
 "failures":{"age: less_than_or_equal_to(110)":1,"job: isin(['admin.', 'blue-collar', ...])":1},
 "cases":[{"column":"age","check":"less_than_or_equal_to(110)","value":"250"},{"column":"job","check":"isin([...])","value":"astronaut"}]}}
HTTP 422
```

(Ez még az R2 előtti változat volt; azóta a `model_version` itt is az md5, lásd lent.)

## R2 – A kiszolgáló image (`serve.Dockerfile`, `make image`)

A `make image` először a `bake-info` parancsot futtatja (`src/mlops_project/rollout.py`,
`model_record()`), és csak `GO` esetén épít:

1. a `models/model.pkl` md5-je egyezik-e azzal, amit a `dvc repro` a `dvc.lock`-ba írt? Ha nem,
   a verdikt `STALE`: a `reports/gate.json` csak egy fájl, és egy kézzel újratanított vagy
   bemásolt modellért a régi GO nem kezeskedhet;
2. ha egyezik, a `reports/gate.json` verdiktje dönt, NO-GO-nál a megbukott ellenőrzések nevével.

Az image-be a modell bele van égetve egy `baked.json`-nal együtt, és ugyanez címkékként is
rákerül. A szerver a `.venv/bin/uvicorn`-nal indul, nem `uv run`-nal (az indításkor
szinkronizálni próbálna, a klaszterben pedig nincs csomagtároló). A `.dockerignore` kizárja a
`.venv`-et, a DVC cache-t és a `.env`-et.

```text
$ make image
model: version=md5-af1fec0d0080 run=b9c37ea8ceeb4751923c8968156d812d gate=GO commit=770c2e7
[+] Building 31.5s (16/16) FINISHED
...
{"hu.bme.mlops.gate-verdict":"GO","hu.bme.mlops.model-version":"md5-af1fec0d0080","hu.bme.mlops.run-id":"b9c37ea8ceeb4751923c8968156d812d","org.opencontainers.image.revision":"770c2e7","org.opencontainers.image.title":"bank-marketing-api"}

$ make run-image   # és egy másik terminálban:
$ curl -s http://127.0.0.1:5542/health
{"status":"ok","store_version":null,"model_version":"md5-af1fec0d0080","run_id":"b9c37ea8ceeb4751923c8968156d812d","gate_verdict":"GO","schema_version":"1.0.0","model_path":"/app/models/model.pkl","provenance_source":"/app/models/baked.json (baked into the image)","revision":null}

$ make image-refusal-demo     # C = 0.0001, a gate NO-GO-t mond, aztán make image
NO-GO - 9 passed, 3 failed, 0 SKIPPED (criteria v1.0.0)
  FAILED:
    minimum.f1                           f1 0.3797 is below the floor 0.4200
    regression.roc_auc                   roc_auc fell 0.0182 below the champion's 0.8047, more than the tolerated 0.0050
    slice.contact.telephone              roc_auc 0.6187 below the slice floor 0.6500; roc_auc is 0.1678 below the aggregate, more than 0.1500
--- make image: must REFUSE ---
model: version=md5-fbbd9bde0ac7 run=ab77a5b8cd3c477e8995572054578102 gate=NO-GO commit=770c2e7

REFUSING to build bank-marketing-api:local: the recorded gate verdict is NO-GO.
  the gate said NO-GO (failed: minimum.f1, regression.roc_auc, slice.contact.telephone)
An image is a release, and only a model with a GO verdict may be released.
make[1]: *** [Makefile:269: image] Error 1
--- restoring params.yaml, the run's outputs and the GO model ---
```

## R3 – Modellverziók és rollout-terv

**A modelltár** a `model-store/` mappa (gitignore-olva), verziónként egy könyvtár a modellel és
a `provenance.json`-nal (verzió, run ID, gate verdikt, `forced`, paraméterek, metrikák, az adat
md5-je, git commit). A publikálás (`make model-publish`) fájlmásolás, ezért ugyanazt a
`model_record()`-ot kérdezi meg, mint az image: NO-GO vagy STALE esetén **még írás előtt**
megáll, és csak `FORCE=1`-gyel publikál, de akkor a provenance a valódi verdiktet és
`"forced": true`-t tartalmaz. A `make model-publish-variant` ideiglenesen átírja a `C`-t,
újratanít, publikál, aztán mindent visszaállít.

```text
$ make model-publish VERSION=v1
published v1 -> .../model-store/v1
{ "store_version": "v1", "model_version": "md5-af1fec0d0080", "run_id": "b9c37ea8ceeb4751923c8968156d812d",
  "gate_verdict": "GO", "forced": false, "params": {"train.C": 1.0, ...} }

$ make model-publish-variant VERSION=v2 C=0.5
GO - 12 passed, 0 failed, 0 SKIPPED (criteria v1.0.0)
published v2 -> .../model-store/v2   (run a21b5a6c2ea34d5387aa6f5bfcb1d91a, GO)

$ make model-publish-variant VERSION=v3 C=0.0001
NO-GO - 9 passed, 3 failed, 0 SKIPPED (criteria v1.0.0)
REFUSING to publish v3: the gate verdict for models/model.pkl is NO-GO.
  the gate said NO-GO (failed: minimum.f1, regression.roc_auc, slice.contact.telephone)
  Only a GO model goes into the store. To publish it anyway (for example as the bad
  model a smoke test must fail), add FORCE=1.
$ ls model-store
v1/  v2/                                      # nem maradt félkész v3

$ make model-publish-variant VERSION=v3 C=0.0001 FORCE=1
$ make store-list
  version  gate    forced       C roc_auc      f1  model              run
  v1       GO      no         1.0  0.8047  0.4673  md5-af1fec0d0080   b9c37ea8ceeb
  v2       GO      no         0.5  0.8047  0.4672  md5-1826b1c0ab8c   a21b5a6c2ea3
  v3       NO-GO   yes     0.0001  0.7865  0.3797  md5-fbbd9bde0ac7   c169cb127bd5
```

A v3 a rossz modell, amit a smoke testnek meg kell buktatnia (R4).

**A rollout-terv:** `release.yaml`, a Lab 10 kulcsaival (`make release-check`: „release.yaml is
complete."). v2 váltja a v1-et, 10 %-os canaryval; a smoke küszöb 0,8 (R4); a terhelés becsült
(a bank kb. 50 hívást kezdeményezett naponta, plusz egy reggeli batch a napi hívólistához:
20 rps, p95 < 300 ms, 1 % 5xx); előléptetés és rollback feltételei soronként.

## R4 – Smoke test, ami megbuktatja a rossz modellt (`src/mlops_project/smoke.py`)

Nyolc ellenőrzés, mindegyik lefut akkor is, ha egy korábbi elbukott:

| Csoport | Ellenőrzés |
| --- | --- |
| identity | a `/health` 200 és `ok`; a várt store-verziót szolgálja ki; a gate verdikt `GO` |
| contract | a 250 éves ügyfél 422-t kap, és a válasz megnevezi az `age: less_than_or_equal_to(110)`-et; a `duration`-t tartalmazó kérés is 422 |
| behaviour | a „biztos igen" ügyfél yes, a „biztos nem" no, és a két valószínűség különbsége legalább 0,8 |

Folyamaton belül egy tárbeli verzión fut (`make smoke-local VERSION=v1`, `TestClient`), és egy
telepített végponton is (`make smoke URL=...`, httpx). Ha bármi elbukik, 1-es kóddal lép ki. A
`tests/test_smoke_suite.py` szintetikus modellekkel ellenőrzi, hogy a GO modell átmegy, a gate
által elutasított (`C = 0.0001`, NO-GO, kényszerítve publikált) modell pedig elbukik, pontosan
az `identity.gate` és a `behaviour.spread` ellenőrzésen.

**A viselkedési rekordok az adat két végéről.** A 41 188 sorból az a „yes", illetve az a „no"
ügyfél, amelyik a v1 alatt a legmagasabb, illetve a legalacsonyabb pontszámot kapja:

- „Biztos igen" (40373. sor): 2010 augusztus, euribor 0,90 % és 4 992 ezer foglalkoztatott (a
  válság évei, amikor a legtöbben mondtak igent), mobilon hívták, és az előző kampány 6 napja
  sikeres volt. A valóságban: yes.
- „Biztos nem" (4107. sor): 2008 május, euribor 4,86 % (a fellendülés, amikor szinte mindenki
  nemet mondott), vezetékes telefon, soha nem keresték korábban, és ebben a kampányban már
  56-szor hívták. A valóságban: no.

**Miért nem változhat a válasz jó modellek között:** mindkét ügyfél egyszerre minden erős jel
szélén áll (gazdasági helyzet, korábbi kampány eredménye, csatorna, hívásszám), messze a 0,5-ös
küszöbtől. Minden modell, ami megtanulta a fő mintát, ugyanígy dönt róluk; még a NO-GO v3 is a
jó oldalra teszi őket, csak bizonytalanabbul (0,84 és 0,15). Ha egy új modell bármelyiket
megfordítja, akkor azt a jelet vesztette el, amire az egész modell épül, bármit mutassanak a
metrikái.

**A `min_probability_spread` = 0,8:** a v1 és a v2 különbsége 0,964, a v3-é 0,689. A 0,8 a kettő
közé esik, így ez az ellenőrzés is megfogja a v3-at, nem csak az `identity.gate`. Közelebb a
0,96-hoz egy kicsit óvatosabb, de egyébként jó modellt is elbuktatna.

```text
$ make smoke-local VERSION=v1
smoke test against model-store/v1 (in-process)
  pass  identity.health                status=ok store_version=v1 model=md5-af1fec0d0080 revision=-
  pass  identity.version               expected v1, serving v1
  pass  identity.gate                  gate_verdict=GO (a release needs GO)
  pass  contract.illegal_rejected      age=250 -> 422 naming ['age: less_than_or_equal_to(110)']
  pass  contract.leak_rejected         a request carrying `duration` -> 422
  pass  behaviour.clearly_yes_is_yes   p=0.9872 -> yes
  pass  behaviour.clearly_no_is_no     p=0.0234 -> no
  pass  behaviour.spread               p(yes) - p(no) = 0.9638 (minimum 0.8, release.yaml smoke.min_probability_spread)
PASS - 8 passed, 0 failed

$ make smoke-local VERSION=v2
...
PASS - 8 passed, 0 failed            (spread 0.9640)

$ make smoke-local VERSION=v3
smoke test against model-store/v3 (in-process)
  pass  identity.health                status=ok store_version=v3 model=md5-fbbd9bde0ac7 revision=-
  pass  identity.version               expected v3, serving v3
  FAIL  identity.gate                  gate_verdict=NO-GO (a release needs GO)
  pass  contract.illegal_rejected      age=250 -> 422 naming ['age: less_than_or_equal_to(110)']
  pass  contract.leak_rejected         a request carrying `duration` -> 422
  pass  behaviour.clearly_yes_is_yes   p=0.8431 -> yes
  pass  behaviour.clearly_no_is_no     p=0.1538 -> no
  FAIL  behaviour.spread               p(yes) - p(no) = 0.6893 (minimum 0.8, release.yaml smoke.min_probability_spread)
FAIL - 6 passed, 2 failed: identity.gate, behaviour.spread
make: *** [Makefile:341: smoke-local] Error 1

$ make smoke URL=http://127.0.0.1:5542          # a futó image ellen, HTTP-n
PASS - 7 passed, 0 failed                       (VERSION nélkül nincs identity.version)
```

## R5 – Canary és rollback (kind + KServe)

A klaszter (`k8s/kind-cluster.yaml`, `bank-mlops`) a projekt `./model-store` mappáját
bemountolja a node-ba; egy PersistentVolume mutat rá (`k8s/model-store.yaml`), a KServe pedig a
pod indulásakor a `pvc://bank-marketing-models/<verzió>` könyvtárat teszi a `/mnt/models` alá. Az
image minden verziónál ugyanaz, csak a `STORAGE_URI` változik. A canary manifest
(`k8s/inferenceservice-canary.yaml`) csak a modellben és a `canaryTrafficPercent`-ben tér el; ezt
és azt, hogy a százalék a `release.yaml`-ból jön, a `tests/test_k8s_manifests.py` ellenőrzi.

**Előtte: egy hiba a KServe telepítésénél.** A Lab 10 telepítője az Istio Helm chartjait a
`istio-release.storage.googleapis.com`-ról tölti, ami nálam `403 Forbidden`-t adott:

```text
[INFO] Adding Istio Helm repository...
Error: looks like "https://istio-release.storage.googleapis.com/charts" is not a valid chart repository or cannot be reached: failed to fetch https://istio-release.storage.googleapis.com/charts/index.yaml : 403 Forbidden
```

Az Istio 2026-ban elköltözik a Google Cloudról (istio.io blog, „retirement-of-gcp": a bucket
december 16-án végleg megszűnik, előtte többször kikapcsolják); a chartok új helye
`https://blob.istio.io/istio-release/charts`, az image-eké a `docker.io/istio`. A `make
kserve-install` ezért a hash-sel ellenőrzött telepítőről másolatot készít, abban ezt az egy URL-t
cseréli, és az Istio image-hubot is megadja. Utána lefutott: cert-manager 3, istio-system 2,
knative-serving 7, kserve 1 pod.

### 1. A v1 telepítése

```text
$ make isvc-deploy
kind load docker-image bank-marketing-api:local --name bank-mlops
kubectl apply -f k8s/model-store.yaml
persistentvolume/bank-marketing-models created
persistentvolumeclaim/bank-marketing-models created
kubectl apply -f k8s/inferenceservice.yaml
inferenceservice.serving.kserve.io/bank-marketing created
inferenceservice.serving.kserve.io/bank-marketing condition met

NAME             URL                                         READY   PREV   LATEST   PREVROLLEDOUTREVISION   LATESTREADYREVISION              AGE
bank-marketing   http://bank-marketing.default.example.com   True           100                              bank-marketing-predictor-00001   10s

traffic split:
  bank-marketing-predictor-00001 100%   tag=latest latest=true

$ make isvc-health
{"status":"ok","store_version":"v1","model_version":"md5-af1fec0d0080","run_id":"b9c37ea8ceeb4751923c8968156d812d","gate_verdict":"GO","schema_version":"1.0.0","model_path":"/mnt/models/model.pkl","provenance_source":"/mnt/models/provenance.json","revision":"bank-marketing-predictor-00001"}
```

A modell a tárból jött (`/mnt/models/provenance.json`), nem az image-be égetett példány.

### 2. A v2 canary 0 %-on, smoke test a saját címén, aztán 10 %

```text
$ make isvc-canary
inferenceservice.serving.kserve.io/bank-marketing configured
NAME             URL                                         READY   PREV   LATEST   PREVROLLEDOUTREVISION            LATESTREADYREVISION              AGE
bank-marketing   http://bank-marketing.default.example.com   True    100    0        bank-marketing-predictor-00001   bank-marketing-predictor-00002   102s
traffic split:
  bank-marketing-predictor-00002 0%     tag=latest latest=true
  bank-marketing-predictor-00001 100%   tag=prev latest=false

$ make canary-shift          # előbb a smoke test (Job a klaszterben), csak PASS után a 10 %
smoke test against http://latest-bank-marketing-predictor.default.svc.cluster.local
  pass  identity.health                status=ok store_version=v2 model=md5-1826b1c0ab8c revision=bank-marketing-predictor-00002
  pass  identity.version               expected v2, serving v2
  pass  identity.gate                  gate_verdict=GO (a release needs GO)
  pass  contract.illegal_rejected      age=250 -> 422 naming ['age: less_than_or_equal_to(110)']
  pass  contract.leak_rejected         a request carrying `duration` -> 422
  pass  behaviour.clearly_yes_is_yes   p=0.9871 -> yes
  pass  behaviour.clearly_no_is_no     p=0.0231 -> no
  pass  behaviour.spread               p(yes) - p(no) = 0.9640 (minimum 0.8, release.yaml smoke.min_probability_spread)
PASS - 8 passed, 0 failed
inferenceservice.serving.kserve.io/bank-marketing patched
bank-marketing   http://bank-marketing.default.example.com   True    90     10       bank-marketing-predictor-00001   bank-marketing-predictor-00002   2m1s
traffic split:
  bank-marketing-predictor-00002 10%    tag=latest latest=true
  bank-marketing-predictor-00001 90%    tag=prev latest=false
```

A smoke test a canary saját címén fut, nem a közös címen: ott a kérések 90 %-a a v1-hez menne,
és a teszt a régi modellt mérné. A `revision=…-00002` mutatja, hogy tényleg a v2 válaszolt.

### 3. Ki válaszolt? 400 kérés a klaszteren belülről

`make split-measure`: egy Job a klaszterben 400 kérést küld a szolgáltatás közös címére, és
minden válaszból kiolvassa a `store_version`-t és a Knative revíziót (`src/mlops_project/traffic.py`).

```text
400 requests in 9.15 s, statuses {200: 400}
answered by:
  v1  (bank-marketing-predictor-00001)                           364   91.0 %
  v2  (bank-marketing-predictor-00002)                            36    9.0 %
declared canary percentage (release.yaml canary.percent): 10 %
```

36 / 400 = 9,0 % a deklarált 10 % mellett; a Knative kérésenként véletlenszerűen oszt, 400
kérésnél a ±3 százalékpont normális.

### 4. Rollback, időméréssel

`make rollback`: `kubectl patch … canaryTrafficPercent: 0`, és méri az időt addig, amíg a klaszter
a régi revíziót újra 100 %-on jelenti.

```text
$ make rollback
inferenceservice.serving.kserve.io/bank-marketing patched
rollback: from the patch to 'previous revision 100 %' in 0.7 s
bank-marketing   http://bank-marketing.default.example.com   True    100    0        bank-marketing-predictor-00001   bank-marketing-predictor-00002   3m58s
traffic split:
  bank-marketing-predictor-00002 0%     tag=latest latest=true
  bank-marketing-predictor-00001 100%   tag=prev latest=false

$ make split-measure
400 requests in 8.9 s, statuses {200: 400}
answered by:
  v1  (bank-marketing-predictor-00001)                           400  100.0 %

$ make isvc-health
{"status":"ok","store_version":"v1",...,"revision":"bank-marketing-predictor-00001"}
```

0,7 másodperc, mert a v1 pod végig futott: a rollback csak az útválasztást írja át, nem indít
podot, nem húz image-et, nem tölt modellt.

### 5. Amit a rollback nem állított vissza

```text
$ git status --short ; uv run dvc status
Data and pipelines are up to date.
$ git log --oneline -1 -- metrics/baseline.json dvc.lock params.yaml release.yaml
828bac1 HW4 R4: smoke test (identity, contract, behaviour) that fails the NO-GO model
$ kubectl get isvc bank-marketing -o jsonpath='{.spec.predictor.canaryTrafficPercent}  {.spec.predictor.containers[0].env[0].value}'
0  pvc://bank-marketing-models/v2
$ kubectl get pods
bank-marketing-predictor-00001-deployment-7b6c4c48ff-fdh8j   2/2     Running   0          14m
bank-marketing-predictor-00002-deployment-7c5b4d79dc-h7ctc   2/2     Running   0          13m
$ make versions
bank-marketing-classifier: 1 version(s)
  version   1  run bc7422ac8c514da8bea75381b401c29c  @staging
```

- **A registry alias:** a `@staging` végig a v1-en (run `bc7422ac…`) volt; a release a modelltárból
  ment, a registryt nem érintette, így a rollbacknek sem kellett. Érdekes, hogy a tárbeli v1 egy
  másik futásból jön (`b9c37ea8…`, a HW3 flow-ja tanította újra, ugyanazzal az adattal és
  paraméterekkel): a registry és a tár két külön nyilvántartás, és semmi nem köti össze őket.
- **A baseline metrikák és a DVC fájlok:** érintetlenek (utolsó módosítás az R4 commitban), mert
  a v2-t a `model-publish-variant` tanította, és utána mindent visszaállított.
- **A klaszter specje:** továbbra is a v2-t írja le, 0 %-kal. A rollback a százalékot vette le,
  nem a v1 manifestjét állította vissza; aki újra `kubectl apply`-olja a canary manifestet, az
  visszaadja a v2-nek a 10 %-ot. A v2 pod is fut tovább, erőforrást foglal (ez egyben jó is: a
  rollback visszafordítható, és a v2 a saját címén tovább vizsgálható).
- **A canary válaszai:** a 36 kérés, amire a v2 válaszolt, nem vonható vissza. Ha ezek valódi
  ügyfelek lettek volna, a hívólistájukat már a v2 állította össze, és a canary idején még nem
  volt predikciós napló, ezért azt sem tudnánk megmondani, melyik ügyfelek voltak (a napló az
  R6-tal került be).
- **A modelltár és a `release.yaml`:** változatlan (`candidate: v2`).

A mérés után a klasztert leállítottam (`docker stop bank-mlops-control-plane`), mert 14 GB-on nem
fér el mellette a Compose stack.

---

# B rész – monitorozás

## R6 – Kérés-metrikák (`src/mlops_project/metrics.py`)

Minden címke értéke egy rövid, leírható listából jön (a modul fejkommentje sorolja fel):

- `http_requests_total{method, route, status}`: a `route` a végpont sablonja (`/predict`),
  soha nem a nyers útvonal; minden 404 közös értéket kap (`__unmatched__`). Különben minden
  elgépelt URL és minden bot-próbálkozás új idősor lenne.
- `http_request_duration_seconds{method, route}`: hisztogram az általam választott határokkal
  (5 ms … 2,5 s). A **0,3 s szándékosan határ**, mert a `release.yaml` p95 < 300 ms-t ígér, így a
  300 ms alatti kérések aránya pontos, nem becsült.
- `model_predictions_total{outcome}`, `model_prediction_score` (a valószínűség tizedekben),
  `model_contract_violations_total{check}` (oszlop és szabály, érték nélkül), `model_info`
  (mindig 1, a címkéi a betöltött modell).
- A `/metrics` magát nem számolja. Minden kérésről egy JSON naplósor is készül (request id, teljes
  útvonal): ami nem lehet címke, az a naplóba megy.
- A teszt, amit a kiírás kér: `tests/test_metrics.py::test_two_unknown_paths_make_one_series_not_two`.

```text
$ make predict-example ; make predict-bad
$ curl -s http://127.0.0.1:5540/nincs-ilyen > /dev/null ; curl -s http://127.0.0.1:5540/ez-sincs > /dev/null
$ curl -s http://127.0.0.1:5540/metrics | grep -E '^(http_requests_total|model_contract|model_info|model_predictions)'
http_requests_total{method="POST",route="/predict",status="200"} 1.0
http_requests_total{method="POST",route="/predict",status="422"} 1.0
http_requests_total{method="GET",route="__unmatched__",status="404"} 2.0
model_predictions_total{outcome="no"} 1.0
model_contract_violations_total{check="age: less_than_or_equal_to"} 1.0
model_contract_violations_total{check="job: isin"} 1.0
model_info{gate_verdict="GO",model_version="md5-af1fec0d0080",store_version="none"} 1.0
```

## R7 – SLO és egy riasztás

**Az SLO** (`slo.yaml`): a `/predict` rendelkezésre állása, 30 napos ablakban, cél 99,5 %.

- SLI = jó / érvényes kérés. Érvényes: a `/predict` kérései, a 4xx-ek kivételével. Jó: érvényes
  és nem 5xx.
- **Egy 422 nem érvényes kérés:** a hívó olyan rekordot küldött, amit a szerződés tilt, ez se nem
  a mi sikerünk, se nem a hibánk (külön figyeli a `model_contract_violations_total`).
- **Error budget:** (1 − 0,995) × 30 nap × 24 óra × 60 perc = 0,005 × 43 200 perc =
  **216 perc** (3 óra 36 perc) havonta. A `tests/test_slo.py` ellenőrzi ezt a számítást.

**Prometheus a Compose-ban:** az `api` (a GO image) és a `prometheus` szolgáltatás a
`monitoring` profilban (`make monitoring-up`), így a sima `make up` a HW1–3 stack marad. A
Prometheus a Compose szolgáltatás nevén éri el a szolgáltatást (`api:8000`,
`prometheus/prometheus.yml`).

**A riasztás:** `ServiceDown` (`prometheus/rules/service.yml`): `up{job="bank-marketing-api"} == 0`
egy percig. Külön riasztás kell rá, mert az SLO arány nem látja a halott szolgáltatást: kérés
nélkül nincs hiba, a 0/0 nem sérti a célt. **Page, nem ticket:** amíg nem fut, egyetlen
hívólistát sem lehet pontozni, és a 216 perces havi keretet néhány óra észrevétlen kiesés
teljesen elviszi. A szabályt a `promtool` is teszteli kitalált adatokon (`make alerts-test`):
30 mp kiesés után még nem tüzel, 90 mp után igen.

```text
$ make alerts-check
  SUCCESS: 1 rule files found
 SUCCESS: /etc/prometheus/prometheus.yml is valid prometheus config file syntax
Checking /etc/prometheus/rules/service.yml
  SUCCESS: 1 rules found
$ make alerts-test
  SUCCESS

$ make alert-demo        # leállítja az api konténert, és figyeli a riasztást
--- 14:43:12 stopping the api container ---
  14:43:13  ServiceDown: inactive
  14:43:23  ServiceDown: inactive
  14:43:33  ServiceDown: pending
  14:43:43  ServiceDown: pending
  ...
  14:44:23  ServiceDown: pending
  14:44:34  ServiceDown: firing
--- the firing alert, from http://127.0.0.1:5560/api/v1/alerts ---
{
    "status": "success",
    "data": {
        "alerts": [
            {
                "labels": {
                    "alertname": "ServiceDown",
                    "instance": "api:8000",
                    "job": "bank-marketing-api",
                    "severity": "page"
                },
                "annotations": {
                    "description": "Prometheus cannot reach api:8000. Check `docker compose ps api` and its logs; on KServe, `make isvc-status`.",
                    "summary": "bank-marketing-api has not answered a scrape for a minute"
                },
                "state": "firing",
                "activeAt": "2026-12-13T13:43:28.953958624Z",
                "value": "0e+00"
            }
        ]
    }
}
--- 14:44:34 starting the api container again ---
```

## R8 – Drift riport és döntés (`src/mlops_project/drift.py`)

- **Módszer:** Evidently 0.7.21 (`ValueDrift`), **PSI** mind a 19 jellemzőre (számokra és
  kategóriákra ugyanaz, így egy küszöb mindenhol ugyanazt jelenti). **Küszöb: 0,2.** Ugyanakkora
  véletlen held-out minta a referenciához mérve legfeljebb 0,013–0,027-et ad (három mintán
  mértem), így a 0,2 messze a zaj felett van, és egy közepes elmozdulást is elkap. 500 sor alatt
  a verdikt `INSUFFICIENT` (nem „minden rendben", hanem „nem tudtuk megnézni").
- **Referencia:** `data/processed/train.csv`, a `data/bank_marketing.csv` DVC-verziójából (md5
  `43806afbb4c9ffcfe2adffe86f0292d7`): **30 891 sor**.
- **Aktuális ablak:** a predikciós napló (`predictions/predictions.jsonl`, az `api` konténer
  írja). A `make replay-batch` a held-out (teszt) sorokat küldte el a 37 000. sortól (37002 …
  41178): az adat időrendben van, így ezek a **legutolsó hónapok, 2010 márciusa–novembere**, és
  a modell nem tanult rajtuk: **1026 sor**.
- **Szűrés:** mindkét ablak átmegy ugyanazon a `PredictionInput` szerződésen, és amit az elutasít,
  az mindkettőből kimarad (itt 0 és 0 sor, mert a naplóba csak elfogadott kérés kerül, és a
  `prepare` már a `ModelInput`-tal szűrt).
- Az Evidently csak a `drift` függőségcsoportban van; a kiszolgáló image (`uv sync --no-dev`) nem
  telepíti.

```text
$ make replay-batch
sending 1026 held-out rows (data rows 37002..41178, the latest months; the model never trained on them) to http://127.0.0.1:5541/predict ...
statuses: {200: 1026}
$ curl -s http://127.0.0.1:5541/metrics | grep '^model_predictions_total'
model_predictions_total{outcome="yes"} 1025.0
model_predictions_total{outcome="no"} 1.0

$ make drift-report
reference: data/processed/train.csv  (dataset data/bank_marketing.csv md5 43806afbb4c9ffcfe2adffe86f0292d7)
           30891 rows used, 0 dropped by the contract
current:   predictions/predictions.jsonl  (2026-12-13T13:59:25+00:00 .. 2026-12-13T13:59:45+00:00, store versions ['baked'])
           1026 rows used, 0 dropped by the contract, predicted yes: 0.999
method: psi per feature, drifted if > 0.2
  feature               psi  drifted
  euribor3m          9.3561  YES
  nr_employed        8.7620  YES
  cons_conf_idx      8.7543  YES
  emp_var_rate       8.0203  YES
  cons_price_idx     4.0411  YES
  month              1.4722  YES
  previous           0.7106  YES
  poutcome           0.7101  YES
  job                0.5347  YES
  age                0.5053  YES
  pdays              0.4853  YES
  default            0.4700  YES
  contact            0.2849  YES
  education          0.1251  -
  campaign           0.1098  -
  marital            0.0257  -
  day_of_week        0.0117  -
  loan               0.0016  -
  housing            0.0002  -
verdict: DRIFT - 13 of 19 features (68%) above 0.2
labels (historical data only): 1026 rows, actual yes 0.4717, predicted yes 0.999, ROC-AUC 0.6908 (test split overall: see metrics/metrics.json)
written: reports/drift.json and reports/drift.html
```

A teljes eredmény: `reports/drift.json`.

**A döntés: címkéket gyűjtök, és csak utána tanítok újra.** A gazdasági mutatók (euribor,
foglalkoztatottság, fogyasztói bizalom) óriásit mozdultak, és a modell erre úgy reagál, hogy
1026 ügyfélből 1025-re „yes"-t mond, vagyis a hívólista rangsora használhatatlan; ezt címkék
nélkül is látom a `model_predictions_total` számlálón, ezért a „nem csinálok semmit" nem opció.
A rollback nem segít: a v1 és a v2 ugyanazon az adaton, szinte ugyanazzal a beállítással tanult,
ugyanígy viselkedik. Vakon újratanítani sem érdemes: a modell a 2010-es sorokból is látott
(véletlen felosztás), mégis ilyen, tehát ugyanazon az adaton újra tanítva ugyanez lenne; előbb
kellenek az új időszak eredményei, és azokkal egy időrendet tisztelő (például az utolsó hónapokra
súlyozott) tanítás. **Élesben a pontosságot ebben az ablakban nem tudnám mérni**, mert az, hogy
az ügyfél végül betétet köt-e, csak hetekkel a hívás után derül ki; itt kivételesen meg tudtam
mérni, mert ez történelmi adat: a ROC-AUC 0,69 a teljes tesztkészleten mért 0,80 helyett, a
valódi „yes" arány 47 %, a modell 99,9 %-ot mond.

---

# R9 – Runbook: kiadás és visszavonás

Egy kollégának, aki nélkülem adna ki vagy vonna vissza egy modellt. Előfeltétel: a `bank-mlops`
klaszter fut (`docker start bank-mlops-control-plane`, vagy elsőre `make kind-up` és `make
kserve-install`), és a Compose stack áll (`make down`), mert a kettő nem fér el egy 16 GB-os gépen.

**Új verzió publikálása** (a gate dönt, NO-GO-t nem enged be):

```bash
make repro                                     # a params.yaml szerint, a végén GO kell
make model-publish VERSION=v4                  # vagy: make model-publish-variant VERSION=v4 C=0.5
make smoke-local VERSION=v4                    # PASS kell, különben nem megy tovább
```

**Canaryként telepíteni:** a `release.yaml`-ban `candidate: v4`, `replaces:` az éppen kiszolgáló
verzió, a `k8s/inferenceservice-canary.yaml`-ban `pvc://bank-marketing-models/v4`. Ha a kód is
változott, előbb `make image` és `kind load docker-image bank-marketing-api:local --name
bank-mlops` (új modellhez nem kell új image). Utána:

```bash
make isvc-canary                               # az új revízió 0 %-on
make canary-shift                              # smoke test a saját címén; csak PASS után kap canary.percent-et
make split-measure                             # ki válaszolt 400 kérésre
```

**Előléptetni** (ha a `release.yaml` `promote.when` feltételei teljesültek):

```bash
make promote-canary                            # az új revízió 100 %
```

és a `k8s/inferenceservice.yaml`-t is át kell írni az új verzióra, hogy a repo és a klaszter
ugyanazt írja le.

**Visszavonni:**

```bash
make rollback                                  # canaryTrafficPercent: 0
```

Ez nálam **0,7 másodperc** volt a patch-től addig, amíg a klaszter a régi revíziót újra 100 %-on
jelentette. **Ellenőrzés:** `make split-measure` (minden válasz a régi verziótól jön, nálam
400/400 v1), `make isvc-health` (`store_version` a régi verzió), `make isvc-status` (a régi
revízió 100 %). Ha egy előléptetett verziót kell visszavonni, a `kubectl apply -f
k8s/inferenceservice.yaml` a v1-gyel egy új revíziót indít (ez lassabb, egy pod indulása).
Utána: a canary manifest még mindig az új verziót írja le, és amit a canary addig válaszolt,
az nem vonható vissza (R5, 5. pont).

---

## Amit útközben megoldottam

- **Az Istio chartok 403-at adtak** a KServe telepítésénél: az Istio elköltözik a Google
  Cloudról, a `make kserve-install` az új címről (`blob.istio.io`) tölti őket (R5).
- **A `dvc.lock` elavult az R1 után:** a `PredictionInput` a `schemas.py`-ba került, amitől a
  `validate` és a `prepare` szakasz függ. A `dvc status` szólt; egy `make repro` (a kimenetek
  nem változtak, csak a lock két md5-je) és commit.
- **A `.dockerignore` először `.dockerignore.txt` néven került a repóba,** és a Docker nem
  használta. Átneveztem.
- **A metrikák külön registryben:** a tesztek és a folyamaton belüli smoke test egy folyamatban
  több appot is létrehoznak, a Prometheus kliens globális registrye a második készletet már
  elutasítaná, ezért minden app saját registryt kap.


