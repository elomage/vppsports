# Scripted simulation runs

`run_sim.sh` runs the luge-VR simulation without a person at the controls and logs each run, for
checking the physics after a change and for the speed and load comparisons in the VR paper.

```bash
# from src/luge-VR; WORK_DIR is created and holds a copy of the project and the logs
GODOT=~/bin/godot tools/run_sim.sh /path/to/WORK_DIR 5                    # 5 runs, no steering
GODOT=~/bin/godot tools/run_sim.sh /path/to/WORK_DIR 1 PUSHES=3 LOGDT=0.05 # 3 start presses, log every 0.05 s
GODOT=~/bin/godot tools/run_sim.sh /path/to/WORK_DIR 1 STEER_AT=20 STEER_DUR=2
```

Each run prints `END t=... pos=... <message>` ("Finish!", "The sled stopped ...", "Oops! ...") and
writes `WORK_DIR/logs/<TAG>_<n>.csv`. The script copies `../vr` once (delete `WORK_DIR/vr` to
pick up later changes), removes the git plugin from the copy and registers `sim_harness.gd` as an
autoload there; the project itself is not changed. The variables and log columns are described at
the top of `sim_harness.gd`. To replay the strain recording, set `preload_input=true` in
`WORK_DIR/vr/config.cfg`.

Runs use a fixed 180 Hz physics step (`--fixed-fps 180`) and take about 10 s each. The physics engine
is not fully deterministic, so repeated runs differ by a few tenths of a second.
