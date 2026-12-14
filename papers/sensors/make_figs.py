#!/usr/bin/env python3
"""Figures and numbers for P1 (sensor system paper).

Reads field data from ../../proj/data (read-only) and writes PDF figures and a
stats file into this directory. Only short fragments and derived quantities
are plotted; raw runs are not redistributed.

Run from anywhere:  python3 -I paper_sensors/figs/make_figs.py
"""
import io
import zipfile
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy.signal import butter, filtfilt, find_peaks

HERE = Path(__file__).resolve().parent
DATA = HERE.parent.parent / "proj" / "data"
OUT = HERE

SENS = 51200.0        # ADXL357, +/-10 g range: LSB per g (datasheet typ.)
FULL = 524287         # 20-bit signed full scale -> saturation
FS = 500.0            # resampling rate, Hz

plt.rcParams.update({
    "font.size": 8, "axes.labelsize": 8, "legend.fontsize": 7,
    "xtick.labelsize": 7, "ytick.labelsize": 7, "lines.linewidth": 0.8,
    "pdf.fonttype": 42, "axes.grid": True, "grid.alpha": 0.3,
})
MM = 1 / 25.4
COLS = ["#1b6ca8", "#d1495b", "#2a9d8f", "#6c4f9c"]   # colour-blind-safe-ish
LS = ["-", "--", "-.", ":"]


# ---------------------------------------------------------------- loading
def load_txt_from_zip(zpath, name):
    with zipfile.ZipFile(zpath) as z:
        a = np.loadtxt(io.BytesIO(z.read(name)), delimiter=",")
    return a[:, 0], a[:, 1:].astype(float)


def load_bin(path):
    """ADXL357 logger binary: packed records <u4 t_us, <i4 x, <i4 y, <i4 z>."""
    a = np.fromfile(path, dtype="<i4").reshape(-1, 4)[1:]
    return a[:, 0].astype(np.uint32) / 1e6, a[:, 1:].astype(float)


def resample(t, x):
    tu = np.arange(t[0], t[-1], 1 / FS)
    return tu, np.column_stack([np.interp(tu, t, x[:, c]) for c in range(x.shape[1])])


def lowpass(x, fc):
    b, a = butter(4, fc / (FS / 2), "low")
    return filtfilt(b, a, x, axis=0)


def march_runs():
    z = DATA / MARCH_ZIP
    return [(f"M{i}", *load_txt_from_zip(z, f"brauciens_{i}.txt")) for i in range(1, 5)]


def dec_runs():
    d = DATA / DEC_DIR
    names = ["brauciens.BIN"] + [f"brauciens_{k}.BIN" for k in range(2, 8)]
    return [(f"D{i+1}", *load_bin(d / n)) for i, n in enumerate(names)]


# ------------------------------------------------- homologation forecast
# FORECAST: (curve, Sx entrance [m], length [m], V_entrance [km/h], V_exit [km/h], maxG) per curve,
# from the designer's pre-homologation extract; with MARCH_ZIP and DEC_DIR it is read from
# local_data.py, which is not public (see local_data.example.py).
import sys  # noqa: E402
sys.path.insert(0, str(HERE))   # python -I does not add the script's folder
from local_data import FORECAST, MARCH_ZIP, DEC_DIR  # noqa: E402
HIGH = [6, -7, 8, -10, 11, -14, -15, 16]   # curves with forecast maxG >= 2 g


def forecast_mid_times():
    """Approximate time at curve mid-point, from Sx and forecast speeds."""
    t, out = 0.0, {}
    for i, (c, sx, L, ve, vx, g) in enumerate(FORECAST):
        vmid = (ve + vx) / 2 / 3.6
        out[c] = (t + (L / 2) / vmid, g)
        if i + 1 < len(FORECAST):
            nxt = FORECAST[i + 1]
            t += (nxt[1] - sx) / (((ve + vx) / 2 + nxt[3]) / 2 / 3.6)
    return out


# ------------------------------------------------------------- analysis
def curve_peaks(t, g):
    tu, gu = resample(t, g / SENS)
    res = np.linalg.norm(lowpass(gu, 2.0), axis=1)
    pk, _ = find_peaks(res, height=1.8, distance=int(1.5 * FS), prominence=0.6)
    return tu, res, pk


def match_high_curves(tu, res, pk):
    """Take the 8 strongest-curve peaks: first peak >= 2 g after t>15 s from start peak."""
    tp, gp = tu[pk], res[pk]
    start = tp[0]
    sel = [i for i in range(len(tp)) if tp[i] - start > 15]
    # keep the last 8 peaks above 1.9 g (curves 6..16); drop doubled peaks within 3 s
    cand = [i for i in sel if gp[i] > 1.9]
    keep = []
    for i in cand:
        if keep and tp[i] - tp[keep[-1]] < 2.5:
            if gp[i] > gp[keep[-1]]:
                keep[-1] = i
            continue
        keep.append(i)
    keep = keep[-8:]
    return tp[keep], gp[keep]


def main():
    stats = []
    runs = march_runs()
    dec = dec_runs()

    # ---- timing quality
    stats.append("Sampling (march runs): median dt, p99, max, frac>5 ms")
    for name, t, g in runs + dec:
        dt = np.diff(t) * 1e3
        dt = dt[dt > 0]
        stats.append(f"  {name}: {np.median(dt):.3f} ms, p99 {np.percentile(dt,99):.2f}, "
                     f"max {dt.max():.1f}, >5ms {100*(dt>5).mean():.2f}%, "
                     f"sat {100*(np.abs(g)>=FULL).any(1).mean():.2f}% of samples")

    # ---- Fig: run overview (raw vs low-pass), run M1
    name, t, g = runs[0]
    tu, gu = resample(t, g / SENS)
    lp = lowpass(gu, 2.0)
    tr, res, pk = curve_peaks(t, g)
    t0 = tr[pk[0]] - 5
    m = (tu > t0) & (tu < t0 + 70)
    fig, ax = plt.subplots(2, 1, figsize=(174 * MM, 80 * MM), sharex=True)
    for c, lab in enumerate(["x (forward)", "y (lateral)", "z (normal)"]):
        ax[0].plot(tu[m] - t0, gu[m, c], color=COLS[c], lw=0.3, label=lab)
        ax[1].plot(tu[m] - t0, lp[m, c], color=COLS[c], ls=LS[c], label=lab)
    ax[1].plot(tu[m] - t0, np.linalg.norm(lp[m], axis=1), color="k", lw=1.0, label="|a|")
    ax[0].set_ylabel("raw [g]"); ax[1].set_ylabel("low-pass 2 Hz [g]")
    ax[1].set_xlabel("time [s]")
    ax[0].set_ylim(-10.5, 10.5)
    ax[0].legend(ncol=3, loc="upper left"); ax[1].legend(ncol=4, loc="upper left")
    fig.tight_layout(); fig.savefig(OUT / "Fig_run_overview.pdf"); plt.close(fig)

    # ---- curve peaks vs forecast
    fc = forecast_mid_times()
    ft = np.array([fc[c][0] for c in HIGH]); fg = np.array([fc[c][1] for c in HIGH])
    ft = ft - ft[0]
    stats.append("\nCurve-load peaks (2 Hz LP |a|) vs forecast, aligned at curve 6")
    stats.append("  curve: " + " ".join(f"{c:>6d}" for c in HIGH))
    stats.append("  fcst t:" + " ".join(f"{x:6.1f}" for x in ft))
    stats.append("  fcst g:" + " ".join(f"{x:6.2f}" for x in fg))
    allt, allg = [], []
    fig, ax = plt.subplots(1, 1, figsize=(174 * MM, 65 * MM))
    for k, (name, t, g) in enumerate(runs):
        tr, res, pk = curve_peaks(t, g)
        tp, gp = match_high_curves(tr, res, pk)
        if len(tp) != 8:
            stats.append(f"  {name}: found {len(tp)} peaks, skipped")
            continue
        a0 = tp[0]
        m = (tr > a0 - 8) & (tr < a0 + 40)
        ax.plot(tr[m] - a0, res[m], color=COLS[k], ls=LS[k], label=f"run {k+1}")
        allt.append(tp - a0); allg.append(gp)
        stats.append(f"  {name} t: " + " ".join(f"{x:6.1f}" for x in tp - a0))
        stats.append(f"  {name} g: " + " ".join(f"{x:6.2f}" for x in gp))
    allt, allg = np.array(allt), np.array(allg)
    ax.plot(ft, fg, "kD", ms=4, mfc="none", label="forecast max g")
    for c, x, y in zip(HIGH, ft, fg):
        ax.annotate(f"C{abs(c)}", (x, y), textcoords="offset points", xytext=(0, 5),
                    ha="center", fontsize=6)
    ax.set_xlabel("time relative to curve 6 [s]"); ax.set_ylabel("|a|, low-pass 2 Hz [g]")
    ax.set_ylim(0.5, 4.5); ax.legend(ncol=5, loc="lower center")
    fig.tight_layout(); fig.savefig(OUT / "Fig_curves_vs_forecast.pdf"); plt.close(fig)
    stats.append("  across-run SD of peak time [s]: " + " ".join(f"{x:6.2f}" for x in allt.std(0, ddof=1)))
    stats.append("  across-run mean peak g:        " + " ".join(f"{x:6.2f}" for x in allg.mean(0)))
    stats.append("  across-run SD of peak g:       " + " ".join(f"{x:6.2f}" for x in allg.std(0, ddof=1)))
    stats.append(f"  mean timing error vs forecast [s]: {np.mean(np.abs(allt.mean(0)-ft)):.2f}")
    stats.append(f"  mean (meas - fcst) g: {np.mean(allg.mean(0)-fg):.2f}")
    stats.append(f"  Pearson r (mean meas g vs fcst g): {np.corrcoef(allg.mean(0), fg)[0,1]:.3f}")

    stats.append("\nStart phase (a_x, low-pass 8 Hz)")
    # ---- Fig: start phase (x axis), 4 runs aligned on first push peak
    fig, ax = plt.subplots(1, 1, figsize=(84 * MM, 60 * MM))
    for k, (name, t, g) in enumerate(runs):
        tu, gu = resample(t, g / SENS)
        xl = lowpass(gu, 8.0)[:, 0]
        tr, res, pk = curve_peaks(t, g)
        win = (tu > tr[pk[0]] - 25) & (tu < tr[pk[0]] + 5)
        # start = first strong forward acceleration
        idx = np.where(win & (xl > 0.8))[0]
        if not len(idx):
            continue
        s = tu[idx[0]]
        m = (tu > s - 2) & (tu < s + 10)
        ax.plot(tu[m] - s, xl[m], color=COLS[k], ls=LS[k], label=f"run {k+1}")
        mm = (tu > s - 0.5) & (tu < s + 4)
        pp, _ = find_peaks(xl[mm], height=0.6, distance=int(0.25 * FS))
        tt = tu[mm][pp] - s
        stats.append(f"  start {name}: {len(pp)} peaks a_x>0.6 g at t=" + " ".join(f"{x:.2f}" for x in tt)
                     + " | g=" + " ".join(f"{x:.2f}" for x in xl[mm][pp]))
    ax.set_xlabel("time from start pull [s]"); ax.set_ylabel("$a_x$, low-pass 8 Hz [g]")
    ax.legend(loc="upper right")
    fig.tight_layout(); fig.savefig(OUT / "Fig_start_phase.pdf"); plt.close(fig)

    (OUT / "stats.txt").write_text("\n".join(stats) + "\n")
    print("\n".join(stats))


if __name__ == "__main__":
    main()
