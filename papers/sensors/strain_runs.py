"""Strain-gauge results, Sigulda 16 March 2026 (P1, Sect. "Steering bow deformation").

Input: data/RBubiss/brauciens{,_2,_3,_4}/output1-8.txt (lines "Raw=<24-bit signed>, Time=<us>"),
channel map in data/RBubiss/Tenzodevēji16.03.2026.pdf. Run 1: women's start; runs 2-4: men's start.
Channels stuck at -2^23 are disconnected (1,3,5 in runs 1-2; 1,3 in runs 3-4).
Output: Fig_strain_runs.pdf and strain_stats.txt.
Run from papers/: python3 -I paper_sensors/figs/strain_runs.py
"""
import numpy as np, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from pathlib import Path
from scipy.signal import butter, sosfiltfilt, welch, correlate

BASE = Path("data/RBubiss"); OUT = Path(__file__).parent
FS = 655.0
# Quarter bridge, reference = excitation voltage, gain 64 (R. Bubiss, 2026-12-15; firmware config.hpp):
# V/Vexc = k*strain/4 (linear approximation, < 1 % error here), code = V/Vexc * gain * 2^23.
GAUGE_FACTOR, GAIN = 2.10, 64
UE = 4 / (GAUGE_FACTOR * GAIN * 2**23) * 1e6      # microstrain per count, nominal (no shunt calibration)
RUNS = ["brauciens", "brauciens_2", "brauciens_3", "brauciens_4"]
LABELS = {r: ["R1", "R4", "R5", "R7", "A1", "A3", "A4", "A5"] for r in RUNS[:2]}
LABELS.update({r: ["R1", "R4", "R5", "R7", "R3", "R2", "R6", "R8"] for r in RUNS[2:]})

def load(run, ch):
    raw, tt = [], []
    for line in open(BASE / run / f"output{ch}.txt"):
        a, b = line.split(",")
        raw.append(int(a.split("=")[1])); tt.append(int(b.split("=")[1]))
    return np.array(tt) * 1e-6, np.array(raw, float)

def descent(run):
    """Descent window from the ice vibration (20-150 Hz RMS in 1 s windows) on channel 4 (R7)."""
    t, r = load(run, 4)
    h = sosfiltfilt(butter(4, [20, 150], "bandpass", fs=FS, output="sos"), r)
    w = int(FS); n = len(h) // w
    rms = np.sqrt((h[:n * w].reshape(n, w) ** 2).mean(1)); tw = t[:n * w].reshape(n, w).mean(1)
    idx = np.where(rms > 6 * np.percentile(rms, 20))[0]
    segs = max(np.split(idx, np.where(np.diff(idx) > 3)[0] + 1), key=len)
    return tw[segs[0]], tw[segs[-1]]

lines = []
low = butter(4, 2.0, "lowpass", fs=FS, output="sos")
data = {}
for run in RUNS:
    a, b = descent(run)
    live = []
    for ch in range(1, 9):
        t, r = load(run, ch)
        if np.median(r) <= -8388600:      # disconnected channel
            continue
        live.append(LABELS[run][ch - 1])
        m = (t >= a) & (t <= b)
        x = UE * (r[m] - np.median(r[(t >= a - 10) & (t < a - 2)]))   # microstrain; zero = before the start
        f, p = welch(x - x.mean(), FS, nperseg=4096)
        def bp(lo, hi):
            k = (f >= lo) & (f < hi); return np.trapz(p[k], f[k])
        tot = bp(0.1, 300)
        data[(run, LABELS[run][ch - 1])] = (t[m] - a, sosfiltfilt(low, x), [bp(*q) / tot for q in [(0.1, .5), (.5, 5), (5, 50), (50, 300)]])
    lines.append(f"{run}: descent {a:.0f}-{b:.0f} s ({b - a:.0f} s); live gauges {' '.join(live)}")

lines.append(f"scale: {UE:.5f} microstrain per count")
for g in ["R4", "R7"]:
    for run in RUNS:
        x = data[(run, g)][1]; t = data[(run, g)][0]
        lines.append(f"{g} {run}: 2 Hz signal min {x.min():.0f} (at {t[x.argmin()]:.0f} s), max {x.max():.0f}, 5-95 % {np.percentile(x, 5):.0f} to {np.percentile(x, 95):.0f} microstrain")

# band shares over the runner gauges, all runs
shares = np.array([v[2] for (run, g), v in data.items() if g.startswith("R")])
lines.append("runner gauges, share of variance: 0.1-0.5 Hz %.0f%%, 0.5-5 Hz %.0f%% (range %.0f-%.0f), 5-50 Hz %.0f%% (range %.0f-%.0f), >50 Hz %.0f%%"
             % (100 * shares[:, 0].mean(), 100 * shares[:, 1].mean(), 100 * shares[:, 1].min(), 100 * shares[:, 1].max(),
                100 * shares[:, 2].mean(), 100 * shares[:, 2].min(), 100 * shares[:, 2].max(), 100 * shares[:, 3].mean()))

def repeat(ra, rb, g):
    ta, xa, _ = data[(ra, g)]; tb, xb, _ = data[(rb, g)]
    xa = (xa - xa.mean())[::13]; xb = (xb - xb.mean())[::13]
    c = correlate(xa, xb, "full"); lag = np.argmax(c) - (len(xb) - 1)
    a, b = (xa[lag:], xb) if lag >= 0 else (xa, xb[-lag:])
    n = min(len(a), len(b)); return lag * 13 / FS, np.corrcoef(a[:n], b[:n])[0, 1]
rs = []
for g in ["R4", "R7"]:
    for ra, rb in [("brauciens_2", "brauciens_3"), ("brauciens_2", "brauciens_4"), ("brauciens_3", "brauciens_4")]:
        lag, r = repeat(ra, rb, g); rs.append(r)
        lines.append(f"repeatability {g} {ra} vs {rb}: r={r:.2f} (lag {lag:.1f} s)")
lines.append(f"repeatability men's start, R4+R7: r = {min(rs):.2f}-{max(rs):.2f}")
lag, r = repeat("brauciens", "brauciens_2", "R4"); lines.append(f"women's vs men's start, R4: r={r:.2f}")
(OUT / "strain_stats.txt").write_text("\n".join(lines) + "\n"); print("\n".join(lines))

# figure: R4 and R7 (2 Hz low-pass) for the three runs from the men's start
fig, ax = plt.subplots(2, 1, figsize=(6.6, 4.4), sharex=True)
cols = {"brauciens_2": "#1f77b4", "brauciens_3": "#d62728", "brauciens_4": "#2ca02c"}
for k, g in enumerate(["R4", "R7"]):
    for run in ["brauciens_2", "brauciens_3", "brauciens_4"]:
        t, x, _ = data[(run, g)]
        lag = 0.0 if run == "brauciens_2" else -repeat("brauciens_2", run, g)[0]
        ax[k].plot(t + lag, x, lw=0.8, color=cols[run], label=f"run {RUNS.index(run) + 1}")
    ax[k].set_ylabel(f"{g}  strain (µm/m)"); ax[k].grid(alpha=.3)
ax[0].legend(ncol=3, fontsize=8, loc="lower left")
ax[1].set_xlabel("time from the start of the descent (s)")
fig.tight_layout(); fig.savefig(OUT / "Fig_strain_runs.pdf"); plt.close(fig)
