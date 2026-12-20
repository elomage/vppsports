# Luge simulation

This project is an attempt to construct a simulation that can be used to simulate the sport of luge.
The attempt still has significant room for improvement, but the baseline functionality has been laid down.

Simulation was made using Godot game engine, more specifically, version 4.8.

## Contents:

* `blender_src ` - blender source files
* `luge_vr` - virtual environment for luge
  * `data` - configuration data
  * `scenes` - Godot scenes and their scripts
  * `utils` - debug utilities and file/math functions

## Tracks

`T` on the start screen switches the track (`[track] tracks` in `vr/config.cfg`):

* `data/track_cortina.json` - Cortina d'Ampezzo, from the designer's data.
* `data/track_sigulda.json` - Sigulda, men's luge start (Sx = 0) to the finish line, 1178 m, 16 curves,
  99 m drop. Reconstructed: centreline from OpenStreetMap (ODbL), elevation profile estimated from
  gyroscope recordings and fitted to 117 m at the start and 18 m at the finish, checked against the
  FIL track sketch (timing points) and the EU-DEM / SRTM elevation models. Curve radii and wall
  heights are estimates. The track crosses itself twice (bridges in OSM): before the finish and on
  the run-out, so the file also sets its own run-out (`outrun_length`, `outrun_rise`).

## Recorded rides

If `vr/recordings/<track>.json` exists for `data/track_<track>.json` (e.g. `recordings/sigulda.json`),
the recorded rides on that track are shown as transparent sleds (ghosts, `scenes/replay/replay.gd`).
The format is described in `vr/recordings/README.md`; the recordings themselves are not committed
(`vr/.gitignore`). `B` on the start screen switches between the simulator and the playback of the
recorded rides (`N` next ride, `Space`/`R` from the start); `G` turns the ghosts (the other recorded
rides) on or off in both. A track without recordings says so on the start screen.

 ## Known limitations

Obviously, for any sort of physics simulation to behave correctly, it is also important to model the track geometry properly.

Here lies one known limitation: cross-section generation. Although it works well for straight walls, curved wall generation may produce overly steep curves when more extreme parameters are present.

## Inspiration

In case someone gets inspired and wants to read a few interesting articles on the topic, here are some:
* https://www.sciencedirect.com/science/article/pii/S259012302601385X - a quite recent article discussing track generation from control points.
* https://arxiv.org/abs/1212.4901 - interesting research on luge track safety.

### Authors
This repository originally created by [Ārija Kalniņa](https://github.com/ArijaK)
