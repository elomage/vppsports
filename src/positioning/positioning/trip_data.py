"""Brauciena GNSS rezultāti no VISA ieraksta apstrādes: CSV/PPK izgriež pēc laika, nevis rēķina no jauna.

Secība (pamatojums README "PPK un griešanas secība"):
    1) viss ieraksts: CSV -> RINEX -> single -> PPK (vienreiz, `combined` filtrs izmanto datus pirms un pēc brauciena)
    2) braucieni = laika logi (pogas/kustība)
    3) katram braucienam: izgriež uztvērēja CSV, single un PPK rezultātus (šis modulis) + XDK pēc pogas laika
    4) fūzija katram braucienam

Izgriešana ir lēta, tāpēc brauciena logu var mainīt bez PPK pārrēķināšanas. Brauciena mapē paliek arī BIN izgriezums,
un "atsevišķa apstrāde" (pipeline.process) joprojām ir pieejama kā rezerves variants.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from . import store
from .binpackets import GPS_EPOCH_UNIX, WEEK_S
from .paths import OUT_DIR, session_dir

GPS_UTC_LEAP_S = 18.0  # RTKLIB rezultāti ir GPS laikā (kā visā projektā)

# (apakšmape, fails, laiks GPS laikā?, statusa solis)
CSV_FILES = (
    ("csv", "bestnavxyz.csv", False, "csv"),
    ("csv", "bestnavxyz_filtered.csv", False, "csv"),
    ("csv", "location_heading_xyz.csv", False, "csv"),
    ("csv", "location_heading_xyz_filtered.csv", False, "csv"),
    ("csv", "uniheading.csv", False, "csv"),
    ("ppk", "observation_single.csv", True, "observation_single"),
    ("ppk", "solution.csv", True, "ppk"),
    ("ppk", "solution_float.csv", True, "ppk"),
    ("ppk", "solution_dgps.csv", True, "ppk"),
)
POS_FILES = (("observation_single.pos", "single"), ("solution.pos", "fixed"), ("solution_float.pos", "float"),
             ("solution_dgps.pos", "dgps"))
Q_LABELS = {1: "fix", 2: "float", 3: "sbas", 4: "dgps", 5: "single", 6: "ppp"}


def _csv_time(text: str) -> float | None:
    text = text.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        d = datetime.fromisoformat(text)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def _pos_time(parts: list[str]) -> float | None:
    """RTKLIB .pos laiks (GPST): 'YYYY/MM/DD HH:MM:SS.sss' vai 'nedēļa tow'."""
    try:
        if "/" in parts[0]:
            d = datetime.strptime(f"{parts[0]} {parts[1]}", "%Y/%m/%d %H:%M:%S.%f")
            return d.replace(tzinfo=timezone.utc).timestamp()
        return GPS_EPOCH_UNIX + int(parts[0]) * WEEK_S + float(parts[1])
    except (ValueError, IndexError):
        return None


def slice_csv(src: Path, dst: Path, start_utc: float, end_utc: float, gps_time: bool) -> int:
    """Kopē CSV rindas, kuru laiks (1. kolonna `utc`/`time`) ir [start, end]. Atgriež rindu skaitu."""
    shift = GPS_UTC_LEAP_S if gps_time else 0.0
    lo, hi = start_utc + shift, end_utc + shift
    dst.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    with src.open("r", encoding="utf-8-sig", newline="") as f, tmp.open("w", encoding="utf-8", newline="") as o:
        header = f.readline()
        cols = [c.strip() for c in header.split(",")]
        col = next((i for i, c in enumerate(cols) if c in ("utc", "time")), 0)
        o.write(header)
        for line in f:
            parts = line.split(",", col + 1)
            t = _csv_time(parts[col]) if len(parts) > col else None
            if t is not None and lo <= t <= hi:
                o.write(line if line.endswith("\n") else line + "\n")
                n += 1
    tmp.replace(dst)
    return n


def slice_pos(src: Path, dst: Path, start_utc: float, end_utc: float) -> Counter:
    """Izgriež RTKLIB .pos (galvene paliek) un saskaita kvalitātes (Q) vērtības logā."""
    lo, hi = start_utc + GPS_UTC_LEAP_S, end_utc + GPS_UTC_LEAP_S
    q: Counter = Counter()
    dst.parent.mkdir(parents=True, exist_ok=True)
    with src.open("r", encoding="utf-8", errors="replace") as f, dst.open("w", encoding="utf-8") as o:
        o.write(f"% sliced from {src.parent.parent.name}/{src.parent.name}/{src.name}: "
                f"{store.iso(start_utc)} .. {store.iso(end_utc)} UTC\n")
        for line in f:
            if line.startswith("%"):
                o.write(line)
                continue
            parts = line.split()
            t = _pos_time(parts)
            if t is None or not lo <= t <= hi:
                continue
            o.write(line)
            try:  # 2 laika lauki (datums+laiks vai nedēļa+tow), lat, lon, h, Q
                q[int(parts[5])] += 1
            except (ValueError, IndexError):
                pass
    return q


def quality(counts: Counter) -> dict:
    n = sum(counts.values())
    out = {"epochs": n}
    for k, label in Q_LABELS.items():
        if counts.get(k):
            out[f"{label}_pct"] = round(100.0 * counts[k] / n, 1)
    return out


_QCACHE: dict[str, tuple[float, int, dict]] = {}


def pos_quality(p: Path) -> dict:
    """Q vērtību sadalījums .pos failā (kešots pēc mtime/izmēra; failā var būt 70 000+ rindu)."""
    st = p.stat()
    key = str(p.resolve())
    hit = _QCACHE.get(key)
    if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
        return hit[2]
    c: Counter = Counter()
    with p.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith("%") or not line.strip():
                continue
            try:
                c[int(line.split()[5])] += 1
            except (ValueError, IndexError):
                pass
    q = quality(c)
    _QCACHE[key] = (st.st_mtime, st.st_size, q)
    return q


def parent_quality(parent: str) -> dict:
    """PPK kvalitāte visam ierakstam (fix/float %), lai redzētu, vai to vispār ir vērts griezt."""
    pdir = session_dir(parent)
    return {label: pos_quality(pdir / "ppk" / fname) for fname, label in POS_FILES if (pdir / "ppk" / fname).is_file()}


def origin_mode(trip: dict) -> str:
    """'parent' (rezultāti izgriezti no visa ieraksta) vai 'trip' (apstrādāts atsevišķi).
    Braucieni no laika pirms šīs sistēmas (bez results_origin), kas jau apstrādāti, skaitās 'trip' — tos nepārraksta."""
    origin = trip.get("results_origin")
    if origin:
        return origin.get("mode", "parent")
    st = trip.get("status") or {}
    return "trip" if any(st.get(k) for k in ("csv", "observation_single", "ppk")) else "parent"


def available(parent: str) -> dict:
    """Kuri visa ieraksta rezultāti ir pieejami izgriešanai."""
    pdir = session_dir(parent)
    return {f"{sub}/{name}": (pdir / sub / name).is_file() for sub, name, _, _ in CSV_FILES}


def slice_into(parent_dir: Path, trip_dir: Path, start_utc: float, end_utc: float) -> dict:
    """Izgriež visus pieejamos vecāka rezultātus brauciena mapē. Atgriež kopsavilkumu (faili, rindas, PPK kvalitāte)."""
    files, steps, warnings = {}, set(), []
    for sub, name, gps, step in CSV_FILES:
        src = parent_dir / sub / name
        dst = trip_dir / sub / name
        if not src.is_file():
            continue
        rows = slice_csv(src, dst, start_utc, end_utc, gps)
        files[f"{sub}/{name}"] = rows
        if rows:
            steps.add(step)
        else:
            dst.unlink(missing_ok=True)
            warnings.append(f"{sub}/{name}: logā nav neviena punkta.")
    ppk_q = {}
    for fname, label in POS_FILES:
        src = parent_dir / "ppk" / fname
        if src.is_file():
            ppk_q[label] = quality(slice_pos(src, trip_dir / "ppk" / fname, start_utc, end_utc))
    if ppk_q:
        (trip_dir / "ppk" / "ppk_quality.json").write_text(json.dumps(ppk_q, indent=2), encoding="utf-8")
    fixed = ppk_q.get("fixed")
    if fixed and fixed.get("epochs") and fixed.get("fix_pct", 0.0) < 50.0:
        warnings.append(f"PPK fixed šajā logā ir tikai {fixed.get('fix_pct', 0.0)} % fix epohu — "
                        "pārējais ir float (decimetri–metri); fūzijā izmanto lielāku σ.")
    return {"files": files, "steps": sorted(steps), "ppk_quality": ppk_q, "warnings": warnings}


def import_from_parent(trip_id: str) -> dict:
    """Atjauno brauciena GNSS rezultātus no visa ieraksta apstrādes (pēc vecāka PPK vai loga maiņas)."""
    trip = store.get_trip(trip_id)
    pdir = session_dir(trip["parent"])
    tdir = OUT_DIR / trip["session"]
    start, end = store.parse_utc(trip["start_utc"]), store.parse_utc(trip["end_utc"])
    res = slice_into(pdir, tdir, start, end)
    now = store.now()
    status = {s: now for s in res["steps"]}
    origin = {"mode": "parent", "sliced": now, "files": res["files"],
              "parent_mtime": {k: _mtime(pdir / k) for k in res["files"]}}
    store.update_trip(trip_id, status=status, results_origin=origin, ppk_quality=res["ppk_quality"],
                      slice_warnings=res["warnings"])
    return {"trip": trip_id, **res}


def reslice_all(parent: str) -> list[dict]:
    """Pēc visa ieraksta (pār)apstrādes atjauno visus braucienus, kuru rezultāti nāk no vecāka."""
    out = []
    for t in store.list_trips(parent):
        if origin_mode(t) == "parent":
            out.append(import_from_parent(t["id"]))
    return out


def stale(trip: dict) -> bool:
    """Vai vecāka rezultāti ir mainījušies kopš izgriešanas."""
    origin = trip.get("results_origin") or {}
    if origin_mode(trip) != "parent":
        return False
    pdir = session_dir(trip["parent"])
    return any(_mtime(pdir / k) != v for k, v in (origin.get("parent_mtime") or {}).items())


def _mtime(p: Path) -> float | None:
    return round(p.stat().st_mtime, 3) if p.is_file() else None
