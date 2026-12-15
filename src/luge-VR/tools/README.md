# Scripted simulation runs

`run_sim.sh` runs the luge-VR simulation without a person at the controls and logs each run, for
checking the physics after a change and for the speed and load comparisons in the VR paper.

```bash
# from src/luge-VR; WORK_DIR is created and holds a copy of the project and the logs
GODOT=~/bin/godot tools/run_sim.sh /path/to/WORK_DIR 5                    # 5 runs, no steering
GODOT=~/bin/godot tools/run_sim.sh /path/to/WORK_DIR 1 PUSHES=3 LOGDT=0.05 # 3 start presses, log every 0.05 s
GODOT=~/bin/godot tools/run_sim.sh /path/to/WORK_DIR 1 STEER_AT=20 STEER_DUR=2
GODOT=~/bin/godot tools/run_sim.sh /path/to/WORK_DIR 1 MODE=realistic AUTOPILOT=1  # realistic mode, simple steering controller
GODOT=~/bin/godot tools/run_sim.sh /path/to/WORK_DIR 1 SLED_KEYS=skid_friction SLED_skid_friction=0.005
```

Each run prints `LOSSES J/kg ...` (energy lost to ice friction, skidding, air drag, impacts) and
`END t=... pos=... <message>` ("Finish!", "The sled stopped ...", "Oops! ...") and
writes `WORK_DIR/logs/<TAG>_<n>.csv`. The script copies `../vr` once (delete `WORK_DIR/vr` to
pick up later changes), removes the git plugin from the copy and registers `sim_harness.gd` as an
autoload there; the project itself is not changed. The variables and log columns are described at
the top of `sim_harness.gd`. To replay the strain recording, set `preload_input=true` in
`WORK_DIR/vr/config.cfg`.

Runs use a fixed 180 Hz physics step (`--fixed-fps 180`) and take about 10 s each. The copy runs
with a single worker thread (`threading/worker_pool/max_threads=1`): with several threads the
physics engine (Jolt) gives slightly different results from run to run, which can grow into
differences of tenths of a second. With one thread, repeated runs with the same settings give the
same result.

`AUTOPILOT` is a crude stand-in for a player: it only steers against the sled's motion across the
track. It is enough to check that realistic mode can be finished, not to find the best line.
