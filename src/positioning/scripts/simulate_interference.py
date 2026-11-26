"""Make SYNTHETIC copies of a GNSS recording as if the receiver had been hit by RF interference (jamming).

The interference is written into the Unicore N4 BIN itself, so every derived product (CSV, RINEX, RTKLIB
single, Kalman fusion) is recomputed from the disturbed data. IMU/XDK logs, SYNC files and video are copied
unchanged, because a GNSS jammer does not affect them.

Usage:
  python scripts/simulate_interference.py 20261103_231217Z_LOG00005                 # all 5 levels
  python scripts/simulate_interference.py 20261103_231217Z_LOG00005 --levels 2 4 --process
  python scripts/simulate_interference.py 20261103_231217Z_LOG00005 --force         # overwrite existing copies

Each copy is out/<recording>_traucets_<n>_<name>/ and has interference/interference.json (parameters,
episodes, statistics) and interference/truth.csv (10 Hz: injected C/N0 drop, satellites kept, injected
position error), so the real effect on any method can be measured against the known disturbance.

Interference model
  drop(t)  C/N0 loss in dB = background + sum of episodes (cosine ramp up, plateau, ramp down) + slow
           fluctuation. L1-band signals get the full drop, other bands 70 % (a typical L1 jammer).
  OBSVMCMP / OBSVHCMP (138/139), per signal:
           C/N0 - drop < 25 dB-Hz  -> signal lost (record removed), re-acquired only above 28 dB-Hz;
           C/N0 - drop < 30 dB-Hz  -> carrier phase lost (lock time restarts = cycle slip);
           extra pseudorange / Doppler / phase noise ~ sqrt(10^(drop/10) - 1) (code tracking jitter).
  BESTNAVXYZ(H) 240/242, BESTNAV(H) 2118/2119:
           < 5 satellites left -> INSUFFICIENT_OBS / NONE (no position);
           otherwise a Gauss-Markov position (tau 10 s) and velocity (tau 1.5 s) error scaled by the drop
           and by the satellite loss, larger reported sigmas and satellite counts.
  UNIHEADING 972: invalid above 12 dB or below 8 satellites, otherwise noisier heading/pitch.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import shutil
import struct
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "converting" / "to_rinex" / "rinex305_toolkit" / "rinex305_toolkit"))

from positioning.binpackets import GPS_EPOCH_UNIX, WEEK_S, iter_pkts, unicore_crc  # noqa: E402
from rinex305_conversion_full import SIGNAL_MAP_STANDARD  # noqa: E402

OUT_DIR = ROOT / "out"

MSG_OBS = (138, 139)
MSG_NAVXYZ = (240, 242)
MSG_NAV = (2118, 2119)
MSG_HEADING = 972

CN0_LOST = 25.0       # dB-Hz: below this the signal is not tracked
CN0_REACQ = 28.0      # dB-Hz: a lost signal is re-acquired only above this
CN0_PHASE = 30.0      # dB-Hz: below this there is no carrier phase
MIN_SATS = 5          # fewer satellites -> no position solution
GRID_DT = 0.1         # s, time grid of the disturbance and the injected errors


@dataclass(frozen=True)
class Level:
    n: int
    name: str
    label: str
    episodes: int
    duration_s: float
    peak_db: float
    background_db: float


LEVELS = {
    1: Level(1, "viegls", "Viegli traucējumi", 1, 20.0, 8.0, 0.0),
    2: Level(2, "merens", "Mēreni traucējumi", 2, 30.0, 15.0, 0.0),
    3: Level(3, "videjs", "Vidēji stipri traucējumi", 3, 40.0, 21.0, 1.0),
    4: Level(4, "stiprs", "Stipri traucējumi", 3, 60.0, 28.0, 3.0),
    5: Level(5, "loti_stiprs", "Ļoti stipri traucējumi", 4, 75.0, 36.0, 5.0),
}


# ---------------------------------------------------------------- helpers
def gm_process(n: int, tau_s: float, rng: np.random.Generator) -> np.ndarray:
    """Unit-variance first-order Gauss-Markov sequence on the GRID_DT grid."""
    a = math.exp(-GRID_DT / tau_s)
    w = rng.standard_normal(n) * math.sqrt(1 - a * a)
    out = np.empty(n)
    out[0] = rng.standard_normal()
    for i in range(1, n):
        out[i] = a * out[i - 1] + w[i]
    return out


def ecef_to_llh(x: float, y: float, z: float) -> tuple[float, float]:
    a, e2 = 6378137.0, 6.69437999014e-3
    lon = math.atan2(y, x)
    p = math.hypot(x, y)
    lat = math.atan2(z, p * (1 - e2))
    for _ in range(5):
        n = a / math.sqrt(1 - e2 * math.sin(lat) ** 2)
        h = p / math.cos(lat) - n
        lat = math.atan2(z, p * (1 - e2 * n / (n + h)))
    return lat, lon


def enu_to_ecef_delta(e: float, n: float, u: float, lat: float, lon: float) -> tuple[float, float, float]:
    sl, cl, sp, cp = math.sin(lat), math.cos(lat), math.sin(lon), math.cos(lon)
    return (-sp * e - sl * cp * n + cl * cp * u,
            cp * e - sl * sp * n + cl * sp * u,
            cl * n + sl * u)


def utc_iso(gps_s: float, leap: int) -> str:
    return datetime.fromtimestamp(GPS_EPOCH_UNIX + gps_s - leap, timezone.utc).isoformat(timespec="milliseconds")


def bits(v: int, off: int, width: int, signed: bool = False) -> int:
    x = (v >> off) & ((1 << width) - 1)
    if signed and x & (1 << (width - 1)):
        x -= 1 << width
    return x


def set_bits(v: int, off: int, width: int, value: int) -> int:
    mask = ((1 << width) - 1) << off
    return (v & ~mask) | ((value & ((1 << width) - 1)) << off)


def repack(header: bytes, payload: bytes) -> bytes:
    h = bytearray(header)
    struct.pack_into("<H", h, 6, len(payload))
    body = bytes(h) + payload
    return body + struct.pack("<I", unicore_crc(body))


# ---------------------------------------------------------------- disturbance in time
class Disturbance:
    def __init__(self, level: Level, t0: float, t1: float, ride: tuple[float, float], seed: int):
        self.level, self.t0 = level, t0
        self.grid = np.arange(t0, t1 + GRID_DT, GRID_DT)
        n = len(self.grid)
        rng = np.random.default_rng(seed)        # the same seed for every level: stronger levels = same shape, scaled
        self.episodes = []
        r0, r1 = ride
        span = r1 - r0
        activity = np.zeros(n)
        for i in range(level.episodes):
            c = r0 + span * (i + 0.5) / level.episodes
            d = min(level.duration_s, span / level.episodes * 0.95)
            s, e = c - d / 2, c + d / 2
            ramp = 0.3 * d
            p = np.zeros(n)
            m = (self.grid >= s) & (self.grid <= e)
            tt = self.grid[m]
            p[m] = np.minimum(1.0, np.minimum(tt - s, e - tt) / ramp)
            p = 0.5 - 0.5 * np.cos(np.pi * np.clip(p, 0, 1))
            activity = np.maximum(activity, p)
            self.episodes.append({"start_gps_s": s, "end_gps_s": e, "peak_db": level.peak_db})
        self.activity = activity
        fluct = gm_process(n, 3.0, rng) * 1.5
        self.drop = np.clip(level.background_db + level.peak_db * activity + fluct * (activity + level.background_db / 10), 0, None)
        self.err_e, self.err_n, self.err_u = (gm_process(n, 10.0, rng) for _ in range(3))
        self.verr_e, self.verr_n, self.verr_u = (gm_process(n, 1.5, rng) for _ in range(3))
        self.hdg = gm_process(n, 2.0, rng)
        self.sig_rng = np.random.default_rng(seed + 1)
        self.sats_orig = np.full(n, np.nan)
        self.sats_kept = np.full(n, np.nan)

    def idx(self, t: float) -> int:
        return int(min(len(self.grid) - 1, max(0, round((t - self.t0) / GRID_DT))))

    def amp(self, i: int) -> float:
        """Noise growth factor. Capped at 20 dB: beyond that the weak satellites are already lost and the
        solution is made of the strongest ones only (their C/N0 is never far below the loss threshold)."""
        return math.sqrt(10 ** (min(float(self.drop[i]), 20.0) / 10)) - 1.0

    def geometry(self, i: int) -> float:
        so, sk = self.sats_orig[i], self.sats_kept[i]
        if not (so > 0 and sk > 0):
            return 1.0
        return float(np.clip(math.sqrt(so / sk), 1.0, 4.0))

    def fill_sats(self, times: list[float], orig: list[int], kept: list[int]) -> None:
        t = np.array(times)
        o = np.argsort(t)
        t, so, sk = t[o], np.array(orig)[o], np.array(kept)[o]
        j = np.clip(np.searchsorted(t, self.grid, side="right") - 1, 0, len(t) - 1)
        self.sats_orig, self.sats_kept = so[j].astype(float), sk[j].astype(float)


# ---------------------------------------------------------------- observations
class ObsState:
    def __init__(self):
        self.lost: dict[tuple, bool] = {}
        self.code_since: dict[tuple, float] = {}
        self.phase_since: dict[tuple, float] = {}
        self.had_phase: dict[tuple, bool] = {}
        self.psr_ar: dict[tuple, float] = {}


def band_factor(sys_bits: int, sig_bits: int) -> float:
    m = SIGNAL_MAP_STANDARD.get((sys_bits, sig_bits))
    if not m:
        return 0.85
    f = m[2] or 1602e6
    return 1.0 if abs(f - 1575.42e6) < 30e6 or abs(f - 1602e6) < 30e6 else 0.7


def disturb_obs(payload: bytes, msg: int, t: float, dist: Disturbance, st: ObsState, stats: dict) -> tuple[bytes, set, set]:
    n = struct.unpack_from("<I", payload, 0)[0]
    if n == 0 or 4 + 24 * n > len(payload):
        return payload, set(), set()
    i = dist.idx(t)
    drop = float(dist.drop[i])
    rng = dist.sig_rng
    out, sats_o, sats_k = [], set(), set()
    for k in range(n):
        v = int.from_bytes(payload[4 + 24 * k:28 + 24 * k], "little")
        status = bits(v, 0, 32)
        sys_b, sig_b, prn = (status >> 16) & 7, (status >> 21) & 31, bits(v, 136, 8)
        key = (msg, sys_b, sig_b, prn)
        code_ok = (status >> 12) & 1
        if code_ok:
            sats_o.add((sys_b, prn))
        stats["signals"] += 1
        stats["signals_jammed"] += drop > 0.5
        d = drop * band_factor(sys_b, sig_b) + (rng.normal(0, 1.0) if drop > 0.5 else 0.0)
        cn0 = bits(v, 165, 5) + 20.0
        cn0_new = cn0 - max(d, 0.0)
        jammed = d > 0.5                      # weak signals of the clean original stay as they were
        if st.lost.get(key, False):
            if jammed and cn0_new < CN0_REACQ:
                stats["signals_lost"] += 1
                continue
            st.lost[key] = False
            st.code_since[key] = t
            st.phase_since[key] = t
        elif jammed and cn0_new < CN0_LOST:
            st.lost[key] = True
            stats["signals_lost"] += 1
            continue
        if jammed:
            # code tracking jitter ~ 1/sqrt(C/N0): 0.3 m at 45 dB-Hz, ~3 m at the 25 dB-Hz loss threshold
            grow = 10 ** ((45 - max(cn0_new, CN0_LOST)) / 10) - 10 ** ((45 - cn0) / 10)
            sigma_psr = 0.3 * math.sqrt(max(0.0, grow))
            ar = st.psr_ar.get(key, 0.0) * math.exp(-0.07) + rng.normal(0, sigma_psr) * math.sqrt(1 - math.exp(-0.14))
            st.psr_ar[key] = ar
            psr = bits(v, 60, 36) / 128.0
            if psr > 0:
                v = set_bits(v, 60, 36, int(round(max(0.0, psr + ar + rng.normal(0, sigma_psr * 0.3)) * 128)))
            dop = bits(v, 32, 28, signed=True) / 256.0 + rng.normal(0, 0.03 * math.sqrt(max(0.0, grow)))
            v = set_bits(v, 32, 28, int(round(dop * 256)))
            adr = bits(v, 96, 32, signed=True) / 256.0 + rng.normal(0, min(0.15, 0.01 * math.sqrt(max(0.0, grow))))
            v = set_bits(v, 96, 32, int(round(adr * 256)))
        phase = (status >> 10) & 1
        if phase:
            if jammed and cn0_new < CN0_PHASE:
                v = set_bits(v, 10, 2, 0)          # phase lock + parity known cleared
                st.had_phase[key] = False
                stats["phase_lost"] += 1
            elif not st.had_phase.get(key, True):
                st.had_phase[key] = True
                st.phase_since[key] = t           # phase re-acquired: lock time restarts
        since = max(st.code_since.get(key, -1e18), st.phase_since.get(key, -1e18))
        lock = bits(v, 144, 21) / 32.0
        if t - since < lock:
            v = set_bits(v, 144, 21, int(max(0.0, t - since) * 32))
        if jammed:
            v = set_bits(v, 165, 5, int(round(min(51.0, max(20.0, cn0_new)) - 20)))
        out.append(v.to_bytes(24, "little"))
        if code_ok:
            sats_k.add((sys_b, prn))
    return struct.pack("<I", len(out)) + b"".join(out), sats_o, sats_k


# ---------------------------------------------------------------- position messages
def sigma_scale(dist: Disturbance, i: int) -> tuple[float, float]:
    """(position error scale in m, velocity error scale in m/s) at grid index i."""
    a, g = dist.amp(i), dist.geometry(i)
    return 0.8 * a * g, 0.05 * a * g


def outage(dist: Disturbance, i: int) -> bool:
    """No position because the interference took the satellites (gaps of the original are left alone)."""
    return bool(dist.drop[i] > 0.5 and dist.sats_kept[i] < MIN_SATS <= dist.sats_orig[i])


def sat_counts(dist: Disturbance, i: int, p: bytearray, off: int) -> None:
    so, sk = dist.sats_orig[i], dist.sats_kept[i]
    if so > 0:
        f = sk / so
        for j in range(4):
            p[off + j] = int(round(p[off + j] * f))


def disturb_navxyz(payload: bytes, t: float, dist: Disturbance, stats: dict | None) -> bytes:
    p = bytearray(payload)
    status, ptype = struct.unpack_from("<II", p, 0)
    if status != 0 or ptype == 0:
        return payload
    i = dist.idx(t)
    stats = stats if stats is not None else {"nav_epochs": 0, "nav_outage": 0, "nav_degraded": 0}
    stats["nav_epochs"] += 1
    if outage(dist, i):
        stats["nav_outage"] += 1
        struct.pack_into("<II3d3f", p, 0, 1, 0, 0, 0, 0, 0, 0, 0)
        struct.pack_into("<II3d3f", p, 44, 1, 0, 0, 0, 0, 0, 0, 0)
        p[104:108] = bytes([p[104], 0, 0, 0])
        return bytes(p)
    sp, sv = sigma_scale(dist, i)
    if sp <= 0:
        return payload
    x, y, z = struct.unpack_from("<3d", p, 8)
    lat, lon = ecef_to_llh(x, y, z)
    dx = enu_to_ecef_delta(dist.err_e[i] * sp, dist.err_n[i] * sp, dist.err_u[i] * sp * 2, lat, lon)
    struct.pack_into("<3d", p, 8, x + dx[0], y + dx[1], z + dx[2])
    sig = struct.unpack_from("<3f", p, 32)
    struct.pack_into("<3f", p, 32, *(s + sp for s in sig))
    vs, vt = struct.unpack_from("<II", p, 44)
    if vs == 0 and vt != 0:
        dv = enu_to_ecef_delta(dist.verr_e[i] * sv, dist.verr_n[i] * sv, dist.verr_u[i] * sv, lat, lon)
        vx, vy, vz = struct.unpack_from("<3d", p, 52)
        struct.pack_into("<3d", p, 52, vx + dv[0], vy + dv[1], vz + dv[2])
        vsig = struct.unpack_from("<3f", p, 76)
        struct.pack_into("<3f", p, 76, *(s + sv for s in vsig))
    sat_counts(dist, i, p, 104)
    stats["nav_degraded"] += 1
    return bytes(p)


def disturb_nav(payload: bytes, t: float, dist: Disturbance) -> bytes:
    p = bytearray(payload)
    status, ptype = struct.unpack_from("<II", p, 0)
    if status != 0 or ptype == 0:
        return payload
    i = dist.idx(t)
    if outage(dist, i):
        und = struct.unpack_from("<f", p, 32)[0]
        struct.pack_into("<II3d", p, 0, 1, 0, 0.0, 0.0, -und)
        struct.pack_into("<3f", p, 40, 0, 0, 0)
        p[64:68] = bytes([p[64], 0, 0, 0])
        struct.pack_into("<II", p, 72, 1, 0)
        struct.pack_into("<3d2f", p, 88, 0, 0, 0, 0, 0)
        return bytes(p)
    sp, sv = sigma_scale(dist, i)
    if sp <= 0:
        return payload
    lat, lon, hgt = struct.unpack_from("<3d", p, 8)
    r = 6378137.0
    lat += math.degrees(dist.err_n[i] * sp / r)
    lon += math.degrees(dist.err_e[i] * sp / (r * math.cos(math.radians(lat))))
    hgt += dist.err_u[i] * sp * 2
    struct.pack_into("<3d", p, 8, lat, lon, hgt)
    sig = struct.unpack_from("<3f", p, 40)
    struct.pack_into("<3f", p, 40, sig[0] + sp, sig[1] + sp, sig[2] + 2 * sp)
    sat_counts(dist, i, p, 64)
    vs, vt = struct.unpack_from("<II", p, 72)
    if vs == 0 and vt != 0:
        hs, trk, vu = struct.unpack_from("<3d", p, 88)
        ve = hs * math.sin(math.radians(trk)) + dist.verr_e[i] * sv
        vn = hs * math.cos(math.radians(trk)) + dist.verr_n[i] * sv
        trk2 = math.degrees(math.atan2(ve, vn)) % 360 if math.hypot(ve, vn) > 0.05 else trk
        sd_v, sd_h = struct.unpack_from("<2f", p, 112)
        struct.pack_into("<3d2f", p, 88, math.hypot(ve, vn), trk2, vu + dist.verr_u[i] * sv, sd_v + sv, sd_h + sv)
    return bytes(p)


def disturb_heading(payload: bytes, t: float, dist: Disturbance) -> bytes:
    p = bytearray(payload)
    status, ptype = struct.unpack_from("<II", p, 0)
    if status != 0 or ptype == 0:
        return payload
    i = dist.idx(t)
    if dist.drop[i] > 12.0 or dist.sats_kept[i] < 8:
        struct.pack_into("<II6f", p, 0, 1, 0, 0, 0, 0, 0, 0, 0)
        p[36:40] = bytes([p[36], 0, 0, 0])
        return bytes(p)
    a = dist.amp(i)
    if a <= 0:
        return payload
    bl, hdg, pitch, res, sd_h, sd_p = struct.unpack_from("<6f", p, 8)
    struct.pack_into("<6f", p, 8, bl, (hdg + dist.hdg[i] * 0.5 * a) % 360, pitch + dist.hdg[i] * 0.8 * a, res,
                     sd_h + 0.5 * a, sd_p + 0.8 * a)
    sat_counts(dist, i, p, 36)
    return bytes(p)


# ---------------------------------------------------------------- whole file
def ride_window(buf: bytes, pkts: list) -> tuple[float, float]:
    """First and last BESTNAV epoch moving faster than 2 m/s (the ride), GPS seconds."""
    moving = []
    for p in pkts:
        if p.msg_id == 2118 and p.valid_time:
            pl = buf[p.pos + p.hlen:p.pos + p.total - 4]
            if struct.unpack_from("<II", pl, 72) [0] == 0 and struct.unpack_from("<d", pl, 88)[0] > 2.0:
                moving.append(p.gps_s)
    if len(moving) < 2:
        ts = [p.gps_s for p in pkts if p.valid_time]
        return min(ts), max(ts)
    return min(moving), max(moving)


def disturb_bin(src: Path, dst: Path, level: Level, seed: int) -> tuple["Disturbance", dict, "ByteMap"]:
    buf = src.read_bytes()
    pkts = list(iter_pkts(buf))
    timed = [p.gps_s for p in pkts if p.valid_time]
    leap = next((p.leap for p in pkts if p.n4 and p.valid_time and 10 <= p.leap <= 30), 18)
    ride = ride_window(buf, pkts)
    dist = Disturbance(level, min(timed), max(timed), ride, seed)
    stats = {k: 0 for k in ("signals", "signals_jammed", "signals_lost", "phase_lost", "nav_epochs", "nav_outage", "nav_degraded")}

    new: dict[int, bytes] = {}
    st = ObsState()
    epoch_sats: dict[float, tuple[set, set]] = {}
    for k, p in enumerate(pkts):          # pass 1: observations (decides how many satellites are left)
        if p.msg_id in MSG_OBS and p.valid_time and p.n4:
            hdr = buf[p.pos:p.pos + p.hlen]
            pl, so, sk = disturb_obs(buf[p.pos + p.hlen:p.pos + p.total - 4], p.msg_id, p.gps_s, dist, st, stats)
            new[k] = repack(hdr, pl)
            if p.msg_id == 138:
                o, kk = epoch_sats.setdefault(p.gps_s, (set(), set()))
                o |= so
                kk |= sk
    if epoch_sats:
        ts = sorted(epoch_sats)
        dist.fill_sats(ts, [len(epoch_sats[t][0]) for t in ts], [len(epoch_sats[t][1]) for t in ts])
    for k, p in enumerate(pkts):          # pass 2: position / heading messages
        if not (p.valid_time and p.n4):
            continue
        pl = buf[p.pos + p.hlen:p.pos + p.total - 4]
        if p.msg_id in MSG_NAVXYZ:
            out = disturb_navxyz(pl, p.gps_s, dist, stats if p.msg_id == 240 else None)
        elif p.msg_id in MSG_NAV:
            out = disturb_nav(pl, p.gps_s, dist)
        elif p.msg_id == MSG_HEADING:
            out = disturb_heading(pl, p.gps_s, dist)
        else:
            continue
        if out != pl:
            new[k] = repack(buf[p.pos:p.pos + p.hlen], out)

    parts, last, size = [], 0, 0
    bmap = ByteMap()
    for k, p in enumerate(pkts):
        gap = buf[last:p.pos]
        parts.append(gap)
        size += len(gap)
        body = new.get(k, buf[p.pos:p.pos + p.total])
        bmap.add(p.pos, p.total, size, len(body))
        parts.append(body)
        size += len(body)
        last = p.pos + p.total
    parts.append(buf[last:])
    dst.write_bytes(b"".join(parts))

    stats["leap_s"] = leap
    stats["ride_utc"] = [utc_iso(ride[0], leap), utc_iso(ride[1], leap)]
    return dist, stats, bmap


class ByteMap:
    """Old BIN byte offset -> new BIN byte offset. The GNSS logger dates a SYNC button press by the number of
    bytes received so far (rx_bytes); a jammed receiver sends fewer bytes, so the presses must move with them."""

    def __init__(self):
        self.old_pos, self.old_len, self.new_pos, self.new_len = [], [], [], []

    def add(self, old_pos: int, old_len: int, new_pos: int, new_len: int) -> None:
        self.old_pos.append(old_pos)
        self.old_len.append(old_len)
        self.new_pos.append(new_pos)
        self.new_len.append(new_len)

    def __call__(self, off: int) -> int:
        import bisect
        i = bisect.bisect_right(self.old_pos, off) - 1
        if i < 0:
            return off
        within = off - self.old_pos[i]
        if within < self.old_len[i]:      # inside a packet: proportionally inside its new length
            return self.new_pos[i] + round(within * self.new_len[i] / self.old_len[i])
        return self.new_pos[i] + self.new_len[i] + (within - self.old_len[i])


def remap_gnss_sync(path: Path, bmap: ByteMap) -> list[dict]:
    """Rewrites rx_bytes of a GNSS SYNCnnnnn.CSV (SYNC,time_us,seq,rx_bytes) for the disturbed BIN."""
    lines, moved = path.read_text(encoding="utf-8").splitlines(), []
    out = []
    for line in lines:
        f = line.split(",")
        if len(f) == 4 and f[0] == "SYNC" and f[3].strip().isdigit():
            old = int(f[3])
            f[3] = str(bmap(old))
            moved.append({"seq": int(f[2]), "rx_bytes_original": old, "rx_bytes": int(f[3])})
            line = ",".join(f)
        out.append(line)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return moved


def write_truth(dist: Disturbance, path: Path, leap: int) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["utc", "gps_s", "cn0_drop_db", "state", "sats_orig", "sats_kept",
                    "err_east_m", "err_north_m", "err_up_m"])
        for i, t in enumerate(dist.grid):
            out = outage(dist, i)
            sp = 0.0 if out else sigma_scale(dist, i)[0]
            state = "outage" if out else ("degraded" if dist.drop[i] > 0.5 else "clean")
            w.writerow([utc_iso(t, leap), f"{t:.1f}", f"{dist.drop[i]:.2f}", state,
                        "" if np.isnan(dist.sats_orig[i]) else int(dist.sats_orig[i]),
                        "" if np.isnan(dist.sats_kept[i]) else int(dist.sats_kept[i]),
                        f"{dist.err_e[i] * sp:.3f}", f"{dist.err_n[i] * sp:.3f}", f"{dist.err_u[i] * sp * 2:.3f}"])


# ---------------------------------------------------------------- recording copy
COPY_IMU = ("LOG_*.CSV", "LOG_*.csv", "imu_links.json", "sync_button_*.json")


def make_copy(recording: str, level: Level, seed: int, force: bool) -> Path:
    src = OUT_DIR / recording
    bins = list((src / "original").glob("*.[Bb][Ii][Nn]"))
    if len(bins) != 1:
        raise SystemExit(f"{recording}: expected exactly one BIN in original/")
    dst = OUT_DIR / f"{recording}_traucets_{level.n}_{level.name}"
    if dst.exists():
        if not force:
            raise SystemExit(f"{dst.name} already exists (use --force to overwrite)")
        shutil.rmtree(dst)
    for sub in ("original", "csv", "rinex", "ppk", "other", "imu", "sync", "video", "interference"):
        (dst / sub).mkdir(parents=True)
    for sub in ("sync", "video"):
        if (src / sub).is_dir():
            for f in (src / sub).iterdir():
                if f.is_file():
                    shutil.copy2(f, dst / sub / f.name)
    for pat in COPY_IMU:
        for f in (src / "imu").glob(pat):
            shutil.copy2(f, dst / "imu" / f.name)

    dist, stats, bmap = disturb_bin(bins[0], dst / "original" / bins[0].name, level, seed)
    from positioning.workspace import sniff
    sync_moved = {f.name: remap_gnss_sync(f, bmap) for f in sorted((dst / "sync").glob("*"))
                  if f.is_file() and sniff(f) == {"kind": "sync", "side": "gnss"}}
    leap = stats.pop("leap_s")
    write_truth(dist, dst / "interference" / "truth.csv", leap)
    grid_out = np.array([outage(dist, i) for i in range(len(dist.grid))])
    info = {
        "synthetic": True,
        "note": "SINTĒTISKS ieraksts: GNSS signāla traucējumi (jamming) ir ģenerēti ar simulate_interference.py, nav reāli izmērīti.",
        "source_recording": recording,
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "seed": seed,
        "level": asdict(level),
        "thresholds": {"cn0_lost_dbhz": CN0_LOST, "cn0_reacq_dbhz": CN0_REACQ, "cn0_phase_dbhz": CN0_PHASE,
                       "min_sats_for_position": MIN_SATS},
        "episodes": [{"start_utc": utc_iso(e["start_gps_s"], leap), "end_utc": utc_iso(e["end_gps_s"], leap),
                      "duration_s": round(e["end_gps_s"] - e["start_gps_s"], 1), "peak_db": e["peak_db"]}
                     for e in dist.episodes],
        "stats": {
            **stats,
            "jammed_s": round(float((dist.drop > 0.5).sum() * GRID_DT), 1),
            "signals_lost_pct_while_jammed": round(100 * stats["signals_lost"] / max(1, stats["signals_jammed"]), 1),
            "phase_lost_pct_while_jammed": round(100 * stats["phase_lost"] / max(1, stats["signals_jammed"]), 1),
            "nav_outage_pct": round(100 * stats["nav_outage"] / max(1, stats["nav_epochs"]), 1),
            "outage_s": round(float(grid_out.sum() * GRID_DT), 1),
            "max_injected_horizontal_error_m": round(float(max(
                (math.hypot(dist.err_e[i], dist.err_n[i]) * sigma_scale(dist, i)[0]
                 for i in range(len(dist.grid)) if not grid_out[i]), default=0.0)), 1),
            "max_drop_db": round(float(dist.drop.max()), 1),
            "min_sats_kept_while_jammed": int(np.nanmin(np.where((dist.drop > 0.5) & (dist.sats_orig >= MIN_SATS),
                                                                  dist.sats_kept, np.inf))),
        },
        "gnss_sync_rx_bytes_remapped": sync_moved,
        "unchanged": ["imu/ (XDK)", "XDK SYNC", "GNSS SYNC Pico times (only rx_bytes follow the shorter BIN)",
                      "video/", "ephemeris 106-109"],
    }
    (dst / "interference" / "interference.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    return dst


def button_clock0(session: Path) -> tuple[float, int] | None:
    """(XDK clock 0 UTC, pairs) from the SYNC button presses of a recording folder, or None without SYNC files."""
    sys.path.insert(0, str(ROOT / "scripts"))
    from positioning.workspace import sniff
    from sync_button import compute_button_sync
    files = [f for f in sorted((session / "sync").glob("*")) if f.is_file()]
    g = next((f for f in files if sniff(f) == {"kind": "sync", "side": "gnss"}), None)
    x = next((f for f in files if sniff(f) == {"kind": "sync", "side": "xdk"}), None)
    bins = list((session / "original").glob("*.[Bb][Ii][Nn]"))
    if not (g and x and bins):
        return None
    b = compute_button_sync(g, x, bins[0])
    return b.xdk_clock0_utc, len(b.pairs)


def check_sync(recording: str, dst: Path) -> None:
    """The IMU timeline must not move: the copy's button sync has to match the original's."""
    a, b = button_clock0(OUT_DIR / recording), button_clock0(dst)
    if a is None or b is None:
        return
    diff_ms = (b[0] - a[0]) * 1000
    flag = "OK" if abs(diff_ms) < 5 and a[1] == b[1] else "WARNING"
    print(f"  [{flag}] button sync: XDK clock 0 differs from the original by {diff_ms:+.1f} ms, pairs {b[1]}/{a[1]}")


def process(dst: Path) -> bool:
    from positioning import pipeline
    ok = True
    for step in ("csv", "rinex", "observation_single"):
        for cmd in pipeline.commands_for(step, dst):
            r = pipeline._run(cmd, None)
            status = "OK" if r["returncode"] == 0 else "FAIL"
            print(f"  [{status}] {step}: {Path(cmd[1]).name}")
            if r["returncode"] != 0:
                print(r["stderr"][-1500:])
                ok = False
    return ok


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("recording", help="Recording folder under out/, e.g. 20261103_231217Z_LOG00005")
    ap.add_argument("--levels", type=int, nargs="+", default=sorted(LEVELS), choices=sorted(LEVELS))
    ap.add_argument("--seed", type=int, default=5)
    ap.add_argument("--force", action="store_true", help="Overwrite existing copies")
    ap.add_argument("--process", action="store_true", help="Also run CSV, RINEX and RTKLIB single for each copy")
    a = ap.parse_args()
    for n in a.levels:
        lv = LEVELS[n]
        dst = make_copy(a.recording, lv, a.seed, a.force)
        s = json.loads((dst / "interference" / "interference.json").read_text(encoding="utf-8"))["stats"]
        print(f"{dst.name}: jammed {s['jammed_s']} s, max {s['max_drop_db']} dB, while jammed: signals lost "
              f"{s['signals_lost_pct_while_jammed']} %, phase lost {s['phase_lost_pct_while_jammed']} %; "
              f"no position {s['outage_s']} s ({s['nav_outage_pct']} % of epochs), "
              f"max injected error {s['max_injected_horizontal_error_m']} m, min satellites {s['min_sats_kept_while_jammed']}")
        check_sync(a.recording, dst)
        if a.process and not process(dst):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
