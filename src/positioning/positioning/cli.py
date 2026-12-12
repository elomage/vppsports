"""python -m positioning <komanda>: list | import-folder | process-recording | detect | split | resize | reslice | process | sync | fuse | video | serve"""
from __future__ import annotations

import argparse
import json
import sys

from . import detect, fusion, import_folder, imu_sync, pipeline, recordings, server, splitter, trip_data, video


def _p(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows konsole (cp1252) nespēj izdrukāt latviešu burtus
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="positioning")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="garie ieraksti")
    s = sub.add_parser("import-folder", help="SD karšu mape (gnss/ + xdk/): ieraksti, XDK piesaiste pēc pogām, brauciens katram XDK, fūzija")
    s.add_argument("folder"); s.add_argument("--dry-run", action="store_true", help="tikai parādīt XDK -> GNSS piesaisti")
    s.add_argument("--no-process", action="store_true"); s.add_argument("--no-fuse", action="store_true")
    s.add_argument("--min-trip-s", type=float, default=import_folder.MIN_TRIP_S)
    s.add_argument("--sources"); s.add_argument("--methods"); s.add_argument("--jobs", type=int, default=4)
    s = sub.add_parser("process-recording", help="1. solis: CSV/RINEX/single/PPK VISAM ierakstam, tad braucieni tiek izgriezti no jauna")
    s.add_argument("recording"); s.add_argument("--steps", default="csv,rinex,observation_single,ppk")
    s.add_argument("--base", default="auto"); s.add_argument("--ppk-mode", default="all"); s.add_argument("--no-reslice", action="store_true")
    s = sub.add_parser("detect", help="2. solis: atrast braucienus (kustība + SYNC pogas)")
    s.add_argument("recording"); s.add_argument("--create", action="store_true", help="uzreiz izveidot atzīmētos")
    s.add_argument("--set", action="append", default=[], help="PARAM=VĒRTĪBA (piem. v_move_mps=3), atkārtojams")
    s = sub.add_parser("split", help="izveido braucienu laika logā")
    s.add_argument("recording"); s.add_argument("start"); s.add_argument("end"); s.add_argument("--name", default="")
    s.add_argument("--separate", action="store_true", help="neņemt rezultātus no visa ieraksta (rezerves režīms griezt->PPK)")
    s = sub.add_parser("resize", help="mainīt brauciena logu (PPK netiek pārrēķināts)")
    s.add_argument("trip"); s.add_argument("start"); s.add_argument("end")
    s = sub.add_parser("reslice", help="atjaunot brauciena(-u) GNSS rezultātus no visa ieraksta")
    s.add_argument("target", help="brauciena id vai ieraksta id (tad visi tā braucieni)")
    s = sub.add_parser("process", help="CSV/RINEX/PPK braucienam")
    s.add_argument("trip"); s.add_argument("--steps", default="csv,rinex,observation_single")
    s.add_argument("--base", default="auto"); s.add_argument("--ppk-mode", default="all")
    s = sub.add_parser("sync", help="IMU sinhronizācija braucienam")
    s.add_argument("trip"); s.add_argument("xdk")
    s.add_argument("--method", default="button", choices=["button", "manual", "pairs", "yaw", "suggest"])
    s.add_argument("--clock0-utc"); s.add_argument("--shift-s", type=float)
    s.add_argument("--pair", action="append", default=[], help="GNSS_UTC=XDK_T_S, atkārtojams")
    s = sub.add_parser("fuse", help="GNSS avots × Kalman metode")
    s.add_argument("trip"); s.add_argument("--sources"); s.add_argument("--methods"); s.add_argument("--jobs", type=int, default=4)
    s = sub.add_parser("video", help="video nobīde")
    s.add_argument("trip"); s.add_argument("--path"); s.add_argument("--start-utc")
    s.add_argument("--video-t", type=float); s.add_argument("--utc"); s.add_argument("--shift-s", type=float)
    s = sub.add_parser("serve", help="HTTP API")
    s.add_argument("--host", default="localhost"); s.add_argument("--port", type=int, default=8765)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "list":
            _p(recordings.list_recordings())
        elif a.cmd == "import-folder":
            r = import_folder.run(a.folder, process=not a.no_process, fuse=not a.no_fuse, dry_run=a.dry_run,
                                  min_trip_s=a.min_trip_s, fuse_sources=a.sources.split(",") if a.sources else None,
                                  fuse_methods=a.methods.split(",") if a.methods else None, jobs=a.jobs, log=print)
            _p(r)
        elif a.cmd == "process-recording":
            r = pipeline.process_recording(a.recording, a.steps.split(","), a.base, a.ppk_mode, reslice=not a.no_reslice, log=print)
            _p({k: v for k, v in r.items() if k != "results"})
            return 0 if r["ok"] else 1
        elif a.cmd == "detect":
            params = {}
            for item in a.set:
                k, _, v = item.partition("=")
                params[k] = v.lower() in ("1", "true", "yes") if k == "include_static" else float(v)
            r = detect.detect(a.recording, params)
            for c in r["candidates"]:
                print(f"{'x' if c['selected'] else ' '} {c['start_utc']} .. {c['end_utc']}  {c['duration_s']:6.0f} s  "
                      f"{c['peak_mps'] * 3.6:5.0f} km/h  {c['distance_m']:6.0f} m  dh {c['height_change_m']:+6.1f}  "
                      f"{c['boundary']:<13} {c['direction']} {'pārklājas: ' + ','.join(c['overlaps']) if c['overlaps'] else ''}")
            if a.create:
                made = detect.create(a.recording, [{"start_utc": c["start_utc"], "end_utc": c["end_utc"], "name": c["suggested_name"]}
                                                   for c in r["candidates"] if c["selected"]])
                _p([{"id": t["id"], "start_utc": t["start_utc"], "end_utc": t["end_utc"]} for t in made])
        elif a.cmd == "split":
            _p(splitter.split(a.recording, a.start, a.end, a.name, from_parent=not a.separate))
        elif a.cmd == "resize":
            _p(splitter.resize(a.trip, a.start, a.end))
        elif a.cmd == "reslice":
            _p(trip_data.import_from_parent(a.target) if "__t" in a.target else trip_data.reslice_all(a.target))
        elif a.cmd == "process":
            r = pipeline.process(a.trip, a.steps.split(","), a.base, a.ppk_mode, log=print)
            return 0 if r["ok"] else 1
        elif a.cmd == "sync":
            if a.method == "suggest":
                _p(imu_sync.suggest(a.trip, a.xdk))
            else:
                pairs = [{"gnss_utc": x.split("=")[0], "xdk_t_s": float(x.split("=")[1])} for x in a.pair]
                _p(imu_sync.set_sync(a.trip, a.method, a.xdk, a.clock0_utc, pairs or None, a.shift_s))
        elif a.cmd == "fuse":
            r = fusion.run_matrix(a.trip, a.sources.split(",") if a.sources else None,
                                  a.methods.split(",") if a.methods else None, a.jobs, log=print)
            _p(r["runs"])
        elif a.cmd == "video":
            _p(video.set_video(a.trip, a.path, a.start_utc, a.video_t, a.utc, shift_s=a.shift_s))
        elif a.cmd == "serve":
            server.serve(a.host, a.port)
    except (ValueError, SystemExit) as exc:
        print(f"Kļūda: {exc}", file=sys.stderr)
        return 2
    return 0
