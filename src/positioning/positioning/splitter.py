"""Garā ieraksta sadalīšana laika intervālā: jauna sesijas mape ar BIN izgriezumu + ephemeris pārnešanu."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np

from . import store
from .binpackets import EPHEMERIS_IDS, GPS_EPOCH_UNIX, WEEK_S, BinIndex, rewrite_time
from .paths import OUT_DIR, session_dir

SUBDIRS = ("original", "csv", "rinex", "ppk", "other", "imu", "sync")


def parent_bin(parent_dir: Path) -> Path:
    bins = sorted({p.resolve() for pat in ("*.BIN", "*.bin") for p in (parent_dir / "original").glob(pat)})
    if len(bins) != 1:
        raise ValueError(f"{parent_dir.name}/original jāsatur tieši vienu BIN (atrasti {len(bins)}).")
    return bins[0]


def get_index(parent: str) -> BinIndex:
    d = session_dir(parent)
    return BinIndex.cached(parent_bin(d), d / "trips" / "bin_index.npz")


def _eph_key(blob: bytes, pos: int, hlen: int, msg: int) -> tuple:
    return (msg, blob[pos + hlen:pos + hlen + 4])


def plan(idx: BinIndex, buf: bytes, start: float, end: float) -> dict:
    """Izvēlas paketes: loga paketes + katram satelītam tuvākā ephemeris, kuras logā nav."""
    inside = np.where(~np.isnan(idx.utc) & (idx.utc >= start) & (idx.utc < end))[0]
    if not len(inside):
        raise ValueError("Norādītajā laika logā nav neviena paketes ar derīgu laiku.")
    first_pos = int(idx.pos[inside[0]])
    last_pos = int(idx.pos[inside[-1]])
    in_set = set(int(i) for i in inside)
    eph_idx = [i for i in range(len(idx.pos)) if int(idx.msg[i]) in EPHEMERIS_IDS]
    in_window_keys, before, after = set(), {}, {}
    for i in eph_idx:
        key = _eph_key(buf, int(idx.pos[i]), int(idx.hlen[i]), int(idx.msg[i]))
        p = int(idx.pos[i])
        if i in in_set:
            in_window_keys.add(key)
        elif p < first_pos:
            before[key] = i  # pēdējā pirms loga
        elif p > last_pos:
            after.setdefault(key, i)  # pirmā pēc loga
    carry = []
    for key, i in before.items():
        if key not in in_window_keys:
            carry.append(i)
    for key, i in after.items():
        if key not in in_window_keys and key not in before:
            carry.append(i)
    carry.sort(key=lambda i: int(idx.pos[i]))
    return {"inside": [int(i) for i in inside], "carry": carry}


def _cut(idx: BinIndex, buf: bytes, src: Path, sdir: Path, start_s: float, end_s: float) -> dict:
    """Ieraksta BIN izgriezumu (loga paketes + pārnestās ephemeris) brauciena original/ mapē."""
    chosen = plan(idx, buf, start_s, end_s)
    inside, carry = chosen["inside"], chosen["carry"]
    first = idx.utc[inside[0]]
    first_gps = first + idx.leap - GPS_EPOCH_UNIX
    week, tow_ms = int(first_gps // WEEK_S), int(round((first_gps % WEEK_S) * 1000))
    out = bytearray()
    for i in carry:  # ephemeris ar derīgu headera laiku (Galileo nedēļu ņem no headera)
        p, t, h = int(idx.pos[i]), int(idx.total[i]), int(idx.hlen[i])
        out += rewrite_time(buf[p:p + t], bool(idx.n4[i]), h, week, tow_ms)
    for i in inside:
        p, t = int(idx.pos[i]), int(idx.total[i])
        out += buf[p:p + t]
    for sub in SUBDIRS:
        (sdir / sub).mkdir(parents=True, exist_ok=True)
    (sdir / "original" / src.name).write_bytes(bytes(out))
    msgs = [int(m) for m in idx.msg[inside]]
    warnings = []
    for mid, label in ((106, "GPS"), (107, "GLONASS"), (108, "BDS"), (109, "Galileo")):
        n_in = sum(1 for m in msgs if m == mid)
        n_carry = sum(1 for i in carry if int(idx.msg[i]) == mid)
        if n_in + n_carry == 0:
            warnings.append(f"Nav {label} ephemeris (ID {mid}) — RINEX NAV šai konstelācijai būs tukšs.")
    return {"start_utc": store.iso(start_s), "end_utc": store.iso(end_s),
            "actual_start_utc": store.iso(float(idx.utc[inside[0]])), "actual_end_utc": store.iso(float(idx.utc[inside[-1]])),
            "packets": len(inside), "ephemeris_carried": len(carry), "warnings": warnings}


def _overlap_warnings(trips: list[dict], start_s: float, end_s: float, skip: str = "") -> list[str]:
    out = []
    for other in trips:
        if other["id"] == skip:
            continue
        o0, o1 = store.parse_utc(other["start_utc"]), store.parse_utc(other["end_utc"])
        if start_s < o1 and end_s > o0:
            out.append(f"Pārklājas ar {other['id']}.")
    return out


def _window(start, end) -> tuple[float, float]:
    start_s, end_s = store.parse_utc(start), store.parse_utc(end)
    if end_s <= start_s:
        raise ValueError("Beigu laikam jābūt vēlākam par sākuma laiku.")
    return start_s, end_s


def split(parent: str, start, end, name: str = "", from_parent: bool = True) -> dict:
    """Izveido jaunu brauciena sesiju. Atgriež brauciena ierakstu (dict), kas saglabāts trips.json.

    from_parent: GNSS rezultātus (CSV, single, PPK) izgriež no visa ieraksta apstrādes (ieteicams; PPK tiek rēķināts
    vienreiz ar visu ieraksta kontekstu). Ja vecākam rezultātu vēl nav, brauciens tos saņems pēc vecāka apstrādes.
    """
    from . import trip_data
    start_s, end_s = _window(start, end)
    pdir = session_dir(parent)
    src = parent_bin(pdir)
    idx = get_index(parent)
    buf = src.read_bytes()
    plan(idx, buf, start_s, end_s)  # pārbauda logu pirms mapes izveides

    trips = store.list_trips(parent)
    trip_id = store.next_id(parent, trips)
    sdir = OUT_DIR / trip_id
    sdir.mkdir(parents=True)
    cut = _cut(idx, buf, src, sdir, start_s, end_s)
    cut["warnings"] += _overlap_warnings(trips, start_s, end_s)
    trip = {
        "id": trip_id, "parent": parent, "session": trip_id,
        "name": name or f"Brauciens {trip_id.rsplit('__t', 1)[1]}",
        **cut, "created": store.now(), "status": {"split": store.now()}, "sync": None, "video": None,
        "results_origin": {"mode": "parent" if from_parent else "trip"},
    }
    (sdir / "trip.json").write_text(json.dumps(trip, indent=2, ensure_ascii=False), encoding="utf-8")
    store.add_trip(parent, trip)
    if from_parent:
        trip_data.import_from_parent(trip_id)
    return store.get_trip(trip_id)


def resize(trip_id: str, start, end) -> dict:
    """Maina brauciena logu tajā pašā mapē: no jauna izgriež BIN un GNSS rezultātus, XDK pēc tā paša pogas laika.
    Fūzijas rezultāti tiek dzēsti (tie attiecas uz veco logu)."""
    from . import imu_sync, trip_data
    trip = store.get_trip(trip_id)
    parent = trip["parent"]
    start_s, end_s = _window(start, end)
    pdir = session_dir(parent)
    src = parent_bin(pdir)
    idx = get_index(parent)
    buf = src.read_bytes()
    plan(idx, buf, start_s, end_s)
    sdir = OUT_DIR / trip["session"]
    for sub in ("original", "csv", "rinex", "ppk", "fusion", "other"):
        if (sdir / sub).is_dir():
            shutil.rmtree(sdir / sub)
    cut = _cut(idx, buf, src, sdir, start_s, end_s)
    cut["warnings"] += _overlap_warnings(store.list_trips(parent), start_s, end_s, skip=trip_id)
    from_parent = trip_data.origin_mode(trip) == "parent"
    store.update_trip(trip_id, **cut, status={"split": store.now(), "csv": None, "rinex": None,
                                              "observation_single": None, "ppk": None, "fusion": None},
                      ppk_quality=None, slice_warnings=[])
    (sdir / "trip.json").write_text(json.dumps(store.get_trip(trip_id), indent=2, ensure_ascii=False), encoding="utf-8")
    if from_parent:
        trip_data.import_from_parent(trip_id)
    if trip.get("sync"):
        imu_sync.retrim(trip_id)
    return store.get_trip(trip_id)


def delete_trip_session(trip_id: str) -> None:
    d = OUT_DIR / trip_id
    if d.is_dir() and (d / "trip.json").is_file():  # dzēš tikai mapes, ko izveidojis dalītājs
        shutil.rmtree(d)
