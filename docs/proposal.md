# Projektjavaslat – Ki fog igent mondani? Egy bank hívólistájának rangsorolása

## 1. Az adat

A **Bank Marketing** adathalmazt választottam (UCI Machine Learning Repository; S. Moro,
P. Cortez, P. Rita, 2014), azon belül a `bank-additional-full.csv` fájlt. Egy portugál bank
telefonos kampányai 2008 májusa és 2010 novembere között: soronként egy hívás, benne az ügyfél
adatai, a korábbi kampányok és öt országos gazdasági mutató.

- Forrás: <https://archive.ics.uci.edu/dataset/222/bank+marketing> · Licenc: CC BY 4.0
- Méret: 41 188 sor, 20 bemeneti oszlop (10 szám, 10 szöveges) + a cél; CSV-ként 4,9 MB
- A projektben: `data/bank_marketing.csv`, a `scripts/convert_source.py` készíti az eredetiből
- Részletes adatszótár: [`DATA_DICTIONARY.md`](DATA_DICTIONARY.md)

Amit nem lehet készpénznek venni:

| Oszlop | Mi a gond vele |
| --- | --- |
| `duration` | A hívás hossza csak a hívás után derül ki: szivárgás, ezért kidobom |
| `pdays` | A `999` azt jelenti, hogy „korábban nem hívták” (a sorok 96%-a), nem 999 napot |
| `job`, `marital`, `education`, `default`, `housing`, `loan` | A hiányzó érték `unknown` szövegként van beírva (a `default`-nál 21%) |

## 2. A feladat

- **Cél:** a `y` oszlop, vagyis hogy az ügyfél lekötött-e betétet (`yes`/`no`).
- **Típus:** bináris osztályozás.
- **Mire jó:** a kampány előtt minden ügyfélre adok egy valószínűséget, és a bank ebben a
  sorrendben hívja őket. Csak a hívások 11%-a sikeres, úgyhogy egy jó sorrend rengeteg
  felesleges hívást spórol meg. Mivel a jóslat a hívás **előtt** kell, a `duration` nem lehet
  bemenet.

## 3. Megfelel-e a feltételeknek?

- A pandas egy másodperc alatt betölti, a kiinduló modell nálam 1 másodpercen belül tanul.
- Egy céloszlop, nyílt licenc, CSV-ként a repóba tehető: minden feltétel teljesül.
- **Amire figyelni kell:** erősen kiegyensúlyozatlan (11,3% `yes`), a hiányzó értékek el vannak
  rejtve (`unknown`, `999`), van benne 12 duplikált sor, és nagyon változik az idővel. A sorok
  időrendben vannak, és átfogják a 2008-as válságot: a `yes` aránya az első 70%-ban 5,6%, az
  utolsó 30%-ban 24,6%. Ha a korábbi sorokon tanítok, a későbbieken csak kb. 0,62 a ROC-AUC,
  véletlen felosztásnál pedig kb. 0,80. A tanításhoz és a gate-hez rétegzett véletlen felosztást
  használok, az időrendet pedig arra, hogy új adat-batcheket szimuláljak, és később a driftet
  vizsgáljam.

## 4. Kiinduló modell

- **Modell:** `LogisticRegression(class_weight="balanced")` egy scikit-learn pipeline-ban, előtte
  egy `ColumnTransformer`: a számokra `StandardScaler`, a szöveges oszlopokra
  `OneHotEncoder(handle_unknown="ignore")`. Az előfeldolgozás a pipeline része, így csak a
  tanítósorokon illeszkedik, és a modellel együtt mentődik.
- **Fő metrika: ROC-AUC.** A feladat a hívólista sorrendje, a ROC-AUC pont a rangsorolást méri,
  és nem függ a döntési küszöbtől. Arra sem érzékeny, ha változik a pozitívak aránya, márpedig itt
  nagyon változik. Az accuracy itt semmit nem ér (ha mindig `no`-t mondok, az is 88,7%). Mellette
  a pozitív osztályra számolt F1-et, precisiont és recallt is jelentem.
- **Mért eredmény** (`uv run python src/main.py`, rétegzett 75/25 felosztás, seed 42):

| Metrika | Érték |
| --- | --- |
| ROC-AUC | 0,8047 |
| F1 | 0,4673 |
| Precision | 0,3667 |
| Recall | 0,6440 |
| Accuracy | 0,8346 (mindig `no`: 0,887) |

- **Fairness:** az `age` érzékeny adat, és az, hogy kit hívunk fel, erőforrás-elosztási döntés.
  A HW2-ben a 60 év felettieket külön szeletként fogom kiértékelni.
