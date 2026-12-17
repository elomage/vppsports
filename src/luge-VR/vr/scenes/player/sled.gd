class_name Sled extends RigidBody3D
## A class for luge sleds. 
##
## A class for luge sled implementation.
## Contains steering logic, parameter processing and physics.
##

## Difficulty, kept across restarts: EASY (the sled keeps itself on a smooth line and steering
## costs nothing) or REALISTIC (see [physics_realistic] in config.cfg and _apply_energy_model).
enum Difficulty { EASY, REALISTIC }
static var difficulty: Difficulty = Difficulty.EASY

## Load felt by the athlete in g (|dv/dt - g| / g, smoothed over g_smoothing seconds) and its
## maximum since the start.
signal g_signal(load_g: float, peak_g: float)
@export var g_smoothing: float = 0.15
var load_g: float = 1.0
var peak_g: float = 1.0
var _v_prev: Vector3 = Vector3.ZERO

## Sled speed notifications.
signal speed_signal(speed: int)
## Sled banking angle notifications.
signal angle_signal(angle: float)
## Distance ridden notifications.
signal distance_signal(distance: int)
## Steering input notifications.
signal steering_signal(strength: float)
## Emitted once when the sled has left the track (airborne for longer than [member off_track_time]).
signal off_track_signal

## Speed given by the first press of the push key at the start (pulling on the start handles) [m/s].
@export var start_push: float = 4.0
## Speed added by each further press, like the paddle strokes on the ice after the start [m/s].
@export var paddle_push: float = 1.5
## Maximum number of paddle strokes after the start push.
@export var paddle_count: int = 4
## Paddling is only possible within this distance from the start [m].
@export var paddle_zone: float = 35.0
## The sled counts as off the track after this long without contact with the track [s].
@export var off_track_time: float = 1.5

## Maximum steering force.
## Steering force is calculated, multiplying this value with steering input (0-1).
@export var max_steer_force: float = 100
## Whether to load steering input from a file.
@export var preload_input: bool = false
## Whether to save last ride parameters.
@export var save_ride_params: bool = false
## Where to write parameters of the last ride.
## [b]Note:[/b] All previous content of the file will be deleted
@export var ride_params_path: String = "res://data/results.txt"
## Where to store trajectory of the last ride.[br]
## [b]Note:[/b] All previous content of the file will be deleted!
@export var ride_trajectory_path: String = "res://data/results_traj.txt"

## Timestamp of the start of the ride in seconds.
var start_time: float = 0
## Simulation time since the scene started [s].
var sim_time: float = 0.0
## Distance ridden up to this moment.
var distance: float = 0
## Preloaded steering input values.
var steering_values: Array = []
## Median of the preloaded steering values (bow at rest) and largest deviation from it.
var steering_rest: float = 0.0
var steering_scale: float = 1.0
## Game time at which the replay started (the start push) [s].
var replay_start: float = -1.0
## Low-pass cut-off for the replayed recording [Hz] (0 = off).
var replay_cutoff: float = 5.0
## Preloaded steering input timestamps.
var stamps = PackedFloat32Array()
## Maximum possible preloaded steering input.
var steering_max: float = 0
## Minimum possible preloaded steering input.
var steering_min: float = 0
## Parameters of the ride to store into a file.
var ride_params: Array = []
## Trajectory of the ride to store into a file.
var ride_trajectory_poses: Array = []
## Whether the start push has been given, and how many paddle strokes followed.
var started: bool = false
var strokes: int = 0
## Physics model (see _apply_energy_model); values from [physics] in config.cfg.
const GRAVITY := 9.81
var energy_model: bool = true
var ice_friction: float = 0.005
var drag_area: float = 0.04
var air_density: float = 1.25
var line_damping_up: float = 8.0
var line_damping_down: float = 2.0
var rebound_limit: float = 0.5
var yaw_alignment: float = 10.0
## Specific mechanical energy followed by the energy model [J/kg].
var e_spec: float = NAN
## Track centreline, set by the main scene (for the direction along the track).
var centerline: Path3D = null
## Time without contact with the track [s], and whether off_track_signal was sent.
var airborne_time: float = 0.0
var off_track: bool = false
## Realistic mode: steering by runner grip (a sideways acceleration proportional to the load on
## the runners), losses from skidding and from the motion across the track.
var steer_model: String = "force"
var steer_grip: float = 0.0
var steer_yaw: float = 0.0
var skid_friction: float = 0.0
var line_loss: float = 0.0
## Wall and floor impacts: the part of the kinetic energy of the motion into the surface above
## impact_threshold [m/s] that is lost (fraction, 0 = none).
var impact_loss: float = 0.0
var impact_threshold: float = 0.5
var v_last: Vector3 = Vector3.ZERO
## Energy lost since the start, per unit mass [J/kg], by cause (for tests and analysis).
var losses := {"ice": 0.0, "skid": 0.0, "drag": 0.0, "impact": 0.0, "line": 0.0}
## Load on the runners per unit mass [m/s^2] and contact normal, from the last physics step.
var contact_acc: float = GRAVITY
var contact_normal: Vector3 = Vector3.UP
## Current steering input in [-1, 1] and the direction in which it pushes the sled.
var steer_now: float = 0.0
## Input shown on the HUD: the side pressed, negative = left.
var steer_shown: float = 0.0
## Left and right swapped (X key); static, so the choice is kept when the run is restarted.
static var swap_steering := false
var steer_side: Vector3 = Vector3.ZERO
## After the finish line the sled is braked at finish_brake [m/s^2] until it stops.
var finished: bool = false
var finish_brake: float = 6.0

func _notification(what: int) -> void:
	if what == NOTIFICATION_EXIT_TREE or what == NOTIFICATION_WM_CLOSE_REQUEST:
		if save_ride_params:
			FileUtils.save_csv(ride_params, ride_params_path)
			FileUtils.save_csv(ride_trajectory_poses, ride_trajectory_path)

## Finds steering input at specific time from preloaded input values.
## Uses linear interpolation between closest input values.
func find_steer_input(time: float) -> float:
	if stamps.size() < 2 or time <= stamps[0]:
		return steering_rest if stamps.size() > 0 else 0.0
	if time >= stamps[stamps.size() - 1]:
		return steering_rest     # after the end of the recording: bow at rest
	var i := stamps.bsearch(time) - 1
	var f: float = (time - stamps[i]) / (stamps[i + 1] - stamps[i])
	return lerp(float(steering_values[i]), float(steering_values[i + 1]), f)

# Loads steering input from file into class variables.
func _parse_steering_txt(file: FileAccess):
	while not file.eof_reached():
		var line = file.get_line().strip_edges()
		if line.is_empty():
			break
		
		var parts = line.split(",")
		var value = int(parts[0].split("=")[1].strip_edges())
		var time = int(parts[1].split("=")[1].strip_edges())
		
		steering_values.append(value)
		stamps.append(time/ 1000000.0)
	
	# Low-pass at replay_cutoff Hz (first order, forward and backward, so without delay): keeps the
	# steering and removes the ice vibration.
	if stamps.size() > 2 and replay_cutoff > 0.0:
		var dt: float = (stamps[stamps.size() - 1] - stamps[0]) / (stamps.size() - 1)
		var k: float = 1.0 - exp(-TAU * replay_cutoff * dt)
		var y: float = float(steering_values[0])
		for i in range(steering_values.size()):
			y += k * (float(steering_values[i]) - y)
			steering_values[i] = y
		for i in range(steering_values.size() - 1, -1, -1):
			y += k * (float(steering_values[i]) - y)
			steering_values[i] = y
	steering_max = steering_values.max()
	steering_min = steering_values.min()
	var sorted_values = steering_values.duplicate()
	sorted_values.sort()
	steering_rest = sorted_values[sorted_values.size() / 2]
	steering_scale = max(abs(steering_max - steering_rest), abs(steering_min - steering_rest), 1.0)

# Start push and paddle strokes. Pushes act along the sled's heading, only near the start, and
# only a limited number of times, as in real luge.
func _apply_pushing():
	if not Input.is_action_just_pressed("ui_accept"):
		return
	# Push along the sled's heading in the horizontal plane (the velocity can point downwards
	# while the sled settles onto the ice at the start).
	var forward := -global_transform.basis.x
	forward.y = 0.0
	forward = forward.normalized() if forward.length() > 0.1 else Vector3.FORWARD
	if not started:
		started = true
		linear_velocity += forward * start_push
	elif strokes < paddle_count and distance < paddle_zone:
		strokes += 1
		linear_velocity += forward * paddle_push
	else:
		return
	# The push adds energy: let the energy model start again from the new state.
	e_spec = NAN
	# Not a load on the athlete: keep the push out of the G meter.
	_v_prev = linear_velocity

# Steering input processing.
# A positive result pushes the sled to the left. The keys are direct (left key = sled goes left).
# The controller (instrumented sled) acts crosswise as on a real luge. swap_steering reverses both.
func _read_steering() -> float:
	var keys := Input.get_axis("key_right", "key_left")
	var controller := Input.get_axis("steer_left", "steer_right") + Input.get_axis("steer_right_second", "steer_left_second")
	# The HUD shows the side that is pressed (negative = left), whichever way the sled goes.
	steer_shown = controller - keys
	return (keys + controller) * (-1.0 if swap_steering else 1.0)

# Applies a steering input in [-1, 1] (from the controller or a replayed recording).
func _apply_steering(steer_input: float) -> float:
	steer_now = steer_input
	var forward = linear_velocity.normalized()
	if steer_model == "grip":
		# Realistic: the athlete twists the runners, which then carve sideways in the plane of the
		# ice. The force grows with the load on the runners, so steering is weak on straights and
		# strong in curves; the skid costs energy (see _apply_energy_model).
		steer_side = contact_normal.cross(forward).normalized()
		apply_central_force(steer_side * steer_input * steer_grip * contact_acc * mass)
		return steer_input
	var steer_force = steer_input * max_steer_force

	# Linear movement (sideways).
	steer_side = Vector3.UP.cross(forward).normalized()
	apply_central_force(steer_side * steer_force)
	# Rotational movement.
	apply_torque(Vector3.UP * steer_force * 0.15)
	
	return steer_input

func _physics_process(delta: float) -> void:
	# Simulation time (physics steps), so that replay and logs stay correct if frames are late.
	sim_time += delta
	var current_time = sim_time
	# Because forward is -Z and speed is m/s (so * -3.6).
	var speed = linear_velocity.length() * 3.6
	distance += linear_velocity.length() * delta
	
	var steer_input = 0.0
	if not preload_input:
		steer_input = _apply_steering(_read_steering())
	elif started:
		# Replay: the recording starts with the start push; values centred on the median (bow at
		# rest) and scaled by the largest deviation to [-1, 1].
		if replay_start < 0.0:
			replay_start = current_time
		var input = find_steer_input(stamps[0] + current_time - replay_start)
		steer_input = _apply_steering(clamp((input - steering_rest) / steering_scale, -1.0, 1.0))
		steer_shown = steer_input
	
	_apply_pushing()
	
	# Saving ride parameters.
	if save_ride_params:
		ride_params.append([
			current_time,
			steer_input,
			speed,
			rotation_degrees.x,
			distance
		])
		ride_trajectory_poses.append([
			transform.basis.x.x, transform.basis.y.x, transform.basis.z.x, transform.origin.x,
			transform.basis.x.y, transform.basis.y.y, transform.basis.z.x, transform.origin.y,
			transform.basis.x.z, transform.basis.y.z, transform.basis.z.x, transform.origin.z,
			0.0, 0.0, 0.0, 1.0
		])
	
	if delta > 0.0 and started:
		var acc := (linear_velocity - _v_prev) / delta
		var raw := (acc - Vector3(0.0, -GRAVITY, 0.0)).length() / GRAVITY
		load_g += (raw - load_g) * (1.0 - exp(-delta / g_smoothing))
		if started and not finished:
			peak_g = max(peak_g, load_g)
	_v_prev = linear_velocity
	g_signal.emit(load_g, peak_g)
	steering_signal.emit(steer_shown)
	speed_signal.emit(int(speed))
	angle_signal.emit(rotation_degrees.x)
	distance_signal.emit(int(distance))

# Updates node parameters.
func _set_config(config: ConfigFile):
	preload_input = config.get_value("player", "preload_input")
	replay_cutoff = config.get_value("player", "replay_cutoff", replay_cutoff)
	max_steer_force = config.get_value("player", "max_steer_force")
	mass = config.get_value("player", "mass")
	save_ride_params = config.get_value("player", "save_ride_params")
	start_push = config.get_value("player", "start_push", start_push)
	paddle_push = config.get_value("player", "paddle_push", paddle_push)
	paddle_count = config.get_value("player", "paddle_count", paddle_count)
	paddle_zone = config.get_value("player", "paddle_zone", paddle_zone)
	energy_model = config.get_value("physics", "energy_model", energy_model)
	ice_friction = config.get_value("physics", "ice_friction", ice_friction)
	drag_area = config.get_value("physics", "drag_area", drag_area)
	air_density = config.get_value("physics", "air_density", air_density)
	line_damping_up = config.get_value("physics", "line_damping_up", line_damping_up)
	line_damping_down = config.get_value("physics", "line_damping_down", line_damping_down)
	rebound_limit = config.get_value("physics", "rebound_limit", rebound_limit)
	yaw_alignment = config.get_value("physics", "yaw_alignment", yaw_alignment)
	finish_brake = config.get_value("player", "finish_brake", finish_brake)
	# Easy values of the settings that only realistic mode changes (so that switching back to easy
	# restores them).
	steer_model = config.get_value("physics", "steer_model", "force")
	steer_grip = config.get_value("physics", "steer_grip", 0.0)
	steer_yaw = config.get_value("physics", "steer_yaw", 0.0)
	skid_friction = config.get_value("physics", "skid_friction", 0.0)
	impact_loss = config.get_value("physics", "impact_loss", 0.0)
	impact_threshold = config.get_value("physics", "impact_threshold", 0.5)
	line_loss = config.get_value("physics", "line_loss", 0.0)
	# Realistic mode: values from [physics_realistic] replace those from [physics].
	if difficulty == Difficulty.REALISTIC and config.has_section("physics_realistic"):
		for key in config.get_section_keys("physics_realistic"):
			set(key, config.get_value("physics_realistic", key))
	ride_params_path = config.get_value("player", "ride_params_path")
	ride_trajectory_path = config.get_value("player", "ride_trajectory_path")	

## Applies the current difficulty without reloading the scene (used when switching before the start).
func apply_difficulty() -> void:
	_set_config(FileUtils.load_config("res://config.cfg"))

func _ready() -> void:
	var cfg = FileUtils.load_config("res://config.cfg")
	_set_config(cfg)
	
	if save_ride_params:
		ride_params.append(["timestamp","steering_input","speed","rotation","distance"])
	
	if preload_input:
		## NOTE: Currently expects already sorted data
		var input_path = cfg.get_value("player", "input_path")
		var input_file = FileAccess.open(input_path, FileAccess.READ)
		
		if input_file == null:
			push_error("Cannot open file " + input_path)
			return
		
		_parse_steering_txt(input_file)
		input_file.close()
	
	start_time = Time.get_ticks_msec() / 1000.0

func _integrate_forces(state: PhysicsDirectBodyState3D) -> void:
	# Before the start push the athlete holds the start handles: the sled settles onto the ice
	# but does not slide down the start ramp.
	if not started:
		var v0 := state.linear_velocity
		state.linear_velocity = Vector3(0.0, min(v0.y, 0.0), 0.0) if state.get_contact_count() == 0 else Vector3.ZERO
		state.angular_velocity = Vector3.ZERO
		return
	# Off-track detection: a luge never flies for long, so a long time without contact
	# means the sled has been thrown out of the track.
	if state.get_contact_count() == 0 and (started or distance > 5.0):
		airborne_time += state.step
		if airborne_time > off_track_time and not off_track:
			off_track = true
			off_track_signal.emit.call_deferred()
	else:
		airborne_time = 0.0
	_apply_energy_model(state)

## Sled physics on top of the physics engine.
##
## The contact solver of the physics engine decides where the sled goes, but on the polygonal
## track surface it also dissipates far more energy than a real sled loses. Therefore the speed is
## set from an energy balance: the specific mechanical energy e = v^2/2 + g*h decreases only by
## ice friction (ice_friction * contact force) and air drag (0.5 * rho * drag_area * v^2), both per
## unit mass. Besides that:
## - rebounds from the surface faster than rebound_limit are removed;
## - the motion across the track is damped (line_damping_up while climbing a wall,
##   line_damping_down while coming down), standing in for the athlete stabilising the sled.
## Airborne the sled is ballistic; at low speed (start, pushes) the engine is followed as it is.
func _apply_energy_model(state: PhysicsDirectBodyState3D) -> void:
	var v := state.linear_velocity
	var nc := state.get_contact_count()
	var n_sum := Vector3.ZERO
	var j_sum := 0.0
	for i in range(nc):
		n_sum += state.get_contact_local_normal(i)
		j_sum += state.get_contact_impulse(i).length()
	if nc > 0:
		contact_acc = j_sum / state.step / mass
	if n_sum.length() > 0.01:
		contact_normal = n_sum.normalized()
	var ke_in := 0.5 * v.length_squared()
	# Impact: velocity into the surface that the contact solver had to stop this step (predicted
	# from the last step's velocity and gravity).
	var impact_e := 0.0
	if impact_loss > 0.0 and n_sum.length() > 0.01:
		var v_pred := v_last + Vector3(0.0, -GRAVITY, 0.0) * state.step
		var vin: float = -v_pred.dot(n_sum.normalized())
		if vin > impact_threshold:
			impact_e = impact_loss * 0.5 * (vin * vin - impact_threshold * impact_threshold)
	if n_sum.length() > 0.01:
		var n := n_sum.normalized()
		var vn := v.dot(n)
		if vn > rebound_limit:
			v -= n * (vn - rebound_limit)
	# Runner alignment: on the ice the sled slides along its runners, so its heading (-x) is
	# turned towards the direction of travel by adjusting the yaw rate about the surface normal.
	if n_sum.length() > 0.01 and v.length() > 2.0 and yaw_alignment > 0.0:
		var nn := n_sum.normalized()
		var vt := v - nn * v.dot(nn)
		var fwd := -state.transform.basis.x
		fwd -= nn * fwd.dot(nn)
		if vt.length() > 1.0 and fwd.length() > 0.1:
			# When steering by grip, the sled points slightly into the turn (steer_yaw radians at
			# full input), so the player sees the runners twist.
			var aim := vt.normalized().rotated(nn, steer_now * steer_yaw) if steer_yaw != 0.0 else vt.normalized()
			var err := fwd.normalized().signed_angle_to(aim, nn)
			var w := state.angular_velocity
			var w_target := err * yaw_alignment
			state.angular_velocity = w + nn * (w_target - w.dot(nn)) * (1.0 - exp(-20.0 * state.step))
	if nc > 0 and centerline != null and centerline.curve.point_count > 1:
		var c := centerline.curve
		var off := c.get_closest_offset(centerline.to_local(state.transform.origin))
		var along := c.sample_baked(min(off + 1.0, c.get_baked_length())) - c.sample_baked(off)
		var tdir := (centerline.global_transform.basis * along).normalized()
		var vc := v - tdir * v.dot(tdir)
		var k := line_damping_up if vc.y > 0.0 else line_damping_down
		v -= vc * (1.0 - exp(-k * state.step))
	# Kinetic energy taken out above (rebounds, motion across the track). In easy mode the energy
	# model gives it back as speed along the track; in realistic mode line_loss of it is lost, so
	# a sled that swings across the track or bounces off the walls slows down.
	var ke_removed: float = max(0.0, ke_in - 0.5 * v.length_squared())
	var e_now := 0.5 * v.length_squared() + GRAVITY * state.transform.origin.y
	var speed := v.length()
	if not energy_model or is_nan(e_spec) or speed < 3.0 or not started or nc == 0:
		# After the finish, at low speed: brake directly to a stop.
		if finished and speed > 0.0:
			v *= max(0.0, speed - finish_brake * state.step) / speed
			e_now = 0.5 * v.length_squared() + GRAVITY * state.transform.origin.y
		e_spec = e_now
		state.linear_velocity = v
		v_last = v
		return
	var contact_force := j_sum / state.step / mass
	var drag := 0.5 * air_density * drag_area * speed * speed / mass
	var skid: float = skid_friction * abs(steer_now) * contact_force
	# After the finish the athlete brakes: a steady deceleration of finish_brake (the run-out climb
	# comes on top through the height in the energy balance).
	var brake: float = finish_brake if finished else 0.0
	losses["ice"] += ice_friction * contact_force * speed * state.step
	losses["skid"] += skid * speed * state.step
	losses["drag"] += drag * speed * state.step
	losses["impact"] += impact_e
	losses["line"] += line_loss * ke_removed
	e_spec -= (ice_friction * contact_force + skid + drag + brake) * speed * state.step + line_loss * ke_removed + impact_e
	e_spec = min(e_spec, e_now + 50.0)
	var ke := e_spec - GRAVITY * state.transform.origin.y
	state.linear_velocity = v.normalized() * sqrt(2.0 * ke) if ke > 0.5 else v
	v_last = state.linear_velocity
