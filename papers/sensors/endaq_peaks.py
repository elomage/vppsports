#!/usr/bin/env python3
"""Curve-load peaks from the commercial reference logger (enDAQ, Cortina, October 2025).

Uses the same 2 Hz low-pass resultant and peak detection as make_figs.py.
Needs the idelib package (pip install idelib); run from papers/:
    tmp/venv/bin/python -I paper_sensors/figs/endaq_peaks.py
Output: paper_sensors/figs/endaq_stats.txt
"""
import sys
from pathlib import Path
import numpy as np
import idelib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import make_figs as M  # noqa: E402

HIGH = [6, 7, 8, 10, 11, 14, 15, 16]
# March 2025 means from our logger (make_figs.py stats.txt)
OURS = np.array([2.05, 2.78, 3.18, 3.42, 3.60, 3.43, 3.45, 2.28])


def high_curves(tu, res, pk):
    """Last 8 peaks above 1.9 g, merging doubled peaks within 2.5 s (curves 6..16)."""
    keep = []
    for i in pk:
        if res[i] <= 1.9:
            continue
        if keep and tu[i] - tu[keep[-1]] < 2.5:
            if res[i] > res[keep[-1]]:
                keep[-1] = i
            continue
        keep.append(i)
    keep = keep[-8:]
    return tu[keep], res[keep]


def main():
    files = sorted((M.DATA / "2025-10_Cortina_Endaq").glob("*.IDE"))
    out, T, G = [], [], []
    out.append("enDAQ reference logger, Cortina Oct 2025: 40 g DC accelerometer channel, "
               "resampled to 500 Hz, 2 Hz low-pass resultant (as make_figs.py)")
    for f in files:
        doc = idelib.importFile(str(f))
        a = doc.channels[80].getSession().arraySlice()      # t [us], x, y, z [g]
        doc.close()
        t = (a[0] - a[0][0]) / 1e6
        tu, res, pk = M.curve_peaks(t, a[1:4].T * M.SENS)
        tp, gp = high_curves(tu, res, pk)
        T.append(tp - tp[0]); G.append(gp)
        out.append(f"  {f.name}: {t[-1]:.1f} s, peaks found {len(tp)}; dt "
                   + " ".join(f"{x:5.1f}" for x in tp - tp[0]) + " | g " + " ".join(f"{x:.2f}" for x in gp))
    T, G = np.array(T), np.array(G)
    out.append("  curve:              " + " ".join(f"{c:6d}" for c in HIGH))
    out.append("  enDAQ mean g:       " + " ".join(f"{x:6.2f}" for x in G.mean(0)))
    out.append("  enDAQ SD g:         " + " ".join(f"{x:6.2f}" for x in G.std(0, ddof=1)))
    out.append("  enDAQ mean t [s]:   " + " ".join(f"{x:6.1f}" for x in T.mean(0)))
    out.append("  ours (Mar 2025) g:  " + " ".join(f"{x:6.2f}" for x in OURS))
    d = OURS - G.mean(0)
    out.append(f"  ours - enDAQ: mean {d.mean():+.2f} g, range {d.min():+.2f}..{d.max():+.2f} g, "
               f"r = {np.corrcoef(OURS, G.mean(0))[0, 1]:.3f}")
    (HERE / "endaq_stats.txt").write_text("\n".join(out) + "\n")
    print("\n".join(out))


if __name__ == "__main__":
    main()
