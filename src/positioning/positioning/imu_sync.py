"""GNSS ↔ XDK/IMU laika sinhronizācija braucienam: poga, manuāli (laiks / punktu pāri / nobīdīšana) vai yaw korelācija.

Visur glabājam absolūtu `xdk_clock0_utc` (UTC epoch sekundes, kad XDK pulkstenis rāda 0). Pogas sinhronizācija
tiek rēķināta pret vecāka PILNO BIN (rx_bytes ir pilnā faila nobīdes), tāpēc brauciena BIN to nepārrēķina.
"""
from __future__ import annotations

import statistics
from pathlib import Path

from . import store
from .paths import OUT_DIR, session_dir

MARGIN_S = 30.0


def _wrap(fn, *a, **k):
    try:
        return fn(*a, **k)
    except SystemExit as exc:  # esošie skripti beidzas ar SystemExit(teksts)
        raise ValueError(str(exc)) from None


def attach_to_parent(parent: str, xdk: str, xdk_sync: str | None = None, gnss_sync: str | None = None,
                     note: str = "", make_default: bool | None = None) -> dict:
    """Piesaista XDK žurnālu (un SYNC failus) garajam ierakstam; pogas sinhronizāciju aprēķina pret pilno BIN."""
    import attach_xdk
    return _wrap(attach_xdk.attach, session_dir(parent), Path(xdk), Path(xdk_sync) if xdk_sync else None,
                 Path(gnss_sync) if gnss_sync else None, make_default, note)


def parent_links(parent: str) -> dict:
    import imu_links
    return imu_links.load(session_dir(parent))


def resolve_xdk(parent: str, xdk: str) -> Path:
    p = Path(xdk)
    if p.is_file():
        return p.resolve()
    cand = session_dir(parent) / "imu" / Path(xdk).name
    if cand.is_file():
        return cand.resolve()
    raise ValueError(f"XDK fails nav atrasts: {xdk}")


def clock0_from_pairs(pairs: list[dict]) -> tuple[float, float]:
    """Pāri {gnss_utc, xdk_t_s} -> (mediānā clock0, izkliede ms). Lietotājs norāda, kurā GNSS laikā notika kāds XDK notikums."""
    if not pairs:
        raise ValueError("Nav punktu pāru.")
    vals = [store.parse_utc(p["gnss_utc"]) - float(p["xdk_t_s"]) for p in pairs]
    med = statistics.median(vals)
    spread = (max(vals) - min(vals)) * 1000.0 if len(vals) > 1 else 0.0
    return med, spread


def trim_xdk_csv(src: Path, dst: Path, t_lo_s: float, t_hi_s: float) -> int:
    """Izgriež XDK CSV rindas ar t_ms ∈ [t_lo, t_hi] sekundēs (galvene paliek)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with src.open("r", encoding="utf-8-sig") as f, dst.open("w", encoding="utf-8", newline="") as o:
        o.write(f.readline())
        for line in f:
            try:
                t = float(line.split(",", 1)[0]) / 1000.0
            except ValueError:
                continue
            if t_lo_s <= t <= t_hi_s:
                o.write(line if line.endswith("\n") else line + "\n")
                n += 1
    return n


LOCAL_REACH_S = 600.0  # pogas pāri tik tālu no brauciena tiek uzskatīti par "lokāliem"
MIN_DRIFT_SPAN_S = 600.0  # drifts tiek novērtēts tikai, ja pāri aptver >= 10 min (īsāk spiediena troksnis ~10 ms > drifts)
MAX_FIT_RESIDUAL_MS = 50.0


def button_sync(parent: str, xdk_name: str):
    """Pilnā pogas sinhronizācija (visi pāri) XDK žurnālam pret vecāka pilno BIN; None, ja nav SYNC failu."""
    import sync_button
    from session_paths import find_original_bin
    pdir = session_dir(parent)
    entry = parent_links(parent)["files"].get(Path(xdk_name).name) or {}
    gs, xs = entry.get("gnss_sync"), entry.get("xdk_sync")
    if not gs or not xs or not (pdir / gs).is_file() or not (pdir / xs).is_file():
        return None
    return _wrap(sync_button.compute_button_sync, pdir / gs, pdir / xs, find_original_bin(pdir))


def local_clock0(pairs: list[tuple[float, float]], start: float, end: float) -> dict:
    """pairs = [(gnss_utc, xdk_clock0_utc)]. Brauciena clock0 ar XDK pulksteņa drifta modeli.

    Viens clock0 visam garam ierakstam pieņem, ka XDK pulkstenis iet tieši tikpat ātri kā GNSS. Ar ~20–50 ppm kristālu
    tas stundā dod 70–180 ms kļūdu. Ja pāri aptver >= MIN_DRIFT_SPAN_S, clock0(t) tiek aproksimēts lineāri un ņemts
    brauciena vidū; citādi — tuvāko pāru mediāna."""
    import numpy as np
    if not pairs:
        raise ValueError("Nav pogas pāru.")
    t = np.array([p[0] for p in pairs], dtype=float)
    c = np.array([p[1] for p in pairs], dtype=float)
    mid = (start + end) / 2.0
    near = (t >= start - LOCAL_REACH_S) & (t <= end + LOCAL_REACH_S)
    out = {"pairs_total": int(len(t)), "pairs_near": int(near.sum()), "drift_ppm": None, "model": "median"}
    if len(t) >= 2 and t.max() - t.min() >= MIN_DRIFT_SPAN_S:
        slope, icpt = np.polyfit(t - mid, c, 1)
        resid = c - (icpt + slope * (t - mid))
        worst = float(np.max(np.abs(resid)) * 1000.0)
        if worst <= MAX_FIT_RESIDUAL_MS:
            out.update(clock0=float(icpt), drift_ppm=float(slope * 1e6), model="linear", fit_residual_ms=worst,
                       extrapolated=bool(mid < t.min() or mid > t.max()))
            return out
        out["note"] = f"lineārais drifta modelis neder (atlikums {worst:.0f} ms) — ņemta mediāna"
    sel = c[near] if near.any() else c
    out["clock0"] = float(np.median(sel))
    out["spread_ms"] = float((sel.max() - sel.min()) * 1000.0) if len(sel) > 1 else 0.0
    return out


def _trip_points(trip: dict):
    import gnss_curves
    return _wrap(gnss_curves.load_curve, OUT_DIR / trip["session"], "bestnav")


def suggest(trip_id: str, xdk: str) -> dict:
    """Pieejamie clock0 aprēķini: poga (no vecāka) un yaw korelācija uz brauciena logu."""
    from xdk_imu import find_offset, load_xdk
    trip = store.get_trip(trip_id)
    parent = trip["parent"]
    path = resolve_xdk(parent, xdk)
    out: dict = {"xdk": path.name, "button": None, "yaw": None}
    entry = parent_links(parent)["files"].get(path.name, {})
    sync = entry.get("sync") or {}
    if sync.get("xdk_clock0_utc"):
        out["button"] = {"xdk_clock0_utc": sync["xdk_clock0_utc"], "confidence": sync.get("confidence"),
                         "spread_ms": sync.get("spread_ms"), "pairs": sync.get("pairs"), "model": "global"}
        try:
            bs = button_sync(parent, path.name)
        except ValueError as exc:
            bs, out["button_local_error"] = None, str(exc)
        if bs and bs.pairs:
            loc = local_clock0([(p.gnss_utc_refined, p.xdk_clock0_utc) for p in bs.pairs],
                               store.parse_utc(trip["start_utc"]), store.parse_utc(trip["end_utc"]))
            out["button"].update({"global_clock0_utc": sync["xdk_clock0_utc"],
                                  "local_vs_global_ms": (loc["clock0"] - sync["xdk_clock0_utc"]) * 1000.0, **loc})
            out["button"]["xdk_clock0_utc"] = loc["clock0"]
    try:
        pts = _trip_points(trip)
        res = find_offset(_wrap(load_xdk, path), pts)
        out["yaw"] = {"xdk_clock0_utc": pts[0].time.timestamp() + res.offset_s, "correlation": res.correlation,
                      "second_correlation": res.second_correlation, "confidence": res.confidence,
                      "overlap_s": res.overlap_s}
    except (ValueError, OSError) as exc:
        out["yaw_error"] = str(exc)
    if out["button"] and out["yaw"]:
        out["button_vs_yaw_ms"] = (out["button"]["xdk_clock0_utc"] - out["yaw"]["xdk_clock0_utc"]) * 1000.0
    return out


def overlap_s(path: Path, clock0: float, start: float, end: float) -> float:
    from xdk_imu import load_xdk
    x = _wrap(load_xdk, path)
    return max(0.0, min(end, clock0 + float(x.t[-1])) - max(start, clock0 + float(x.t[0])))


def set_sync(trip_id: str, method: str, xdk: str, xdk_clock0_utc=None, pairs: list[dict] | None = None,
             shift_s: float | None = None, note: str = "") -> dict:
    """method: button | manual | pairs | yaw. Saglabā brauciena sync + izgrieztu XDK CSV brauciena imu/ mapē."""
    trip = store.get_trip(trip_id)
    parent = trip["parent"]
    path = resolve_xdk(parent, xdk)
    info: dict = {}
    if method == "button":
        sug = suggest(trip_id, xdk)["button"]
        if xdk_clock0_utc is None:
            if not sug:
                raise ValueError("Šim XDK vecākam nav pogas sinhronizācijas (piesaisti ar SYNC failiem vai izmanto manual).")
            xdk_clock0_utc = sug["xdk_clock0_utc"]
            info = {k: sug.get(k) for k in ("confidence", "spread_ms", "model", "drift_ppm", "pairs_near",
                                            "pairs_total", "local_vs_global_ms") if sug.get(k) is not None}
    elif method == "yaw":
        sug = suggest(trip_id, xdk)
        if not sug["yaw"]:
            raise ValueError(f"Yaw sinhronizācija nav iespējama: {sug.get('yaw_error', 'nav kustības')}")
        xdk_clock0_utc = sug["yaw"]["xdk_clock0_utc"]
        info = {"confidence": sug["yaw"]["confidence"], "correlation": sug["yaw"]["correlation"]}
    elif method == "pairs":
        xdk_clock0_utc, spread = clock0_from_pairs(pairs or [])
        info = {"spread_ms": spread, "pairs": len(pairs or [])}
    elif method == "manual":
        if xdk_clock0_utc is None:
            prev = (trip.get("sync") or {}).get("xdk_clock0_utc")
            if shift_s is None or prev is None:
                raise ValueError("manual: norādi xdk_clock0_utc vai shift_s (ja sync jau ir iestatīts).")
            xdk_clock0_utc = prev + float(shift_s)
        xdk_clock0_utc = store.parse_utc(xdk_clock0_utc)
    else:
        raise ValueError(f"Nezināma metode: {method}")
    if shift_s is not None and method != "manual":
        xdk_clock0_utc = float(xdk_clock0_utc) + float(shift_s)
    return _apply(trip_id, path, float(xdk_clock0_utc), {"method": method, "note": note, **info})


def _apply(trip_id: str, path: Path, clock0: float, meta: dict) -> dict:
    """Saglabā brauciena sync un izgriež XDK CSV brauciena logam (+ rezerve)."""
    import imu_links
    trip = store.get_trip(trip_id)
    start, end = store.parse_utc(trip["start_utc"]), store.parse_utc(trip["end_utc"])
    ov = overlap_s(path, clock0, start, end)
    warnings = [] if ov >= 0.8 * (end - start) else [f"XDK pārklājas tikai {ov:.0f} s no {end - start:.0f} s brauciena."]
    session = OUT_DIR / trip["session"]
    trimmed = session / "imu" / path.name
    rows = trim_xdk_csv(path, trimmed, start - MARGIN_S - clock0, end + MARGIN_S - clock0)
    if rows < 100:
        warnings.append(f"Izgrieztajā XDK ir tikai {rows} rindas.")
    sync = {"xdk": path.name, "note": "", **meta, "xdk_clock0_utc": clock0, "xdk_clock0": store.iso(clock0),
            "overlap_s": ov, "trimmed_rows": rows, "updated": store.now(), "warnings": warnings}
    imu_links.register(session, path.name, {"kind": "xdk", "attached_utc": store.now(), "note": f"trip sync ({sync.get('method')})",
                                            "source": str(path), "sync": {k: sync[k] for k in ("xdk_clock0_utc", "xdk_clock0")},
                                            "duration_s": None, "overlap_s": ov, "warnings": warnings}, True)
    store.update_trip(trip_id, sync=sync)
    return sync


def retrim(trip_id: str) -> dict | None:
    """Pēc brauciena loga maiņas: tas pats clock0 (pogai — pārrēķināts lokāli jaunajam logam), XDK izgriezts no jauna."""
    trip = store.get_trip(trip_id)
    old = trip.get("sync")
    if not old:
        return None
    path = resolve_xdk(trip["parent"], old["xdk"])
    meta = {k: v for k, v in old.items() if k not in ("xdk", "xdk_clock0_utc", "xdk_clock0", "overlap_s", "trimmed_rows",
                                                       "updated", "warnings")}
    clock0 = float(old["xdk_clock0_utc"])
    if old.get("method") == "button":
        sug = suggest(trip_id, old["xdk"]).get("button")
        if sug:
            clock0 = float(sug["xdk_clock0_utc"])
    return _apply(trip_id, path, clock0, meta)
