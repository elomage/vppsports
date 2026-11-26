"""Braucienu plūsma: atpazīšana (kustība + pogas), rezultātu izgriešana no visa ieraksta, loga maiņa, XDK drifts.

Palaišana: python -m unittest discover -s src/positioning/tests"""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

from test_positioning import T0, Base  # noqa: E402

LEAP = 18


def iso(t: float, z: bool = True) -> str:
    s = datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="milliseconds")
    return s.replace("+00:00", "Z") if z else s.replace("+00:00", "")


def write_parent_results(root: Path) -> None:
    """Visa ieraksta (rec1) rezultāti: uztvērēja CSV ik 1 s (UTC), PPK CSV/POS ik 0.5 s (GPS laiks)."""
    rec = root / "rec1"
    (rec / "csv").mkdir(parents=True, exist_ok=True)
    (rec / "ppk").mkdir(parents=True, exist_ok=True)
    with (rec / "csv" / "bestnavxyz.csv").open("w") as f:
        f.write("utc,x_m,y_m,z_m\n")
        for s in range(100):
            f.write(f"{iso(T0 + s)},1,2,3\n")
    with (rec / "ppk" / "solution.csv").open("w") as f:
        f.write("time,x,y,z,direction\n")
        for k in range(200):
            f.write(f"{iso(T0 + LEAP + k * 0.5, z=False)},1,2,3,\n")  # RTKLIB: GPS laiks bez zonas
    with (rec / "ppk" / "solution.pos").open("w") as f:
        f.write("% program   : test\n%  GPST  latitude(deg) longitude(deg)  height(m)   Q  ns\n")
        for k in range(200):
            t = datetime.fromtimestamp(T0 + LEAP + k * 0.5, timezone.utc)
            q = 1 if k % 4 == 0 else 2  # 25 % fix
            f.write(f"{t.strftime('%Y/%m/%d %H:%M:%S.%f')[:-3]}   56.9   23.9   10.0   {q}  12\n")


class DetectTests(unittest.TestCase):
    def _track(self):
        t = np.arange(0.0, 600.0, 1.0)
        speed = np.zeros_like(t)
        speed[(t >= 100) & (t < 160)] = 20.0   # 1. brauciens, lejup
        speed[(t >= 130) & (t < 136)] = 0.5    # īsa apstāšanās brauciena vidū -> netiek dalīts
        speed[(t >= 300) & (t < 400)] = 6.0    # 2. brauciens (transports uz augšu)
        speed[250] = 40.0                       # viens izlēciens -> nav brauciens
        x = np.cumsum(speed)
        y = np.zeros_like(t)
        h = np.full_like(t, 100.0)
        h[(t >= 100) & (t < 160)] = np.linspace(100, 40, 60)
        h[t >= 160] = 40.0
        h[(t >= 300) & (t < 400)] = np.linspace(40, 100, 100)
        h[t >= 400] = 100.0
        return t, speed, x, y, h

    def test_motion_and_button_boundaries(self):
        from positioning import detect
        t, speed, x, y, h = self._track()
        presses = [{"seq": 1, "utc": 80.0}, {"seq": 2, "utc": 80.5}, {"seq": 3, "utc": 170.0}, {"seq": 4, "utc": 170.4}]
        c = detect.build_candidates(t, speed, x, y, h, presses)
        self.assertEqual(len(c), 2)
        a, b = c
        self.assertEqual(a["boundary"], "pogas")
        self.assertAlmostEqual(a["start"], 78.0)   # poga - 2 s
        self.assertAlmostEqual(a["end"], 172.4)    # pēdējais spiediens + 2 s
        self.assertEqual(a["direction"], "down")
        self.assertEqual(b["boundary"], "kustība")
        self.assertAlmostEqual(b["start"], 290.0)  # kustība - 10 s
        self.assertEqual(b["direction"], "up")

    def test_overlapping_windows_split_between_rides(self):
        from positioning import detect
        t = np.arange(0.0, 200.0, 1.0)
        speed = np.where(((t >= 20) & (t < 60)) | ((t >= 70) & (t < 110)), 10.0, 0.0)
        x = np.cumsum(speed)
        c = detect.build_candidates(t, speed, x, np.zeros_like(t), np.zeros_like(t), [], {"merge_gap_s": 5.0})
        self.assertEqual(len(c), 2)
        self.assertLessEqual(c[0]["end"], c[1]["start"])
        self.assertAlmostEqual(c[0]["end"], 64.5)  # vidū starp 59 (1. kustības beigas) un 70 (2. sākums)

    def test_static_button_pair_only_on_request(self):
        from positioning import detect
        t = np.arange(0.0, 100.0, 1.0)
        z = np.zeros_like(t)
        presses = [{"seq": 1, "utc": 10.0}, {"seq": 2, "utc": 60.0}]
        self.assertEqual(detect.build_candidates(t, z, z, z, z, presses), [])
        c = detect.build_candidates(t, z, z, z, z, presses, {"include_static": True})
        self.assertEqual(len(c), 1)
        self.assertFalse(c[0]["moving"])

    def test_press_markers_group(self):
        from positioning import detect
        m = detect.press_markers([{"seq": i, "utc": u} for i, u in enumerate([1.0, 1.4, 5.0, 100.0, 101.0])], 15.0)
        self.assertEqual([(x.n, x.start, x.end) for x in m], [(3, 1.0, 5.0), (2, 100.0, 101.0)])


class ClockDriftTests(unittest.TestCase):
    def test_linear_drift_gives_local_clock0(self):
        from positioning import imu_sync
        ppm = 40e-6
        # XDK pulkstenis iet par 40 ppm ātrāk: clock0(t) = c + ppm*(t - t0)
        pairs = [(t, 5000.0 - ppm * (t - 1000.0)) for t in (1000.0, 1001.0, 4600.0, 4601.0)]
        loc = imu_sync.local_clock0(pairs, 4500.0, 4560.0)
        self.assertEqual(loc["model"], "linear")
        self.assertAlmostEqual(loc["drift_ppm"], -40.0, places=3)
        self.assertAlmostEqual(loc["clock0"], 5000.0 - ppm * 3530.0, places=6)
        glob = float(np.median([c for _, c in pairs]))
        self.assertGreater(abs(glob - loc["clock0"]) * 1000.0, 30.0)  # globālais clock0 te kļūdītos > 30 ms

    def test_short_span_uses_median(self):
        from positioning import imu_sync
        loc = imu_sync.local_clock0([(100.0, 7.0), (101.0, 7.002)], 90.0, 150.0)
        self.assertEqual(loc["model"], "median")
        self.assertAlmostEqual(loc["clock0"], 7.001, places=6)

    def test_pairing_tolerates_drift(self):
        import sync_button
        drift = 80e-6
        g = [sync_button.Press(i + 1, t, 0) for i, t in enumerate([10.0, 10.5, 3010.0, 3010.6])]
        x = [sync_button.Press(i + 1, (t - 10.0) * (1 + drift) + 3.0, 0) for i, t in enumerate([10.0, 10.5, 3010.0, 3010.6])]
        self.assertEqual(len(sync_button.pair_presses(g, x)), 4)


class SliceTests(Base):
    def setUp(self):
        super().setUp()
        write_parent_results(Path(self.tmp.name))

    def test_split_takes_results_from_parent(self):
        from positioning import splitter, store, tracks
        trip = splitter.split("rec1", T0 + 70, T0 + 90)
        tdir = Path(self.tmp.name) / trip["session"]
        rows = (tdir / "csv" / "bestnavxyz.csv").read_text().splitlines()
        self.assertEqual(len(rows) - 1, 21)  # 70..90 ieskaitot
        ppk = (tdir / "ppk" / "solution.csv").read_text().splitlines()
        self.assertEqual(len(ppk) - 1, 41)   # 0.5 s solis, GPS laiks nobīdīts par 18 s
        self.assertTrue(ppk[1].startswith(iso(T0 + 70 + LEAP, z=False)[:19]))
        t = store.get_trip(trip["id"])
        self.assertEqual(t["results_origin"]["mode"], "parent")
        self.assertTrue(t["status"].get("ppk") and t["status"].get("csv"))
        q = t["ppk_quality"]["fixed"]
        self.assertEqual(q["epochs"], 41)
        self.assertAlmostEqual(q["fix_pct"], round(100 * 11 / 41, 1))
        self.assertTrue(any("fix" in w for w in t["slice_warnings"]))
        self.assertIn("fixed_ppk", tracks.available_gnss(tdir))

    def test_separate_mode_does_not_slice(self):
        from positioning import splitter
        trip = splitter.split("rec1", T0 + 70, T0 + 90, from_parent=False)
        self.assertFalse((Path(self.tmp.name) / trip["session"] / "ppk" / "solution.csv").exists())

    def test_stale_and_reslice_after_parent_reprocessing(self):
        import os
        import time
        from positioning import splitter, store, trip_data
        trip = splitter.split("rec1", T0 + 70, T0 + 90)
        self.assertFalse(trip_data.stale(store.get_trip(trip["id"])))
        p = Path(self.tmp.name) / "rec1" / "ppk" / "solution.csv"
        st = p.stat()
        os.utime(p, (st.st_atime, st.st_mtime + 5))
        self.assertTrue(trip_data.stale(store.get_trip(trip["id"])))
        trip_data.reslice_all("rec1")
        self.assertFalse(trip_data.stale(store.get_trip(trip["id"])))

    def test_legacy_processed_trip_not_overwritten(self):
        from positioning import splitter, store, trip_data
        trip = splitter.split("rec1", T0 + 70, T0 + 90, from_parent=False)
        store.update_trip(trip["id"], results_origin=None, status={"ppk": "2026-11-01T00:00:00+00:00"})
        self.assertEqual(trip_data.origin_mode(store.get_trip(trip["id"])), "trip")
        self.assertEqual(trip_data.reslice_all("rec1"), [])

    def test_resize_keeps_id_and_reslices(self):
        from positioning import splitter, store
        trip = splitter.split("rec1", T0 + 70, T0 + 90)
        (Path(self.tmp.name) / trip["session"] / "fusion").mkdir()
        new = splitter.resize(trip["id"], T0 + 60, T0 + 95)
        self.assertEqual(new["id"], trip["id"])
        self.assertEqual(new["packets"], 36)  # 35 BESTNAV + GPS ephemeris t=60
        tdir = Path(self.tmp.name) / trip["session"]
        self.assertEqual(len((tdir / "csv" / "bestnavxyz.csv").read_text().splitlines()) - 1, 36)
        self.assertFalse((tdir / "fusion").exists())
        self.assertEqual(len(store.list_trips("rec1")), 1)


class PpkQualityCsvTests(unittest.TestCase):
    def test_pos_quality_becomes_position_type_and_sigma(self):
        import tempfile
        from gnss_to_csv import convert_pos_to_csv
        from gnss_imu_fusion import FusionConfig
        from imu_kalman import load_gnss
        with tempfile.TemporaryDirectory() as d:
            pos, out = Path(d) / "s.pos", Path(d) / "s.csv"
            pos.write_text("% (lat/lon/height=WGS84/ellipsoidal,Q=1:fix,2:float)\n"
                           "2026/05/19 17:30:00.000   56.9493   23.9349   30.3   1  20\n"
                           "2026/05/19 17:30:00.050   56.9493   23.9349   30.3   2  20\n"
                           "2026/05/19 17:30:00.100   56.9493   23.9349   30.3   4  20\n")
            convert_pos_to_csv(pos, out)
            lines = out.read_text().splitlines()
            self.assertEqual(lines[0], "time,x,y,z,direction,q,position_type")
            self.assertEqual([l.split(",")[-1] for l in lines[1:]], ["NARROW_INT", "NARROW_FLOAT", "PSRDIFF"])
            cfg = FusionConfig.load(None, {})
            sig = [cfg.sigma_for("fixed_ppk", p.position_type, p.sigma_m) for p in load_gnss(out)]
            self.assertEqual(sig, [0.05, 0.3, 0.8])  # agrāk visām 0.05 (avota noklusējums)


class ApiTests(Base):
    def setUp(self):
        super().setUp()
        write_parent_results(Path(self.tmp.name))

    def test_batch_patch_and_from_parent(self):
        import json
        import threading
        import urllib.request
        from positioning import server

        srv = server.make_server("127.0.0.1", 0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def req(path, body=None, method=None):
            r = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                       headers={"Content-Type": "application/json"}, method=method)
            with urllib.request.urlopen(r) as resp:
                return json.loads(resp.read())

        r = req("/api/recordings/rec1/trips/batch", {"windows": [{"start_utc": iso(T0 + 10), "end_utc": iso(T0 + 30), "name": "A"},
                                                                {"start_utc": iso(T0 + 50), "end_utc": iso(T0 + 70), "name": "B"}]})
        self.assertEqual([t["name"] for t in r["trips"]], ["A", "B"])
        tid = r["trips"][1]["id"]
        r = req(f"/api/trips/{tid}", {"start_utc": iso(T0 + 50), "end_utc": iso(T0 + 80)}, "PATCH")
        self.assertEqual(r["trip"]["end_utc"], iso(T0 + 80))
        r = req(f"/api/trips/{tid}/from-parent", {})
        self.assertEqual(r["files"]["csv/bestnavxyz.csv"], 31)
        r = req("/api/recordings/rec1/ppk-quality")
        self.assertEqual(r["quality"]["fixed"]["fix_pct"], 25.0)
        r = req("/api/recordings/rec1/trips")
        self.assertEqual([t["stale"] for t in r["trips"]], [False, False])


if __name__ == "__main__":
    unittest.main()
