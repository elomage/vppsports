# positioning — UM982 GNSS apstrāde + garo ierakstu dalīšana braucienos

Viens garš UM982 ieraksts (`out/<ieraksts>/original/*.BIN`) tiek sadalīts īsākos **braucienos** — automātiski (kustība +
SYNC pogas spiedieni) vai ar roku. Katrs brauciens ir īsta sesijas mape `out/<ieraksts>__tNN/`, tāpēc visi `scripts/` rīki
(fūzija, karte, salīdzināšana) strādā tam bez izmaiņām. **GNSS rezultāti (CSV, single, PPK) tiek rēķināti vienreiz visam
ierakstam un braucienam izgriezti pēc laika** (sk. [PPK un griešanas secība](#ppk-un-griešanas-secība)).
Pakotne `positioning/` to orķestrē un piedāvā HTTP API. Visa sistēma (iepriekšējais `src/gnss`) ir šajā vienā mapē.

Palaišana (`python -m venv .venv`, `pip install -r requirements.txt`):

```bash
cd src/positioning
python -m positioning list
python -m positioning serve            # http://localhost:8765
python -m unittest discover -s tests
```

`POSITIONING_OUT` maina `out/` mapi, `POSITIONING_PYTHON` — Python apakšprocesiem.

## Struktūra: viss pa GNSS ierakstiem
Katrs GNSS ieraksts ir sava mape `out/<ieraksts>/`, un viss, kas pie tā pieder, ir tajā pašā mapē. Obligāts ir tikai BIN:

```text
out/<ieraksts>/
  original/   BIN                       csv/ rinex/ ppk/   apstrāde
  imu/        XDK/IMU žurnāli           sync/              POGU SPIEDIENU faili (GNSS un XDK kopā)
  video/      video                     trips/ fusion/     braucieni, Kalman rezultāti
```
Kopīgi visiem ierakstiem ir tikai IMU/akselerometra konfigurācijas faili (`config/imu_bias_profiles.csv`,
`config/imu_processing_profiles.csv`, filtru noklusējumi), ar kuriem tiek rēķināta sensora kļūda.

**Viens serveris** (`python -m positioning serve` vai `python scripts/viewer_server.py`, noklusējums http://localhost:8765):
karte `/` (`map.html`), **Ieraksti** `/recordings.html` (augšupielāde, braucieni, IMU + SYNC, video), apstrāde, analīze, sapludināšana.
Failus augšupielādē lapā: BIN kā jaunu ierakstu; XDK un SYNC failus veida atpazīšana ir automātiska, `Savienot automātiski`
izmēģina SYNC failu pārus un ņem labāko (`POST /api/recordings/<id>/link`).

**Karte** (`/`): sānjoslā katram ierakstam un katram braucienam savas līnijas ar ieslēgšanu, krāsu un biezumu; sagrupētas pa
Receiver, Observation, PPK (fixed/float/DGPS), Kalman sapludināšana (pa GNSS avotiem, visas metodes) un IMU bez GNSS
(`imu:raw` = tīrā XDK integrēšana, `imu:constrained` = ar ZUPT/NHC; poga "Aprēķināt IMU raw"). Apakšā laika slīdnis ar atskaņošanu.
API: `GET /api/sessions`, `/api/sessions/<id>/catalog`, `/api/sessions/<id>/tracks?tracks=a,b`, `POST /api/sessions/<id>/imu-raw`.
Video: ieraksta lapā augšupielādē failu un brauciena kartītē izvēlies to un sākuma laiku ("Saistīt"); kartē brauciena blokā parādās "▶ Video" — peldošs atskaņotājs, kas ir sinhronizēts ar slīdni un punktiem kartē (nobīdi var pielāgot ±0.1/1 s vai "Sinhronizēt ar karti").
Vecā karte (`index.html`) ir saglabāta, bet vairs nav navigācijā.

## Darbplūsma

```text
1. viss ieraksts:  BIN -> CSV -> RINEX -> single -> PPK (fixed/float/DGPS)          vienreiz, ar visu kontekstu
2. braucieni:      kustība (uztvērēja Doppler ātrums) + SYNC pogas grupas -> laika logi   automātiski, var labot
3. katram braucienam: CSV/single/PPK izgriezti pēc laika (+ PPK kvalitāte logā)     lēti, logu var mainīt
                      XDK izgriezts pēc pogas laika (lokāls clock0, XDK drifts)
4. fūzija katram braucienam (GNSS avots × Kalman metode)
```

| solis | CLI | API |
|---|---|---|
| 0. visa SD karšu mape (gnss/ + xdk/) | `python -m positioning import-folder <mape> [--dry-run] [--no-fuse]` | — |
| 1. visa ieraksta apstrāde | `python -m positioning process-recording <ieraksts>` | `POST /api/recordings/<id>/process {steps, base:"auto", ppk_mode:"all"}` → darbs |
| PPK kvalitāte (fix/float %) | — | `GET /api/recordings/<id>/ppk-quality` |
| 2. braucienu atrašana | `python -m positioning detect <ieraksts> [--create] [--set v_move_mps=3]` | `POST /api/recordings/<id>/detect {params}` |
| izveide no kandidātiem | `detect --create` | `POST /api/recordings/<id>/trips/batch {windows:[{start_utc,end_utc,name}]}` |
| izveide ar roku | `python -m positioning split <ieraksts> <sākums> <beigas>` | `POST /api/trips {recording,start_utc,end_utc,name}` |
| loga maiņa | `python -m positioning resize <brauciens> <sākums> <beigas>` | `PATCH /api/trips/<id> {start_utc,end_utc}` |
| izgriezt no jauna | `python -m positioning reslice <brauciens vai ieraksts>` | `POST /api/trips/<id>/from-parent` |
| 3. IMU sinhronizācija | `python -m positioning sync <brauciens> LOG_005.CSV --method button` | `POST /api/trips/<id>/sync {xdk, method}` |
| 4. fūzija | `python -m positioning fuse <brauciens>` | `POST /api/trips/<id>/fusion {sources, methods}` |

Lapa **Ieraksti** (`/recordings.html`): "Apstrādāt visu ierakstu" → "Atrast braucienus automātiski" (tabula ar kandidātiem,
laikus var labot, atzīmē un "Izveidot atzīmētos"; laika joslā zaļie rāmji = atrastie, violetās līnijas = pogas) → brauciena
kartītē sinhronizācija un fūzija. Brauciena kartīte rāda, no kurienes ir GNSS dati, PPK fix/float % šajā logā un vai visa
ieraksta rezultāti kopš izgriešanas ir mainījušies ("Atjaunot no ieraksta"). Pēc visa ieraksta (pār)apstrādes braucieni tiek
atjaunoti automātiski.

**Braucienu atrašana** (`positioning/detect.py`). Kustība = uztvērēja ātrums > `v_move_mps` (2 m/s); apstāšanās īsāka par
`merge_gap_s` (20 s) braucienu nepārtrauc; braucienam jābūt ≥ `min_moving_s` (15 s), ≥ `min_distance_m` (50 m) un ar
98. procentiles ātrumu ≥ `min_peak_mps` (4 m/s), tāpēc viens Doppler izlēciens nav brauciens. **Pogu spiež pirms brauciena un pēc
apstāšanās** (2026-11-03 LOG00005: 23:13:01 un 23:19:14), tāpēc spiedienu grupa (`press_gap_s` 15 s) `press_reach_s` (180 s)
attālumā no kustības ir brauciena robeža (± 2 s); ja pogas nav — kustība ± 10 s. Katram kandidātam ir Δh un virziens
(`down`/`up`/`flat`): kamaniņu brauciens ir lejup, transports atpakaļ — augšup (pēc noklusējuma paslēpts). Pogu pāri bez
kustības (sinhronizācijas tests, LOG00004) tiek piedāvāti tikai ar `include_static`. Pārklājošiem kandidātiem robeža ir
pa vidu starp kustībām.

**IMU sinhronizācija braucienam.** Pogas sasaiste tiek rēķināta pret vecāka **pilno** BIN (`rx_bytes` attiecas uz to), bet
braucienam clock0 tiek ņemts lokāli (`imu_sync.local_clock0`): ja pogu pāri aptver ≥ 10 min, clock0(t) tiek aproksimēts
lineāri (XDK kristāla drifts, ~20–50 ppm → 70–180 ms stundā) un ņemts brauciena vidū; citādi — tuvāko pāru mediāna.
`sync_button.pair_presses` pieļauj spiedienu atstarpju kļūdu 0.2 s + 100 ppm no atstarpes, lai garā ierakstā tālie
spiedieni joprojām sapārotos. Mainot brauciena logu, XDK tiek izgriezts no jauna ar to pašu (pogai — pārrēķināto) clock0.

Pārējais API: pārskats `GET /api/recordings/<id>/overview`; RINEX `GET /api/trips/<id>/rinex.zip` (brauciena BIN izgriezums
paliek, tāpēc rezerves "griezt → PPK" `POST /api/trips/<id>/process {steps:[…]}` joprojām darbojas); augšupielāde
`POST /api/recordings/upload?name=LOG.BIN`, `POST /api/recordings/<id>/files?name=…[&kind=xdk|sync|video]`, `POST …/link`;
`POST /api/trips/<id>/sync/suggest {xdk}`; fūzija `GET /api/fusion/methods`, `GET /api/trips/<id>/fusion`;
`GET /api/trips/<id>/catalog`, `…/tracks?tracks=a,b`, `…/compare?tracks=ref,b,c`; video `POST /api/trips/<id>/video …`,
`GET …/video/position`, `…/video/tracks`, `…/video/stream`.
Trajektoriju id: `gnss:bestnav|fixed_ppk|float_ppk|dgps|observation`, `fusion:<avots>__<metode>`.
Visas atbildes: `{ok:true,…}` vai `{ok:false,error}` (400/500).

**Vairāki XDK žurnāli vienam GNSS ierakstam** (`positioning/import_folder.py`). GNSS loggeris ieraksta ilgāk nekā katrs XDK
žurnāls, un numuri nesakrīt (2026-11-30: LOG00001.BIN ↔ LOG_001..004, LOG00002 ↔ LOG_005..008, LOG00003 ↔ LOG_009).
`import-folder` arhivē BIN, apstrādā visu ierakstu, katram XDK žurnālam atrod GNSS ierakstu pēc pogu spiedienu atstarpēm
(alkatīgi: vispirms žurnāli ar visvairāk sapārotiem spiedieniem, GNSS spiedieni tiek "aizņemti", logi nepārklājas, vajag ≥ 2
pārus), izveido braucienu `XDK LOG_nnn` tieši XDK žurnāla logā, iestata pogas sinhronizāciju un palaiž fūziju. Kartē zem
ieraksta ir "Viss ieraksts" un katrs XDK gabals. Ja GNSS BIN XDK logā nav datu (LOG_008: GNSS loggeris pārstāja rakstīt
13:40), brauciens netiek veidots. Spiedieni, kuriem BIN vairs nav derīga laika, tiek datēti ar Pico pulksteni.

## PPK un griešanas secība

**Lēmums: vispirms PPK visam ierakstam, tad griezt, tad sapludināt.** "Griezt → PPK" paliek kā rezerve (brauciena kartītē
"Atsevišķi: …", CLI `split --separate`).

Kāpēc:
1. **Konverģence.** Fāzes PPK nesakritības (ambiguities) jāatrisina no nepārtrauktiem datiem. Izgriezts brauciens sāk no
   nulles, tātad brauciena sākums (starts — svarīgākā daļa) ir float. Visa ieraksta filtrs konverģē stāvēšanas laikā
   pirms starta un ienes atrisinājumu braucienā; `combined` (uz priekšu + atpakaļ) izmanto arī stāvēšanu pēc finiša.
2. **Viena bāzes stacija, viens aprēķins.** Bāzes RINEX (JURM: 245 MB dienā) RTKLIB nolasa vienreiz, nevis N reizes.
3. **Logu var mainīt bez PPK.** Izgriešana ir lēta, tāpēc brauciena robežas var precizēt (vai atrast automātiski no jauna)
   bez pārrēķina; IMU pogas sinhronizācija jau tāpat tiek rēķināta pret pilno BIN.
4. **Kvalitāte redzama katram braucienam.** No `.pos` Q vērtībām tiek saskaitīts fix/float % tieši brauciena logā
   (`ppk/ppk_quality.json`), un brīdinājums, ja fix < 50 %.

**Mērījums (2026-11-17, JURM bāze, ~9 km).** Skripts salīdzināja abas secības ar `forward` un `combined` filtru.

*LOG00043 (2026-05-19): ~6 min stāv, tad kustas* — tieši kamaniņu situācija (gaida startā). Brauciena logs 17:33:55–17:35:05;
pirmās 10 s rover vēl stāv, tāpēc patiesā pozīcija ir zināma (5 min statiskā vidējā, izkliede ~1 cm). 3D kļūda brauciena
sākumā (mediāna pirmajās 10 s):

| secība | filtrs | L1+L2+L5 | tikai L1 |
|---|---|---|---|
| **PPK visam ierakstam → griezt** | forward | **0.19 m** | **0.30 m** |
| **PPK visam ierakstam → griezt** | combined | **0.15–0.17 m** | **0.26 m** |
| griezt → PPK | forward | 1.9–2.3 m | 1.8 m (max 3.2) |
| griezt → PPK | combined | 0.8 m | 1.2 m |

Izgrieztā brauciena (L1, forward) 5 "fix" epohas no visa ieraksta risinājuma atšķīrās par ~4.9 m — kļūdaini fix pēc
aukstā starta.

*LOG00040 (2026-05-19, 7 min braukšana, tikai ~10 s stāvēšanas)*: 3 logi pa 75–90 s. Bez stāvēšanas nevienai secībai
nav, ar ko konverģēt: abas dod 0–40 % "fix" un savā starpā atšķiras par 1.5–3.5 m (izgrieztā loga ātrie "fix" pēc 1–2 s
ar pilno nesakrīt, t.i. ir aizdomīgi). `combined` visam ierakstam fix % palielināja 0.8 → 7.1 % (L1).

Tāpēc `config/rtklib_ppk_fixed.conf` un `rtklib_ppk_float.conf` tagad ir `pos1-soltype=combined` (bija `forward`).

### Kāpēc PPK reti iegūst fix (diagnoze 2026-11-17)

`solution.csv` ("fixed") failos pārsvarā ir float (LOG00040: 99 % Q=2; LOG00043: 0 % fix pat 5 min stāvot). Pārbaudīts:

| hipotēze | tests | rezultāts |
|---|---|---|
| konverteris bojā fāzi | LOG00013 ar pašreizējo konverteri | RINEX baitu līmenī = 2026-05-20 versija, kas deva 51 % fix → **nav regresijas** |
| fāzes zīme / lēcieni / LLI | code-minus-carrier, GF lēcieni, LLI skaits | zīme pareiza, lēcienu nav, LLI 1 no ~11 000 |
| OBSVMCMPB sliktāks par RANGE | tas pats LOG00040 BIN abos avotos | fāzes troksnis vienāds (6–16 mm) |
| konstelācija / GLONASS IFB / frekvences | tikai GPS, GPS+GAL, GPS+BDS, GLO AR on/off, L1, L1+L2(+L5) | ratio 1.0–1.4 visur |
| 20 Hz rover pret 1 Hz bāzi | `-ti 1`, `misc-timeinterp` | nemainās |
| jonosfēra 9 km bāzes līnijā | `ionoopt=est-stec` (+`est-ztd`) | nemainās |
| svari | `errphase` 8 mm, `eratio` 300/1000, fix-and-hold | GPS L1 ≤ 9 % fix |
| bāzes antenas augstums (`DELTA H 37.428`) | PPK augstums pret uztvērēja SPP | 30.3 m pret 27.8 m → bāzes koordinātas der |

**Cēlonis ir rover datu kvalitāte, nevis kods.** Stāvot (LOG00043) rover:
- kods (C − λL izkliede): 0.3–2 m L1, 1.5–4 m L2, bāzei 0.1–0.4 m;
- fāze (ģeometrijas brīvā kombinācija, 1 s solis): 3–13 mm, bāzei 0.5–1 mm;
- platjoslas ambiguities divās 2.5 min pusēs atšķiras par 0.3–1.7 cikliem — koda multipath nevidējas pat minūtēs.

Tas atbilst antenai bez zemes plaknes vai spēcīgai atstarojumu videi (automašīna, ēkas). Daži ieraksti fiksējas
(LOG00013 51 %, LOG00041 22 %, garākās fix sērijas 600–830 epohu), tātad ar labākiem apstākļiem ķēde strādā.

**Kas mainīts kodā:** `gnss_to_csv.convert_pos_to_csv` tagad saglabā RTKLIB Q kolonnās `q` un `position_type`
(fix → `NARROW_INT` 0.05 m, float → `NARROW_FLOAT` 0.3 m, dgps → `PSRDIFF` 0.8 m, single → `SINGLE` 2.5 m), un fūzija
(`sigma_for`) σ ņem katrai epohai. Agrāk "fixed" PPK saņēma 0.05 m visām epohām (LOG00043: 8117 no 8150 bija float).
Esošajiem ierakstiem tas sāk darboties pēc PPK pārrēķina ("Apstrādāt visu ierakstu").

**Ko darīt aparatūrā/mērījumos**, lai fix būtu biežāk: ģeodēziska vai vismaz zemes plaknes antena rover; antena pēc
iespējas tālāk no metāla un ķermeņa; ≥ 2–5 min stāvēšana atklātā vietā pirms starta (filtrs visa ieraksta PPK to izmanto);
tuvāka bāze (savs UM982 uz zināma punkta trases tuvumā) — Siguldas trase no JURM ir ~65 km, kas ar šādiem datiem fix nedos.

### GLONASS AR izslēgts (mērījums 2026-12-10) — pašreizējais labākais veids

**Lēmums:** visos `config/rtklib_ppk*.conf` ir `pos2-gloarmode=off`. GLONASS mērījumi joprojām tiek izmantoti,
tikai to fāzes nesakritības netiek fiksētas: UM982 un JURM ir dažādu ražotāju uztvērēji, un GLONASS (FDMA) starpfrekvenču
nobīdes starp tiem atšķiras, tāpēc GLONASS fix ir neuzticams un velk lejā arī pārējo sistēmu fix.

*LOG00013 (2026-05-12, 86 s, gandrīz stāv, JURM bāze), RINEX ar `--obs-profile full`, `rtklib_ppk_fixed.conf`:*

| konfigurācija | fix % |
|---|---|
| L1, visas sistēmas, `gloarmode=on` (iepriekšējā) | 52.6 |
| L1+L2 vai L1+L2+L5, visas sistēmas, `gloarmode=on` | 0.1 |
| L1+L2: tikai GPS / GPS+GLO / GPS+GAL / GPS+BDS | 69.6 / 25.7 / 88.0 / 92.0 |
| **L1, visas sistēmas, `gloarmode=off`** | **91.7** |
| L1+L2 / L1+L2+L5, visas sistēmas, `gloarmode=off` | 87.7 / 86.8 |

Fix pozīcijas starp neatkarīgām kombinācijām (piem., L1 visas sistēmas pret L1+L2 GPS+BDS) sakrīt 0.6–1.0 cm robežās
(p95 ≤ 1.2 cm, > 10 cm tikai 1–2 epohas no ~1400), tātad fix ir īsti. Vairākas frekvences īsā bāzes līnijā fix % nepalielina,
bet fix ir nedaudz ciešāki (0.6–0.8 cm pret 1.0 cm); garā bāzes līnijā (Sigulda–JURM ~65 km) L1+L2 būs vajadzīgs jonosfēras
dēļ — tad `pos1-frequency=2` un RINEX ar `--obs-profile full`, bet **tikai kopā ar `gloarmode=off`**. GPS L5 (tikai GPS:
L1+L2+L5 39.7 % pret L1+L2 69.6 %) strādā sliktāk nekā L2; iespējamais iemesls ir rover `L5Q` pret bāzes `L5X` (nepārbaudīts).

LOG00043 (slikta antena, sk. augstāk) ar jebkuru frekvenču skaitu un `gloarmode=on` fix nedeva (0–1 %, ratio ~1.0); L1+L2+L5
tur samazināja statiskās pozīcijas izkliedi par ~15–20 % (H std 0.062 → 0.051 m). Šis ir viens īss ieraksts labos apstākļos;
trasē ar lielu ātrumu fix būs mazāk.

## Ierobežojumi
- GPS→UTC 18 s (kā visā projektā; `BinIndex` ņem N4 headera leap, ja derīgs).
- PPK vajag RTKLIB (`.env`) un bāzes RINEX, kas pārklāj ieraksta laiku; bez tā `ppk` solis neizdodas, bet pārējie darbojas.
- Izgrieztie rezultāti ir precīzi brauciena logā (bez rezerves); filtra iesildīšanai logā jāiekļauj stāvēšana pirms starta
  (pogas robeža to dod automātiski).
- `observation + ekf_*` fūzija ir nestabila (trokšņaina single līkne, zems `forward_axis_r2`) — tas bija arī pirms
  braucienu sistēmas (LOG00005 visam ierakstam: 19 m RMS pret uztvērēju).

---

# Skriptu atsauce (UM982 rīki, viewer, IMU)


Python skriptu komplekts Unicore UM982 GNSS ierakstu savākšanai, arhivēšanai,
pārveidošanai un analīzei. Projekts apstrādā uztvērēja bināros ierakstus, veido
CSV un RINEX failus, aprēķina RTKLIB PPK risinājumus, atjauno kopējo viewer
datu kopu un ļauj kombinēt GNSS datus ar IMU mērījumiem.

## Iespējas

- UM982 datu ierakstīšana no seriālā/USB porta;
- ierakstu automātiska arhivēšana pēc GNSS laika;
- Unicore N4 ziņojumu eksportēšana uz CSV;
- UM982 BIN pārveidošana uz RINEX 3.03 vai 3.05;
- rover-only single, fixed PPK, float PPK un DGPS aprēķini ar RTKLIB;
- bāzes stacijas automātiska izvēle pēc RINEX laika pārklājuma;
- GNSS, PPK un IMU trajektoriju vizualizācija kartē;
- GNSS un IMU trajektorijas sapludināšana ar Kalmana filtru;
- lokāla pārlūka saskarne datu apstrādei un rezultātu salīdzināšanai.

## Ātrais starts

Priekšnosacījumi:

- Python 3.11 vai jaunāks;
- Git;
- RTKLIB 2.4.3 b34 `rnx2rtkp`, ja vajadzīgi single vai PPK aprēķini;
- interneta savienojums tiešsaistes karšu slāņu ielādei.

PowerShell:

```powershell
git clone <repozitorija-adrese>
cd src/positioning

python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

Copy-Item .env.example .env
```

`requirements.txt` ietver `pyserial`, kas vajadzīgs datu ierakstīšanai no
uztvērēja.

Minimālā darba plūsma jau saglabātam `.BIN` failam:

```powershell
# 1. Ievieto failu mapē in/, pēc tam arhivē.
python scripts/archive_in_recordings.py

# 2. Aizstāj <ieraksts> ar izveidotās out/ mapes nosaukumu.
python scripts/process_recording_all.py <ieraksts>

# 3. Atver apstrādes un rezultātu saskarni.
python scripts/viewer_server.py --port 8765
```

Pārlūkā atver `http://localhost:8765/app.html`.

### Braucienu datu analīze

Atver `http://localhost:8765/analysis.html` vai saiti **Datu analīze** skatītājā.
Pēc servera koda atjaunināšanas pārstartē `scripts/viewer_server.py`.
Lapa izmanto `out/` ierakstus, ļauj izvēlēties mēnesi un ierakstu un aprēķināt
mēneša salīdzinājumu. Tajā redzams punktu skaits un biežums, pozīcijas pieejamība,
laika iztrūkumi, satelīti, 3D nenoteiktība, uztvērēja vidējais 3D ātrums, virziena
kvalitāte un pēcapstrādes datu pieejamība. C/N₀ tiek nolasīts no RINEX 3 `S`
novērojumiem, ja tie ir pieejami; satelītu skaits netiek izmantots kā signāla
stipruma aizvietotājs. Pēcapstrādes punkti netiek pieskaitīti uztvērēja punktiem.
Aprēķini ir tikai lasīšanai, un to kešatmiņa atjaunojas, mainoties avota failiem.

## Projekta datu plūsma

```text
UM982 / IMU
    |
    +--> in/*.BIN ----------------------+
    |                                   |
    +--> in_imu/*                       v
                              archive_in_recordings.py
                                        |
                                        v
                              out/<ieraksts>/original/
                                        |
             +--------------------------+--------------------------+
             |                          |                          |
             v                          v                          v
          CSV dati                 RINEX OBS/NAV             viewer dati
             |                          |
             |                          +--> rover-only single
             |                          |
             |              base/rinex/ + rover RINEX
             |                          |
             |                          v
             |                    RTKLIB PPK/DGPS
             |                          |
             +------------+-------------+
                          v
                 viewer/ un GNSS+IMU
```

Galvenā vienība projektā ir viena ieraksta mape `out/<ieraksts>/`. Gandrīz
visiem skriptiem var padot tikai šīs mapes nosaukumu:

```powershell
python scripts/process_recording_all.py 20260503_132939Z_test_log_1
```

Var padot arī pilnu vai relatīvu ceļu:

```powershell
python scripts/process_recording_all.py out/20260503_132939Z_test_log_1
```

## Mapju struktūra

```text
.
|-- base/
|   |-- raw/                 # bāzes stacijas neapstrādātie dati
|   |-- rinex/<bāze>/        # PPK izmantotie bāzes RINEX faili
|   `-- notes/<bāze>/        # antenas, stacijas un importa piezīmes
|-- config/
|   |-- ppk.yaml             # RTKLIB izpildfaila un rezultātu konfigurācija
|   |-- rtklib_ppk_fixed.conf
|   |-- rtklib_ppk_float.conf
|   `-- rtklib_ppk_dgps.conf
|-- in/                      # jauni rover BIN ieraksti
|-- in_base/                 # ienākošas publisko bāzes staciju pakotnes
|-- in_imu/                  # jauni IMU BIN vai CSV ieraksti
|-- out/<ieraksts>/          # viena rover sesija un visi tās rezultāti
|-- scripts/                 # komandrindas rīki
|-- viewer/                  # ģenerētais skatītājs un vadības panelis
|-- .env.example
`-- requirements.txt
```

Vienas apstrādātas sesijas struktūra:

```text
out/<ieraksts>/
|-- original/
|   `-- LOG00001.BIN
|-- csv/
|   |-- bestnavxyz.csv
|   |-- bestnavxyz_filtered.csv
|   |-- location_heading_xyz.csv
|   |-- message_summary.csv
|   `-- records_index.csv
|-- rinex/
|   |-- LOG00001.26O
|   |-- LOG00001.26P
|   `-- LOG00001_conversion_report.txt
|-- ppk/
|   |-- observation_single.csv
|   |-- solution.csv
|   |-- solution_float.csv
|   |-- solution_dgps.csv
|   `-- ppk_report*.txt
|-- imu/
|   |-- raw/
|   |-- assignment.csv
|   `-- kalman_*.csv
`-- other/
    `-- process_all_report.txt
```

`in/`, `in_base/`, `in_imu/`, `out/`, bāzes staciju dati un ģenerētie
`viewer/data/` faili ir lokāli darba dati un netiek glabāti Git repozitorijā.

## Ieraksta iegūšana un arhivēšana

Tieša UM982 datu ierakstīšana:

```powershell
python scripts/capture/capture_um982_usb.py COM7 LOG00001.BIN
```

Ja faila nosaukums nav norādīts, skripts izveido
`in/capture_YYYYMMDD_HHMMSS.BIN`. Ierakstīšanu aptur ar `Ctrl+C`.

Jau esošu failu var vienkārši ievietot `in/`. Pēc tam:

```powershell
python scripts/archive_in_recordings.py
```

Arhivētājs:

- nolasa pirmo derīgo GPS laiku no N4/OEM paketes;
- izveido `out/YYYYMMDD_HHMMSSZ_<faila-nosaukums>/`;
- pārvieto oriģinālu uz `original/`;
- izveido rezultātu apakšmapes;
- ar SHA-256 pārbauda, vai identisks fails jau nav arhivēts;
- ja GNSS laiku nevar atrast, mapes nosaukumā izmanto lokālo laiku.

Pēc noklusējuma tiek arhivēti tikai `.BIN` faili. Citiem failiem:

```powershell
python scripts/archive_in_recordings.py --all-files
```

## Pilnā apstrāde

Ieteicamā galvenā komanda:

```powershell
python scripts/process_recording_all.py <ieraksts>
```

Tā secīgi:

1. eksportē Unicore N4 ziņojumus uz CSV;
2. izfiltrē rindas ar nulles koordinātām;
3. izveido RINEX OBS un NAV failus;
4. mēģina aprēķināt rover-only single risinājumu;
5. aprēķina PPK, ja padots `--base`;
6. atjauno kopējo `viewer/` datu kopu;
7. ieraksta visu soļu izvadi `other/process_all_report.txt`.

Vairāki vai visi ieraksti:

```powershell
python scripts/process_recording_all.py <ieraksts-1> <ieraksts-2>
python scripts/process_recording_all.py all
```

Pilnā apstrāde ar automātiski piemeklētu bāzes staciju:

```powershell
python scripts/process_recording_all.py all --base auto
python scripts/process_recording_all.py all --base auto:JURM
```

Noderīgas opcijas:

```text
--base <nosaukums|auto>       ieslēdz PPK aprēķinu
--ppk-mode <režīms>           all, fixed, float, dgps, both vai configured
--rinex-obs-source <avots>    izvēlas UM982 novērojumu ziņojumu
--skip-observation-single     izlaiž rover-only single aprēķinu
--skip-viewer-update          neatjauno viewer/
--rnx2rtkp <ceļš>             īslaicīgi pārraksta RTKLIB izpildfaila ceļu
```

Pilnu opciju sarakstu var apskatīt ar:

```powershell
python scripts/process_recording_all.py --help
```

## CSV un RINEX atsevišķi

Unicore N4 ziņojumu eksports:

```powershell
python scripts/converting/to_csv/unicore_n4_extract.py <ieraksts>
python scripts/converting/to_csv/filter_zero_coords.py <ieraksts>
```

Vispārīgais BIN, RTKLIB POS vai RINEX uz CSV pārveidotājs:

```powershell
python scripts/converting/to_csv/gnss_to_csv.py <ieraksts>
```

Pilnais RINEX 3.05 pārveidotājs:

```powershell
python scripts/converting/to_rinex/rinex305_toolkit/rinex305_toolkit/rinex305_conversion_full.py <ieraksts>
```

Automātiskā novērojumu avotu prioritāte ir:

```text
rangecmpb -> obsvmcmpb -> obsvmb -> rangeb
```

Master vai slave antenas avotu var norādīt manuāli:

```powershell
python scripts/converting/to_rinex/rinex305_toolkit/rinex305_toolkit/rinex305_conversion_full.py <ieraksts> --obs-source obsvmcmpb
python scripts/converting/to_rinex/rinex305_toolkit/rinex305_toolkit/rinex305_conversion_full.py <ieraksts> --obs-source obsvhcmpb --basename rover_slave
```

Atbalstītie avoti: `auto`, `rangeb`, `rangecmpb`, `obsvmb`, `obsvmcmpb`,
`obsvhb` un `obsvhcmpb`.

Rezultātā var tikt izveidoti:

```text
<nosaukums>.yyO    novērojumi
<nosaukums>.yyP    jaukta GNSS navigācija
<nosaukums>.yyN    GPS navigācija
<nosaukums>.yyG    GLONASS navigācija
<nosaukums>.yyC    BeiDou navigācija
<nosaukums>.yyL    Galileo navigācija
```

GPS nedēļa parasti tiek noteikta automātiski. `--date` vai `--gps-week` ir
vajadzīgs tikai tad, ja automātiskā noteikšana neizdodas.

## RTKLIB un PPK

Nokopē `.env.example` uz `.env` un norādi lokālo RTKLIB ceļu:

```dotenv
RTKLIB_VERSION="2.4.3 b34"
RTKLIB_RNX2RTKP_EXE="C:/tools/RTKLIB_2.4.3_b34/bin/rnx2rtkp.exe"
RTKLIB_CONFIG_FILE="config/rtklib_ppk_fixed.conf"
```

Linux vai macOS gadījumā pēc RTKLIB kompilēšanas ceļš parasti norāda uz:

```text
<RTKLIB>/app/consapp/rnx2rtkp/gcc/rnx2rtkp
```

`.env` satur konkrētās darbstacijas iestatījumus un nav jākomitē Git.

### Bāzes stacijas dati

Manuāli sakārtoti bāzes RINEX faili jāievieto:

```text
base/rinex/<bāzes-nosaukums>/
```

Publiskas stacijas pakotni no `in_base/` var importēt:

```powershell
python scripts/ppk/import_base_rinex.py <pakotnes-mape>
```

Imports atdala RINEX failus uz `base/rinex/<bāze>/`, piezīmes uz
`base/notes/<bāze>/` un izveido `import_report.txt`.

### PPK palaišana

```powershell
python scripts/ppk/run_ppk.py <ieraksts> --base <bāzes-nosaukums>
```

`--base` pieņem:

- mapes nosaukumu zem `base/rinex/`;
- pilnu ceļu uz bāzes RINEX mapi;
- `auto`, lai izvēlētos staciju pēc OBS laika pārklājuma;
- `auto:JURM` vai PowerShell pēdiņās `"auto|JURM"`, lai papildus filtrētu pēc
  stacijas nosaukuma.

Pēc noklusējuma `--mode all` aprēķina:

| Režīms | RTKLIB konfigurācija | Galvenie faili |
|---|---|---|
| fixed | `rtklib_ppk_fixed.conf` | `solution.pos`, `solution.csv` |
| float | `rtklib_ppk_float.conf` | `solution_float.pos`, `solution_float.csv` |
| dgps | `rtklib_ppk_dgps.conf` | `solution_dgps.pos`, `solution_dgps.csv` |

Tikai viens režīms:

```powershell
python scripts/ppk/run_ppk.py <ieraksts> --base auto --mode fixed
python scripts/ppk/run_ppk.py <ieraksts> --base auto --mode float
python scripts/ppk/run_ppk.py <ieraksts> --base auto --mode dgps
```

Rover-only risinājums bez bāzes:

```powershell
python scripts/ppk/run_observation_single.py <ieraksts>
```

Uztvērēja parastā risinājuma un fixed PPK salīdzinājums:

```powershell
python scripts/ppk/compare_ppk_to_regular.py <ieraksts>
```

Tas izveido `ppk/regular_vs_ppk.csv` un
`ppk/regular_vs_ppk_report.txt`.

## Skatītājs

Kopējā visu ierakstu viewer datu atjaunošana:

```powershell
python scripts/maps/build_recording_viewer.py
```

Pilnā lokālā saskarne:

```powershell
python scripts/viewer_server.py --host localhost --port 8765
```

Atver `http://localhost:8765/app.html`. Saskarne ļauj:

- izvēlēties ierakstu un ieslēgt/izslēgt trajektoriju slāņus;
- palaist CSV, RINEX, single, PPK vai pilnās apstrādes soli;
- pievienot IMU ierakstu;
- mainīt laika nobīdi un Kalmana filtra parametrus;
- salīdzināt vairākus GNSS, PPK un IMU rezultātus.

Serveris paredzēts lokālai lietošanai. Nepublicē to internetā bez papildu
autentifikācijas un drošības ierobežojumiem.

## IMU un Kalmana filtrs

### Manuāla laika sasaiste

Atver `http://localhost:8765/alignment.html` (navigācijā **Laika sasaiste**).
Pēc servera koda atjaunināšanas pārstartē `scripts/viewer_server.py`.
Izvēlies GNSS sesiju, pieejamu avotu un IMU failu, tad ielādē grafikus.
Abiem grafikiem ir kopīga laika ass: peles ritenis tuvina, vilkšana pārvieto logu.
IMU grafikā var izvēlēties asi; GNSS grafikā — horizontālo pārvietojumu no
sākuma, no koordinātām iegūtu ātrumu vai tā atvasinājumu.

Atzīmē vienu un to pašu notikumu katrā grafikā un nospied **Savietot atzīmes**.
Pozitīva nobīde novieto IMU sākumu vēlāk par pirmo GNSS punktu.
Nobīdi var precizēt skaitliski. **Saglabāt sasaisti** ieraksta
`out/<sesija>/imu/alignment_<avots>_<imu>.json`; šī pati failu/avota izvēle
atjauno saglabāto nobīdi. Lapa izveido CLI komandu ar `--imu-start-utc`, ko
izmantot turpmākajam Kalmana aprēķinam. Esošās apstrādes lapas iestatījumi
netiek automātiski pārrakstīti.

Grafiks saglabā signāla minimumu un maksimumu katrā ekrāna pikseļa intervālā.
Tuvinot izmanto pilnos mērījumus. Nekustīgam ierakstam ar kustības salīdzināšanu
nepietiek, lai noteiktu laika nobīdi. Ievades solis nav precizitātes garantija.

Ievieto IMU `.BIN` vai `.csv` failus `in_imu/`.

Atrodi ticamākās IMU un GNSS sesiju atbilstības pēc ilguma:

```powershell
python scripts/assign_imu_recording.py list --source bestnav
```

Piešķir IMU failu konkrētam GNSS ierakstam:

```powershell
python scripts/assign_imu_recording.py assign <ieraksts> brauciens_1.BIN
```

BIN fails tiek nokopēts uz `imu/raw/`, pārveidots uz CSV un reģistrēts
`imu/assignment.csv`.

GNSS un IMU Kalmana trajektorija:

```powershell
python scripts/imu_kalman.py <ieraksts> `
  --imu out/<ieraksts>/imu/brauciens_1.csv `
  --source fixed_ppk `
  --auto-align `
  --update-viewer
```

### Sapludināšanas algoritms (`scripts/gnss_imu_fusion.py`)

`imu_kalman.py` izmanto Kalmana filtru ar RTS izlīdzināšanu. IMU šeit ir tikai
3 asu akselerometrs (bez žiroskopa), tāpēc orientāciju no tā iegūt nevar:

- stāvoklis `[E, N, vE, vN, b]` (b ir akselerometra nobīde gar kustības virzienu);
- IMU dod paredzēšanu ar garenisko paātrinājumu. Kustības ass sensora koordinātās
  tiek noteikta automātiski (mazāko kvadrātu fits pret GNSS paātrinājumu), un
  gravitācijas daļa `g·sin(slīpums)` tiek atņemta, izmantojot GNSS augstuma profilu;
- GNSS pozīcija (un bestnav Doppler ātrums, ja ir) koriģē filtru reālajos GNSS
  mērījumu laikos, nevis interpolētos punktos;
- kļūdaini GNSS punkti tiek noraidīti ar innovācijas vārtiem (`outlier_gate_sigma`)
  un daļēji nosvērti ar Huber svaru (`huber_sigma`). Ja punkti tiek noraidīti ilgāk par
  `max_reject_duration_s`, filtrs tos pieņem atkal ar palielinātu nenoteiktību;
- ZUPT: kad GNSS ātrums un IMU trokšņi norāda uz stāvēšanu, ātrums tiek turēts uz 0;
- ja IMU neatbilst GNSS paātrinājumam (`forward_axis_r2 < min_axis_r2`, parasti
  nepareiza laika sasaiste), IMU tiek ignorēts un rezultāts ir tikai no GNSS.

**Noklusētie parametri** ir `config/fusion_defaults.json`. GNSS pozīcijas σ pēc noklusējuma
tiek ņemta no avota (`fixed_ppk` 0.05 m, `float_ppk` 0.3, `dgps` 0.8, `bestnav` pēc
`position_type`, `observation` 2.5). Izmaiņas var norādīt:

```powershell
# vienam palaidienam
python scripts/imu_kalman.py <ieraksts> --imu <imu> --source fixed_ppk `
  --position-sigma-m 0.1 --outlier-gate-sigma 4 --fusion-set smooth=false

# cits konfigurācijas fails
python scripts/imu_kalman.py <ieraksts> --imu <imu> --fusion-config my_fusion.json
```

Viewer cilnē Kalman tukši lauki **GNSS sigma / Accel noise / Update s** nozīmē
automātisko vērtību; **Fusion options** pieņem `key=value; key=value`.

**GNSS pārtraukuma tests.** `--gnss-outage 60:75` (sekundes no pārklāšanās sākuma)
noņem GNSS šajā logā un atskaitē parāda kļūdu pret noņemtajiem punktiem. Tā var
objektīvi novērtēt, vai IMU palīdz. Piemēram, pārtraukums taisnā posmā pie ~28 m/s
deva ~0.3 m kļūdu, bet pagriezienos (bez žiroskopa sānu kustība nav novērojama) kļūda
ir ievērojami lielāka.

Papildu izejas: `kalman_*.csv` tagad satur `sigma_e_m`, `sigma_n_m`, `bias_mps2`,
`gnss_status` (`used/downweighted/rejected/reacquired/outage/none`) un
`innovation_sigma`; `fusion_gnss_kalman_*.csv` saraksta katru GNSS epohu ar statusu.
Atskaites fails satur visus izmantotos parametrus.

**Svarīgi:** sapludināšanas kvalitāte ir ļoti atkarīga no pareizas IMU/GNSS laika
sasaistes. `--auto-align` ir ticams tikai ar korelāciju virs ~0.3; pārbaudi
`forward_axis_r2` (labs ≥ 0.5) atskaitē.

### GNSS + XDK (akselerometrs un žiroskops): `scripts/gnss_xdk_fusion.py`

Bosch XDK SD kartes ieraksti (`LOG_00N.CSV`: `t_ms`, `ax..az` mg, `gx..gz` mdps) satur arī
žiroskopu, tāpēc šis filtrs nestrādā plaknē kā `gnss_imu_fusion.py`, bet ir pilns
inerciālais filtrs (kļūdu stāvokļa Kalmana filtrs, ESKF) lokālajā ENU koordinātu sistēmā.

**Pāru atrašana.** XDK ierakstam nav absolūta laika, un ierakstu numuri nesakrīt ar GNSS
numuriem (īss `LOG_003` bija tikai ~1 s starts). Pāri un laika nobīde tiek atrasti pēc
*grozīšanās ātruma*: žiroskopa rotācija ap vertikāli (vertikāle no gravitācijas, tāpēc
XDK stiprinājums nav jāzina) salīdzināta ar GNSS ātruma vektora virziena maiņu.

```powershell
python scripts/xdk_imu.py --xdk <LOG_001.CSV> <LOG_004.CSV> ... --recordings <ieraksts1> <ieraksts2> ...
```

Izdrukā korelāciju matricu (labs pāris ≥ 0.9, un abu ierakstu ilgumi sakrīt).
2026-10-22 testam: GNSS LOG1↔XDK LOG_004 (0.95), LOG2↔LOG_005 (0.99), LOG3↔LOG_006 (0.95).

**Palaišana:**

```powershell
python scripts/gnss_xdk_fusion.py 20261021_150415Z_LOG00001 --xdk <ceļš>/LOG_004.CSV
python scripts/gnss_xdk_fusion.py <ieraksts> --xdk <XDK.CSV> --gnss-outage 60:80   # GNSS pārtraukuma tests
python scripts/gnss_xdk_fusion.py <ieraksts> --xdk <XDK.CSV> --gnss-only           # salīdzinājums bez XDK
```

Laika nobīde pēc noklusējuma tiek atrasta automātiski (`--time-offset-s` to aizstāj).
Rezultāts ir `out/<ieraksts>/imu/kalman_bestnav_<XDK>.csv` (20 Hz, ar `heading/pitch/roll`,
ātrumu un nobīdēm), tāpēc viewer to rāda kā parasto Kalman slāni.

**Algoritms.** Stāvoklis (16): pozīcija, ātrums, orientācija, akselerometra nobīde, žiroskopa
nobīde un akselerometra jutības kļūda. Katrs XDK paraugs (200 Hz) integrē žiroskopu
orientācijā un īpatnējo spēku ātrumā/pozīcijā; korekcijas:

- GNSS pozīcija un Doppler ātrums (3D) reālajās GNSS epohās, ar tiem pašiem vārtiem un
  Huber svaru kā `gnss_imu_fusion.py`;
- ZUPT + ZARU, kad GNSS rāda stāvēšanu (ZARU nolasa žiroskopa nobīdi no stāvoša žiroskopa;
  stāvēšana tiek uzskatīta par ticamu tikai, ja tā ilgst `zupt_guard_s` abās pusēs, jo
  Doppler ātrums kavējas pēc kustības sākuma);
- NHC (non-holonomic constraint): automašīna neslīd uz sāniem un nelec uz augšu. Tas notur
  virzienu starp GNSS epohām.

Sākuma virziens: kustības ass XDK koordinātās tiek atrasta ar to pašu GNSS paātrinājuma
fitu kā vecajā filtrā, virziens tiek paņemts no GNSS kursa kustības sākumā.
Parametri: `config/xdk_fusion_defaults.json`, pārrakstāmi ar `--fusion-set KEY=VALUE`.

**Pārbaude (10 GNSS pārtraukumi pa 20–30 s, 3 braucienos).** GNSS šajos logos tika noņemts un
filtra pozīcija salīdzināta ar noņemtajiem punktiem (atsauces σ ≈ 2.5 m):

| metode | RMSE mediāna | sliktākais logs |
|---|---|---|
| tikai GNSS (konstants ātrums) | 28 m | 65 m |
| vecais akselerometra filtrs | 1.3 m | 14 m (pagriezienā) |
| GNSS + XDK (šis filtrs) | 1.4 m | 7 m |

Taisnēs vecais filtrs ir tikpat labs (mediāna vienāda), bet pagriezienos tas nezina virzienu; žiroskops samazina sliktāko gadījumu uz pusi.
Atlikusī kļūda galvenokārt ir žiroskopa nobīdes precizitāte (~0.02 °/s dod ~0.4° pēc 20 s).

**Zināmie ierobežojumi.** RTS izlīdzinājums ir tikai pēc pieprasījuma (`--smooth`); netiek ņemta vērā XDK un GNSS
antenas atstarpe (lever arm); XDK magnetometrs un spiediens netiek izmantoti.

#### Laika sasaiste ar SYNC pogu

Abām ierīcēm (Pico GNSS reģistrētājs un XDK) var pievienot pogu, ko nospiež vienlaikus:

- Pico ([`src/gnss/src/um982_sd_logger.cpp`](../gnss/README.md)): poga starp **GP14 (kāja 19)** un **GND (kāja 18)**, ieraksts
  `SYNC00N.CSV`: `SYNC,<time_us>,<seq>,<rx_bytes>` (`rx_bytes` = vieta `LOG0000N.BIN` failā);
- XDK: `SYNC_00N.CSV`: `SYNC,<t_ms>,<seq>,<rows>`.

`scripts/sync_button.py` sasaista spiedienus pēc to atstarpēm (lieks vai atlecis spiediens vienā pusē netraucē),
GNSS spiedienu datē pēc uztvērēja laika pie `rx_bytes` un ar Pico pulksteni (tas ir precīzs starp spiedieniem)
izlīdzina. Rezultāts ir laiks, kad XDK pulkstenis rādīja 0. Skaita arī izkliedi starp pāriem un, ja ir, pārbauda
XDK spiediena laiku pret ierakstītās rindas `t_ms`.

```powershell
python scripts/process_sync.py --data-dir <mape ar gnss/ un xdk/> --log 5 --session <ieraksts>
python scripts/gnss_xdk_fusion.py <ieraksts> --xdk LOG_005.CSV --gnss-sync SYNC00005.CSV --xdk-sync SYNC_005.CSV   # --sync auto: poga
python scripts/gnss_xdk_fusion.py <ieraksts> --xdk LOG_005.CSV --sync yaw                                          # iepriekšējais veids
```

Piezīmes: SYNC faila galvenē rakstītais `log=` ir SD kartes numurs (ja faili pārsaukti, numurs nesakrīt ar faila
vārdu; pāri tiek veidoti pēc faila numura), un `rx_bytes` tiek salīdzināts ar `.BIN` izmēru.
2026-11-02/03 testā pogas laiks un yaw-rate korelācija atšķīrās par 43 ms.

#### XDK žurnāla piesaiste GNSS ierakstam (noklusējums)

Katram GNSS ierakstam var piesaistīt vienu vai vairākus XDK žurnālus ar to SYNC failiem; viens ir **noklusējums**:
GUI to iezīmē ar ★ un izvēlas automātiski, un skripti to izmanto, ja failu nenorāda. Jebkuru citu failu var izvēlēties
joprojām.

```powershell
python scripts/attach_xdk.py <ieraksts> --data-dir <mape ar gnss/ un xdk/> --log 5      # pievieno un saista pogas spiedienus
python scripts/attach_xdk.py <ieraksts> --list                                          # kas piesaistīts, SYNC stāvoklis
python scripts/attach_xdk.py <ieraksts> --set-default LOG_004.CSV                       # mainīt noklusējumu
python scripts/fusion_compare.py <ieraksts>                                             # izmanto noklusēto XDK + tā SYNC
python scripts/gnss_xdk_fusion.py <ieraksts>                                            # tāpat
```

Ko tas izveido ierakstā `out/<ieraksts>/`:

| fails | saturs |
|---|---|
| `imu/LOG_00N.CSV` | XDK žurnāla kopija |
| `sync/SYNC_00N.CSV`, `sync/SYNC0000N.CSV` | XDK un GNSS pogu spiedieni |
| `imu/imu_links.json` | noklusējums, kuri faili, kuram kuri SYNC faili, pogas sasaistes rezultāts (pāri, izkliede, drošums), pārklājums ar GNSS, brīdinājumi |

Pievienojot tiek pārbaudīts, vai SYNC spiedieni sasaistās, un vai XDK žurnāls pārklājas ar GNSS ierakstu (ja ne, tas
droši vien ir nepareizs pāris). Pazīmes: SYNC faila galvenē `log=` ir SD kartes numurs, kas var atšķirties no faila vārda.
Viewer: `alignment.html` 1. solī noklusējuma IMU ir ★ un iepriekšizvēlēts, tur ir arī "Padarīt par noklusējumu" un
"Pievienot XDK žurnālu šim ierakstam". Pēc servera koda izmaiņām `viewer_server.py` jāpārstartē.

**XDK galvenajā plūsmā (`alignment.html` 1.–6. solis).** Ja 1. solī izvēlas XDK žurnālu (iezīmēts "XDK (akselerometrs + žiroskops)"),
lapa pati pārslēdzas uz filtru ar žiroskopu (`gnss_xdk_fusion.py`), nevis 2D akselerometra filtru:
- 2. solis: laika nobīde jau ir no SYNC pogas (ja tā ir); meklēšana izmanto žiroskopa grozīšanās ātrumu un rāda pogu kā pirmo variantu;
- 3. solis: XDK iestatījumi (troksnis, žiroskopa/akselerometra nobīdes, ZUPT/ZARU, NHC, RTS);
- 4.–6. solis: tas pats aprēķins, saglabāšana, rezultāta kartes un salīdzināšana kā akselerometra failiem; rezultātā redzamas arī žiroskopa nobīdes.
Akselerometra bias profils XDK žurnālam netiek lietots.

#### Atsevišķi katram datu veidam, tad sapludināšana

| datu veids | skripts |
|---|---|
| GNSS (BIN → CSV, RINEX, single, PPK) | `scripts/archive_in_recordings.py`, `scripts/process_recording_all.py`; līknes pārskats: `scripts/gnss_curves.py <ieraksts>` |
| XDK (tīrīšana, kvalitāte, miera segmenti, žiroskopa nobīde) | `scripts/process_xdk.py LOG_005.CSV` |
| SYNC poga | `scripts/process_sync.py` |
| sapludināšana, visas kombinācijas | `scripts/fusion_compare.py` |

`gnss_curves.py` ielādē katru pieejamo GNSS līkni (`bestnav`, `observation`, `fixed_ppk`, `float_ppk`, `dgps`).
RTKLIB līkņu laiks ir GPS laiks (CSV to atzīmē kā UTC), tāpēc ielādē tiek atņemtas 18 s; atsevišķi pozīcijas
izlēcieni tiek izmesti; līknei bez Doppler ātrums tiek aprēķināts no pozīcijām (±1 s) un padots ar lielāku σ.

#### Visu līkņu un metožu salīdzinājums: `scripts/fusion_compare.py`

Katra GNSS līkne tiek sapludināta ar katru metodi (visās tiek izmantots XDK akselerometrs un žiroskops):

| metode | apraksts |
|---|---|
| `gnss_only` | konstanta ātruma filtrs, XDK netiek izmantots (atskaite) |
| `ekf_full` | pilnais ESKF: ZUPT+ZARU, NHC |
| `ekf_rts` | `ekf_full` + RTS izlīdzināšana atpakaļ |
| `ekf_zupt_only` / `ekf_nhc_only` / `ekf_free` | bez NHC / bez ZUPT / bez abiem |
| `ekf_nhc_forced` | NHC arī tad, ja kustības ass novērtējums ir vājš |
| `ekf_loose_imu` | 4x lielāks IMU troksnis, GNSS dominē |
| `accel2d_legacy` | vecais akselerometra 2D filtrs (bez žiroskopa) |

```powershell
python scripts/fusion_compare.py <ieraksts> --data-dir <mape ar gnss/ un xdk/> --log 5
python scripts/fusion_compare.py <ieraksts> --xdk LOG_005.CSV --gnss-sync SYNC00005.CSV --xdk-sync SYNC_005.CSV --curves bestnav,observation --methods ekf_full,ekf_rts,gnss_only
```

Izvade: `out/<ieraksts>/imu/compare_<XDK>/` ar `<līkne>__<metode>.csv`, `summary.csv/json` un `report.html`. Ar noklusējuma `--register` katrs variants tiek saglabāts arī kā parasts aprēķins (`kalman_*.csv` + DB), tāpēc visi ir `alignment.html` 6. solī un kartē; 4. solī ir poga "Aprēķināt visus variantus"
(visas trajektorijas vienā zīmējumā ar ieslēdzamiem slāņiem, metriku tabula, sinhronizācijas pārskats).
`--sync button|yaw|auto`, `--static auto|yes|no`, `--jobs N`, `--fusion-set KEY=VALUE`.

Kā spriest, kas ir tuvāk patiesībai:
- **Nekustīgs ieraksts** (automātiski atpazīts pēc Doppler ātruma): pareizā trajektorija ir punkts, tāpēc mēra
  izklaidi ap mediānu, ātruma RMS (patiesībā 0) un ceļa garumu. Filtrs tad izmanto ZUPT pēc IMU miera.
- **Kustība**: patiesības nav. Tiek noņemti 3 GNSS logi pa 10 s braukšanas laikā un mērīta kļūda pret noņemtajiem
  punktiem (prognoze bez GNSS); RTS kolonna ir izlīdzinātā kļūda. Papildus: trajektorijas nelīdzenums,
  attālums līdz citām GNSS līknēm (ar PPK tā ir labākā atsauce) un ātrums pret Doppler.
- NHC tiek automātiski izslēgts, ja kustības ass fita R² < `nhc_min_axis_r2` (0.10), jo tad XDK droši vien nav
  stingri nostiprināts; `process_xdk.py` to parāda kā "mean horizontal specific force varies between minutes".

### Sapludināšanas lapa un vairāki aprēķini

`http://localhost:8765/alignment.html` (navigācijā **Sapludināšana**) ir grafiska saskarne sešos soļos:
dati, laika sasaiste (automātiska meklēšana + savietošana ar roku), iestatījumi ar paskaidrojumiem,
aprēķins, rezultāts un aprēķinu salīdzināšana. Pēc servera koda atjaunināšanas pārstartē `scripts/viewer_server.py`.

Vienam GNSS ierakstam (tam pašam avotam un IMU) var izveidot cik vien vēlies aprēķinu ar dažādiem
iestatījumiem. Katrs aprēķins tiek saglabāts atsevišķi:

- faili `out/<ieraksts>/imu/kalman_<avots>_<imu>_<laiks>.csv` (un `…_report.txt`, `fusion_gnss_….csv`);
- iestatījumi, rezultātu metrikas, nosaukums un piezīme datubāzē `out/fusion_runs.sqlite`
  (SQLite; to var atvērt ar jebkuru SQLite rīku, tabula `fusion_runs`).

6. solī vari atzīmēt vairākus aprēķinus un redzēt to trajektorijas vienā attēlā, salīdzināt metrikas,
pārdēvēt tos, pievienot piezīmes, **ielādēt aprēķina iestatījumus atpakaļ 3. solī** un dzēst aprēķinu
(tiek dzēsti arī tā faili). Vecāki `kalman_*.csv` faili bez datubāzes ieraksta tiek rādīti tikai
apskatei.

Akselerometra bias kalibracija no statiska IMU ieraksta:

```powershell
python scripts/imu_bias_calibration.py in_imu/static.BIN `
  --profile static_table `
  --start-s 2 `
  --end-s 60
```

Pilna IMU pēcapstrādes profila kalibrācija (bias + drift/ZUPT iestatījumi) no nekustīga brauciena:

```powershell
python scripts/imu_processing_profile.py in_imu/brauciens_5.BIN `
  --profile from_static_brauciens_5 `
  --recording out/20260521_125445Z_LOG00005 `
  --start-s 2 `
  --end-s 60
```

Profils tiek saglabats `config/imu_processing_profiles.csv`. Pec tam to var pielietot
Kalman vai IMU diagnostikas aprēķinam (viewer: izvēlies profilu un Calculate Kalman):

```powershell
python scripts/imu_kalman.py <ieraksts> `
  --imu out/<ieraksts>/imu/brauciens_1.csv `
  --source bestnav `
  --accel-bias -0.0457,0.0338,0.5442 `
  --drift-correct `
  --static-speed-mps 0.2 `
  --accel-residual-gate-mps2 0.065 `
  --update-viewer
```

Vai viewer dashboard IMU cilnē: **Calibrate from static recording** → izvēlies to pašu **IMU processing profile** uz kustīgā brauciena → **Calculate Kalman with profile**.

Vecais bias-only fails joprojām lasās kā migrācija uz processing profiliem.

GNSS avoti:

- `bestnav` - uztvērēja koordinātas;
- `fixed_ppk` - `ppk/solution.csv`;
- `float_ppk` - `ppk/solution_float.csv`;
- `dgps` - `ppk/solution_dgps.csv`;
- `observation` - `ppk/observation_single.csv`.

Laika sasaistes varianti:

```text
--time-offset-s N       IMU sākums = GNSS sākums + N sekundes
--imu-start-utc <laiks> absolūts IMU sākuma UTC laiks
--auto-align            nobīdes meklēšana pēc kustības korelācijas
```

Galvenie rezultāti:

```text
imu/kalman_<avots>_<imu>.csv
imu/imu_dead_reckoning_<avots>_<imu>.csv
imu/imu_drift_corrected_<avots>_<imu>.csv
```

Drift korekcija pirms Kalman (pēc noklusējuma ieslēgta): residual gate + ZUPT, kad GNSS ātrums ≈ 0.
Parametri: `--static-speed-mps`, `--accel-residual-gate-mps2`, `--no-drift-correct`.

Zemas `--auto-align` pārliecības gadījumā rezultāts jāpārbauda pret zināmu
`--time-offset-s` vai `--imu-start-utc`.

## Papildu rīki

| Skripts | Uzdevums |
|---|---|
| `scripts/archive_in_recordings.py` | arhivē jaunus rover ierakstus |
| `scripts/session_paths.py` | kopīgās sesiju ceļu funkcijas |
| `scripts/gnss_track_utils.py` | kopīgās GNSS/PPK trajektoriju un RTKLIB helper funkcijas |
| `scripts/capture/capture_um982_usb.py` | ieraksta UM982 seriālos datus |
| `scripts/converting/to_csv/unicore_n4_extract.py` | eksportē N4 ziņojumus uz CSV |
| `scripts/converting/to_csv/filter_zero_coords.py` | izmet nulles koordinātu rindas |
| `scripts/converting/to_csv/gnss_to_csv.py` | vispārīgs GNSS/POS uz CSV rīks |
| `scripts/converting/filter_recording_messages.py` | izveido BIN kopiju bez norādītiem ziņojumu ID |
| `scripts/ppk/import_base_rinex.py` | importē bāzes stacijas pakotni |
| `scripts/ppk/run_ppk.py` | palaiž RTKLIB PPK/DGPS |
| `scripts/ppk/run_observation_single.py` | aprēķina rover-only single risinājumu |
| `scripts/ppk/compare_ppk_to_regular.py` | salīdzina uztvērēja un PPK koordinātas |
| `scripts/maps/build_recording_viewer.py` | atjauno visu sesiju skatītāju |
| `scripts/assign_imu_recording.py` | piesaista IMU failu GNSS sesijai |
| `scripts/imu_kalman.py` | veido GNSS+IMU trajektoriju |
| `scripts/ImuBinToCSV.py` | atsevišķi dekodē IMU BIN uz CSV tekstu |
| `scripts/viewer_server.py` | palaiž lokālo saskarni un API |
| `scripts/process_recording_all.py` | izpilda galveno pilno darba plūsmu |
| `scripts/simulate_interference.py` | izveido sintētiski traucētas ieraksta kopijas (5 līmeņi) |

Piemērs BIN ziņojumu filtrēšanai:

```powershell
python scripts/converting/filter_recording_messages.py <ieraksts> `
  --output-name <jauns-ieraksts> `
  --remove-ids 138,139
```

### Sintētiski traucēti ieraksti (`scripts/simulate_interference.py`)

Izveido ieraksta kopijas, it kā GNSS signālu būtu traucējis jammer. Traucējumi tiek ierakstīti pašā BIN failā, tāpēc
CSV, RINEX, single un fūzija tiek pārrēķināti no traucētajiem datiem. IMU/XDK, XDK SYNC un video paliek nemainīti.
Zaudētie novērojumi BIN failu saīsina, tāpēc GNSS `SYNCnnnnn.CSV` pogu `rx_bytes` tiek pārrēķināti uz jaunajām baitu
pozīcijām (kā īsts traucēts uztvērējs sūtītu mazāk baitu). Citādi pogu laiki un līdz ar to XDK laika līnija nobīdītos;
skripts pēc katras kopijas pārbauda, ka pogu sinhronizācija sakrīt ar oriģinālu (`[OK] button sync ... +0.0 ms`).

```powershell
python scripts/simulate_interference.py 20261103_231217Z_LOG00005 --process            # visi 5 līmeņi
python scripts/simulate_interference.py 20261103_231217Z_LOG00005 --levels 4 --force   # pārraksta vienu
```

| Līmenis | Epizodes | Ilgums | Max C/N0 kritums | Fons |
|---|---|---|---|---|
| `1_viegls` | 1 | 20 s | 8 dB | 0 dB |
| `2_merens` | 2 | 30 s | 15 dB | 0 dB |
| `3_videjs` | 3 | 40 s | 21 dB | 1 dB |
| `4_stiprs` | 3 | 60 s | 28 dB | 3 dB |
| `5_loti_stiprs` | 4 | 75 s | 36 dB | 5 dB |

Epizodes ir izkārtotas brauciena laikā (BESTNAV ātrums > 2 m/s). Signāls zūd zem 25 dB-Hz (atgūst virs 28 dB-Hz), fāze
zūd zem 30 dB-Hz (lock laiks sākas no jauna = cycle slip), koda troksnis aug kā 1/√(C/N0). Ja paliek mazāk par 5
satelītiem, BESTNAV/BESTNAVXYZ ir `INSUFFICIENT_OBS`/`NONE`, citādi tiem pieliek Gauss-Markov kļūdu, un UNIHEADING
kļūst nederīgs. Katrā kopijā `interference/interference.json` (parametri, epizodes, statistika) un
`interference/truth.csv` (10 Hz: kritums dB, satelīti, ieliktā kļūda), lai metožu rezultātus var salīdzināt ar zināmo
traucējumu. Ieraksti ir **sintētiski**, nav reāli izmērīti.

## Konfigurācija

Aktuālajai darba plūsmai svarīgi faili:

- `.env` - lokālais RTKLIB izpildfaila ceļš;
- `config/ppk.yaml` - PPK rezultātu failu nosaukumi un `.env` mainīgo saites;
- `config/rtklib_ppk_fixed.conf` - kinemātisks risinājums ar ambiguity resolution;
- `config/rtklib_ppk_float.conf` - kinemātisks float risinājums;
- `config/rtklib_ppk_dgps.conf` - koda diferenciālais rezerves risinājums.

`config/project.yaml` un `scripts/pipeline/process_trip.py` pieder vecākai
cauruļvada versijai. `process_trip.py` tikai izvada novecošanas ziņojumu un
norāda uz `scripts/process_recording_all.py`.

## Problēmu novēršana

**`No .BIN file found`**

Pārbaudi, vai sesijā ir tieši viens fails zem
`out/<ieraksts>/original/`.

**`Could not find a receiver CSV`**

Vispirms palaid `unicore_n4_extract.py` un `filter_zero_coords.py` vai pilno
`process_recording_all.py`.

**`No module named serial`**

```powershell
python -m pip install -r requirements.txt
```

**RTKLIB izpildfails nav atrasts**

Pārbaudi `RTKLIB_RNX2RTKP_EXE` vērtību `.env` vai izmanto
`--rnx2rtkp <pilns-ceļš>`.

**Automātiski netiek atrasta bāzes stacija**

Pārbaudi, vai rover un bāzes OBS failu `TIME OF FIRST OBS` un
`TIME OF LAST OBS` intervāli pārklājas. Vajadzības gadījumā norādi bāzes mapi
manuāli.

**PPK rezultāts izskatās nekorekts**

Izlasi `ppk/ppk_report*.txt` un `rnx2rtkp_stderr*.txt`. Pārbaudi bāzes stacijas
koordinātas, antenas informāciju, RINEX laika pārklājumu, izmantoto novērojumu
avotu un RTKLIB konfigurāciju. `solution.csv` esamība pati par sevi negarantē
derīgu fixed risinājumu.

## Piezīmes izstrādei

- Skripti ir paredzēti palaišanai no projekta saknes.
- Katrai sesijai `original/` mapē jābūt tieši vienam rover `.BIN` failam.
- Ģenerētie un lielie mērījumu faili netiek komitēti Git.
- Pirms būtiskām izmaiņām pārbaudi komandas ar `--help`.
- Projektā pašreiz nav automatizētu testu komplekta.
- Repozitorijā nav norādīta atsevišķa licence.
