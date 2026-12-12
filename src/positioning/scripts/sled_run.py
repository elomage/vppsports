#!/usr/bin/env python3
"""Viena kamanu nobrauciena trajektorija Siguldas trasē no IMU (XDK) žurnāla, starta laika un brauciena ilguma.

    python scripts/sled_run.py LOG_002.CSV --starts 127.85 --ilgums 49.094
    python scripts/sled_run.py LOG_002.CSV --starts 12:01:43 --zurnala-sakums 11:59:35.2 --ilgums 49.094 --skats

--starts          hronometra starts: sekundes no žurnāla t_ms nulles vai pulksteņa laiks HH:MM:SS (tad vajag --zurnala-sakums)
--ilgums          hronometra laiks no starta līdz finišam, s
--zurnala-sakums  pulksteņa laiks, kad žurnāla t_ms = 0 (XDK pats pulksteņa laiku neieraksta)
--foto M=S        starplaiks, ja zināms, piemēram --foto 259.2=17.26 --foto 600.25=30.24 (precīzāk)
--starta-kluda    cik droši zināms starts, s (noklusējums 0.5)
--skats           pievieno braucienu lapām kamaninas.html un kamaninas3d.html

Pirms starta kamanām kādas 5 s jāstāv nekustīgi (no tā nosaka slīpumu un žiroskopa nobīdi). Nekustīgo posmu un apstāšanos atrod
automātiski; ja atrod nepareizi, norādi --nekustigs A B un --stop T (žurnāla sekundēs).
Rezultāts: <žurnāls>_trajektorija.csv. Vieta ir uz trases ass; augstums ir no trases profila, nevis šī brauciena mērījums.
"""
from __future__ import annotations
import argparse, csv, json, re, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
from sled_track_fit import HZ, curves, imu_heading, solve, track
from xdk_imu import load_xdk

VIEWER = Path(__file__).resolve().parents[1] / "viewer"
PUSH_S = 2.35     # kamanas sāk kustēties tik sekundes pirms hronometra
# Tipisks nobrauciens (laika daļa no starta līdz finišam -> metri): tikai sākuma minējums, rezultātu nosaka IMU un finišs.
TYPICAL = [(0.0, 25), (.351, 259.2), (.426, 344.8), (.616, 600), (.804, 889), (.902, 1050), (1.0, 1200)]


def read_js(path: Path, name: str) -> dict:
    return json.loads(re.search(rf"const {name}\s*=\s*(\{{.*\}});", path.read_text(encoding="utf-8"), re.S).group(1))


def clock_s(text: str) -> float:
    h, m, s = text.split(":"); return int(h) * 3600 + int(m) * 60 + float(s)


def hhmmss(sec: float) -> str:
    ms = round(sec * 1000) % 86_400_000; return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


def quietest(x, t0: float, t1: float, width: float) -> tuple[float, float]:
    """Klusākā loga sākums posmā [t0, t1] un žiroskopa svārstības tajā, °/s."""
    best = None
    for a in np.arange(t0, t1 - width, .1):
        m = (x.t >= a) & (x.t < a + width)
        if m.sum() < 20 * width: continue
        q = float(np.degrees(x.gyro[m].std(0).max()))
        if best is None or q < best[1]: best = (a, q)
    if best is None: raise SystemExit(f"Žurnālā nav datu posmā {t0:.1f}–{t1:.1f} s; pārbaudi --starts.")
    return best


def find_stop(x, fin: float) -> float | None:
    """Apstāšanās = slieču vibrācija (akselerometra izmaiņa starp paraugiem) pazūd uz 1 s."""
    for a in np.arange(fin + 3, min(x.t[-1] - 1, fin + 40), .1):
        m = (x.t >= a) & (x.t < a + 1)
        if m.sum() > 20 and np.sqrt((np.diff(x.acc[m], axis=0) ** 2).mean()) < 2.0: return float(a)
    return None


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("zurnals", type=Path); ap.add_argument("--starts", required=True); ap.add_argument("--ilgums", type=float, required=True)
    ap.add_argument("--zurnala-sakums"); ap.add_argument("--foto", action="append", default=[], metavar="M=S")
    ap.add_argument("--starta-kluda", type=float, default=.5); ap.add_argument("--nekustigs", type=float, nargs=2, metavar=("A", "B"))
    ap.add_argument("--atraviens", type=float, help="kustības sākums, žurnāla s"); ap.add_argument("--stop", type=float, help="apstāšanās, žurnāla s")
    ap.add_argument("--finiss-m", type=float, default=1200.0); ap.add_argument("--izvade", type=Path, help="mape rezultātam (noklusējums: žurnāla mape)")
    ap.add_argument("--nosaukums"); ap.add_argument("--skats", action="store_true"); a = ap.parse_args(argv)
    if not 30 <= a.ilgums <= 120: raise SystemExit("--ilgums jābūt hronometra laikam sekundēs (30–120).")
    base = clock_s(a.zurnala_sakums) if a.zurnala_sakums else None
    if ":" in a.starts:
        if base is None: raise SystemExit("Ja --starts ir pulksteņa laiks, vajag arī --zurnala-sakums.")
        z0 = (clock_s(a.starts) - base) % 86400
    else: z0 = float(a.starts)
    x = load_xdk(a.zurnals); name = a.nosaukums or a.zurnals.stem; fin = z0 + a.ilgums
    if not x.t[0] + 5 < z0 < fin < x.t[-1]: raise SystemExit(f"Brauciens {z0:.1f}–{fin:.1f} s neietilpst žurnālā ({x.t[0]:.1f}–{x.t[-1]:.1f} s).")
    on = a.atraviens if a.atraviens is not None else z0 - PUSH_S
    if a.nekustigs: still = tuple(a.nekustigs)
    else:
        s0, q = quietest(x, max(x.t[0], on - 40), on - 1, 5.0); still = (s0, s0 + 5.0)
        if q > 3: print(f"BRĪDINĀJUMS: pirms starta nav nekustīga posma (svārstības {q:.1f} °/s); slīpums var būt neprecīzs.")
    stop = a.stop or find_stop(x, fin)
    if stop is None: raise SystemExit("Apstāšanos pēc finiša neatradu; norādi --stop (žurnāla sekundēs).")
    trase = read_js(VIEWER / "sigulda_trase.js", "TRASE"); T = track(trase["centerline"])
    foto = sorted([tuple(map(float, f.split("="))) for f in a.foto] + [(a.finiss_m, a.ilgums)], key=lambda q: q[1])
    t, psi, roll, wz, pitch = imu_heading(x, still, on, stop + 2); tt = np.arange(on - 1, stop + 1, 1 / HZ); p = np.interp(tt, t, psi)
    known = {m: s for m, s in foto}; init = [(on, 20.0)] + [(z0 + known.get(m, f * a.ilgums), m) for f, m in TYPICAL] + [(stop, a.finiss_m + 115)]
    f = solve(dict(T, tt=tt, psi=p - p[0], on=on, stop=stop, z0=z0, splits=[s for _, s in foto], pos=[m for m, _ in foto], init=init, sig_zero=a.starta_kluda), range(len(foto)))
    mv = np.flatnonzero((f["t"] > on) & (f["t"] < stop)); ts, s, v = f["t"][mv], f["s"][mv], np.abs(f["v"][mv]) * 3.6
    rms = float(np.sqrt((f["resid"][mv] ** 2).mean())); rl, pt = np.interp(ts, t, roll), np.interp(ts, t, pitch)
    num = np.zeros(len(s), int); cv = [c for c in curves(s, rl) if s[c[0]] < a.finiss_m]
    for k, (i, j, _) in enumerate(cv, 1): num[i:j] = k
    z = np.interp(s, *zip(*trase["profile"])); la, lo = np.interp(s, T["S"], T["lat"]), np.interp(s, T["S"], T["lon"])
    rows = [dict(xdk_t_s=round(float(ts[k]), 3), laiks=hhmmss(base + ts[k]) if base is not None else "", tablo_s=round(float(ts[k] - f["zero"]), 3),
                 s_m=round(float(s[k]), 1), lat=round(float(la[k]), 7), lon=round(float(lo[k]), 7), augstums_m=round(float(z[k]), 1), v_kmh=round(float(v[k]), 1),
                 sansvere_deg=round(float(rl[k]), 1), garensvere_deg=round(float(pt[k]), 1), viraza=int(num[k]) or "") for k in range(len(s))]
    out = (a.izvade or a.zurnals.parent) / f"{name}_trajektorija.csv"; out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    print(f"{name}: nekustīgs {still[0]:.1f}–{still[1]:.1f} s, atrāviens {on:.2f} s, hronometra starts {f['zero']:.2f} s (dots {z0:.2f}), apstāšanās {stop:.1f} s")
    print(f"  vmax {v.max():.0f} km/h, virāžas {len(cv)} (trasē 16), virziena atlikums {rms:.1f}° -> {out}")
    if rms > 8 or len(cv) != 16: print("BRĪDINĀJUMS: IMU slikti sakrīt ar trasi; pārbaudi starta laiku, ilgumu un nekustīgo posmu.")
    if a.skats:
        js = VIEWER / "data" / "kamaninas.js"; js.parent.mkdir(exist_ok=True)
        data = read_js(js, "DATA") if js.is_file() else {**trase, "rides": {}}
        data["rides"][name] = [[q["lat"], q["lon"], q["laiks"] or f"{q['xdk_t_s']:.1f} s", q["v_kmh"], q["s_m"], q["tablo_s"], q["sansvere_deg"], q["viraza"], q["garensvere_deg"], q["augstums_m"]] for q in rows[::2]]
        js.write_text("const DATA=" + json.dumps(data) + ";", encoding="utf-8"); print("  pievienots skatam: kamaninas3d.html, kamaninas.html")


if __name__ == "__main__":
    main()
