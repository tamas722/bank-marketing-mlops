# HW1 – Adatverziózás és kísérletkövetés

Ebben a fájlban vannak a bizonyítékok az R3–R9 követelményekhez (parancsok, kimenetek, valódi
értékek a projektemből), a végén pedig egy bekezdés a legnehezebb hibáról. A futtatás leírása és a
portok a [README](../README.md)-ben vannak.

## R3 – Az adat DVC alatt

- `dvc init` a repó gyökerében, a `.dvc/config` commitolva.
- Az adatot a `dvc add data/bank_marketing.csv` követi. A Gitben csak a mutató van
  (`data/bank_marketing.csv.dvc`), maga a CSV a `data/.gitignore`-ban szerepel.
- A jelenlegi mutató (2. verzió):

```yaml
outs:
- md5: 43806afbb4c9ffcfe2adffe86f0292d7
  size: 4912041
  hash: md5
  path: bank_marketing.csv
```

Ez 41 188 sor és 21 oszlop (20 bemenet + a `y` cél).

## R4 – A Silo mint DVC remote

A `.dvc/config` (nincs benne kulcs, a Makefile minden DVC-hívásnál a `.env`-ből adja át):

```ini
[core]
    autostage = true
    analytics = false
    remote = storage
['remote "storage"']
    url = s3://dvc-storage/dvcstore
    endpointurl = http://127.0.0.1:5510
```

A `dvc push` után a Silo konzolon (`dvc-storage` bucket) mindkét verzió ott van az md5-je
szerinti helyen:

- 1. verzió: `dvcstore/files/md5/4d/a2254915c406898838ebb74cf8a2c4`
- 2. verzió: `dvcstore/files/md5/43/806afbb4c9ffcfe2adffe86f0292d7`

**Friss klón + `dvc pull`:** a GitHubról klónoztam egy új mappába. A klónban nincs CSV, csak a
mutató; a `dvc pull` letölti a Silóból, és az md5 ugyanaz, mint az eredeti mappában. A végén a
`dvc repro` is azt mondja, hogy minden naprakész, tehát a pipeline kimenetei is hiánytalanul
visszajöttek.

```text
$ cd /tmp
$ git clone https://github.com/tamas722/bank-marketing-mlops.git fresh-clone
$ cd fresh-clone
$ ls data
bank_marketing.csv.dvc  processed/  README.md
$ cp <az eredeti mappa>/.env .        # a .env nincs a Gitben, kézzel kell
$ uv sync --all-groups -q
$ make dvc-pull
A       data/bank_marketing.csv
A       data/processed/test.csv
A       data/processed/train.csv
A       models/model.pkl
4 files fetched and 4 files added
$ md5sum data/bank_marketing.csv
43806afbb4c9ffcfe2adffe86f0292d7  data/bank_marketing.csv
$ make repro
'data/bank_marketing.csv.dvc' didn't change, skipping
Stage 'prepare' didn't change, skipping
Stage 'train' didn't change, skipping
Stage 'evaluate' didn't change, skipping
Data and pipelines are up to date.
```

## R5 – Két adatverzió

Az adat időrendben van (2008 május – 2010 november), ezt használtam ki. Úgy csináltam, mintha
a bank kétszer küldött volna exportot:

| Verzió | Commit | Mi van benne | Sorok | md5 |
| --- | --- | --- | --- | --- |
| 1 | `d810dd6` | az első 30 000 hívás (a „bank első exportja”) | 30 000 | `4da2254915c406898838ebb74cf8a2c4` |
| 2 | `735e23b` | a teljes fájl, megjöttek a későbbi hónapok | 41 188 | `43806afbb4c9ffcfe2adffe86f0292d7` |

Mindkettőt a `scripts/convert_source.py` készíti az eredeti UCI fájlból (az 1. verziót a
`--first-rows 30000` opcióval), így bárki újra elő tudja állítani.

Váltás a két verzió között:

```text
$ git checkout d810dd6 -- data/bank_marketing.csv.dvc
$ uv run dvc checkout
M       data/bank_marketing.csv
$ wc -l data/bank_marketing.csv
30001 data/bank_marketing.csv
$ md5sum data/bank_marketing.csv
4da2254915c406898838ebb74cf8a2c4  data/bank_marketing.csv

$ git checkout HEAD -- data/bank_marketing.csv.dvc
$ uv run dvc checkout
M       data/bank_marketing.csv
$ wc -l data/bank_marketing.csv
41189 data/bank_marketing.csv
$ md5sum data/bank_marketing.csv
43806afbb4c9ffcfe2adffe86f0292d7  data/bank_marketing.csv
```

(A `wc -l` a fejléc miatt eggyel többet mutat.)

## R6 – A pipeline (`dvc.yaml`)

Három szakasz: `prepare` (tisztítás, a `duration` kidobása, rétegzett felosztás) → `train`
(tanítás és MLflow-futás) → `evaluate` (metrikák a teszthalmazon). Mindegyik `cmd` kézzel is
futtatható (`uv run python src/main.py prepare|train|evaluate`). A forrásfájlok a `deps` között
vannak, a hiperparaméterek a `params.yaml`-ban, a `metrics/metrics.json` `cache: false`, és a
`dvc.lock` commitolva van.

A `dvc repro` második futtatása semmit nem futtat újra:

```text
$ make repro      # másodszor
'data/bank_marketing.csv.dvc' didn't change, skipping
Stage 'prepare' didn't change, skipping
Stage 'train' didn't change, skipping
Stage 'evaluate' didn't change, skipping
Data and pipelines are up to date.
```

A `train.C` átírása után (1.0 → 0.1) csak az érintett szakaszok futnak. A `prepare` kimarad, mert
a `C` nem az ő paramétere; a `train` a `C` miatt fut, az `evaluate` pedig azért, mert a
`model.pkl` (az ő bemenete) megváltozott:

```text
$ sed -i -E 's/^  C: [0-9.]+ /  C: 0.1 /' params.yaml
$ make repro
'data/bank_marketing.csv.dvc' didn't change, skipping
Stage 'prepare' didn't change, skipping
Running stage 'train':
> uv run python src/main.py train
...
Running stage 'evaluate':
> uv run python src/main.py evaluate
```

A gráf (`make dag`): `data/bank_marketing.csv.dvc → prepare → train → evaluate`, a `prepare`-ből
a `test.csv` közvetlenül az `evaluate`-be is megy.

## R7 – MLflow futások és a registry

Minden futás a `bank-marketing` kísérletbe kerül a Dockerben futó MLflow-szerveren, paraméterekkel,
metrikákkal, a modellel (`mlflow.sklearn.log_model`) és `git_commit`, `git_dirty`, `dvc_md5`,
`dvc_url` tagekkel. Két hiperparamétert hasonlítottam össze: a `C`-t (regularizáció) és a
`class_weight`-et. Mindegyik a 2. adatverzión tanult, ugyanazzal a felosztással (seed 42):

| C | class_weight | ROC-AUC | F1 | Precision | Recall | run_id |
| --- | --- | --- | --- | --- | --- | --- |
| **1.0** | **balanced** | **0.8047** | **0.4673** | 0.3667 | **0.6440** | `bc7422ac…` |
| 0.1 | balanced | 0.8044 | 0.4673 | 0.3659 | 0.6466 | `2fdf5e3f…` |
| 0.01 | balanced | 0.8034 | 0.4562 | 0.3519 | 0.6483 | `4a4a4d9d…` |
| 10.0 | balanced | 0.8047 | 0.4683 | 0.3680 | 0.6440 | `996a5596…` |
| 1.0 | none | 0.8052 | 0.3327 | 0.7008 | 0.2181 | `6a910825…` |
| 0.1 | none | 0.8051 | 0.3401 | 0.7227 | 0.2224 | `0ecb8233…` |

**Melyik a legjobb és miért:** a fő metrika a ROC-AUC, de ebben a hat futás gyakorlatilag
egyforma (0,8034–0,8052), a különbség ezredrészekben van, ami egy másik seed mellett meg is
fordulhatna. A `C` szinte semmit nem számít: 30 ezer sornál és ennyi oszlopnál a modell nem
tanul túl, csak a nagyon erős regularizáció (`C = 0,01`) ront egy kicsit. A `class_weight` viszont
sokat számít, csak nem a ROC-AUC-ban: `none` mellett 0,5-ös küszöbnél a `yes` ügyfeleknek csak
kb. 22%-át találja meg a modell, `balanced` mellett 64%-át (az accuracy közben 0,90-re nő, de ez
csak annyit jelent, hogy többször mond `no`-t). Egy hívólistánál egy kimaradt `yes` egy elveszett
ügyfél, ezért a **`C = 1.0`, `class_weight = balanced`** beállítást választottam: a ROC-AUC
ugyanaz, a recall sokkal jobb, és a `C`-ben nincs okom eltérni az alapértéktől.

**A regisztrált modell:** `bank-marketing-classifier`, **1. verzió**, alias **`staging`**. A
verzió `run_id`-je ki van töltve: `bc7422ac8c514da8bea75381b401c29c` (a `logreg-C1-balanced`
futás, a `runs:/<run_id>/model` címről regisztrálva). A verzión tagként ott van a ROC-AUC, az F1,
és hogy ki és mikor léptette elő.

```text
$ make register
Created version '1' of model 'bank-marketing-classifier'.
Registered bank-marketing-classifier version 1 (run_id bc7422ac8c514da8bea75381b401c29c)
$ make promote
bank-marketing-classifier version 1 -> alias 'staging'
```

(A regisztrációnál az MLflow 3 kiírja, hogy a futás alatt nincs `model` nevű fájl, és a
`models:/m-…` címről regisztrál. Ez azért van, mert az MLflow 3 a naplózott modellt külön
objektumként (LoggedModel) tárolja; a verzió `run_id`-je így is kitöltődik.)

## R8 – Az adatverzió a futáson

Minden tanító futáson ott van a `dvc_md5` tag (az adat md5-je a mutatóból) és a `dvc_url` (a
pontos Silo-cím). A `train` ráadásul ellenőrzi, hogy a lemezen lévő CSV md5-je egyezik-e a
mutatóval, és ha nem (elfelejtett `dvc add`), nem indít futást, hogy ne kerüljön hamis md5 a
futásra.

A `runs-for-data` parancs (`uv run python src/main.py runs-for-data [--md5 <md5>]`, vagy
`make runs-for-data` a mostani adatverzióra) kilistázza az adott adaton tanult futásokat:

```text
$ make runs-for-data
Runs with tags.dvc_md5 = '43806afbb4c9ffcfe2adffe86f0292d7'
                          run_id   tags.mlflow.runName params.C params.class_weight  metrics.roc_auc  metrics.f1 tags.git_commit
bc7422ac8c514da8bea75381b401c29c    logreg-C1-balanced      1.0            balanced           0.8047      0.4673         c98aeaa
0ecb8233d529496f8f1536c044be13fc      logreg-C0.1-none      0.1                none           0.8051      0.3401         c98aeaa
6a910825b536442da3fd512652c36a43        logreg-C1-none      1.0                none           0.8052      0.3327         c98aeaa
996a5596c5674e47baa07d59744ffdc5   logreg-C10-balanced     10.0            balanced           0.8047      0.4683         c98aeaa
4a4a4d9d26c64b54a5ea44f1b63fec54 logreg-C0.01-balanced     0.01            balanced           0.8034      0.4562         c98aeaa
2fdf5e3f6aea4c7bba60b04f9c9f3c82  logreg-C0.1-balanced      0.1            balanced           0.8044      0.4673         c98aeaa
8d9e8f9e0b2e4bfb979e261bfccfaf51    logreg-C1-balanced      1.0            balanced           0.8047      0.4673         b5e98cd
14093e0718424980aa9cd4e5a4f33f7b    logreg-C1-balanced      1.0            balanced           0.8047      0.4673         c1d8e40
  8 run(s)
```

(Az utolsó futás a `dvc.yaml` előtti kézi próba volt, a többit a `dvc repro` indította. A 7c és a
`C`/`class_weight` összehasonlító futások ugyanazon a commiton futottak; a `params.yaml`
eltérését a futáson a `git_dirty` tag jelzi, és a paraméterek is fel vannak írva.)

## R9 – A nyomkövetési lánc

```text
alias -> model version -> run id -> params + metrics -> git commit -> data md5 -> remote URI
```

A `make trace` kimenete, a regisztrált modellemre:

```text
alias       : models:/bank-marketing-classifier@staging
version     : 1
run id      : bc7422ac8c514da8bea75381b401c29c  (logreg-C1-balanced)
params      : {"C": "1.0", "class_weight": "balanced", "drop_columns": "duration", "max_iter": "1000", "model": "LogisticRegression", "n_rows_train": "30891", "random_seed": "42", "test_size": "0.25"}
metrics     : {"accuracy": 0.8346, "f1": 0.4673, "precision": 0.3667, "recall": 0.644, "roc_auc": 0.8047}
git commit  : c98aeaa
data md5    : 43806afbb4c9ffcfe2adffe86f0292d7
remote URI  : s3://dvc-storage/dvcstore/files/md5/43/806afbb4c9ffcfe2adffe86f0292d7
```

Hogyan lehet minden nyilat kézzel is követni:

1. **alias → verzió:** MLflow felület → Models → `bank-marketing-classifier` → a `staging` alias
   az 1. verzión áll.
2. **verzió → run id:** a verzió oldalán a *Source run* link, vagyis a `run_id`
   `bc7422ac8c514da8bea75381b401c29c`.
3. **run id → paraméterek és metrikák:** a futás oldalán a Parameters és a Metrics fül (a fenti
   értékek).
4. **futás → git commit:** a futás `git_commit` tagje `c98aeaa`, a `git_dirty` tagje `False`.
   `git checkout c98aeaa` pontosan azt a kódot és `params.yaml`-t adja vissza, ami tanított.
5. **futás → adat md5:** a futás `dvc_md5` tagje `43806afb…`. Ugyanez áll a `c98aeaa` commit
   `data/bank_marketing.csv.dvc` mutatójában.
6. **md5 → Silo:** a `dvc_url` tag, vagyis a Silo konzolon `dvc-storage` →
   `dvcstore/files/md5/43/806afbb4c9ffcfe2adffe86f0292d7`. A `git checkout c98aeaa` után a
   `dvc pull` (vagy `dvc checkout`) pontosan ezt a fájlt teszi vissza a lemezre.

## A legnehezebb hiba

Az első `make up` után a Postgres és a Silo rendben elindult, de az MLflow konténer folyamatosan
újraindult (`Restarting (1)` a `docker compose ps` kimenetében). A `docker compose logs mlflow`
legalján ez állt: `ModuleNotFoundError: No module named 'psycopg'`, fölötte pedig a SQLAlchemy
Postgres-dialektusa. Kiderült, hogy a `mlflow.Dockerfile` a régebbi `psycopg2` drivert telepíti,
a backend címe viszont csak `postgresql://...` volt, driver nélkül. Ilyenkor a SQLAlchemy maga
választ drivert, és a 2.1-es verzió már az újabb `psycopg`-ot (v3) választja. Az MLflow
`==3.13.0`-ra van rögzítve, a SQLAlchemy viszont nem, így az építéskor a 2.1 jött le: ugyanaz a
Dockerfile egy korábbi napon még működött volna. A javítás az volt, hogy a címben megneveztem a
drivert: `postgresql+psycopg2://...`. Ez szerintem jobb, mint a SQLAlchemy verzióját rögzíteni,
mert azt írja le, amit akarok, és nem egy alapértékre támaszkodik.
