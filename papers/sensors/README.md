# Analysis scripts: luge sensor system paper (P1)

Scripts that produce the figures and numbers of the article on the on-sled sensor system.
The run data are not public (agreements with the athletes), so the scripts cannot be run
without them. They document how every reported number was computed.

| Script | Produces |
|---|---|
| `make_figs.py` | run overview, curve loads vs. the designer's forecast, start phase, sampling statistics (`stats.txt`) |
| `endaq_peaks.py` | curve-load peaks from the commercial reference logger (enDAQ), compared with ours (`endaq_stats.txt`); needs `idelib` |
| `strain_runs.py` | strain-gauge results, Sigulda 16 March 2026 (`Fig_strain_runs.pdf`, `strain_stats.txt`) |

`make_figs.py` reads the data locations and the designer's per-curve forecast from
`local_data.py`, which is not published; `local_data.example.py` shows its format.

Requirements: Python 3 with numpy, scipy and matplotlib. Run from the papers working folder,
for example `python3 -I paper_sensors/figs/make_figs.py`.
