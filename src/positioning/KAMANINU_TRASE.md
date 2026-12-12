# Siguldas kamaniņu trase: trajektorija no IMU

Trase ir `viewer/sigulda_trase.js` (ass līnija © OpenStreetMap autori, ODbL; fotoelementi pēc FIL skices; augstums novērtēts).
Lapas `kamaninas3d.html` (3D) un `kamaninas.html` (2D) rāda trasi; ja ir vietējie dati `viewer/data/kamaninas.js`, arī braucienus.

## Viena brauciena trajektorija

Vajag XDK žurnālu, hronometra starta laiku un brauciena ilgumu (vīriešu starts, finišs 1200 m):

```
python scripts/sled_run.py LOG_002.CSV --starts 127.85 --ilgums 49.094 --skats
python scripts/sled_run.py LOG_002.CSV --starts 12:01:43 --zurnala-sakums 11:59:35.2 --ilgums 49.094 --skats
```

`--starts` ir žurnāla sekundes vai pulksteņa laiks; otrajā gadījumā vajag laiku, kad žurnāla `t_ms` bija 0. Starts var būt neprecīzs
par ~1 s (`--starta-kluda 1`). Ja zināmi starplaiki, pievieno `--foto 259.2=17.26`. Rezultāts ir `LOG_002_trajektorija.csv`,
`--skats` to pievieno abām lapām. Pārējās opcijas: `--help`.

## Kas ir izmērīts un kas pieņemts

- Sānsvere un garensvere: no IMU.
- Vieta trasē un ātrums: IMU virziena maiņas saskaņotas ar trases līkumiem, piesaistītas startam un finišam. Trijos pārbaudes
  braucienos atšķirība no varianta ar visiem starplaikiem bija ap 1,5 m vidēji un līdz 7 m; ātrumam pie finiša līdz 13 km/h.
  Pēc finiša kļūda var būt desmitiem metru.
- Līnija no augšas: trases ass. Novietojums trases platumā nav izmērīts.
- Augstums: trases profils, pieskaņots 117 m startā un 18 m finišā; nav šī brauciena mērījums.

`scripts/sled_track_fit.py` ir pilnā metode vairākiem braucieniem ar visiem starplaikiem un iestatījumu failu.
