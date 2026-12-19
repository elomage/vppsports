extends Node
## Main scene: connects the sled to the HUD, tracks the run and handles the global keys.
##
## The HUD shows the position along the track (distance from the start line, measured on the
## track centreline), not the distance travelled by the sled, so sliding sideways or backwards
## does not add to it. The run ends with a message and a pause when the sled
## - has stopped on the run-out after the finish line (the time from the start line to the finish
##   line is shown as soon as it is crossed),
## - stops or rolls backwards for STOP_TIME seconds, or
## - leaves the track (it falls for FALL_TIME seconds first).
## Keys: Esc quits, R restarts the run, P pauses/resumes, M (before the start) switches between
## the easy and realistic difficulty (see Sled.Difficulty), T (before the start) switches the
## track ([track] tracks in config.cfg), X swaps left and right steering, V changes the view
## (chase camera / first person).
## On a track with recorded rides (Sigulda, see scenes/replay/replay.gd), B (before the start)
## switches between the simulator and the playback of the recorded rides. In the playback the
## player's sled is switched off; N goes to the next ride, Space or R plays it from the start, and
## B goes back to the simulator with a fresh sled. G shows/hides the ghosts (the other recorded
## rides) in both.

@onready var hud = $Control
@onready var player = $World/Player/Sled
@onready var centerline: Path3D = $World/Track/Centerline
@onready var track_data = $World/Track/TrackData

## How long the sled keeps falling after it is detected off the track, before the pause [s].
const FALL_TIME := 1.0
## How long the sled may stand still or roll backwards before the run ends [s].
const STOP_TIME := 2.0
## Below this speed along the track the sled counts as stopped [m/s].
const STOP_SPEED := 0.5

## Position along the track: distance from the start line [m] (negative before it).
var track_position := 0.0
var _prev_position := 0.0
var _stopped_for := 0.0
var _run_time := -1.0   # time since the start line [s]; -1 before the start, -0.1 before the line
var _run_over := false
## Run counter, so that a delayed off-track message from a previous run is ignored after a restart.
var _run_id := 0
## The replay and track scripts have no class_name; they are preloaded here.
const REPLAY_SCRIPT := preload("res://scenes/replay/replay.gd")
const TRACK_SCRIPT := preload("res://scenes/track/track.gd")
var replay: Node3D
var _cfg: ConfigFile = FileUtils.load_config("res://config.cfg")
const PLAYER_SCENE := preload("res://scenes/player/player.tscn")
var _finished := false
var _finish_time := 0.0
## Playback of the recorded rides instead of the simulator (V).
var playback := false
## First-person view (V) instead of the chase camera; kept over restarts.
var _first_person := false

func _ready():
	# Keep handling keys while the game is paused.
	process_mode = Node.PROCESS_MODE_ALWAYS
	replay = REPLAY_SCRIPT.new()
	replay.name = "Replay"
	$World.add_child(replay)
	replay.setup(centerline, track_data, hud)
	_attach_player()

## Connects the sled to the HUD and puts it on the ice at the start (the track descends from its
## first point, so the ice at the sled's start position lies below the sled's position in the scene).
func _attach_player() -> void:
	player.speed_signal.connect(hud._on_speed_signal)
	player.angle_signal.connect(hud._on_rotation_signal)
	player.steering_signal.connect(hud._on_steering_signal)
	player.g_signal.connect(hud._on_g_signal)
	player.off_track_signal.connect(_on_off_track)
	player.centerline = centerline
	if centerline.curve.point_count > 1:
		var o: float = centerline.curve.get_closest_offset(centerline.to_local(player.global_position))
		var ice: Vector3 = centerline.to_global(centerline.curve.sample_baked(o))
		player.global_position.y = ice.y + 0.25
	_show_start_message()

func _show_start_message() -> void:
	var keys := "Space: start     M: switch mode     T: switch track     X: swap steering"
	keys += "\nV: change view"
	if replay and replay.has_rides():
		keys += "     B: watch the recorded rides     G: ghosts on/off"
	keys += "     Esc: quit"
	if not (replay and replay.has_rides()):
		keys += "\nNo recorded rides on this track"
	hud.show_message("%s  -  %s mode" % [_track_name(), _mode_name()], keys)

func _track_name() -> String:
	return TRACK_SCRIPT.track_name(_cfg)

## The player's camera in the chosen view (V): the chase camera or the first-person one.
func _player_camera() -> Camera3D:
	var fpv: Camera3D = player.get_node_or_null("Camera3D-FPV")
	return fpv if _first_person and fpv else player.get_node("Camera3D")

func _mode_name() -> String:
	return "Realistic" if Sled.difficulty == Sled.Difficulty.REALISTIC else "Easy"

func _physics_process(delta: float) -> void:
	if playback or get_tree().paused or _run_over or centerline.curve.point_count < 2:
		return
	var curve := centerline.curve
	var finish: float = track_data.finish_offset
	var offset := curve.get_closest_offset(centerline.to_local(player.global_position))
	# Scale the built centreline to the track length from the data file (the curves are built in
	# steps of the bake interval and come out slightly short), so the finish is at the data's length.
	track_position = track_data.start_at + offset * track_data.nominal_length / finish
	hud._on_distance_signal(int(track_position))

	replay.set_race_time(_run_time)
	if player.started and _run_time < -0.5:
		hud.hide_message()
		_run_time = -0.1
	if _run_time >= 0.0 and not _finished:
		_run_time += delta
	elif player.started and _run_time < 0.0 and track_position >= track_data.start_line:
		# The run time starts when the sled crosses the start line.
		_run_time = 0.0

	if not _finished and offset >= finish:
		_finished = true
		player.finished = true
		hud.show_message("Finish!  %.2f s" % _run_time, "%s  -  %s mode" % [_track_name(), _mode_name()])
	if _finished:
		# Run-out: wait until the sled has been braked to a stop.
		if player.linear_velocity.length() < 0.3:
			_end_run("Finish!  %.2f s" % _run_time, "%s  -  %s mode     R: restart     Esc: quit" % [_track_name(), _mode_name()])
		return

	# Stopped or rolling backwards (only once the run is under way).
	var along := (track_position - _prev_position) / delta
	_prev_position = track_position
	if (player.started or track_position > 5.0) and along < STOP_SPEED:
		_stopped_for += delta
		if _stopped_for > STOP_TIME:
			_end_run("The sled stopped at %d m." % int(track_position), "R: restart     Esc: quit")
	else:
		_stopped_for = 0.0

func _end_run(text: String, hint: String) -> void:
	_run_over = true
	hud.show_message(text, hint)
	get_tree().paused = true

func _on_off_track():
	if _run_over:
		return
	_run_over = true
	var run := _run_id
	await get_tree().create_timer(FALL_TIME).timeout
	if run != _run_id:
		return
	hud.show_message("Oops! The sled left the track.", "R: restart     Esc: quit")
	get_tree().paused = true

func _unhandled_input(event: InputEvent) -> void:
	if not (event is InputEventKey and event.pressed and not event.echo):
		return
	match event.keycode:
		KEY_ESCAPE:
			get_tree().quit()
		KEY_R:
			if playback:
				replay.restart_playback()
			else:
				_restart()
		KEY_SPACE, KEY_ENTER:
			# In the simulator the sled handles these itself (start push); in playback: from the start.
			if playback:
				replay.restart_playback()
		KEY_N:
			if playback:
				replay.next_ride()
		KEY_M:
			# Switch difficulty before the start; applied to the sled at once (no reload).
			if not player.started and not playback:
				Sled.difficulty = Sled.Difficulty.EASY if Sled.difficulty == Sled.Difficulty.REALISTIC else Sled.Difficulty.REALISTIC
				player.apply_difficulty()
				_show_start_message()
		KEY_X:
			# Swap left and right steering, at any time; the steering panel shows the state.
			Sled.swap_steering = not Sled.swap_steering
			hud.show_steering_swapped(Sled.swap_steering)
		KEY_G:
			replay.toggle_others()
		KEY_B:
			# Simulator <-> playback of the recorded rides (from the start screen).
			if playback:
				_exit_playback()
			elif not player.started:
				if replay.has_rides():
					_enter_playback()
				else:
					hud.show_message("No recorded rides on %s" % _track_name(), "T: switch track     Space: start     Esc: quit")
		KEY_T:
			# Switch track before the start: the track is built when the scene loads, so reload it.
			if not player.started and not playback:
				TRACK_SCRIPT.track_index = (TRACK_SCRIPT.track_index + 1) % TRACK_SCRIPT.track_paths(_cfg).size()
				get_tree().paused = false
				get_tree().reload_current_scene()
		KEY_P:
			if _run_over:
				return
			get_tree().paused = not get_tree().paused
			if get_tree().paused:
				hud.show_message("Paused", "P: resume     R: restart     Esc: quit \n V: change view")
			else:
				hud.hide_message()
		KEY_V:
			# The playback has its own camera (it follows the watched ride).
			if playback:
				return
			_first_person = not _first_person
			_player_camera().make_current()

## Playback: the player's sled is hidden and switched off (no physics, no input), so nothing of
## the simulator runs meanwhile; the replay drives the camera and the HUD.
func _enter_playback() -> void:
	playback = true
	get_tree().paused = false
	player.get_parent().visible = false
	player.process_mode = Node.PROCESS_MODE_DISABLED
	hud.hide_message()
	replay.start_playback(0)

## Back to the simulator with a fresh sled at the start (as after a restart).
func _exit_playback() -> void:
	playback = false
	_restart()

## Restarts the run at once: the track and scenery stay, the sled and the run state are reset.
func _restart() -> void:
	_run_id += 1
	get_tree().paused = false
	# A new sled (a fresh physics body, without contact data cached by the engine from the old
	# run) at the start; the track and the scenery stay, so this takes only milliseconds.
	var old: Node3D = player.get_parent()
	var parent := old.get_parent()
	var index := old.get_index()
	var xform := old.transform
	parent.remove_child(old)
	old.queue_free()
	var fresh: Node3D = PLAYER_SCENE.instantiate()
	fresh.name = "Player"
	fresh.transform = xform
	parent.add_child(fresh)
	parent.move_child(fresh, index)
	player = fresh.get_node("Sled")
	_attach_player()
	track_position = 0.0
	_prev_position = 0.0
	_stopped_for = 0.0
	_run_time = -1.0
	_run_over = false
	_finished = false
	_finish_time = 0.0
	replay.reset()
	replay.stop_watching()
	# The new sled's camera in the chosen view (the old sled's camera has gone).
	_player_camera().make_current()
