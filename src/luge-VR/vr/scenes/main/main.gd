extends Node
## Main scene: connects the sled to the HUD, tracks the run and handles the global keys.
##
## The HUD shows the position along the track (distance from the start line, measured on the
## track centreline), not the distance travelled by the sled, so sliding sideways or backwards
## does not add to it. The run ends with a message and a pause when the sled
## - passes the finish line (with the time from the start line),
## - stops or rolls backwards for STOP_TIME seconds, or
## - leaves the track (it falls for FALL_TIME seconds first).
## Keys: Esc quits, R restarts the run, P pauses/resumes.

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
var _run_time := -1.0   # time since the start line [s], -1 before it
var _run_over := false

func _ready():
	# Keep handling keys while the game is paused.
	process_mode = Node.PROCESS_MODE_ALWAYS
	player.speed_signal.connect(hud._on_speed_signal)
	player.angle_signal.connect(hud._on_rotation_signal)
	player.steering_signal.connect(hud._on_steering_signal)
	player.off_track_signal.connect(_on_off_track)
	player.centerline = centerline

func _physics_process(delta: float) -> void:
	if get_tree().paused or _run_over or centerline.curve.point_count < 2:
		return
	var curve := centerline.curve
	var baked := curve.get_baked_length()
	var offset := curve.get_closest_offset(centerline.to_local(player.global_position))
	# Scale the built centreline to the nominal track length from the data file: the centreline
	# is built in steps and comes out about 2 % shorter, so the finish is at the data's length.
	track_position = track_data.start_at + offset * track_data.nominal_length / baked
	hud._on_distance_signal(int(track_position))

	if _run_time >= 0.0:
		_run_time += delta
	elif track_position >= 0.0:
		_run_time = 0.0

	if offset >= baked - 0.5:
		_end_run("Finish!", "Time %.2f s     R: restart     Esc: quit" % _run_time)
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
	await get_tree().create_timer(FALL_TIME).timeout
	hud.show_message("Oops! The sled left the track.", "R: restart     Esc: quit")
	get_tree().paused = true

func _unhandled_input(event: InputEvent) -> void:
	if not (event is InputEventKey and event.pressed and not event.echo):
		return
	match event.keycode:
		KEY_ESCAPE:
			get_tree().quit()
		KEY_R:
			get_tree().paused = false
			get_tree().reload_current_scene()
		KEY_P:
			if _run_over:
				return
			get_tree().paused = not get_tree().paused
			if get_tree().paused:
				hud.show_message("Paused", "P: resume     R: restart     Esc: quit")
			else:
				hud.hide_message()
