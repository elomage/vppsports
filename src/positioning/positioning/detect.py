"""Braucienu automātiska atrašana garā GNSS ierakstā: kustības posmi (uztvērēja Doppler ātrums) + SYNC pogas spiedieni.

Praksē pogu nospiež (parasti 2x) pirms brauciena un pēc apstāšanās, tāpēc spiedienu grupa ir dabiska brauciena robeža
un vienlaikus IMU sinhronizācijas punkts. Ja pogas nav, robeža = kustības sākums/beigas ± rezerve.

Rezultāts ir tikai ieteikums (kandidāti); braucienus izveido `splitter.split` (UI: atzīmē un "Izveidot atzīmētos").
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np

from . import store

DEFAULTS = {
    "v_move_mps": 2.0,       # virs šī ātruma = kustība
    "merge_gap_s": 20.0,     # īsāks apstāšanās brīdis nepārtrauc braucienu
    "min_moving_s": 15.0,    # īsāka kustība netiek uzskatīta par braucienu
    "min_peak_mps": 4.0,
    "min_distance_m": 50.0,
    "pre_s": 10.0,           # rezerve pirms kustības, ja nav pogas
    "post_s": 10.0,
    "press_gap_s": 15.0,     # spiedieni tuvāk par šo = viena grupa
    "press_reach_s": 180.0,  # cik tālu no kustības meklē pogas grupu
    "press_pad_s": 2.0,      # rezerve ap pogas grupu
    "include_static": False,  # pogas pāri bez kustības (piem. sinhronizācijas tests)
}


@dataclass
class Marker:
    start: float
    end: float
    n: int
    seqs: list = field(default_factory=list)


def press_markers(presses: list[dict], gap_s: float) -> list[Marker]:
    """GNSS pogas spiedieni [{seq, utc}] -> grupas (spiedieni tuvāk par gap_s)."""
    pts = sorted((p for p in presses if p.get("utc") is not None), key=lambda p: p["utc"])
    out: list[Marker] = []
    for p in pts:
        if out and p["utc"] - out[-1].end <= gap_s:
            out[-1].end = p["utc"]
            out[-1].n += 1
            out[-1].seqs.append(p.get("seq"))
        else:
            out.append(Marker(p["utc"], p["utc"], 1, [p.get("seq")]))
    return out


def motion_segments(t: np.ndarray, speed: np.ndarray, x: np.ndarray, y: np.ndarray, p: dict) -> list[dict]:
    """Kustības posmi: ātrums > v_move, apvienoti pāri īsām apstāšanām, filtrēti pēc ilguma/maks. ātruma/attāluma."""
    if len(t) < 2:
        return []
    moving = np.asarray(speed) > p["v_move_mps"]
    raw: list[list[int]] = []
    i, n = 0, len(t)
    while i < n:
        if moving[i]:
            j = i
            while j + 1 < n and moving[j + 1]:
                j += 1
            raw.append([i, j])
            i = j + 1
        else:
            i += 1
    merged: list[list[int]] = []
    for a, b in raw:
        if merged and t[a] - t[merged[-1][1]] <= p["merge_gap_s"]:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    out = []
    for a, b in merged:
        sl = slice(a, b + 1)
        dist = float(np.sum(np.hypot(np.diff(x[sl]), np.diff(y[sl])))) if b > a else 0.0
        seg = {"i0": a, "i1": b, "start": float(t[a]), "end": float(t[b]), "moving_s": float(t[b] - t[a]),
               "peak_mps": float(np.percentile(speed[sl], 98)), "distance_m": dist}  # 98 %: viens Doppler izlēciens nav maksimums
        if seg["moving_s"] >= p["min_moving_s"] and seg["peak_mps"] >= p["min_peak_mps"] and dist >= p["min_distance_m"]:
            out.append(seg)
    return out


def _direction(h: np.ndarray, a: int, b: int, dist: float) -> tuple[float, str]:
    k = max(1, min(5, (b - a + 1) // 4))
    dh = float(np.median(h[b - k + 1:b + 1]) - np.median(h[a:a + k]))
    thr = max(3.0, 0.01 * dist)
    return dh, ("down" if dh < -thr else "up" if dh > thr else "flat")


def build_candidates(t, speed, x, y, h, presses: list[dict], params: dict | None = None,
                     t_range: tuple[float, float] | None = None) -> list[dict]:
    """Kandidātu logi no kustības posmiem un pogu grupām (tīra funkcija, bez failiem)."""
    p = {**DEFAULTS, **(params or {})}
    t, speed, x, y, h = (np.asarray(a, float) for a in (t, speed, x, y, h))
    lo, hi = t_range or ((float(t[0]), float(t[-1])) if len(t) else (0.0, 0.0))
    segs = motion_segments(t, speed, x, y, p)
    marks = press_markers(presses, p["press_gap_s"])
    used: set[int] = set()
    cands = []
    for s in segs:
        before = [k for k, m in enumerate(marks) if k not in used and s["start"] - p["press_reach_s"] <= m.end <= s["start"] + 5.0]
        after = [k for k, m in enumerate(marks) if k not in used and s["end"] - 5.0 <= m.start <= s["end"] + p["press_reach_s"]]
        kb = before[-1] if before else None
        ka = next((k for k in after if k != kb), None)
        start = marks[kb].start - p["press_pad_s"] if kb is not None else s["start"] - p["pre_s"]
        end = marks[ka].end + p["press_pad_s"] if ka is not None else s["end"] + p["post_s"]
        for k in (kb, ka):
            if k is not None:
                used.add(k)
        dh, direction = _direction(h, s["i0"], s["i1"], s["distance_m"])
        boundary = "pogas" if kb is not None and ka is not None else "poga+kustība" if (kb is not None or ka is not None) else "kustība"
        cands.append({"start": start, "end": end, "motion_start": s["start"], "motion_end": s["end"],
                      "moving_s": s["moving_s"], "peak_mps": s["peak_mps"], "distance_m": s["distance_m"],
                      "height_change_m": dh, "direction": direction, "boundary": boundary, "moving": True,
                      "press_start": asdict(marks[kb]) if kb is not None else None,
                      "press_end": asdict(marks[ka]) if ka is not None else None})
    if p["include_static"]:
        free = [m for k, m in enumerate(marks) if k not in used]
        for m0, m1 in zip(free[::2], free[1::2]):
            cands.append({"start": m0.start - p["press_pad_s"], "end": m1.end + p["press_pad_s"], "motion_start": None,
                          "motion_end": None, "moving_s": 0.0, "peak_mps": 0.0, "distance_m": 0.0, "height_change_m": 0.0,
                          "direction": "flat", "boundary": "pogas", "moving": False,
                          "press_start": asdict(m0), "press_end": asdict(m1)})
    cands.sort(key=lambda c: c["start"])
    for a, b in zip(cands, cands[1:]):  # pārklāšanās -> robeža pa vidu starp kustībām
        if b["start"] < a["end"]:
            ea = a["motion_end"] if a["motion_end"] is not None else a["end"]
            sb = b["motion_start"] if b["motion_start"] is not None else b["start"]
            mid = (ea + sb) / 2.0 if sb > ea else (a["end"] + b["start"]) / 2.0
            a["end"], b["start"] = mid, mid
    for c in cands:
        c["start"], c["end"] = max(lo, c["start"]), min(hi, c["end"])
        c["duration_s"] = c["end"] - c["start"]
    return [c for c in cands if c["duration_s"] > 1.0]


def detect(recording: str, params: dict | None = None) -> dict:
    """Ieteiktie braucieni ierakstam (laiki ISO UTC). Atzīmē arī pārklāšanos ar esošiem braucieniem."""
    from . import pipeline, recordings, tracks, workspace
    from .paths import session_dir
    p = {**DEFAULTS, **{k: v for k, v in (params or {}).items() if k in DEFAULTS}}
    pdir = session_dir(recording)
    if not (pdir / "csv" / "bestnavxyz.csv").is_file():
        for cmd in pipeline.commands_for("csv", pdir):
            if pipeline._run(cmd, None)["returncode"] != 0:
                raise ValueError("CSV izgūšana neizdevās; nevar atrast braucienus.")
    tr = tracks.load_track(pdir, "gnss:bestnav")
    if not len(tr):
        raise ValueError("Ierakstā nav uztvērēja pozīciju.")
    x, y = tracks.xy(tr.lat, tr.lon, float(tr.lat[0]), float(tr.lon[0]))
    speed = tr.speed if tr.speed is not None else np.zeros(len(tr))
    notes = []
    try:
        pr = workspace.presses(recording)
        presses = pr["gnss"]
        notes += pr.get("notes", [])
    except (ValueError, SystemExit, OSError) as exc:
        presses = []
        notes.append(f"Pogu spiedienus nevarēja nolasīt: {exc}")
    rng = recordings.splitter.get_index(recording).time_range()
    cands = build_candidates(tr.t, speed, x, y, tr.h, presses, p, rng)
    existing = store.list_trips(recording)
    for n, c in enumerate(cands, 1):
        c["overlaps"] = [e["id"] for e in existing
                         if store.parse_utc(e["start_utc"]) < c["end"] and store.parse_utc(e["end_utc"]) > c["start"]]
        c["suggested_name"] = f"Brauciens {n}" + ("" if c["direction"] != "up" else " (uz augšu)")
        c["selected"] = c["moving"] and not c["overlaps"]
        for k in ("start", "end", "motion_start", "motion_end"):
            if c[k] is not None:
                c[k + "_utc"] = store.iso(c[k])
        for k in ("press_start", "press_end"):
            if c[k]:
                c[k] = {"start_utc": store.iso(c[k]["start"]), "end_utc": store.iso(c[k]["end"]), "n": c[k]["n"], "seqs": c[k]["seqs"]}
    marks = press_markers(presses, p["press_gap_s"])
    return {"recording": recording, "params": p, "presses": [{"start_utc": store.iso(m.start), "end_utc": store.iso(m.end), "n": m.n}
                                                             for m in marks],
            "candidates": cands, "notes": notes}


def create(recording: str, windows: list[dict], process_from_parent: bool = True) -> list[dict]:
    """Izveido braucienus no atzīmētajiem kandidātiem [{start_utc, end_utc, name}]."""
    from . import splitter
    out = []
    for w in windows:
        out.append(splitter.split(recording, w["start_utc"], w["end_utc"], w.get("name", ""), from_parent=process_from_parent))
    return out
