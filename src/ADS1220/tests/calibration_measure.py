import sys, time, csv, math, statistics
import serial
import serial.tools.list_ports

LSB_UV = (3.3 / (64.0 * 8388608.0)) * 1e6  # 0.006147 uV/count (VREF=3.3V, GAIN=64)

def find_port():
    if len(sys.argv) > 1:
        return sys.argv[1]
    for p in serial.tools.list_ports.comports():
        if "usbmodem" in p.device or "ACM" in p.device or "Pico" in (p.description or ""):
            return p.device
    raise RuntimeError("Pico serial port not found! Pass it manually: python3 m2_measure.py /dev/tty.usbmodemXXX")

def read_stream_for(ser, duration_s):
    ser.reset_input_buffer()
    ser.write(b"S")
    rows = []
    t_end = time.time() + duration_s
    while time.time() < t_end:
        line = ser.readline().decode("utf-8", errors="ignore").strip()
        if line.startswith("D,"):
            parts = line.split(",")
            if len(parts) == 6:
                rows.append((int(parts[1]), int(parts[2]), int(parts[3]), int(parts[4]), int(parts[5])))
    ser.write(b"X")
    time.sleep(0.1)
    ser.reset_input_buffer()
    return rows

def run_m2a(ser):
    print("\n=== M2(a): 5x Calibration Repeatability ===")
    results = []
    for i in range(1, 6):
        input(f"\nRun {i}/5 — Press ENTER to start 10 s calibration (keep hands off first 2 s!)...")
        ser.reset_input_buffer()
        ser.write(b"C")
        while True:
            line = ser.readline().decode("utf-8", errors="ignore").strip()
            if line == "CAL_ZERO":
                print("  [0-2s] HANDS OFF (measuring zero)...")
            elif line == "CAL_PRESS":
                print("  [2-10s] PRESS BOTH BOWS INWARD TO MAX!")
            elif line.startswith("CAL_DONE,"):
                vals = [int(x) for x in line.split(",")[1:]]
                z1, p1, min1, max1, z2, p2, min2, max2 = vals
                print(f"  DONE -> CH1: zero={z1}, peak={p1}, min={min1}, max={max1}")
                print(f"       -> CH2: zero={z2}, peak={p2}, min={min2}, max={max2}")
                results.append((i, z1, p1, min1, max1, z2, p2, min2, max2))
                break

    with open("m2a_calibration.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["run", "zero1", "peak1", "min1", "max1", "zero2", "peak2", "min2", "max2"])
        w.writerows(results)

    print("\n--- M2(a) SUMMARY (saved to m2a_calibration.csv) ---")
    for name, idx in [("CH1 min", 3), ("CH1 max", 4), ("CH1 span", None), ("CH2 min", 7), ("CH2 max", 8), ("CH2 span", None)]:
        if name == "CH1 span":
            arr = [r[4] - r[3] for r in results]
        elif name == "CH2 span":
            arr = [r[8] - r[7] for r in results]
        else:
            arr = [r[idx] for r in results]
        mean = statistics.mean(arr)
        sd = statistics.stdev(arr) if len(arr) > 1 else 0.0
        cv = (sd / abs(mean) * 100.0) if mean != 0 else 0.0
        print(f"  {name:10s}: mean={mean:10.1f} | std={sd:8.1f} | CV={cv:.2f}%")

def linreg(xs, ys):
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    syy = sum((y - my) ** 2 for y in ys)
    slope = sxy / sxx if sxx else 0.0
    intercept = my - slope * mx
    r2 = (sxy ** 2) / (sxx * syy) if (sxx and syy) else 0.0
    return slope, intercept, r2

def run_m2b(ser):
    print("\n=== M2(b): Known Weights / Linearity ===")
    print("Tip: Run M2(a) calibration at least once first so axis (0..127) is calibrated!")
    bow = input("Which bow are you testing? (L = CH1/X, R = CH2/Y): ").strip().upper()
    weights_str = input("Weights in kg (comma-separated, e.g. 0,1,2,5,10): ").strip()
    weights = [float(x) for x in weights_str.split(",")]
    reps = int(input("Repetitions per weight [3]: ").strip() or "3")

    rows_out = []
    for rep in range(1, reps + 1):
        print(f"\n--- Repetition {rep}/{reps} ---")
        for kg in weights:
            input(f"  Apply {kg} kg on bow {bow} and press ENTER (1 s average)...")
            data = read_stream_for(ser, 1.0)
            r1 = statistics.mean(d[1] for d in data)
            r2 = statistics.mean(d[2] for d in data)
            ax = statistics.mean(d[3] for d in data)
            ay = statistics.mean(d[4] for d in data)
            raw = r1 if bow == "L" else r2
            axis = ax if bow == "L" else ay
            print(f"    {kg:5.1f} kg -> raw={raw:10.1f} | axis={axis:6.2f} (n={len(data)})")
            rows_out.append((bow, rep, kg, round(raw, 2), round(axis, 2), round(r1, 2), round(r2, 2), round(ax, 2), round(ay, 2)))

    fname = f"m2b_weights_{bow}.csv"
    with open(fname, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["bow", "rep", "weight_kg", "raw_active", "axis_active", "raw1", "raw2", "axis_X", "axis_Y"])
        w.writerows(rows_out)

    xs = [r[2] for r in rows_out]
    ys_raw = [r[3] for r in rows_out]
    ys_ax = [r[4] for r in rows_out]
    s_raw, b_raw, r2_raw = linreg(xs, ys_raw)
    s_ax, b_ax, r2_ax = linreg(xs, ys_ax)
    print(f"\n--- M2(b) BOW {bow} SUMMARY (saved to {fname}) ---")
    print(f"  Raw ADC : slope={s_raw:.1f} counts/kg ({s_raw*LSB_UV:.2f} uV/kg) | R^2 = {r2_raw:.6f}")
    print(f"  Axis    : slope={s_ax:.2f} /kg | R^2 = {r2_ax:.6f}")

def run_m2c(ser):
    print("\n=== M2(c): 60 s Zero-Load Noise & Drift ===")
    input("Hands OFF both bows! Press ENTER to record for 60 seconds...")
    print("  Recording 60.0 s...")
    data = read_stream_for(ser, 60.0)
    with open("m2c_60s_drift.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["timestamp_us", "raw1", "raw2", "axis_X", "axis_Y"])
        w.writerows(data)

    t0 = data[0][0]
    ts = [(d[0] - t0) / 1e6 for d in data]
    dur = ts[-1]
    print(f"\n--- M2(c) 60 s SUMMARY (n={len(data)}, dur={dur:.2f} s, saved to m2c_60s_drift.csv) ---")
    for label, col, is_raw in [("CH1 raw", 1, True), ("CH2 raw", 2, True), ("Axis X", 3, False), ("Axis Y", 4, False)]:
        vals = [d[col] for d in data]
        mean = statistics.mean(vals)
        rms = statistics.stdev(vals)
        p2p = max(vals) - min(vals)
        slope, _, _ = linreg(ts, vals)
        drift_60 = slope * dur
        n1s = max(1, int(len(vals) / dur))
        end_minus_start = statistics.mean(vals[-n1s:]) - statistics.mean(vals[:n1s])
        if is_raw:
            print(f"  {label:8s}: RMS={rms:7.1f} ({rms*LSB_UV:.2f} uV) | p2p={p2p:7d} ({p2p*LSB_UV:.2f} uV) | drift60s={drift_60:+.1f} ({drift_60*LSB_UV:+.2f} uV, end-start={end_minus_start:+.1f})")
        else:
            print(f"  {label:8s}: mean={mean:.2f} | RMS={rms:.2f} | min/max={min(vals)}/{max(vals)} | drift60s={drift_60:+.2f}")

def main():
    port = find_port()
    print(f"Connecting to {port}...")
    ser = serial.Serial(port, 115200, timeout=1.0)
    time.sleep(1.5)
    ser.reset_input_buffer()
    while True:
        print("\n[1] M2(a) 5x Calibration | [2] M2(b) Known Weights | [3] M2(c) 60s Noise & Drift | [q] Quit")
        cmd = input("Choice: ").strip().lower()
        if cmd == "1": run_m2a(ser)
        elif cmd == "2": run_m2b(ser)
        elif cmd == "3": run_m2c(ser)
        elif cmd == "q": break
    ser.close()

if __name__ == "__main__":
    main()