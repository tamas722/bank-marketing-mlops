# Adatszótár – Bank Marketing (UCI, `bank-additional-full`)

Egy portugál bank telefonos marketingkampányainak adatai. Minden sor egy hívás egy
ügyféllel, és az a kérdés, hogy az ügyfél a végén lekötött-e betétet. Banki szakértő nem
vagyok, úgyhogy az oszlopok jelentését az adathoz mellékelt leírásból
(`bank-additional-names.txt`) és az eredeti cikkből szedtem össze. A „reális tartomány”
oszlop azt mutatja, mit látok az adatban, nem valami hivatalos banki szabályt.

## Röviden

- **Adat / forrás / licenc:** Bank Marketing, UCI Machine Learning Repository
  (S. Moro, P. Cortez, P. Rita, 2014), a `bank-additional/bank-additional-full.csv` fájl.
  Licenc: CC BY 4.0. <https://archive.ics.uci.edu/dataset/222/bank+marketing>
- **Fájl a projektben:** `data/bank_marketing.csv`, a `scripts/convert_source.py` készíti.
  Csak a formátumon változtattam: `;` helyett `,` az elválasztó, és a pontos oszlopnevekből
  snake_case lett (`emp.var.rate` → `emp_var_rate`). Az értékekhez nem nyúltam.
  Forrás sha256: `74adfc57…afb4d8`, a kimenet sha256: `0fe399a3…b16020`.
- **Méret:** 41 188 sor, 20 bemeneti oszlop (10 szám, 10 szöveges) + a cél. Ebből a
  `duration`-t kidobom tanítás előtt (lásd lent), így a modell 19 oszlopot lát.
- **Feladat:** bináris osztályozás, a cél a `y` oszlop (`yes` = lekötött, `no` = nem).
- **Osztályarány:** 4 640 `yes` (11,3%) és 36 548 `no` (88,7%).
- **Idő:** a sorok **időrendben** vannak, 2008 májusától 2010 novemberéig. Dátum vagy év
  oszlop nincs, az idő csak a sorrendből derül ki.

## Oszlopok

### Az ügyfél

| Oszlop | Mit jelent | Egység | Reális tartomány | Megbízható? (hiányzó / kódolt érték) | Megjegyzés |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `age` | Az ügyfél kora | év | 17–98 | igen | Érzékeny adat (életkor szerinti megkülönböztetés). Külön szeletként nézem: a 60 felettiek sokkal gyakrabban mondanak igent (39,6% vs 10,4%). |
| `job` | Foglalkozás | kategória (12) | admin., blue-collar, technician, services, management, retired, entrepreneur, self-employed, housemaid, unemployed, student, unknown | `unknown` = hiányzik (330 sor, 0,8%) | |
| `marital` | Családi állapot | kategória (4) | married, single, divorced, unknown | `unknown` = hiányzik (80 sor) | A `divorced` az özvegyeket is jelenti. |
| `education` | Legmagasabb végzettség | kategória (8) | basic.4y, basic.6y, basic.9y, high.school, professional.course, university.degree, illiterate, unknown | `unknown` = hiányzik (1 731 sor, 4,2%) | Valójában van sorrendje, de szövegként van tárolva. |
| `default` | Van-e nem fizetett hitele? | kategória | no, yes, unknown | `unknown` = hiányzik (**8 597 sor, 20,9%**) | Mindössze **3** sor `yes`, szóval önmagában szinte semmit nem mond. Itt inkább az `unknown` az érdekes. |
| `housing` | Van-e lakáshitele? | kategória | no, yes, unknown | `unknown` = hiányzik (990 sor) | Ugyanaz a 990 sor `unknown` a `loan`-ban is. |
| `loan` | Van-e személyi kölcsöne? | kategória | no, yes, unknown | `unknown` = hiányzik (990 sor) | |

### Az aktuális kampány utolsó hívása

| Oszlop | Mit jelent | Egység | Reális tartomány | Megbízható? (hiányzó / kódolt érték) | Megjegyzés |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `contact` | Hogyan hívták | kategória | cellular, telephone | igen | |
| `month` | Az utolsó hívás hónapja | kategória (10) | mar–dec (jan és feb nincs) | igen | Nem dátum: ugyanaz a hónap 2008-ban, 2009-ben és 2010-ben is előfordul. |
| `day_of_week` | A hét melyik napján hívták | kategória | mon–fri | igen | |
| `duration` | Az utolsó hívás hossza | másodperc | 0–4 918 | — | **SZIVÁRGÁS (leakage), tanítás előtt kidobom.** Csak a hívás után derül ki, amikor a `y` is. Ha `duration = 0`, a válasz mindig `no`. Az adat leírása is azt mondja, hogy reális modellhez ki kell hagyni. Kipróbáltam: ha bent hagyom, a ROC-AUC 0,80-ról 0,94-re ugrik, ami csak papíron szép. |

### Korábbi kampányok

| Oszlop | Mit jelent | Egység | Reális tartomány | Megbízható? (hiányzó / kódolt érték) | Megjegyzés |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `campaign` | Hányszor hívták ebben a kampányban (az utolsóval együtt) | darab | 1–56 | igen | Hosszú farok, a medián 2. |
| `pdays` | Hány nap telt el a legutóbbi korábbi kampányos hívás óta | nap | 0–27 | **`999` = korábban nem hívták (kódolt érték), 39 673 sor (96,3%)** | A 999 nem 999 nap, hanem egy kód! Ha a modell sima számként kapja, azt hiszi, nagyon régen hívták. |
| `previous` | Hányszor hívták a mostani kampány előtt | darab | 0–7 | igen | |
| `poutcome` | Hogyan végződött az előző kampány | kategória | failure, nonexistent, success | `nonexistent` = nem volt előző kampány (35 563 sor) | Nem teljesen stimmel a `pdays`-szel: 4 110 sorban van előző eredmény, de a `pdays` mégis 999. |

### Gazdasági környezet (országos mutatók, Banco de Portugal)

| Oszlop | Mit jelent | Egység | Reális tartomány | Megbízható? | Megjegyzés |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `emp_var_rate` | Foglalkoztatottság változása | negyedéves, % | −3,4 – 1,4 | igen | Mindenkinek ugyanaz, akit ugyanabban az időszakban hívtak: azt írja le, **mikor** hívták, nem azt, hogy **kit**. |
| `cons_price_idx` | Fogyasztói árindex | havi index | 92,2–94,8 | igen | |
| `cons_conf_idx` | Fogyasztói bizalmi index | havi index | −50,8 – −26,9 | igen | |
| `euribor3m` | 3 havi Euribor kamatláb | napi, % | 0,63–5,05 | igen | A 2008-as válság alatt kb. 4,7-ről kb. 1,1-re esik. |
| `nr_employed` | Foglalkoztatottak száma | negyedéves (az egységet a forrás nem írja, valószínűleg ezer fő) | 4 963,6–5 228,1 | igen | |

### A cél

| Oszlop | Mit jelent | Értékek | Megjegyzés |
| :--- | :--- | :--- | :--- |
| `y` | Lekötött-e betétet az ügyfél? | `yes` / `no` | A kódban 1/0 lesz belőle (`POSITIVE_LABEL=yes`). |

## Amire figyelni kell

- **Szivárgás:** a `duration` nem kerülhet a modellbe. Benne van a `DROP_COLUMNS`-ban, a
  `build_dataset` kidobja, és egy teszt figyeli, hogy ez így is maradjon.
- **Rejtett hiányzó értékek:** üres cella egy sincs, ezért egy `isna()` azt mondaná, hogy
  minden rendben. Valójában a hiányzó érték `unknown` szövegként van beírva (hat oszlopban),
  a `pdays`-ben pedig `999`-ként. Egy séma, ami csak a típusokat nézi, mindkettőt átengedi.
- **Kiegyensúlyozatlan osztályok:** csak 11,3% a `yes`. Ha mindig `no`-t mondok, 88,7%-os az
  accuracy, szóval az accuracy itt nem jó mérőszám.
- **Duplikátumok:** 12 teljesen azonos sor van benne.
- **Erősen változik az idővel:** ha az első 70%-ot összevetem az utolsó 30%-kal, a `yes` aránya
  5,6%-ról 24,6%-ra nő, az `euribor3m` átlaga pedig 4,69-ről 1,14-re esik. Ha a korábbi
  sorokon tanítok és a későbbieken mérek, a ROC-AUC kb. 0,80-ról (véletlen felosztás) kb.
  0,62-re esik. Vagyis a véletlen felosztás túl szép képet ad. Ez valódi drift, ezt használom
  majd a monitorozós résznél.
- **A gazdasági mutatók az időt írják le, nem az embert:** mindenkinél ugyanazok, akit
  ugyanabban az időszakban hívtak. Sokat segítenek a modellnek, de emiatt a modell attól az
  időszaktól is függ, amelyiken tanult.
- **Érzékeny adat:** az `age` (és a `marital`). Hogy kit hívunk fel, az erőforrás-elosztási
  döntés (allocation), ezért csoportonként is meg kell nézni az eredményeket.

