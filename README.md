# Bank Marketing – ki köt le betétet?

Féléves projekt a **Mesterséges intelligencia rendszerek életciklusa** (BMEVIHIBXAV054) tárgyhoz.

**Mit jósol:** egy portugál bank telefonos kampányaiból (UCI Bank Marketing, 2008–2010) azt, hogy
egy ügyfél a hívás után lekötött-e betétet (`y` = `yes`/`no`, bináris osztályozás). A cél egy
hívólista sorrendje, ezért a fő metrika a ROC-AUC. A hívás hosszát (`duration`) kidobom, mert csak
a hívás után derül ki (szivárgás). Részletek: [`docs/proposal.md`](docs/proposal.md),
[`docs/DATA_DICTIONARY.md`](docs/DATA_DICTIONARY.md), a HW1 bizonyítékai: [`docs/hw1.md`](docs/hw1.md),
a HW2-é (adatszerződés és értékelési kapu): [`docs/hw2.md`](docs/hw2.md),
a HW3-é (Prefect-orkesztráció): [`docs/hw3.md`](docs/hw3.md).

## Mi fut benne

| Rész | Mire jó |
| --- | --- |
| Docker Compose: Postgres + Silo + MLflow | kísérletkövetés és modellregiszter; a Silo az objektumtár az MLflow-nak és a DVC-nek |
| DVC | az adat verziózása (a Gitben csak a mutató van), és a pipeline: `validate → prepare → train → evaluate → gate` |
| Pandera | két adatszerződés: a beérkező fájlra (`validate`) és arra, amit a modell láthat (`prepare`) |
| A gate | az `acceptance` blokk alapján GO / NO-GO; a `register` és a `promote` csak GO mellett fut |
| Prefect | a pipeline flow-ként, újrapróbálással, ütemezéssel és futási rekorddal (`reports/flow_runs.log`) |
| `params.yaml` | minden, ami a modell eredményét befolyásolja (oszlopok, felosztás, `C`, `class_weight`) |
| `.env` | csak bekötés: jelszavak, portok, címek (nincs a Gitben) |

## Az adat

A Gitben csak a DVC-mutató van (`data/bank_marketing.csv.dvc`), maga a CSV a Silóban:

| | |
| --- | --- |
| md5 | `43806afbb4c9ffcfe2adffe86f0292d7` |
| size | 4 912 041 bájt |
| sorok × oszlopok | 41 188 × 21 (20 bemenet + a `y` cél) |

Az 1. verzió (az első 30 000 sor) a `d810dd6` commitban van, md5 `4da2254915c406898838ebb74cf8a2c4`.

## Portok

A laborok 55xx-es portjait használom, úgyhogy **egyszerre csak egy stack futhat**: indítás előtt
állítsd le a laborét.

| Szolgáltatás | Cím a gépen |
| --- | --- |
| MLflow felület | <http://127.0.0.1:5500> |
| Silo S3 API | `http://127.0.0.1:5510` |
| Silo konzol | <http://127.0.0.1:5511> (belépés: `S3_ACCESS_KEY` / `S3_SECRET_KEY` a `.env`-ből) |
| Postgres | `127.0.0.1:5532` |
| Prefect UI | <http://127.0.0.1:5520> |

## Futtatás

Kell hozzá: Docker (Compose-zal), `uv`, `git`, `make`.

```bash
git clone https://github.com/tamas722/bank-marketing-mlops.git
cd bank-marketing-mlops
cp .env.example .env        # és írd át a két change-me jelszót
uv sync --all-groups        # a pontos csomagverziók az uv.lock-ból
make up                     # Postgres + Silo + MLflow + Prefect, megvárja, amíg egészségesek
make dvc-pull               # letölti az adatot (és a pipeline kimeneteit) a Silóból
                            # (friss gépen, üres Silóval: make data — letölti az UCI-ról)
make repro                  # lefuttatja a pipeline elavult szakaszait, a végén GO kell
make metrics                # a metrikák (metrics/metrics.json)
uv run pytest -q            # a tesztek (az élő teszt Docker nélkül kimarad)
```

**Friss gépen az első alkalommal** a Silo még üres, ott a `make dvc-pull` nem talál semmit. Ilyenkor
az eredeti UCI fájlból kell előállítani az adatot, és feltölteni:

```bash
uv run python scripts/convert_source.py path/to/bank-additional-full.csv
make dvc-push
```

### Hasznos parancsok

| Parancs | Mit csinál |
| --- | --- |
| `make up` / `make down` / `make down-v` | szolgáltatások indítása / leállítása / leállítás és a kötetek törlése |
| `make dvc-status` | eltér-e a munkakönyvtár, a cache és a remote |
| `make verify-data` | a lemezen lévő adat md5-je egyezik-e a mutatóval |
| `make dag` | a pipeline gráfja |
| `make runs-for-data` | az MLflow-futások, amelyek a mostani adatverzión tanultak |
| `make register` / `make promote` | az utolsó futás modelljének regisztrálása / a `staging` alias ráállítása |
| `make trace` | a lánc: alias → verzió → futás → git commit → adat md5 → Silo-cím |
| `make validate` / `make slices` / `make gate` | az adatszerződés / a szelettábla / a kapu döntése |
| `make baseline-sync` | a `metrics/baseline.json` frissítése a `staging` aliasú modellből (utána commitold) |
| `make data-gate-fail` | bemutató: lehetetlen adat → a `dvc repro` megáll a `validate`-nél |
| `make model-gate-fail` | bemutató: rossz modell → a `dvc repro` megáll a `gate`-nél, a `register` megtagadja |
| `make gate-no-baseline` | bemutató: baseline nélkül a regresszió-ellenőrzés `skipped`, nem pass |
| `make data` | friss gépen: az adat letöltése az UCI-ról, ellenőrzése és feltöltése a Silóba |
| `make flow` / `make flow-scheduled` | kézi flow-futás / pontosan az, amit az ütemezés futtat |
| `make serve` | a deployment cron-ütemezéssel és a folyamat, ami végrehajtja (`CRON="..."`) |
| `make history` / `make flow-log` | a Prefect futásai, újrapróbálásai, deploymentjei / a futási rekordok |
| `make flow-fail-demo` / `make flow-gate-demo` / `make retry-demo` | a HW3 bemutatói (lásd `docs/hw3.md`) |
| `make serve-api` / `make predict-example` / `make predict-bad` | HW4: a szolgáltatás a gépen (5540) / egy jó és egy rossz kérés |
| `make image` / `make run-image` / `make image-refusal-demo` | a kiszolgáló image (csak GO-ra épül) / futtatása (5542) / a visszautasítás bemutatója |
| `make model-publish VERSION=v1` / `make model-publish-variant VERSION=v2 C=0.5` / `make store-list` | a modelltár (csak GO-t enged be, `FORCE=1` a rossz modellhez) |
| `make release-check` / `make smoke-local VERSION=v1` / `make smoke URL=...` | a rollout-terv / a smoke test folyamaton belül / egy végpont ellen |
| `make kind-up` / `make kserve-install` / `make isvc-deploy` / `make isvc-canary` / `make canary-shift` / `make split-measure` / `make rollback` | a canary és a rollback a kind + KServe klaszteren (lásd `docs/hw4.md`, R9) |
| `make monitoring-up` / `make alerts-test` / `make alert-demo` | a szolgáltatás és a Prometheus a Compose-ban / a riasztás tesztje / kiváltása |
| `make replay-batch` / `make drift-report` | a legutolsó held-out sorok a szolgáltatáson át / az Evidently drift riport |

Egy hiperparaméter kipróbálása: írd át a `params.yaml`-ban (például `train.C`), és `make repro`.
A DVC csak az érintett szakaszokat futtatja újra, és minden tanítás egy új MLflow-futás lesz.
