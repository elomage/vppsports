"""Vienas brauciena dienas SD karšu mapes imports: GNSS ieraksti + vairāki XDK žurnāli katram ierakstam.

    <mape>/gnss/LOGnnnnn.BIN, SYNCnnnnn.CSV     (Pico + UM982; viens SYNC fails katram BIN)
    <mape>/xdk/LOG_nnn.CSV, SYNC_nnn.CSV        (XDK; viens SYNC fails katram žurnālam)

GNSS loggeris ieraksta ilgāk nekā katrs XDK žurnāls, tāpēc vienam GNSS ierakstam pieder vairāki XDK žurnāli. Numuri
nesakrīt (LOG00001.BIN ↔ LOG_001..004), tāpēc XDK žurnāls tiek piesaistīts pēc pogu spiedienu atstarpēm:

1. katram GNSS ierakstam Pico pulkstenis tiek datēts no visiem spiedieniem, ko BIN var datēt (rx_bytes -> UTC);
2. katram (XDK žurnāls, GNSS ieraksts) pārim spiedieni tiek sapāroti pēc atstarpēm (sync_button.pair_presses);
3. alkatīgi: vispirms pāris ar visvairāk sapārotiem spiedieniem (tad mazāko atstarpju kļūdu); tā GNSS spiedieni tiek
   "aizņemti", un XDK žurnālu laika logi vienā ierakstā nedrīkst pārklāties. Tā divu spiedienu žurnāls nevar nozagt
   spiedienus, kas jau pieder trīs-piecu spiedienu žurnālam.

Pēc tam katram XDK žurnālam tiek izveidots brauciens tieši XDK žurnāla laika logā (sagriezts pa XDK ierakstiem),
iestatīta pogas sinhronizācija un (pēc izvēles) palaista fūzija. Atkārtota palaišana ir droša: BIN dublikāti netiek
veidoti, esošie braucieni ar to pašu nosaukumu tiek izmantoti atkārtoti.
"""
from __future__ import annotations

import re
import shutil
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import store
from .paths import OUT_DIR, session_dir

Log = Callable[[str], None]
MIN_TRIP_S = 30.0          # īsāks GNSS pārklājums -> brauciens netiek veidots (XDK bez GNSS)
WINDOW_SLACK_S = 2.0       # blakus esošo XDK žurnālu logi drīkst pieskarties
MIN_SPAN_OVERLAP = 0.5     # XDK logam jāatrodas GNSS loggera darbības laikā vismaz par pusi
MIN_PAIRS = 2              # viens spiediens sapārojas ar jebkuru (atstarpes nav ar ko salīdzināt)


def _num(name: str) -> int | None:
    m = re.search(r"(\d+)", Path(name).stem)
    return int(m.group(1)) if m else None


@dataclass
class Gnss:
    bin: Path
    sync: Path | None
    presses: list = field(default_factory=list)
    pico_to_utc: float | None = None
    t0: float = 0.0  # pirmais/pēdējais derīgais uztvērēja laiks BIN
    t1: float = 0.0
    span1: float = 0.0  # loggera darbības beigas (pēdējais derīgais laiks vai pēdējais spiediens pēc Pico pulksteņa)
    recording: str | None = None
    claimed: set = field(default_factory=set)
    windows: list = field(default_factory=list)


@dataclass
class Xdk:
    log: Path
    sync: Path | None
    presses: list = field(default_factory=list)
    t_first: float = 0.0
    t_last: float = 0.0
    rows: int = 0


def _xdk_span(path: Path) -> tuple[float, float, int]:
    first = last = None
    rows = 0
    with path.open("r", encoding="utf-8-sig") as f:
        next(f, None)
        for line in f:
            try:
                t = float(line.split(",", 1)[0]) / 1000.0
            except ValueError:
                continue
            first = t if first is None else first
            last, rows = t, rows + 1
    if first is None:
        raise ValueError(f"{path.name}: nav datu rindu")
    return first, last, rows


def scan(folder: Path) -> tuple[list[Gnss], list[Xdk]]:
    """Atrod GNSS BIN (+ SYNC ar to pašu numuru) un XDK žurnālus (+ SYNC_nnn) mapē (rekursīvi)."""
    from .workspace import sniff
    folder = Path(folder)
    gnss = []
    for b in sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() == ".bin"):
        n = _num(b.name)
        cand = [p for p in b.parent.glob("*") if p.is_file() and re.fullmatch(r"SYNC\d+\.CSV", p.name, re.I) and _num(p.name) == n]
        gnss.append(Gnss(b, cand[0] if cand else None))
    xdk = []
    for p in sorted(p for p in folder.rglob("*.[Cc][Ss][Vv]") if p.is_file()):
        if re.match(r"SYNC", p.name, re.I) or sniff(p).get("kind") != "xdk":
            continue
        n = _num(p.name)
        cand = [s for s in p.parent.glob("*") if re.fullmatch(r"SYNC_\d+\.CSV", s.name, re.I) and _num(s.name) == n]
        xdk.append(Xdk(p, cand[0] if cand else None))
    return gnss, xdk


def prepare(gnss: list[Gnss], xdk: list[Xdk], log: Log | None = None) -> None:
    """Nolasa spiedienus, BIN laika diapazonu un Pico pulksteņa nobīdi; XDK žurnālu laika diapazonu."""
    import sync_button as sb
    for g in gnss:
        clock = sb.ByteClock(g.bin)
        g.t0, g.t1 = clock.seconds[0], clock.seconds[-1]
        g.presses = sb.read_gnss_sync(g.sync) if g.sync else []
        dated = [(clock.utc_at(p.marker), p.t_s) for p in g.presses]
        res = [u - t for u, t in dated if u is not None]
        g.pico_to_utc = statistics.median(res) if res else None
        g.span1 = max([g.t1] + ([p.t_s + g.pico_to_utc for p in g.presses] if g.pico_to_utc is not None else []))
        if log:
            log(f"GNSS {g.bin.name}: {store.iso(g.t0)} .. {store.iso(g.t1)}, spiedieni {len(g.presses)}"
                + ("" if g.pico_to_utc is not None else " (Pico pulkstenis nav datējams)"))
    for x in xdk:
        x.t_first, x.t_last, x.rows = _xdk_span(x.log)
        x.presses = sb.read_xdk_sync(x.sync) if x.sync else []


def _candidate(g: Gnss, x: Xdk) -> dict | None:
    import sync_button as sb
    if g.pico_to_utc is None or not x.presses:
        return None
    free = [p for p in g.presses if p.seq not in g.claimed]
    pairs = sb.pair_presses(free, x.presses) if free else []
    if len(pairs) < MIN_PAIRS:
        return None
    c0s = [gp.t_s + g.pico_to_utc - xp.t_s for gp, xp, _ in pairs]
    c0 = statistics.median(c0s)
    lo, hi = c0 + x.t_first, c0 + x.t_last
    if any(lo < w1 - WINDOW_SLACK_S and hi > w0 + WINDOW_SLACK_S for w0, w1 in g.windows):
        return None
    span_ov = max(0.0, min(hi, g.span1) - max(lo, g.t0))
    if span_ov < MIN_SPAN_OVERLAP * (hi - lo):
        return None
    errs = [abs(e) for *_, e in pairs]
    return {"gnss": g, "xdk": x, "pairs": pairs, "clock0": c0, "lo": lo, "hi": hi,
            "spread_ms": (max(c0s) - min(c0s)) * 1000.0, "max_err_ms": max(errs) * 1000.0,
            "gnss_overlap_s": max(0.0, min(hi, g.t1) - max(lo, g.t0)),
            "score": (len(pairs), -max(errs))}


def match(gnss: list[Gnss], xdk: list[Xdk]) -> tuple[list[dict], list[Xdk]]:
    """Alkatīga XDK -> GNSS piesaiste pēc spiedienu atstarpēm (sk. moduļa aprakstu)."""
    left, out = list(xdk), []
    while left:
        cands = [c for x in left for g in gnss if (c := _candidate(g, x))]
        if not cands:
            break
        best = max(cands, key=lambda c: c["score"])
        g, x = best["gnss"], best["xdk"]
        g.claimed |= {gp.seq for gp, _, _ in best["pairs"]}
        g.windows.append((best["lo"], best["hi"]))
        out.append(best)
        left.remove(x)
    return sorted(out, key=lambda c: c["lo"]), left


def _ensure_recording(g: Gnss, log: Log | None) -> str:
    from .workspace import create_recording
    tmp_dir = OUT_DIR / ".import_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp = tmp_dir / g.bin.name
    shutil.copy2(g.bin, tmp)
    try:
        r = create_recording(tmp, g.bin.name)
    finally:
        if tmp.exists():
            tmp.unlink()
        shutil.rmtree(tmp_dir, ignore_errors=True)
    sdir = session_dir(r["id"])
    if g.sync:
        (sdir / "sync").mkdir(parents=True, exist_ok=True)
        shutil.copy2(g.sync, sdir / "sync" / g.sync.name)
    if log:
        log(f"{g.bin.name} -> {r['id']}{' (jau bija)' if r['duplicate'] else ''}")
    return r["id"]


def _trip_by_name(rec: str, name: str) -> dict | None:
    return next((t for t in store.list_trips(rec) if t.get("name") == name), None)


def run(folder: Path, process: bool = True, fuse: bool = True, dry_run: bool = False, min_trip_s: float = MIN_TRIP_S,
        fuse_sources: list[str] | None = None, fuse_methods: list[str] | None = None, jobs: int = 4,
        log: Log | None = None) -> dict:
    from . import fusion, imu_sync, pipeline, splitter
    log = log or (lambda s: None)
    gnss, xdk = scan(folder)
    if not gnss:
        raise ValueError(f"{folder}: nav neviena GNSS .BIN")
    prepare(gnss, xdk, log)
    matched, unmatched = match(gnss, xdk)
    report: dict = {"folder": str(folder), "recordings": [], "links": [], "unmatched": [x.log.name for x in unmatched]}
    for c in matched:
        g, x = c["gnss"], c["xdk"]
        log(f"  {x.log.name} -> {g.bin.name}: {len(c['pairs'])} pāri (GNSS #{[gp.seq for gp, _, _ in c['pairs']]}), "
            f"kļūda ≤ {c['max_err_ms']:.0f} ms, logs {store.iso(c['lo'])} .. {store.iso(c['hi'])}, GNSS pārklājums {c['gnss_overlap_s']:.0f} s")
    for x in unmatched:
        log(f"  {x.log.name}: nav piesaistāms nevienam GNSS ierakstam")
    if dry_run:
        report["links"] = [{"xdk": c["xdk"].log.name, "gnss": c["gnss"].bin.name, "pairs": len(c["pairs"]),
                            "start_utc": store.iso(c["lo"]), "end_utc": store.iso(c["hi"]),
                            "gnss_overlap_s": c["gnss_overlap_s"]} for c in matched]
        return report

    for g in gnss:
        g.recording = _ensure_recording(g, log)
        sdir = session_dir(g.recording)
        entry = {"id": g.recording, "bin": g.bin.name}
        if process and not (sdir / "csv" / "bestnavxyz.csv").is_file():
            log(f"Apstrādā visu ierakstu {g.recording} (csv, rinex, single, ppk)…")
            r = pipeline.process_recording(g.recording, ["csv", "rinex", "observation_single", "ppk"], reslice=True)
            entry["processed"] = r["done"]
            log(f"  gatavi soļi: {', '.join(r['done']) or '—'}")
        report["recordings"].append(entry)

    import attach_xdk
    for c in matched:
        g, x = c["gnss"], c["xdk"]
        sdir = session_dir(g.recording)
        first = not (sdir / "imu" / "imu_links.json").is_file()
        entry = attach_xdk.attach(sdir, x.log, x.sync, g.sync, first, note="import_folder")
        link = {"xdk": x.log.name, "recording": g.recording, "pairs": len(c["pairs"]),
                "clock0": store.iso(c["clock0"]), "start_utc": store.iso(c["lo"]), "end_utc": store.iso(c["hi"])}
        c0 = (entry.get("sync") or {}).get("xdk_clock0_utc")
        if c0 is None or abs(c0 - c["clock0"]) > 0.5:
            link["warning"] = f"attach_xdk pogu sasaiste nesakrīt ar importa piesaisti ({c0} pret {c['clock0']:.3f})"
        lo, hi = max(c["lo"], g.t0), min(c["hi"], g.t1)
        name = f"XDK {x.log.stem}"
        if hi - lo < min_trip_s:
            link["trip"] = None
            link["skipped"] = f"GNSS datu XDK logā tikai {max(0.0, hi - lo):.0f} s (BIN beidzas {store.iso(g.t1)})"
            log(f"{x.log.name}: brauciens netiek veidots — {link['skipped']}")
            report["links"].append(link)
            continue
        trip = _trip_by_name(g.recording, name)
        if trip is None:
            trip = splitter.split(g.recording, lo, hi, name)
            log(f"{x.log.name}: brauciens {trip['id']} {trip['start_utc']} .. {trip['end_utc']}")
        sync = imu_sync.set_sync(trip["id"], "button", x.log.name)
        link.update(trip=trip["id"], sync_model=sync.get("model"), sync_confidence=sync.get("confidence"),
                    overlap_s=sync.get("overlap_s"), warnings=sync.get("warnings"))
        if fuse:
            try:
                runs = fusion.run_matrix(trip["id"], fuse_sources, fuse_methods, jobs)["runs"]
                link["fusion_runs"] = len(runs)
                log(f"  fūzija: {len(runs)} varianti")
            except ValueError as exc:
                link["fusion_error"] = str(exc)
                log(f"  fūzija neizdevās: {exc}")
        report["links"].append(link)
    return report
