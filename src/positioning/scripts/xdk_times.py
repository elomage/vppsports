"""XDK žurnālu sākuma/beigu un pogu spiedienu pulksteņa laiki no GNSS (pogu sasaiste).

Lietošana (no src/positioning):
    .venv/Scripts/python scripts/xdk_times.py <SD mape ar gnss/ un xdk/> . <izvades.csv>
"""
import csv, json, sys, statistics
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(sys.argv[2])
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from positioning import import_folder as imf  # noqa: E402
import sync_button as sb  # noqa: E402

folder = Path(sys.argv[1])
out_csv = Path(sys.argv[3])
gnss, xdk = imf.scan(folder)
imf.prepare(gnss, xdk, print)
clocks = {g.bin: sb.ByteClock(g.bin) for g in gnss}
matched, unmatched = imf.match(gnss, xdk)
RIGA = timezone(timedelta(hours=2))


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def local(t):
    return datetime.fromtimestamp(t, RIGA).strftime("%H:%M:%S.%f")[:-3]


def gnss_utc(g, gp):
    u = clocks[g.bin].utc_at(gp.marker)
    return (u, "rx_bytes") if u is not None else (gp.t_s + g.pico_to_utc, "pico")


rows, summary = [], []
for c in matched:
    g, x = c["gnss"], c["xdk"]
    pts = []
    for gp, xp, _ in c["pairs"]:
        u, src = gnss_utc(g, gp)
        pts.append((xp.t_s, u, gp.seq, xp.seq, src))
    ts, us = [p[0] for p in pts], [p[1] for p in pts]
    # lineārs modelis UTC = a + b * t_xdk (XDK pulksteņa dreifs); ja tikai 2 punkti vai īss pārklājums -> tikai nobīde
    if len(pts) >= 3 and max(ts) - min(ts) > 60:
        b, a = statistics.linear_regression(ts, us)
    else:
        b, a = 1.0, statistics.median(u - t for t, u in zip(ts, us))
    res = [u - (a + b * t) for t, u in zip(ts, us)]
    off_only = statistics.median(u - t for t, u in zip(ts, us))
    res_off = [u - (off_only + t) for t, u in zip(ts, us)]
    f = lambda t: a + b * t
    pair_of = {p[3]: p for p in pts}
    rows.append(dict(xdk=x.log.name, notikums="sākums", seq="", xdk_t_ms=round(x.t_first * 1000), utc=iso(f(x.t_first)),
                     riga=local(f(x.t_first)), gnss_seq="", atlikums_ms=""))
    for xp in x.presses:
        p = pair_of.get(xp.seq)
        rows.append(dict(xdk=x.log.name, notikums="poga", seq=xp.seq, xdk_t_ms=round(xp.t_s * 1000), utc=iso(f(xp.t_s)),
                         riga=local(f(xp.t_s)), gnss_seq=p[2] if p else "",
                         atlikums_ms=round(res[pts.index(p)] * 1000, 1) if p else ""))
    rows.append(dict(xdk=x.log.name, notikums="beigas", seq="", xdk_t_ms=round(x.t_last * 1000), utc=iso(f(x.t_last)),
                     riga=local(f(x.t_last)), gnss_seq="", atlikums_ms=""))
    summary.append(dict(xdk=x.log.name, start=iso(f(x.t_first)), end=iso(f(x.t_last)), dur_s=round(x.t_last - x.t_first, 1),
                        pairs=len(pts), presses=len(x.presses), drift_ppm=round((b - 1) * 1e6, 1),
                        max_res_ms_linear=round(max(map(abs, res)) * 1000, 1),
                        max_res_ms_offset_only=round(max(map(abs, res_off)) * 1000, 1),
                        src=sorted({p[4] for p in pts})))

with out_csv.open("w", newline="", encoding="utf-8-sig") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
print(json.dumps({"summary": summary, "unmatched": [x.log.name for x in unmatched]}, ensure_ascii=False, indent=1))
for x in unmatched:
    print(x.log.name, "spiedieni", [(p.seq, p.t_s) for p in x.presses], "ilgums", x.t_last - x.t_first)
