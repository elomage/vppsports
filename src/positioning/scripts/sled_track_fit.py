#!/usr/bin/env python3
"""Kamanu nobrauciena trajektorija no XDK žiroskopa, trases ass līnijas un fotoelementu starplaikiem (bez GNSS).

    .venv/Scripts/python scripts/sled_track_fit.py <brauciena mape/imu_trase/iestatijumi.json>

Stāvoklis s(t) ir attālums pa trasi ik 0.05 s. Žiroskopa virziens tiek saskaņots ar trases virzienu, starplaiki piesaista
s zināmos laikos, ātrums ir gluds (jerk sods) un nav negatīvs. Akselerometrs ātrumam netiek lietots (±2 g piesātinās).
Punkti atrodas uz ass līnijas. Virāžās tiek rēķināts sānsveres leņķis = sienas slīpums zem kamanām (0 = apakša, 90 = vertikāla
siena); augstumu metros tas nedod, jo trases šķērsprofils nav zināms un vertikālajā daļā leņķis vairs nemainās. Pārbaude: katrs fotoelements pa vienam tiek atstāts ārā.
"""
from __future__ import annotations
import csv, json, math, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
from xdk_imu import load_xdk
HZ = 20

def quat_mul(q, r):
    w0, x0, y0, z0 = q; w1, x1, y1, z1 = r
    return np.array([w0*w1-x0*x1-y0*y1-z0*z1, w0*x1+x0*w1+y0*z1-z0*y1, w0*y1-x0*z1+y0*w1+z0*x1, w0*z1+x0*y1-y0*x1+z0*w1])

def rotm(q):
    w, x, y, z = q
    return np.array([[1-2*(y*y+z*z), 2*(x*y-w*z), 2*(x*z+w*y)], [2*(x*y+w*z), 1-2*(x*x+z*z), 2*(y*z-w*x)], [2*(x*z-w*y), 2*(y*z+w*x), 1-2*(x*x+y*y)]])

def attitude(t, acc, gyro, i0, i1, static):
    """Strapdown attitude from i0 to i1; initial tilt + gyro bias from static slice. Returns R (n,3,3) body->world(ENU-ish, z up), bias."""
    bias = gyro[static].mean(axis=0)
    f = acc[static].mean(axis=0); up = f / np.linalg.norm(f)
    # rotation taking 'up' to z
    z = np.array([0, 0, 1.0]); v = np.cross(up, z); c = up @ z
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    R0 = np.eye(3) + vx + vx @ vx / (1 + c)
    # to quaternion
    w = math.sqrt(max(1e-12, 1 + np.trace(R0))) / 2
    q = np.array([w, (R0[2,1]-R0[1,2])/(4*w), (R0[0,2]-R0[2,0])/(4*w), (R0[1,0]-R0[0,1])/(4*w)])
    Rs = np.empty((i1 - i0, 3, 3))
    for k, i in enumerate(range(i0, i1)):
        Rs[k] = rotm(q)
        dt = t[i+1] - t[i] if i + 1 < len(t) else 0.005
        wv = (gyro[i] - bias) * dt; a = np.linalg.norm(wv)
        dq = np.r_[math.cos(a/2), (wv/a)*math.sin(a/2)] if a > 1e-12 else np.array([1, 0, 0, 0.])
        q = quat_mul(q, dq); q /= np.linalg.norm(q)
    return Rs, bias


def track(pts, step=1.0):
    pts = np.array(pts); la0, lo0 = pts[0]; kx = 111320 * math.cos(math.radians(la0)); ky = 111320
    e = (pts[:, 1] - lo0) * kx; n = (pts[:, 0] - la0) * ky; d = np.r_[0, np.cumsum(np.hypot(np.diff(e), np.diff(n)))]
    s = np.arange(0, d[-1], step); E = np.interp(s, d, e); N = np.interp(s, d, n)
    sm = lambda a, m: np.convolve(np.pad(a, m // 2, mode='edge'), np.hanning(m) / np.hanning(m).sum(), 'valid')
    ps = sm(np.unwrap(np.arctan2(np.gradient(sm(E, 15)), np.gradient(sm(N, 15)))), 9)
    return dict(S=s, PS=ps, DPS=np.gradient(ps, s), lat=la0 + N / ky, lon=lo0 + E / kx)


def imu_heading(x, static, t0, t1):
    i0, i1 = np.searchsorted(x.t, [static[0], t1]); st = (x.t >= static[0]) & (x.t < static[1])
    R, bias = attitude(x.t, x.acc, x.gyro, i0, i1, st); t = x.t[i0:i1]; up = R[:, 2, :]; m = t >= t0
    gb = x.gyro[i0:i1][m] - bias; gh = gb - (gb * up[m]).sum(1, keepdims=True) * up[m]
    fwd = np.linalg.eigh(gh.T @ gh)[1][:, -1]      # dominējošā horizontālā griešanās ass = sasveres (garenass) ass
    ax = int(np.argmax(np.abs(fwd))); fwd = fwd * np.sign(fwd[ax])   # XDK +x ass rāda braukšanas virzienā (starta atrāviens ir +x)
    fw = R @ fwd; psi = np.unwrap(np.arctan2(fw[:, 0], fw[:, 1]))
    sm = lambda y, k: np.convolve(np.pad(y, k // 2, mode='edge'), np.ones(k) / k, 'valid')
    up0 = R[0][2]; f0 = fwd - (fwd @ up0) * up0; f0 /= np.linalg.norm(f0)
    roll = np.degrees(np.arctan2((R @ np.cross(f0, up0))[:, 2], (R @ up0)[:, 2]))   # + = labā puse augstāk (kreisā virāža)
    return t, sm(psi, 21), sm(roll, 41), np.gradient(sm(psi, 41), t), np.degrees(np.arcsin(np.clip((R @ f0)[:, 2], -1, 1)))


def solve(R, use, sig_pos=1.5, sig_psi=4.0, sig_jerk=2.0, iters=60):
    tt, psi, S, PS, DPS, POS = R['tt'], R['psi'], R['S'], R['PS'], R['DPS'], R['pos']
    n = len(tt); tc = tt - tt[0]; sp = np.array(R['splits']); z0 = R['z0']
    # sākuma minējums: rupja interpolācija starp startu, fotoelementiem un apstāšanos (tikai inicializācijai)
    kn = [(R['on'], 20.0)] + [(z0 + a, p) for a, p in zip(sp, POS) if p] + [(R['stop'], POS[-1] + 120)]
    s = np.interp(tt, *zip(*(R.get('init') or kn))); sz = R.get('sig_zero', .2); s = np.convolve(np.pad(s, 20, mode='edge'), np.ones(41) / 41, 'valid')
    x = np.r_[s, PS[0], 0.0, z0]
    I = np.eye(n); D3 = np.diff(I, 3, axis=0) * HZ ** 3; D1 = np.diff(I, axis=0) * HZ
    mid = (tt[1:] + tt[:-1]) / 2; still = (mid < R['on']) | (mid > R['stop'])
    Z3 = np.zeros((len(D3), 3))
    for it in range(iters):
        s, o, dr, z = x[:n], *x[n:]
        sc = np.clip(s, 0, S[-1]); r = np.angle(np.exp(1j * (psi + o + dr * tc - np.interp(sc, S, PS))))
        w = 1 / np.maximum(1, np.abs(r) / np.radians(2 * sig_psi))   # Huber
        J = np.zeros((n, n + 3)); J[np.arange(n), np.arange(n)] = -np.interp(sc, S, DPS); J[:, n] = 1; J[:, n + 1] = tc
        W = w / np.radians(sig_psi) ** 2 / 4      # blakus paraugi nav neatkarīgi
        A = J.T @ (W[:, None] * J); b = -J.T @ (W * r)
        Jj = np.hstack([D3, Z3]) / sig_jerk; A += Jj.T @ Jj; b -= Jj.T @ (D3 @ s / sig_jerk)
        v = D1 @ s; neg = (neg | (v < 0)) if it > 12 else (v < 0); rows = still | neg;  # vēlāk aktīvā kopa tikai aug, citādi svārstās
        Jv = np.hstack([D1[rows], np.zeros((rows.sum(), 3))]) / 0.05
        A += Jv.T @ Jv; b -= Jv.T @ (v[rows] / 0.05)
        A[n + 1, n + 1] += 1 / np.radians(.1) ** 2; b[n + 1] -= dr / np.radians(.1) ** 2
        A[n + 2, n + 2] += 1 / sz ** 2; b[n + 2] -= (z - z0) / sz ** 2
        for j in use:
            ta = z + sp[j]; i = int((ta - tt[0]) * HZ); f = (ta - tt[i]) * HZ
            g = np.zeros(n + 3); g[i] = 1 - f; g[i + 1] = f; g[n + 2] = (s[i + 1] - s[i]) * HZ
            e = (1 - f) * s[i] + f * s[i + 1] - POS[j]; A += np.outer(g, g) / sig_pos ** 2; b -= g * e / sig_pos ** 2
        dx = np.linalg.solve(A + 1e-9 * np.eye(n + 3), b); m = np.abs(dx[:n]).max(); x = x + dx * min(1 if it < 25 else .6, 15 / max(m, 1e-9))
        if m < .02: break
    s = x[:n]; z = x[n + 2]
    sc = np.clip(s, 0, S[-1]); r = np.degrees(np.angle(np.exp(1j * (psi + x[n] + x[n + 1] * tc - np.interp(sc, S, PS)))))
    return dict(t=tt, s=s, v=np.gradient(s, tt), resid=r, zero=z, it=it + 1, m=m, at=np.interp(z + sp, tt, s))


def height_profile(rides, start_z, finish_z, finish_s):
    """Trases augstums z(s) no garensveres: visu braucienu vidējais slīpums, gludināts ~30 m (lai izlīdzinātu braukšanu pa sienu),
    ar nemainīgu slīpuma nobīdi, kas pieskaņo kritumu līdz finišam zināmajiem augstumiem."""
    s0 = float(np.mean([s[0] for s, _ in rides])); g = np.arange(s0, max(s[-1] for s, _ in rides), 1.0); P = []
    for s, pt in rides:
        u, i = np.unique(np.round(s, 2), return_index=True); p = np.sin(np.radians(np.interp(g, u, pt[i])))
        p[g > u[-1]] = np.nan; P.append(p)
    raw = np.array(P); gr = np.nanmean(raw, 0); gr = np.convolve(np.pad(gr, 15, mode='edge'), np.hanning(31) / np.hanning(31).sum(), 'valid')
    f = int(round(finish_s - s0)); bias = (finish_z - start_z - gr[:f].sum()) / f; each = np.nancumsum(raw[:, :f], 1)
    each = each + ((finish_z - start_z - each[:, -1:]) / f) * np.arange(1, f + 1)
    print('augstums: slipuma nobide', round(float(np.degrees(bias)), 2), 'deg; lielaka starpiba starp braucieniem', round(float(np.ptp(each, 0).max()), 1), 'm')
    return g, start_z + np.r_[0, np.cumsum(gr + bias)[:-1]]


def curves(s, roll, on=20.0, min_m=8.0):
    """Virāžas = posmi ar |sānsvere| > on un vienu zīmi."""
    q = np.where(roll > on, 1, np.where(roll < -on, -1, 0)); out = []; i = 0
    while i < len(q):
        j = i
        while j < len(q) and q[j] == q[i]: j += 1
        if q[i] and s[j - 1] - s[i] >= min_m: out.append((i, j, int(q[i])))
        i = j
    return out


def to_viewer(name, rows):
    """Līnija kopējai kartei: out/<brauciens>/sled/<XDK>.csv braucienam, kura laika logā un XDK žurnālam nobrauciens pieder."""
    root = Path(__file__).resolve().parents[1] / 'out'; ep = lambda q: datetime.fromisoformat(q.replace('Z', '+00:00')).timestamp()
    for tj in sorted(root.glob('*__t*/trip.json')):
        trip = json.loads(tj.read_text(encoding='utf-8'))
        if name not in json.dumps([trip.get('name'), trip.get('sync')]) or not ep(trip['start_utc']) <= ep(rows[0]['utc']) <= ep(trip['end_utc']): continue
        dst = tj.parent / 'sled'; dst.mkdir(exist_ok=True)
        with (dst / f'{name}.csv').open('w', newline='', encoding='utf-8') as fh:
            w = csv.writer(fh); w.writerow(['time', 'lat', 'lon', 'speed_mps', 's_m', 'wall_deg', 'curve', 'height_m'])
            w.writerows([q['utc'], q['lat'], q['lon'], round(float(q['v_kmh']) / 3.6, 3), q['s_m'], q['sansvere_deg'], q['viraza'], q['augstums_m']] for q in rows)
        print('   karte:', tj.parent.name)


def main():
    cfg_p = Path(sys.argv[1]); cfg = json.loads(cfg_p.read_text(encoding='utf-8')); out = cfg_p.parent; data = out.parent
    T = track(cfg['ass_linija']); cells = cfg['fotoelementi']; pos = [c['m'] for c in cells]
    clock = list(csv.DictReader((data / 'xdk_laiki.csv').open(encoding='utf-8-sig'))); riga = timezone(timedelta(hours=2))
    ll = lambda s: (np.interp(s, T['S'], T['lat']), np.interp(s, T['S'], T['lon']))
    web = dict(centerline=np.column_stack([T['lat'], T['lon']])[::3].tolist(), rides={}, cells=[], curves=[]); summary = []; done = []
    for c in cells:
        if c['m']: web['cells'].append([*map(float, ll(c['m'])), c['nosaukums']])
    for name, r in cfg['braucieni'].items():
        x = load_xdk(data / 'xdk' / f'{name}.CSV'); t, psi, roll, wz, pitch = imu_heading(x, r['nekustigs'], r['atraviens'], r['stop'] + 2)
        tt = np.arange(r['atraviens'] - 1, r['stop'] + 1, 1 / HZ); p = np.interp(tt, t, psi)
        R = dict(T, tt=tt, psi=p - p[0], on=r['atraviens'], stop=r['stop'], z0=r['tablo_nulle'], splits=r['starplaiki'], pos=pos)
        use = [j for j, q in enumerate(pos) if q and cells[j].get('lietot', True)]
        f = solve(R, use); loo = {cells[j]['nosaukums']: round(float(solve(R, [k for k in use if k != j])['at'][j] - pos[j]), 1) for j in use}
        mv = (f['t'] > R['on']) & (f['t'] < R['stop'])
        print(name, 'vmax', round(f['v'].max() * 3.6), 'km/h; virziena rms', round(float(np.sqrt((f['resid'][mv] ** 2).mean())), 1),
              'deg; s starplaikos', f['at'].round(1).tolist(), '; pedeja solis', round(float(f['m']), 3), 'm; ATSTATS ARA, kluda m:', loo)
        pr = [c for c in clock if c['xdk'] == name + '.CSV' and c['notikums'] == 'poga']
        xt = np.array([float(c['xdk_t_ms']) / 1000 for c in pr]); ut = np.array([datetime.fromisoformat(c['utc'].replace('Z', '+00:00')).timestamp() for c in pr])
        b, a = np.polyfit(xt, ut - ut[0], 1); rows = []
        for i in np.flatnonzero(mv):
            u = ut[0] + a + b * f['t'][i]; la, lo = ll(f['s'][i]); z = f['t'][i] - f['zero']
            rows.append(dict(xdk_t_s=round(f['t'][i], 3), laiks=datetime.fromtimestamp(u, riga).strftime('%H:%M:%S.%f')[:-3],
                utc=datetime.fromtimestamp(u, timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z'), tablo_s=round(float(z), 3),
                s_m=round(float(f['s'][i]), 1), lat=round(float(la), 7), lon=round(float(lo), 7), v_kmh=round(abs(float(f['v'][i])) * 3.6, 1),
                virziena_atlikums_deg=round(float(f['resid'][i]), 1), posms='starts' if z < r['starplaiki'][0] else 'trase' if z <= r['starplaiki'][-1] else 'izskrejiens'))
        idx = np.flatnonzero(mv); ts = f['t'][idx]; s, v = f['s'][idx], np.abs(f['v'][idx])
        rl, bal, pt = np.interp(ts, t, roll), np.degrees(np.arctan(-v * np.interp(ts, t, wz) / 9.81)), np.interp(ts, t, pitch)
        timed = (s > 60) & (s < pos[-1] - 5); cv = [c for c in curves(s, rl) if s[c[0]] < pos[-1]]; num = np.zeros(len(s), int)
        for k, (i, j, sign) in enumerate(cv, 1):
            num[i:j] = k; m = i + int(np.argmax(np.abs(rl[i:j])))
            summary.append(dict(viraza=k, brauciens=name, virziens='pa kreisi' if sign > 0 else 'pa labi', sakums_m=round(s[i]), beigas_m=round(s[j - 1]),
                max_sansvere_deg=round(abs(rl[m])), max_vieta_m=round(s[m]), videja_sansvere_deg=round(float(np.abs(rl[i:j]).mean())),
                laiks_virs_80_s=round(float((np.abs(rl[i:j]) > 80).sum() / HZ), 2), v_vid_kmh=round(float(v[i:j].mean() * 3.6))))
        line = timed & (np.abs(np.interp(s, T['S'], T['DPS'])) < 0.0005) & (np.abs(rl) < 20)
        drop = -np.sum(np.sin(np.radians(pt)) * v / HZ * (s < pos[-1]))
        print('   sansvere: virazas', len(cv), '; taisnes vid/std', round(float(rl[line].mean()), 1), round(float(rl[line].std()), 1), 'deg; pret lidzsvaru r',
              round(float(np.corrcoef(rl[timed], bal[timed])[0, 1]), 3), 'rms', round(float(np.sqrt(((rl - bal)[timed] ** 2).mean())), 1), 'deg; kritums lidz finisam no pitch', round(float(drop)), 'm')
        for k, q in enumerate(rows): q.update(viraza=int(num[k]) or '', sansvere_deg=round(float(rl[k]), 1), lidzsvara_lenkis_deg=round(float(bal[k]), 1), garensvere_deg=round(float(pt[k]), 1))
        done.append((name, rows, s, pt))
    g, z = height_profile([(s, pt) for _, _, s, pt in done], cfg['augstums']['starts_m'], cfg['augstums']['finiss_m'], pos[-1])
    web['profile'] = [[round(float(a), 1), round(float(b), 2)] for a, b in zip(g[::2], z[::2])]
    for name, rows, s, pt in done:
        for k, q in enumerate(rows): q['augstums_m'] = round(float(np.interp(s[k], g, z)), 1)
        with (out / f'{name}_trajektorija.csv').open('w', newline='', encoding='utf-8-sig') as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
        to_viewer(name, rows)
        web['rides'][name] = [[q['lat'], q['lon'], q['laiks'], q['v_kmh'], q['s_m'], q['tablo_s'], q['sansvere_deg'], q['viraza'], q['garensvere_deg'], q['augstums_m']] for q in rows[::2]]
    summary.sort(key=lambda q: (q['viraza'], q['brauciens']))
    with (out / 'virazas.csv').open('w', newline='', encoding='utf-8-sig') as fh:
        w = csv.DictWriter(fh, fieldnames=list(summary[0])); w.writeheader(); w.writerows(summary)
    web['curves'] = summary
    js = 'const DATA=' + json.dumps(web) + ';'
    viewer = Path(__file__).resolve().parents[1] / 'viewer' / 'data'; viewer.mkdir(exist_ok=True)
    for dst in (out / 'data.js', viewer / 'kamaninas.js'):     # otrais: lietotnes lapa kamaninas.html
        dst.write_text(js, encoding='utf-8')


if __name__ == '__main__':
    main()
