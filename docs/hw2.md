# HW2 – Adatvalidáció és értékelési kapuk

A pipeline most két helyen tud nemet mondani: a **bejáratnál** (`validate`: az adat nem felel meg
a szerződésnek) és a **kijáratnál** (`gate`: a modell nem felel meg az előre leírt
feltételeknek). Mindkettő okát le is írja.

```text
validate -> prepare -> train -> evaluate -> gate
```

Egy fontos dolgot előre leírok: **a küszöböket a modell eredményeinek ismeretében választottam.**
Egy igazi projektben ez fordítva kéne legyen (először a feltételek, aztán a modell), de itt a
modell már a HW1-ből megvolt. Ahol ez számít, ott külön jelzem.

## R1 – A két Pandera-szerződés (`src/mlops_project/schemas.py`)

**`Ingestion`** – milyen lehet a beérkező fájl:

- `strict = True`: pontosan a 21 oszlop, se több, se kevesebb;
- `coerce = True` és minden oszlopnak típus (`int`, `float`, `str`);
- minden szám oszlopnak tartomány. Ezek tágabbak mindennél, ami az adatban előfordul (lásd az
  adatszótárt), így a valódi adat átmegy, egy elírás vagy egy elcsúszott oszlop viszont nem:

| Oszlop | Tartomány | Miért ennyi |
| --- | --- | --- |
| `age` | 17–110 | felnőtt ügyfelek; a legfiatalabb 17, a legidősebb 98 |
| `duration` | 0–14 400 s | 4 óránál hosszabb telefonos eladás nincs (max. 4 918 s) |
| `campaign` | 1–100 | az utolsó hívás is számít, tehát legalább 1 (max. 56) |
| `pdays` | 0–999, és **vagy 999, vagy ≤ 365** | a 999 a „korábban nem hívták” kód, a valódi értékek 0–27 nap; egy 500-as érték se nem kód, se nem valós |
| `previous` | 0–50 | max. 7 |
| `emp_var_rate` | −10 – 10 | 2008–2010-ben −3,4 és 1,4 között |
| `cons_price_idx` | 50–150 | 92,2–94,8 |
| `cons_conf_idx` | −100 – 100 | −50,8 – −26,9 |
| `euribor3m` | −1 – 10 | 0,63–5,05; 2014 után negatív is volt, ezért −1 az alja |
| `nr_employed` | 4 000–6 000 | 4 963,6–5 228,1 |

- a szöveges oszlopoknál `isin` a lehetséges értékekkel (az `unknown`-nal együtt), így egy
  ismeretlen foglalkozás vagy egy elírt hónap is elbukik;
- a cél `yes` vagy `no`.

**`ModelInput`** – amit a modell láthat. Szigorúbb az `Ingestion`-nél:

- **a `duration` nem lehet benne.** Nincs deklarálva, és `strict = True` mellett a jelenléte
  hiba. Ez a projektem legfontosabb szabálya: a hívás hossza csak a hívás után derül ki, és ha a
  modell látja, „csal” (ROC-AUC 0,94 a 0,80 helyett). Eddig ezt csak a kód ejtette ki, most egy
  szerződés is őrzi;
- a cél már `0`/`1`, nem `yes`/`no`.

A `prepare` szakasz a tisztítás után ezzel ellenőriz, és ha nem felel meg, nem ír ki semmit.

A **duplikált sorokat** (12 db) szándékosan nem tiltom: a szerződésnek a valódi adaton át kell
mennie, és 41 188 sorból 12 nem torzít érdemben. Ezt a „mit nem fog meg” részben is leírom.

## R2 – Az adatkapu a pipeline-ban

A `validate` szakasz lefuttatja az `Ingestion` szerződést, és a döntést a
`reports/validation.json`-ba írja (`cache: false`, commitolva). Ha a szerződés elbukik, a
fájl akkor is kiíródik (hogy látszódjon az ok), és a szakasz nem nullás kóddal lép ki. A
`prepare` szakasz `deps` listájában ott van a `reports/validation.json`: **ez az él a kapu**, ha
a `validate` elbukik, a `prepare` el sem indul.

Bemutatás: `make data-gate-fail`. Beír egy lehetetlen életkort (250) az első sorba, lefuttatja
a `dvc repro`-t, megmutatja, hogy a `data/processed/` fájljai nem változtak, aztán visszaállítja
az adatot:

```text
$ make data-gate-fail
--- processed data before (timestamps) ---
-rw-r--r--. 1 tamas722 tamas722 1177962 18:29:00 test.csv
-rw-r--r--. 1 tamas722 tamas722 3532873 18:29:00 train.csv

--- planting an impossible age (250) in row 1 ---

--- dvc repro: must STOP at validate ---
Running stage 'validate':
> uv run python src/main.py validate
Cannot run `validate`: the data broke the ingestion contract (1 failure case(s)):
[FAIL] Ingestion v1.0.0 on bank_marketing.csv - 41188 rows, 21 columns
  1 failure case(s):
    row      0  age            less_than_or_equal_to(110)               250
ERROR: failed to reproduce 'validate': failed to run: uv run python src/main.py validate, exited with 1

--- processed data after: the same timestamps, prepare never ran ---
-rw-r--r--. 1 tamas722 tamas722 1177962 18:29:00 test.csv
-rw-r--r--. 1 tamas722 tamas722 3532873 18:29:00 train.csv

--- restoring the data and re-running ---
Running stage 'validate':
[PASS] Ingestion v1.0.0 on bank_marketing.csv - 41188 rows, 21 columns
Stage 'prepare' didn't change, skipping
Stage 'train' didn't change, skipping
Stage 'evaluate' didn't change, skipping
Stage 'gate' didn't change, skipping
```

## R3 – Szeletek (`metrics/slices.json`)

Az `evaluate` szakasz az összesített metrikák mellett szeletenként is kiértékel. A szeletek a
`params.yaml` `evaluation.slices` blokkjában vannak, nem a kódban. Minden csoport sorában ott
van az `n` és a pozitívak száma. A tesztkészlet 10 297 sor, ebből 1 160 `yes`:

```text
  slice: age_band
  group                   n   pos roc_auc      f1  recall     sel
  17-29                1373   212  0.8226  0.5024  0.7500  0.3066
  30-44                5721   571  0.7742  0.4211  0.5517  0.1617
  45-59                2896   258  0.7907  0.4492  0.6085  0.1523
  60+                   307   119  0.7462  0.6287  0.9748  0.8143

  slice: contact
  cellular             6515   977  0.8024  0.4900  0.7042  0.2810
  telephone            3782   183  0.6679  0.3033  0.3224  0.0545

  slice: previously_contacted
  never_contacted      9946   931  0.7670  0.3959  0.5564  0.1695
  contacted_before      351   229  0.6928  0.7897  1.0000  1.0000
```

**Kik vannak a csoportokban, és kit érdekel:**

- **`age_band`** – korcsoportok. Az életkor érzékeny adat, és hogy kit hívunk fel, az
  erőforrás-elosztási döntés. A megfelelőségi (compliance) csapatot érdekli, nem bánik-e a modell
  másként egy korosztállyal.
- **`contact`** – vezetékes telefon vagy mobil. A kampányvezető dönti el, melyik csatornán megy
  egy lista. Itt látszik a modell legnagyobb gyengesége: a vezetékes ügyfeleket sokkal rosszabbul
  rangsorolja (ROC-AUC 0,668 a 0,802 helyett), tehát egy vezetékes listát nem szabadna pusztán a
  modell pontszáma alapján rövidíteni.
- **`previously_contacted`** – a `pdays = 999` kód szerint: új érdeklődők vagy visszatérő ügyfelek.
  Másképp kell kampányolni őket, és a visszatérők közül a modell mindenkit felhívna
  (`sel` = 1,0).

**A szeletek a nyers értékeken készülnek.** A pipeline-om semmit nem imputál: az `unknown` saját
kategória marad, a `pdays = 999` kód marad. A tesztsorok, amiken szeletelek, ugyanazok, amiket a
modell kap. Ha a 999-et hiányzónak vettem volna és mediánnal pótoltam volna, és **utána**
szeletelnék, a `previously_contacted` szelet eltűnne: a 9 946 sosem hívott ügyfél egy kitalált
„pár napja hívták” értéket kapna, és összekeveredne a 351 valódi visszatérővel.

## R4 – Elfogadási feltételek és az indoklásuk

Minden szám mögött a saját projektem egy mért értéke áll. A mérések:

- **Triviális alapvonal:** ha a modell mindig `no`-t mond, a tesztkészleten az accuracy
  **0,8873**, a ROC-AUC **0,5**, az F1 **0** és a recall **0**.
- **A modell (seed 42):** ROC-AUC 0,8047, F1 0,4673, recall 0,644, accuracy 0,8346.
- **Öt különböző felosztás (seed 0–4):** ROC-AUC 0,7806–0,8057, F1 0,4401–0,4700, recall
  0,6052–0,6595. Ennyit mozog a modell csak attól, melyik sorok kerülnek a tesztbe.
- **A HW1 hiperparaméter-összehasonlítása ugyanazon a felosztáson:** a ROC-AUC 0,8034 és 0,8052
  között mozgott (`C` 0,01–10, `class_weight` balanced/none).

| Feltétel | Érték | Indoklás |
| --- | --- | --- |
| `minimum.roc_auc` | 0,78 | A konstans jóslat 0,5. Az öt felosztás közül a legrosszabb is 0,7806, így egy rendben lévő modell bármelyik felosztáson átmegy. Ami ez alá esik, az már nem a felosztás szerencséje, hanem elromlott valami. |
| `minimum.f1` | 0,42 | A konstans jóslat 0. Az öt felosztás legrosszabbja 0,4401, a küszöb ez alatt van egy kicsivel. A túlregularizált modell (`C = 0,0001`) 0,3797-et ad, azt megfogja. |
| `minimum.recall` | 0,55 | A konstans jóslat 0. Az öt felosztás legrosszabbja 0,6052. A súlyozás nélküli modell (`class_weight: none`) 0,218-at ad: a `yes` ügyfelek 78%-át elveszítené, ezt ez a küszöb megfogja. |
| *accuracy-küszöb* | **nincs** | A konstans „no” jóslat 0,8873-at ér el, a mi modellünk 0,8346-ot. Egy accuracy-küszöb vagy a rossz modellt engedné át, vagy a jót buktatná. |
| `regression.primary_metric` | `roc_auc` | A feladat a hívólista sorrendje, ezt a ROC-AUC méri, és nem függ a küszöbtől és a pozitívak arányától. |
| `regression.max_drop` | 0,005 | A baseline-t ugyanazon a tesztkészleten pontozom, tehát a felosztás zaja (0,78–0,81) itt nem számít. Ugyanazon a felosztáson a HW1 beállításai legfeljebb 0,0018-cal mozgatták a ROC-AUC-ot. A 0,005 ennek majdnem háromszorosa: egy ártalmatlan módosítás belefér, a `C = 0,0001` 0,0182-es esése nem. |
| `slice_rules.metric` | `roc_auc` | A szeletek között nagyon eltér a pozitívak aránya (a 60+ csoportban 39%, a 30–44-ben 10%), és az F1 ezzel együtt mozog. A ROC-AUC nem. |
| `slice_rules.min_support` | 100 | A legkisebb csoportom 307 sor (60+), tehát most egyik sem esik ki. 100 sor alatt egy csoport ROC-AUC-ja már nagyon zajos. |
| `slice_rules.min_positives` | 30 | 30 pozitívnál egy ügyfél 3,3 százalékponttal mozgatja a recallt; ennél kevesebbnél a csoport eredménye inkább zaj. A legkisebb most a 60+ csoport 119 pozitívval. |
| `slice_rules.min_value` | 0,65 | **A modell ismeretében választottam.** A leggyengébb csoport a vezetékes (0,6679). A 0,65 a mostani állapotot elfogadja, de ha ez a csoport tovább romlik, megfog (a `C = 0,0001` modellnél 0,6187, ott elbukik). |
| `slice_rules.max_gap` | 0,15 | Ugyanígy: a vezetékes csoport 0,137-tel van az összesített alatt. A 0,15 elfogadja a mostani, ismert gyengeséget, de egy nagyobb szétnyílást nem. Egy 0,10-es határ a mostani, már élesben lévő modellt is elbuktatná. |
| `criteria_version` | 1.0.0 | Minden küszöbváltozásnál emelni kell. A `reports/gate.json`-ba és az MLflow-futásra is felkerül. |

## R5 – A kapu (`reports/gate.json`)

A `gate` szakasz beolvassa a metrikákat, a szeleteket, a baseline-t és az `acceptance` blokkot,
kiírja a döntést, és NO-GO esetén nem nullás kóddal lép ki. Minden ellenőrzésnek háromféle
állapota lehet: **pass**, **fail** vagy **skipped** (nem lehetett kiértékelni, például nincs
baseline vagy túl kicsi a szelet). A kihagyottak száma a fejlécben van:

```text
$ make gate
GO - 12 passed, 0 failed, 0 SKIPPED (criteria v1.0.0)
```

A fájlban nincs időbélyeg, és két futás között bájtra azonos (`cmp` két futás után nem talál
különbséget). Az MLflow-futásra tagként felkerül a `gate_verdict`, a `criteria_version` és a
`gate_skipped`.

## R6 – A kapunak foga van

A `register` és a `promote` is a `require_go`-t hívja: ha a `reports/gate.json` nem GO, vagy
nincs is, megtagadja a közzétételt. A modellfájlt a kapu nem törli, mert kell, hogy kiderüljön,
miért bukott el.

Bemutatás: `make model-gate-fail`. A `train.C`-t 0,0001-re állítja (túl erős regularizáció),
lefuttatja a pipeline-t, megpróbál regisztrálni, megmutatja, hogy a modell megvan, aztán
visszaállítja a `C`-t:

```text
$ make model-gate-fail
--- setting train.C to 0.0001 (far too strong regularisation) ---
  C: 0.0001                  # inverse regularisation strength of LogisticRegression

--- dvc repro: must STOP at gate with a NO-GO ---
Stage 'validate' didn't change, skipping
Stage 'prepare' didn't change, skipping
Running stage 'train':
> uv run python src/main.py train
train: wrote models/model.pkl
  MLflow run : 8aaca3132a3a40b094a841acdd9a36ca
  data md5   : 43806afbb4c9ffcfe2adffe86f0292d7

Running stage 'evaluate':
evaluate:
{
  "roc_auc": 0.7865,
  "f1": 0.3797,
  "precision": 0.2559,
  "recall": 0.7353,
  "accuracy": 0.7293
}
Running stage 'gate':
NO-GO - 9 passed, 3 failed, 0 SKIPPED (criteria v1.0.0)

  FAILED:
    minimum.f1                           f1 0.3797 is below the floor 0.4200
    regression.roc_auc                   roc_auc fell 0.0182 below the champion's 0.8047, more than the tolerated 0.0050
    slice.contact.telephone              roc_auc 0.6187 below the slice floor 0.6500; roc_auc is 0.1678 below the aggregate, more than 0.1500
...
  versus the recorded champion:
    roc_auc    -0.0182
    f1         -0.0876
    recall     +0.0913

ERROR: failed to reproduce 'gate': failed to run: uv run python src/main.py gate, exited with 1

--- register: must REFUSE ---
Cannot run `register`: the recorded verdict is NO-GO (criteria v1.0.0): minimum.f1, regression.roc_auc, slice.contact.telephone. Refusing to publish this model.

--- the model artifact still exists (the gate does not delete it) ---
-rw-r--r--. 1 tamas722 tamas722 6737 Dec  5 20:04 models/model.pkl

--- restoring train.C and re-running: must end in a GO ---
Stage 'validate' didn't change, skipping
Stage 'prepare' didn't change, skipping
Running stage 'train':
  MLflow run : 0ddc4d99b0e6482380683fffb3c2df7c
...
Running stage 'gate':
GO - 12 passed, 0 failed, 0 SKIPPED (criteria v1.0.0)
```

A NO-GO futás (`8aaca313…`, `logreg-C0.0001-balanced`) az MLflow-ban is látszik, `gate_verdict = NO-GO` taggel.

Érdekes, hogy a rossz modell ROC-AUC-ja (0,7865) a 0,78-as küszöb fölött van, tehát az
abszolút küszöb egyedül átengedné. A baseline-hoz mért visszaesés és az F1-küszöb fogja meg. Ezért
van mindkettő: a küszöb a nagy bajt, a baseline-összehasonlítás a kisebb romlást.

A commitolt állapot GO.

## R7 – A rögzített baseline (`metrics/baseline.json`)

A fájlban a jelenlegi champion metrikái vannak. A gate ezzel hasonlít. Frissíteni így lehet:

```text
$ make baseline-sync
baseline: models:/bank-marketing-classifier@staging  (version 1, run bc7422ac8c514da8bea75381b401c29c)
  roc_auc    0.8047
  f1         0.4673
  precision  0.3667
  recall     0.6440
  accuracy   0.8346
Wrote metrics/baseline.json. Commit it: raising the bar is a decision, not a side effect.
```

A baseline a HW1-ben regisztrált 1. verzió (ugyanaz a futás, mint az R9-es láncban). A frissítés
után a `make repro` csak a `gate` szakaszt futtatta újra (a `metrics/baseline.json` csak az ő
`deps` listájában van), és a regresszió-ellenőrzés `pass` lett, `+0.0000` különbséggel.

Az aliast használja (`@staging`), nem a verziószámot: betölti a modellt a registryből, és a mai
tesztkészleten pontozza. Mivel a gate a `metrics/baseline.json`-tól függ, a frissítés után csak a
`gate` fut újra. A frissítés szándékos, külön commitban látszik.

**Baseline nélkül** a regresszió-ellenőrzés `skipped`, és a döntés nem lesz csendben pass
(`make gate-no-baseline`):

```text
$ make gate-no-baseline
GO - 11 passed, 0 failed, 1 SKIPPED (criteria v1.0.0)
  SKIPPED (not checked - read before trusting the verdict):
    regression.roc_auc                   no baseline recorded (metrics/baseline.json is absent or empty): run `make baseline-sync` once a model is registered
```

## R8 – Fairness

**A tengely: `age_band`.** Az életkor a legérzékenyebb adat, ami az adathalmazban egyáltalán
megvan (a nemet nem tartalmazza), és az idősebb ügyfeleket a jog is kiemelten védi. Két arányt
mérek csoportonként, és a legnagyobb és legkisebb különbségét (`metrics/slices.json`,
`fairness`):

| Csoport | n | valódi `yes` arány | kiválasztási arány (`sel`) | TPR (recall) |
| --- | --- | --- | --- | --- |
| 17–29 | 1 373 | 15,4% | 0,307 | 0,750 |
| 30–44 | 5 721 | 10,0% | 0,162 | 0,552 |
| 45–59 | 2 896 | 8,9% | 0,152 | 0,609 |
| 60+ | 307 | 38,8% | 0,814 | 0,975 |

- **Kiválasztási arány különbsége (demographic parity): 0,662.**
- **TPR-különbség (equal opportunity): 0,423.**

**Gate-elem vagy csak jelentem? Csak jelentem.** Ennek okai:

1. A különbségek nagy része abból jön, hogy a csoportokban nagyon eltér a valódi `yes` arány
   (60+: 39%, 45–59: 9%). A kiválasztási arányok kiegyenlítése azt jelentené, hogy a 60 felettieket
   ritkábban hívjuk, mint ahányan valóban érdeklődnek. Egy hívólistánál ez senkinek nem jó.
2. A TPR egy rögzített 0,5-ös küszöbön mér, és a küszöb körüli helyzet a pozitívak arányától függ.
   Hogy a modell egy csoporton belül jól rangsorol-e, azt a küszöbtől független ROC-AUC mutatja,
   és azt már **gate-elem** a szeletszabályokkal (a 60+ csoport: 0,746, a 0,65-ös küszöb fölött).
3. Az igazi kockázat a 60+ csoportnál fordított: a modell a 60 felettiek 81%-át felhívná. Az
   idős ügyfeleknek való agresszív értékesítés (mis-selling) valódi probléma, de erre egy üzleti
   szabály való (például hogy egy ügyfelet hányszor lehet hívni), nem egy modell-gate.

Ha a modell egy korcsoportnál rangsorolni sem tudna jól, azt a szeletszabály megfogja. A
különbségeket minden futás kiírja, így ha nagyot változnak, látszik.

**Akit szeretnék auditálni, de nem tudok:** a **nem** (és a nemzetiség) szerinti csoportokat. Az
adatban ilyen oszlop nincs. Ahhoz, hogy auditálni lehessen, a banknak már az ügyfél
felvételekor rögzítenie kellett volna (jogalappal, az ügyfél tájékoztatásával), és még a
2008–2010-es kampányok előtt hozzá kellett volna kapcsolnia a kampányrekordokhoz, egy külön,
korlátozott hozzáférésű táblában. Az UCI-nak kiadott változatból ráadásul adatvédelmi okból
valószínűleg ki is maradt volna, ezért ezt csak a bankon belül lehetne megcsinálni. A
nemzetiség vagy etnikai származás a GDPR szerint különleges adat, azt gyakorlatilag nem is
lehetne erre a célra gyűjteni.

## Mit nem fog meg a kapu

- **Az időbeli változást.** A felosztás véletlen, ezért a teszt ugyanabból az időszakból jön, mint
  a tanítás. Ha a korábbi sorokon tanítok és a későbbieken mérek, a ROC-AUC 0,80-ról 0,62-re esik
  (2008-as válság). A gate ezt egyáltalán nem látja. Ez a 11–12. hét anyaga (drift), nem gate.
- **Az érvényes, de rossz értékeket.** Ha a bank rossz napi Euribort ír be, vagy egy ügyfél
  foglalkozását rosszul rögzítik, az értékek a tartományon belül vannak, a szerződés átengedi.
- **A duplikátumokat:** 12 teljesen azonos sort szándékosan átengedek.
- **A tesztkészlet túlhasználatát.** Minden döntést (hiperparaméterek, küszöbök) ugyanazon a
  tesztkészleten hoztam, egyetlen felosztáson. Minél többször nézek rá, annál inkább hozzá
  igazodnak a döntéseim.
- **A saját előítéletemet a küszöböknél.** A küszöböket a modell ismeretében választottam, és a
  vezetékes csoport gyengeségét (0,668) elfogadtam, ahelyett hogy a modellt javítottam volna.
- **A küszöb (0,5) jóságát.** A gate a ROC-AUC-ot nézi, de hogy a bank hány embert hív fel, azt a
  küszöb dönti el, és azt senki nem ellenőrzi.
- **Azokat a csoportokat, amelyekről nincs adat** (nem, nemzetiség), lásd az R8-at.

## AI-használat

A megoldáshoz AI-asszisztenst használtam, lépésenként. Minden parancsot magam futtattam, a
kimeneteket ellenőriztem, és a döntéseket (a szerződések tartományai, a szeletek, a küszöbök és a
fairness-döntés) meg tudom indokolni.
