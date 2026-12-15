#!/usr/bin/env bash
# Scripted test runs of the luge-VR simulation, without touching the project itself.
# Usage: tools/run_sim.sh WORK_DIR [N_RUNS] [extra environment, e.g. PUSHES=3 LOGDT=0.05]
# Copies ../vr to WORK_DIR/vr (without the git plugin), registers tools/sim_harness.gd as an
# autoload, and runs the simulation headless with a fixed 180 Hz step. Logs go to WORK_DIR/logs.
# Needs Godot 4.x as "godot" on the PATH (or set GODOT=/path/to/godot).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
work="$(realpath -m "${1:?usage: run_sim.sh WORK_DIR [N_RUNS] [VAR=value ...]}")"; shift
n="${1:-1}"; [ $# -gt 0 ] && shift
godot="${GODOT:-godot}"
mkdir -p "$work/logs"
if [ ! -d "$work/vr" ]; then
  cp -r "$here/../vr" "$work/vr"
  rm -rf "$work/vr/.godot" "$work/vr/addons/godot-git-plugin"
  sed -i '/^version_control\//d' "$work/vr/project.godot"
  cp "$here/sim_harness.gd" "$work/vr/sim_harness.gd"
  printf '\n[autoload]\n\nSimHarness="*res://sim_harness.gd"\n' >> "$work/vr/project.godot"
  # One worker thread: the physics engine (Jolt) then gives identical results in repeated runs.
  printf '\n[threading]\n\nworker_pool/max_threads=1\n' >> "$work/vr/project.godot"
  timeout 300 "$godot" --headless --path "$work/vr" --import >/dev/null 2>&1 || true
fi
for i in $(seq 1 "$n"); do
  env LOG_DIR="$work/logs" TAG="${TAG:-run}_$i" "$@" \
    timeout 300 "$godot" --headless --fixed-fps 180 --path "$work/vr" 2>&1 | grep -E '^(END|LOSSES|PHYS_MS|SCRIPT ERROR)' || true
done
