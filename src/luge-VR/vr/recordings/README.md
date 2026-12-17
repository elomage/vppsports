# Recorded rides (ghosts)

Put recorded rides here to see them in the simulator as transparent sleds ("ghosts"): alongside
your own run, or on their own with `V` on the start screen (`G` turns them on or off).

The files in this folder are **not committed** (`vr/.gitignore`), only this description. Keep
the recordings themselves where they came from and copy or export them here.

## File name

One file per track, named after the track's data file without `track_`:

| Track            | Recordings              |
|------------------|-------------------------|
| `data/track_sigulda.json` | `recordings/sigulda.json` |
| `data/track_cortina.json` | `recordings/cortina.json` |

A track without such a file runs normally, the start screen says that it has no recorded rides.

## Format

JSON with a list `rides`; each ride is one object with arrays of equal length, one entry per
sample, sorted by time:

```json
{
  "rides": [
    {
      "name": "LOG_002",
      "finish_time": 49.34,
      "t":    [-1.96, -1.86, -1.76, ...],
      "Sx":   [0.0, 0.0, 0.1, ...],
      "v":    [0.0, 0.4, 1.1, ...],
      "roll": [0.3, -0.2, 0.5, ...]
    }
  ]
}
```

| Field         | Unit | Meaning |
|---------------|------|---------|
| `name`        | -    | Shown above the ghost and in the playback. |
| `finish_time` | s    | Time at the finish line, shown in the playback; `null` or left out if the ride did not finish. |
| `t`           | s    | Time from the start. 0 = the moment the sled crosses the start line, when the simulator's clock starts too; negative before the start (2 s before is enough). |
| `Sx`          | m    | Position along the track, as in the track file: 0 at the start, the track's `length` at the finish. It must not go backwards. |
| `v`           | km/h | Speed, shown in the HUD during the playback. |
| `roll`        | deg  | Lean of the sled across the track: 0 = flat on the floor, **positive = up the right-hand wall** (in the direction of travel), negative = up the left wall. It places the ghost on the wall of the curve. |

Other fields are ignored (e.g. `clock`, the time of day of the recording).

The samples may be at any rate (the Sigulda recordings are 10 Hz); the simulator interpolates
between them. Before the first sample a ghost waits at its first position, after the last it
stays at its last one.

## Sigulda recordings

`sigulda.json` is made from the processed IMU + GNSS rides of the vppsports `gnss` branch
(`src/positioning/viewer/data/kamaninas.js`): `Sx` = distance along the track centreline minus
the distance of the men's start, `roll` from the IMU.
