# HW1 – Adatverziózás és kísérletkövetés

Ebben a fájlban vannak a bizonyítékok az R3–R9 követelményekhez (parancsok, kimenetek, valódi
értékek a projektemből), a végén pedig egy bekezdés a legnehezebb hibáról. Ahol még `TODO` áll,
azt a megfelelő lépés után töltöm ki.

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

**Friss klón + `dvc pull`:** TODO (9. lépés: parancsok és kimenet)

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

TODO (6. lépés): a `dvc repro` kétszer egymás után (másodszorra semmi nem fut), és egy
paraméter átírása után csak az érintett szakaszok futnak.

## R7 – MLflow futások és a registry

TODO (7–8. lépés): legalább 4 futás táblázatban, melyik a legjobb és miért, a regisztrált
verzió és a `run_id`.

## R8 – Az adatverzió a futáson

TODO (8. lépés): a `make runs-for-data` kimenete.

## R9 – A nyomkövetési lánc

TODO (8. lépés), valódi értékekkel:

```text
alias -> model version -> run id -> params + metrics -> git commit -> data md5 -> remote URI
```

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
