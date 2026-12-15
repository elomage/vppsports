extends Node
## Scripted test runs of the luge-VR simulation (autoload, used only in a copy made by run_sim.sh).
##
## Environment variables:
##   TAG        log name (default "run"); the log is written to $LOG_DIR/<TAG>.csv
##   LOG_DIR    folder for logs and screenshots (absolute path; required)
##   PUSHES     number of presses of the push key at the start (default 5: handle pull + 4 paddle strokes)
##   LOGDT      logging interval [s] (default 0.1)
##   MAX_T      stop after this many seconds (default 200)
##   STEER_AT, STEER_DUR, STEER_STR, STEER_ACT  one steering input (start [s], duration [s],
##              strength 0-1, input action, default steer_left)
##   MODE       "realistic" for the realistic difficulty (default easy)
##   AUTOPILOT  gain [s/m] of a simple steering controller that steers against the sled's motion
##              across the track, standing in for a player who keeps a smooth line (default off)
##   SLED_<name>  overrides the sled property <name> after loading, e.g. SLED_skid_friction=0.005
##   SHOT1..SHOT3  times [s] at which to save a screenshot (needs a display, not --headless)
##
## Log columns: t [s], pos (track position from the start line) [m], speed [km/h], contact count,
## lat (offset from the centreline, + right) [m], vert (height above the centreline) [m],
## h (height) [m], yaw_err (heading vs direction of travel) [deg],
## load_g (|dv/dt - g| / g averaged over the logging interval: the load felt by the athlete),
## impact (impact losses so far [J/kg]), steer (steering input).
## At the end, one line "END t=... pos=... <message>" is printed and the run quits.

var t := 0.0
var logf: FileAccess
var log_dir := ""
var pushed := 0
var main
var s
var done := false
var acc := 0.0
var v_prev := Vector3.ZERO
var a_sum := Vector3.ZERO
var a_n := 0
var phys_ms := []

func envf(k: String, d: float) -> float:
	var v := OS.get_environment(k)
	return d if v == "" else float(v)

func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	if OS.get_environment("MODE") == "realistic":
		Sled.difficulty = Sled.Difficulty.REALISTIC
	log_dir = OS.get_environment("LOG_DIR")
	var tag := OS.get_environment("TAG")
	if tag == "":
		tag = "run"
	logf = FileAccess.open(log_dir.path_join(tag + ".csv"), FileAccess.WRITE)
	logf.store_line("t,pos,speed_kmh,contacts,lat,vert,h,yaw_err,load_g,impact,steer")

func _physics_process(delta: float) -> void:
	if done:
		return
	if main == null:
		main = get_tree().root.get_node_or_null("Main")
		if main == null:
			return
		s = main.player
		for k in OS.get_environment("SLED_KEYS").split(",", false):
			s.set(k, float(OS.get_environment("SLED_" + k)))
	t += delta
	# Start: presses of the push key every 0.5 s.
	if pushed < int(envf("PUSHES", 5)) and t > 0.5 + pushed * 0.5:
		Input.action_press("ui_accept")
		pushed += 1
	elif Input.is_action_pressed("ui_accept"):
		Input.action_release("ui_accept")
	# Optional steering input.
	var sa := envf("STEER_AT", -1.0)
	if sa >= 0.0:
		var act := OS.get_environment("STEER_ACT")
		if act == "":
			act = "steer_left"
		if t >= sa and t < sa + envf("STEER_DUR", 2.0):
			Input.action_press(act, envf("STEER_STR", 1.0))
		elif t >= sa:
			Input.action_release(act)
	var kp := envf("AUTOPILOT", 0.0)
	if kp > 0.0 and s.started:
		var u: float = clamp(-kp * s.linear_velocity.dot(s.steer_side), -1.0, 1.0)
		Input.action_release("steer_left")
		Input.action_release("steer_right")
		if u > 0.02:
			Input.action_press("steer_right", u)
		elif u < -0.02:
			Input.action_press("steer_left", -u)
	for k in ["SHOT1", "SHOT2", "SHOT3"]:
		var at := envf(k, -1.0)
		if at > 0.0 and t >= at and not has_meta(k):
			set_meta(k, true)
			get_viewport().get_texture().get_image().save_png(log_dir.path_join("%s_%s.png" % [OS.get_environment("TAG"), k]))
	# Load felt by the athlete.
	var vnow: Vector3 = s.linear_velocity
	if t > 0.1:
		a_sum += ((vnow - v_prev) / delta - Vector3(0, -9.81, 0)) / 9.81
		a_n += 1
	v_prev = vnow
	if t > 2.0:
		phys_ms.append(Performance.get_monitor(Performance.TIME_PHYSICS_PROCESS) * 1000.0)
	acc += delta
	if acc >= envf("LOGDT", 0.1):
		acc = 0.0
		var cl: Path3D = main.centerline
		var c := cl.curve
		var lp := cl.to_local(s.global_position)
		var off := c.get_closest_offset(lp)
		var cp := c.sample_baked(off)
		var cq := c.sample_baked(min(off + 1.0, c.get_baked_length()))
		var right := (cq - cp).normalized().cross(Vector3.UP).normalized()
		var d := lp - cp
		logf.store_line("%.2f,%.1f,%.1f,%d,%.2f,%.2f,%.2f,%.1f,%.3f,%.2f,%.2f" % [t, main.track_position,
			vnow.length() * 3.6, s.get_contact_count(), d.dot(right), d.y, s.global_position.y,
			_yaw_error(), (a_sum / max(a_n, 1)).length(), s.losses["impact"], s.steer_now])
		a_sum = Vector3.ZERO
		a_n = 0
	var end := ""
	if get_tree().paused:
		end = main.hud._message.text if main.hud._message else "paused"
	if t > envf("MAX_T", 200.0):
		end = "timeout"
	if end != "":
		done = true
		if phys_ms.size() > 0:
			phys_ms.sort()
			print("PHYS_MS median %.3f p95 %.3f" % [phys_ms[phys_ms.size() / 2], phys_ms[int(phys_ms.size() * 0.95)]])
		logf.store_line("# END t=%.1f pos=%.1f msg=%s" % [t, main.track_position, end])
		logf.close()
		var L: Dictionary = s.losses
		print("LOSSES J/kg ice %.0f skid %.0f drag %.0f impact %.0f line %.0f" % [L["ice"], L["skid"], L["drag"], L["impact"], L["line"]])
		print("END t=%.1f pos=%.1f %s" % [t, main.track_position, end])
		get_tree().quit()

func _yaw_error() -> float:
	var v: Vector3 = s.linear_velocity
	if v.length() < 1.0:
		return 0.0
	return rad_to_deg((-s.global_transform.basis.x).angle_to(v))
