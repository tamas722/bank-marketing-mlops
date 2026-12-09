# HW3 – Orkesztráció

A pipeline most egy Prefect-flow-ból fut. Elindulhat kézzel vagy ütemezve, minden futásáról
rekord készül (a sikertelenekről is), és a Prefect-szerveren visszanézhető, melyik task futott,
hányszor próbálkozott, és mit írt a naplóba.

```text
training_flow:  check_params -> [pull_data] -> run_pipeline -> read_params_used -> [push_data] -> [register_model] -> record_run
                                                    |
                                       dvc repro: validate -> prepare -> train -> evaluate -> gate
```

A szögletes zárójeles taskok a flow paramétereitől függenek (lásd R3).

## Futtatás egy friss klónban

```bash
uv sync --locked --all-groups
uv run --frozen pytest -q                 # Docker nélkül is zöld
cp .env.example .env                      # a két change-me jelszót bármire át lehet írni
docker compose up -d --wait               # Postgres, Silo, MLflow, Prefect
make data                                 # lásd lent
make flow                                 # egy kézi futás; a végén: verdict GO
```

**Az adat egy friss gépen.** A Silo a saját gépeden fut, ezért egy friss klónnál üres, és a
`dvc pull`-nak nincs honnan húznia. Az adat viszont nyilvános: a `make data` letölti az UCI
archívumát (`scripts/fetch_data.py`), sha256-tal ellenőrzi, hogy pontosan az a forrásfájl-e,
amiből a projekt készült, átalakítja, és feltölti a Silóba. Az eredmény md5-je megegyezik a
commitolt DVC-mutatóéval (`43806afb…`), ezért a DVC a követett verziónak tekinti. Ha nincs
internet, de megvan az archívum: `make data ZIP=/út/a/bankmarketing.zip`. Jelszó vagy saját
hozzáférés nem kell hozzá.

Portok: Prefect UI <http://127.0.0.1:5520>, MLflow <http://127.0.0.1:5500>, Silo konzol
<http://127.0.0.1:5511>. A laborok 55xx-es portjait használom, ezért egyszerre csak egy stack
futhat.

## R1 – A flow és a Prefect-szerver

- A flow: `src/mlops_project/flows.py` (`training_flow`, `scheduled_flow`), a taskok:
  `src/mlops_project/tasks.py`. A taskok a munkát egyszerű függvényekre bízzák, a `@task` csak a
  nevet, a naplót és az újrapróbálást adja hozzá.
- **A Prefect-szerver** a `compose.yaml`-ban: `prefecthq/prefect:3.8.2-python3.12`, a kliens
  ugyanerre van rögzítve (`prefect==3.8.2` a `pyproject.toml`-ban).
- **Az állapota tartós:** egy második adatbázisban (`prefectdb`) van ugyanabban a Postgres-
  konténerben, named volume-on. Az adatbázist egy egyszer lefutó job hozza létre
  (`postgres-create-prefect-db`), ha még nincs. Nem initdb-szkriptet használok, mert az csak egy
  vadonatúj köteten fut le, és az én kötetemen már ott van a HW1–HW2 MLflow-története.
- `PREFECT_API_URL=http://127.0.0.1:5520/api` a `.env.example`-ben. Ha ez nincs beállítva, a
  Prefect minden futáshoz egy ideiglenes szervert indít, és a történet elveszik; ezért a parancsaim
  meg is tagadják a futást, ha a szerver nem érhető el.

**Miért egy task a `dvc repro`, és nem öt?** A DVC már tudja, melyik szakasz elavult, milyen
sorrendben kell futni és mit lehet kihagyni. Ha öt Prefect-task hívná egyenként a
`dvc repro -s <szakasz>`-t, két ütemező döntene ugyanarról a gráfról, és a kevesebbet tudó
(a Prefect) dönthetné el, mi fusson. Így a feladatmegosztás tiszta: **a DVC dönti el, mi
elavult, a Prefect azt, mi történik, mikor, hányszor és mi van, ha elbukik.** Az ára, hogy a
Prefect a DVC-szakaszokat nem külön taskként látja; ezért a `run_pipeline` minden DVC-sort
bemásol a naplójába, és a futás rekordjába is beírja, melyik szakasz futott, melyik maradt ki és
hol bukott el.

**Az első futás** (`make flow`, `delicate-cuttlefish`) a kódváltozás után: a `pipeline.py`
megváltozott (bekerült a `prefect_flow_run` tag), ezért a DVC a `prepare`, `train`, `evaluate` és
`gate` szakaszt futtatta újra, a `validate`-et kihagyta (az nem függ a `pipeline.py`-tól). GO lett,
és a kimenetét (`dvc.lock`, `models/mlflow_run_id.json`) commitoltam. A futás előtt commitoltam a
kódot, hogy az MLflow-futás `git_commit` tagje egy létező commitra mutasson, és `git_dirty = False`
legyen.

## R2 – Újrapróbálási szabályok

**Az elv:** egy task csak akkor próbálkozzon újra, ha ugyanaz a hívás pár másodperccel később
sikerülhet, és ha biztonságos megismételni. Ez nálam a hálózati hívásokra igaz. A többi task
helyi és determinisztikus: ha egyszer elbukott, újra el fog, és az újrapróbálás csak késlelteti a
hibaüzenetet.

| Task | Újrapróbál? | Miért |
| --- | --- | --- |
| `check_params` | nem | A helyi Git-et kérdezi; egy újrapróbálás ugyanazt a választ adná. |
| `pull_data` | **igen, 3×, exponenciális backoff (2, 4, 8 s) + jitter (±50%)** | Hálózati hívás a Silóhoz: egy újrainduló tároló vagy megszakadt kapcsolat pár másodperc múlva rendben van. Idempotens: a fájl neve az md5-je, kétszer letöltve ugyanaz a tartalom. |
| `run_pipeline` (`dvc repro`) | nem | Ha a `validate` elutasította az adatot, újra elutasítja; ha a gate NO-GO-t mondott, újra azt mondja. Ráadásul egy újrapróbálás újra tanítana, és egy újabb MLflow-futást hozna létre. |
| `read_params_used` | nem | Helyi fájl (`dvc.lock`) olvasása. |
| `push_data` | **igen, 3×, ugyanígy backoff + jitter** | Hálózati hívás; idempotens, mert a DVC nem tölti fel újra, ami már fent van. |
| `register_model` | **igen, 2×, exponenciális backoff** | Hálózati hívás az MLflow-hoz. **Nem idempotens**, lásd lent. |
| `record_run` | nem | Helyi fájlhoz fűz egy sort. Nem bukik el átmenetileg, és nem is idempotens: egy újrapróbálás két sort írhatna. |

A jitter azért kell, hogy ha több task (vagy több gép) egyszerre bukik el egy leálló szolgáltatás
miatt, ne pontosan egyszerre próbálkozzanak újra, és ne terheljék le újra ugyanabban a pillanatban.

**A nem idempotens művelet: a modell regisztrálása.** Minden hívás új modellverziót hoz létre. Az
újrapróbálás tipikus esete itt veszélyes: az MLflow létrehozza a verziót, de a válasz elveszik
(időtúllépés), a task hibát lát, és egy vak újrapróbálás egy második, azonos verziót
regisztrálna. Ezért a `register_model` regisztrálás előtt megnézi, van-e már verzió ebből a
`run_id`-ből, és ha van, azt adja vissza (`existing_version_for_run`, teszt is van rá). Így egy
újrapróbálás nem duplikál. Ami megmarad: ha két futás pontosan ugyanabban a pillanatban
regisztrálná ugyanazt a futást, mindkettő „nincs még” választ kaphat. Ez nálam nem fordul elő,
mert egyszerre egy flow fut, és az MLflow registry nem ad idempotencia-kulcsot, amivel ezt teljesen
ki lehetne zárni.

A `record_run` is nem idempotens (hozzáfűz), ezért nem is próbálkozik újra.

**Két réteg újrapróbál, nem egy.** Ezt a saját gépemen vettem észre (R7): a DVC alatt futó S3-kliens
(botocore) magától is újrapróbálja a visszautasított kapcsolatot, egy leállított Silónál kb. 14
másodpercig. Egy rövid kiesést tehát már ez elnyel, és a Prefect nem is látja. Ez élesben jó így: a
rövid kieséseket a kliens kezeli, a hosszabbakat (amikor egy teljes `dvc push` bukik el) a Prefect
task-szintű újrapróbálása, és csak ez utóbbi látszik a futás történetében. A tanulság: az
újrapróbálási szabályt a teljes hívási láncra kell végiggondolni, nem csak a saját kódomra.

## R3 – Paraméterek commitban

- A hiperparaméterek a `params.yaml`-ban vannak (`train.C`, `train.class_weight`,
  `train.max_iter`). A Git-történetben több commit is változtatja őket (például a HW1-es
  összehasonlítás és ennek a résznek a bemutatója).
- **Minden tanító futás rögzíti az értékeket és az állapotot:**
  - a `reports/flow_runs.log` minden sora tartalmazza a `dvc.lock`-ból kiolvasott értékeket
    (`params`) és azt, hogy a `params.yaml` `committed` vagy `uncommitted` volt (`params_yaml`);
  - az MLflow-futáson a paraméterek mellett ott a `git_commit`, a `git_dirty` és most a
    `prefect_flow_run` tag is, így az MLflow-futás és a Prefect-futás összekapcsolható.
- **Az ütemezett belépési pont** (`scheduled_flow`) az első taskban megnézi a `params.yaml`-t, és
  ha van rajta commitolatlan (stage-elt vagy nem stage-elt) változás, **tanítás előtt** megtagadja
  a futást, és kiírja, hogyan lehet javítani.
- **A flow paraméterei** csak azt döntik el, mit csinál egy futás: `pull` (adat letöltése előtte),
  `push` (eredmények feltöltése utána), `register_model_version` (regisztráljon-e GO esetén),
  `require_committed_params`. A modell felépítését egyik sem változtatja meg.

| | Parancs | Mit csinál |
| --- | --- | --- |
| Kézi futás | `make flow` (`uv run python src/main.py flow`) | Commitolatlan `params.yaml` mellett is fut, a rekord `uncommitted`-et ír. |
| Ugyanaz, mint az ütemezés | `make flow-scheduled` (`uv run python src/main.py flow-scheduled`) | Pontosan a `scheduled_flow`, ugyanazokkal a beállításokkal, mint a deployment: commitolt paraméter kell, előtte `pull`, utána `push`, regisztráció nincs. |

**A bemutató:**

```bash
# 1. Commitolatlan változás, kézi futás: a rekord "uncommitted"
sed -i -E 's/^  C: [0-9.e-]+ /  C: 0.5 /' params.yaml
make flow
make flow-log LAST=1

# 2. Az ütemezett belépési pont ugyanezzel: tanítás előtt megtagadja
make flow-scheduled
make flow-log LAST=1

# 3. Commit, aztán újra: a rekord az új értéket és "committed"-et mutat
git commit -m "Try train.C = 0.5" params.yaml
make flow-scheduled
make flow-log LAST=1

# Visszaállítás: a futások által módosított fájlok vissza, a bemutató commit visszavonva
make restore-outputs
git revert --no-edit HEAD
uv run dvc checkout
uv run dvc status               # Data and pipelines are up to date.
git status --short              # üres
```

A kimenetem (a lényeges sorok):

```text
# 1. kézi futás, commitolatlan C = 0.5  (flow run 'sly-kudu')
Task run 'check_params-6f8' - params.yaml is uncommitted
Task run 'run_pipeline-437' - Stage 'validate' didn't change, skipping
Task run 'run_pipeline-437' - Stage 'prepare' didn't change, skipping
Task run 'run_pipeline-437' - Running stage 'train':
Task run 'run_pipeline-437' - 🏃 View run logreg-C0.5-balanced at: http://127.0.0.1:5500/#/experiments/2/runs/1722451cd57d4a3f883cebab8bd1fe7d
Task run 'run_pipeline-437' - GO - 12 passed, 0 failed, 0 SKIPPED (criteria v1.0.0)
{"time": "2026-12-09T16:18:29+00:00", "entry_point": "manual", "deployment": null, "status": "completed",
 "verdict": "GO", "failed_task": null, "error": null,
 "tasks_completed": ["check_params", "run_pipeline", "read_params_used"],
 "params": {"train.C": 0.5, "train.class_weight": "balanced", "train.max_iter": 1000},
 "params_yaml": "uncommitted", "stages_ran": ["train", "evaluate", "gate"],
 "stages_skipped": ["validate", "prepare"], "stage_failed": null, "registered_version": null,
 "flow_run": "sly-kudu"}

# 2. ütemezett belépési pont, ugyanaz a commitolatlan fájl  (flow run 'banana-stoat', subflow 'loyal-anteater')
Task run 'check_params-7b3' - params.yaml is uncommitted
Cannot run `flow-scheduled`: params.yaml has uncommitted changes (staged or unstaged), so this scheduled run will not train: nobody would know which values built the model.
  Fix: commit the change   git add params.yaml && git commit -m "Change <param>"
   or undo it              git restore --staged --worktree params.yaml
  A manual run (`make flow`) may use an uncommitted params.yaml; its record says so.
make: *** [Makefile:160: flow-scheduled] Error 1
{"time": "2026-12-09T16:18:39+00:00", "entry_point": "scheduled", "deployment": null, "status": "failed",
 "verdict": null, "failed_task": "check_params", "error": "params.yaml has uncommitted changes ...",
 "tasks_completed": ["check_params"], "params": null, "params_yaml": "uncommitted",
 "stages_ran": null, "stages_skipped": null, "stage_failed": null, "registered_version": null,
 "flow_run": "loyal-anteater"}

# 3. commit (d6ad590 "Try train.C = 0.5"), aztán újra  (flow run 'tangerine-mandrill', subflow 'cream-badger')
Task run 'check_params-4ca' - params.yaml is committed
Task run 'pull_data-358' - dvc pull: ['Everything is up to date.']
Task run 'run_pipeline-2b1' - DVC stages ran: none; skipped: ['validate', 'prepare', 'train', 'evaluate', 'gate']
Task run 'push_data-eab' - Finished in state Completed()
{"time": "2026-12-09T16:19:38+00:00", "entry_point": "scheduled", "deployment": null, "status": "completed",
 "verdict": "GO", "failed_task": null, "error": null,
 "tasks_completed": ["check_params", "pull_data", "run_pipeline", "read_params_used", "push_data"],
 "params": {"train.C": 0.5, "train.class_weight": "balanced", "train.max_iter": 1000},
 "params_yaml": "committed", "stages_ran": [],
 "stages_skipped": ["validate", "prepare", "train", "evaluate", "gate"], "stage_failed": null,
 "registered_version": null, "flow_run": "cream-badger"}

# visszaállítás
M       models/model.pkl                       # dvc checkout: visszajött a C = 1.0-s modell
[main 5b60905] Revert "Try train.C = 0.5"
Data and pipelines are up to date.
```

A 2. lépésben két flow-futás neve látszik: a `scheduled_flow` (`banana-stoat`) subflow-ként hívja a
`training_flow`-t (`loyal-anteater`). A rekord a belső futás nevét viseli.

A 3. lépésben a DVC semmit nem futtat újra: a `C = 0.5`-ös modell már az 1. lépésben elkészült,
ugyanazokkal az értékekkel, a DVC pedig a tartalmat nézi. A rekord ezért az új értéket és a
`committed` állapotot mutatja; az 1. lépés MLflow-futásán (`1722451c…`) viszont `git_dirty = True`
marad, mert az még commitolatlan fájlból tanult. Ezt tartom őszintének: a futás, amelyik tanított,
valóban commitolatlan értékkel tanított.

A bemutató két commitja (`d6ad590` és a visszavonó `5b60905`) a Git-történetben marad: ez a
bizonyíték, hogy a paraméter commitban változott, és commitban állt vissza.

**A visszaállításról:** a DVC `autostage` beállítása miatt a `dvc.lock` stage-elve van, ezért a
`make restore-outputs` `git restore --staged --worktree`-t használ, és utána `dvc checkout`-tal a
modellt is visszahozza a cache-ből.

## R4 – Ütemezés

A deploymentet és az azt végrehajtó folyamatot egy parancs hozza létre:

```bash
make serve                         # cron "0 3 * * *": minden éjjel 3-kor (Europe/Budapest)
make serve CRON="*/2 * * * *"      # a bizonyítékhoz: kétpercenként
```

Ez a `scheduled_flow.serve(...)`: regisztrálja a deploymentet (`bank-marketing-scheduled/
nightly-retrain`) a cron-ütemezéssel a szerveren, és életben tartja a folyamatot, amelyik a
futásokat végrehajtja. Ctrl-C állítja le.

**Bizonyíték egy ütemezett futásról** (`make serve CRON="*/2 * * * *"`, 17:39-kor indítva):

```text
Deployment `bank-marketing-scheduled/nightly-retrain` on cron `*/2 * * * *` (Europe/Budapest).
Your flow 'bank-marketing-scheduled' is being served and polling for scheduled runs!

17:40:06.180 | INFO | Flow run 'pumpkin-locust' - Beginning flow run 'pumpkin-locust' for flow 'bank-marketing-scheduled'
17:40:06.350 | INFO | Flow run 'jasmine-cricket' - Beginning subflow run 'jasmine-cricket' for flow 'bank-marketing-training'
17:40:06.393 | INFO | Task run 'check_params-5aa' - params.yaml is committed
17:40:06.983 | INFO | Task run 'pull_data-205' - dvc pull: ['Everything is up to date.']
17:40:07.477 | INFO | Task run 'run_pipeline-f7b' - DVC stages ran: none; skipped: ['validate', 'prepare', 'train', 'evaluate', 'gate']
17:40:08.130 | INFO | Task run 'push_data-bfb' - Finished in state Completed()
17:40:08.133 | INFO | Task run 'record_run-b93' - record: {"time": "2026-12-09T16:40:08+00:00", "entry_point": "scheduled", "deployment": "nightly-retrain", "status": "completed", "verdict": "GO", ...}
17:40:09.367 | INFO | Flow run 'pumpkin-locust' - Finished in state Completed()
^C17:41:26.837 | INFO | prefect.runner - Pausing all deployments...
17:41:26.868 | INFO | prefect.runner - All deployments have been paused!
```

A `pumpkin-locust` futást nem én indítottam: a szerver hozta létre a cron alapján 17:40-re, a
`serve` folyamat hajtotta végre. A rekordban ezért először nem `null` a `deployment`:
`"deployment": "nightly-retrain"`. A `make history` is a deploymentből indult futások között
listázza (R7).

**Mi van, ha az ütemezés nem indít futásokat, és ki venné észre?**

Erről mást vártam, mint ami történt. Azt hittem, ha leállítom a `serve`-et, a futások `Late`
állapotban gyűlnek. A Prefect 3.8.2 viszont Ctrl-C-re **szünetelteti a deploymentet** (lásd a
fenti utolsó két sort), így két eset van:

| Hogyan áll le a `serve` | Mi történik |
| --- | --- |
| Szabályosan (Ctrl-C) | A deployment `paused` lesz, és **egyáltalán nem jön létre új futás**. Nincs `Late`, nincs `Failed`, nincs hibaüzenet: teljes csend. |
| Nem szabályosan (összeomlik, `kill -9`, újraindul a gép) | A szüneteltetés nem fut le, a szerver tovább hozza létre a futásokat, de senki nem hajtja végre őket: `Scheduled`, majd `Late` állapotban maradnak. Ez legalább a Prefect UI-ban látszik. |
| A Prefect-szerver vagy a Docker nem fut | Egyáltalán nem jön létre futás, semmi nyom. |

**Ki venné észre:** jelenleg senki automatikusan. A jel mindhárom esetben a *hiány*: a
`reports/flow_runs.log`-ba nem kerül új sor, és az MLflow-ban sincs új futás. Ehhez egy
„frissességi” ellenőrzés kellene (például riasztás, ha 26 órája nincs új sor a naplóban), ami a 11.
hét anyaga, és itt nincs megcsinálva. A meglepő az, hogy a szabályos leállás a csendesebb eset.

A `make serve` újraindítása (alapból `0 3 * * *`) frissíti a deployment ütemezését, és újra
aktívvá teszi.

## R5 – Hibák rögzítése

Minden flow-futás egy JSON-sort ír a `reports/flow_runs.log`-ba (gitignore-ban van, mert helyi
napló). A sor **a hiba ágán is** kiíródik: a flow egy `try/except` blokkban fut, és a `except`
ág is meghívja a `record_run`-t, mielőtt továbbdobná a hibát (a futás így `Failed` marad).
A formátum rögzített:

```text
{"time", "entry_point", "deployment", "status", "verdict", "failed_task", "error",
 "tasks_completed", "params", "params_yaml", "stages_ran", "stages_skipped",
 "stage_failed", "registered_version", "flow_run"}
```

**Bemutató:** `make flow-fail-demo`. Egy lehetetlen életkort (250) ír az adatba, lefuttatja a
flow-t, megmutatja a rekordot, aztán visszaállít mindent. A kimenetem (`frisky-coati`):

```text
--- the flow: must FAIL inside run_pipeline ---
Task run 'check_params-269' - params.yaml is committed
Task run 'check_params-269' - Finished in state Completed()
Task run 'run_pipeline-643' - Running stage 'validate':
Task run 'run_pipeline-643' - Cannot run `validate`: the data broke the ingestion contract (1 failure case(s)):
Task run 'run_pipeline-643' - [FAIL] Ingestion v1.0.0 on bank_marketing.csv - 41188 rows, 21 columns
Task run 'run_pipeline-643' -     row      0  age            less_than_or_equal_to(110)               250
Task run 'run_pipeline-643' - ERROR: failed to reproduce 'validate': failed to run: uv run python src/main.py validate, exited with 1
Task run 'run_pipeline-643' - Finished in state Failed("Task run encountered an exception PipelineFailed: dvc repro failed at stage 'validate': ...")
Task run 'record_run-e10' - Finished in state Completed()
Flow run 'frisky-coati' - Finished in state Failed("Flow run encountered an exception: PipelineFailed: dvc repro failed at stage 'validate': ...")
make: [Makefile:187: flow-fail-demo] Error 1 (ignored)

--- the failure record (reports/flow_runs.log) ---
{"time": "2026-12-09T16:21:46+00:00", "entry_point": "manual", "deployment": null, "status": "failed",
 "verdict": null, "failed_task": "run_pipeline",
 "error": "dvc repro failed at stage 'validate': | > uv run python src/main.py validate | Cannot run `validate`: the data broke the ingestion contract (1 failure case(s)): | [FAIL] Ingestion v1.0.0 on bank_marketing.csv - 41188 rows, 21 columns | 1 failure case(s): | row      0  age            less_than_or_equal_to(110)               250",
 "tasks_completed": ["check_params"], "params": null, "params_yaml": "committed",
 "stages_ran": ["validate"], "stages_skipped": [], "stage_failed": "validate",
 "registered_version": null, "flow_run": "frisky-coati"}

--- restoring ... ---
git restore --staged --worktree reports/validation.json data/bank_marketing.csv.dvc
Data and pipelines are up to date.
```

- **Prefect-taskok, amelyek lefutottak:** `check_params` (Completed), `run_pipeline` (Failed),
  és a `record_run` a hiba ágán.
- **Amelyek el sem indultak:** `read_params_used`, és (ha be lennének kapcsolva) `push_data`,
  `register_model`.
- **DVC-szakaszok a `run_pipeline` naplójából:** a `validate` lefutott és elbukott; a `prepare`,
  `train`, `evaluate` és `gate` el sem indult.

**Visszaállítás:** az adatot a mentésből teszi vissza, és visszaállítja a `reports/validation.json`-t
**és a DVC-mutatót** (`data/bank_marketing.csv.dvc`). Ez utóbbi meglepett: a `dvc repro` a megváltozott
adatforrásnál a mutatót is átírja a rossz adat md5-jére. A végén a `dvc status` „up to date”, a
`git status` üres.

## R6 – A minőségi kapu marad

A flow csak akkor regisztrál, ha a gate döntése GO, és a `register_model` task maga is meghívja a
`require_go`-t közvetlenül a regisztrálás előtt. A NO-GO nem hiba, hanem válasz: a `run_pipeline`
ilyenkor nem bukik el, hanem visszaadja a döntést, a flow pedig nem regisztrál.

**Bemutató:** `make flow-gate-demo` (commitolatlan `C = 0.0001`, flow `--register`-rel). A
kimenetem (`enchanted-ara`):

```text
--- registered versions BEFORE ---
bank-marketing-classifier: 1 version(s)
  version   1  run bc7422ac8c514da8bea75381b401c29c  @staging

Task run 'run_pipeline-fe4' - "roc_auc": 0.7865, "f1": 0.3797, "precision": 0.2559, "recall": 0.7353, "accuracy": 0.7293
Task run 'run_pipeline-fe4' - NO-GO - 9 passed, 3 failed, 0 SKIPPED (criteria v1.0.0)
Task run 'run_pipeline-fe4' -   FAILED:
Task run 'run_pipeline-fe4' -     minimum.f1              f1 0.3797 is below the floor 0.4200
Task run 'run_pipeline-fe4' -     regression.roc_auc      roc_auc fell 0.0182 below the champion's 0.8047, more than the tolerated 0.0050
Task run 'run_pipeline-fe4' -     slice.contact.telephone roc_auc 0.6187 below the slice floor 0.6500; roc_auc is 0.1678 below the aggregate, more than 0.1500
Task run 'run_pipeline-fe4' - Finished in state Completed()
Flow run 'enchanted-ara' - verdict is NO-GO (minimum.f1, regression.roc_auc, slice.contact.telephone): NOT registering
Flow run 'enchanted-ara' - Finished in state Completed()

--- registered versions AFTER (must be the same) ---
bank-marketing-classifier: 1 version(s)
  version   1  run bc7422ac8c514da8bea75381b401c29c  @staging

{"time": "2026-12-09T16:22:50+00:00", "entry_point": "manual", "deployment": null, "status": "completed",
 "verdict": "NO-GO", "failed_task": null, "error": null,
 "tasks_completed": ["check_params", "run_pipeline", "read_params_used"],
 "params": {"train.C": 0.0001, "train.class_weight": "balanced", "train.max_iter": 1000},
 "params_yaml": "uncommitted", "stages_ran": ["train", "evaluate", "gate"],
 "stages_skipped": ["validate", "prepare"], "stage_failed": null, "registered_version": null,
 "flow_run": "enchanted-ara"}
```

Érdemes összevetni az R5-tel: ott a flow `Failed` lett, itt `Completed`, és a `failed_task` `null`.
A NO-GO nem hiba, hanem a pipeline rendes eredménye. A recall közben nőtt (+0,09): ha csak azt
néznénk, ez a modell jobbnak tűnne, ezért ér valamit, hogy a kapu több dolgot néz egyszerre.

Utána a bemutató visszaállítja a `params.yaml`-t, a `dvc.lock`-ot, a metrikákat és a riportokat,
és `dvc checkout`-tal a modellt (`dvc status`: up to date, `git status`: üres).

## R7 – A futások története

`make history` (a Prefect API-ból számol), az összes bemutató után:

```text
flow runs: 12  Completed: 9, Failed: 3
task runs: 42  Completed: 40, Failed: 2

task runs that RETRIED (run_count > 1):
  push_data-32b            attempts 3  final state Completed  started 2026-12-09 17:38:37

deployments:
    nightly-retrain  PAUSED  schedules: ['*/2 * * * *']  (flow id 17dca060-4d26-4cfa-9222-5b9124b7ca5b)

scheduled flow runs (started by a deployment):
  pumpkin-locust           state Completed  start 2026-12-09 17:40:06
```

A 3 sikertelen flow-futás: az R3 2. lépése (a `banana-stoat` és a subflow-ja, a `loyal-anteater`)
és az R5 bemutatója (`frisky-coati`). A 12-ben a subflow-k is benne vannak.

**Egy task, amelyik tényleg újrapróbálkozott:** `make retry-demo` leállítja a Silót, 8 másodperc
múlva a háttérben újraindítja, és közben `--push`-sal futtatja a flow-t. (Azért `--push`, és nem
`--pull`: a `dvc pull` nem is szól a hálózathoz, ha az adat már a helyi cache-ben van, így sosem
bukna el.) A kimenetem (`tungsten-mole`):

```text
17:38:37.787 | INFO | Task run 'push_data-32b' - Task run failed with exception: RuntimeError('dvc push failed (exit 255):\n  ERROR: unexpected error - Could not connect to the endpoint URL: "http://127.0.0.1:5510/dvc-storage?list-type=2&prefix=dvcstore%2Ffiles%2Fmd5%2F00%2F0&delimiter=&encoding-type=url" ...') - Retry 1/3 will start 2 second(s) from now
17:38:40.388 | INFO | Task run 'push_data-32b' - Task run failed with exception: RuntimeError('dvc push failed (exit 255): ... Could not connect to the endpoint URL ...') - Retry 2/3 will start 4 second(s) from now
17:38:44.987 | INFO | Task run 'push_data-32b' - Finished in state Completed()
17:38:45.553 | INFO | Flow run 'tungsten-mole' - Finished in state Completed()
```

Itt látszik az exponenciális backoff is (2 s, aztán 4 s), és hogy a flow szintjén a két átmeneti
hibából semmi nem marad: a futás `Completed`, csak a task `run_count`-ja árulja el.

**Az első próbálkozásom nem működött, és ebből tanultam a legtöbbet.** Először 5 másodperces
kieséssel és a kliens alapbeállításával futtattam (`jasper-copperhead`): a `push_data` egyetlen
próbálkozással, 7 másodperc alatt `Completed` lett, Prefect-újrapróbálás nélkül. A botocore
saját újrapróbálása elnyelte a kiesést (lásd R2, „két réteg”). A bemutató ezért most
`AWS_MAX_ATTEMPTS=1`-gyel kikapcsolja a belső réteget, csak erre az egy futásra, hogy a külső
látszódjon, és 8 másodpercre hosszabbítottam a kiesést.

## R9 – Tesztek

`tests/test_flows.py`, Docker és projekt-Prefect-szerver nélkül (a `prefect_test_harness` egy
ideiglenes, helyi szervert indít):

- csak a három hálózati task próbálkozik újra, és a két adatátvitel backoffot és jittert használ;
- **egy valódi task-futás:** a `pull_data` kétszer hibát kap, harmadszorra sikerül, és a teszt
  megszámolja, hogy **3** próbálkozás volt; egy tartós hibánál 1 + 3 próbálkozás után elbukik;
- a NO-GO választ ad, a `validate` hibája kivételt dob a szakasz nevével;
- a használt paraméterek a `dvc.lock`-ból jönnek, nem a `params.yaml`-ból;
- a `params.yaml` állapota stage-elt és nem stage-elt változásnál is `uncommitted`;
- az ütemezett belépési pont tanítás előtt megtagadja a commitolatlan paramétert, és ezt rögzíti;
- NO-GO esetén nincs regisztráció; egy hiba a flow-ban rögzítve van, a hátralévő taskok nem
  indulnak el;
- a regisztráció újrapróbálása nem hoz létre második verziót.

**Két verziórögzítés, amire rá kellett jönni:** a Prefect 3.8.2 szerverkódja (amit a teszt-harness
is futtat) nem működik a FastAPI 0.150+ és a SQLAlchemy 2.1 verziókkal. Az első a harness indulásakor
száll el (`Body() got an unexpected keyword argument 'min_items'`), a második az ütemezőt töri el
(`Can't evaluate bulk DML statement`). Mindkettőt felső korláttal rögzítettem a `pyproject.toml`-ban,
megjegyzéssel. Ugyanaz a jelenség, mint a HW1-es MLflow-hibánál: egy rögzített csomag rögzítetlen
függősége egy későbbi napon máshogy oldódik fel.

## Amit az orkesztrátor nem tud megmondani

- **Hogy a modell jó-e.** Egy `Completed` futás csak annyit jelent, hogy a taskok lefutottak. A
  minőségről a gate dönt, és az is csak a tesztkészleten; az időbeli driftet (a 2008-as válságnál a
  ROC-AUC 0,80-ról 0,62-re esik) senki nem nézi.
- **Hogy egy futás tényleg tanított-e.** Ha semmi nem változott, a `dvc repro` mindent kihagy, a flow
  `Completed` és `GO`, de a döntés egy korábbi futás `gate.json`-jából jön. Ezt csak a rekord
  `stages_ran` mezője árulja el, a Prefect állapota nem.
- **Hogy az adat friss-e.** A `pull_data` azt húzza le, amire a commitolt mutató mutat. Ha a bank új
  adatot küld, de senki nem futtat `dvc add`-ot és commitot, az ütemezett futás minden éjjel
  hibátlanul tanít ugyanarra a régi adatra.
- **Hogy egy ütemezett futás elmaradt-e.** Ha a `serve` folyamat vagy a gép nem fut, nincs `Failed`
  futás, csak `Late` vagy semmi; Ctrl-C után kifejezetten semmi, mert a deployment szünetel (R4).
  Az orkesztrátor a saját kimaradását nem jelenti.
- **Mi történt a DVC-szakaszokon belül.** A `dvc repro` egy task, ezért a Prefect a szakaszok idejét
  és állapotát külön nem látja, csak a naplósorokat. Egy lassuló `train` szakaszt a Prefect UI-ban
  nem lehet kiszúrni.
- **Hogy két futás nem zavarja-e egymást.** Ugyanabban a munkakönyvtárban dolgoznak; ha egy kézi és
  egy ütemezett futás egyszerre indul, egymás fájljait írhatják felül. Ezt semmi nem tiltja.
- **Hogy az újrapróbálás mit takar el.** Ha a Silo minden éjjel egyszer kiesik, de a második
  próbálkozásra sikerül, a futás zöld, és a romló infrastruktúra csak a `run_count` mezőben látszik.


