extends Node
## Main scene: connects the sled to the HUD and handles the global keys.
##
## Keys: Esc quits, R restarts the run, P pauses/resumes.
## When the sled leaves the track it falls for a moment, then the game pauses with a message.

@onready var hud = $Control
@onready var player = $World/Player/Sled

## How long the sled keeps falling after it is detected off the track, before the pause [s].
const FALL_TIME := 1.0

func _ready():
	# Keep handling keys while the game is paused.
	process_mode = Node.PROCESS_MODE_ALWAYS
	player.speed_signal.connect(hud._on_speed_signal)
	player.angle_signal.connect(hud._on_rotation_signal)
	player.distance_signal.connect(hud._on_distance_signal)
	player.steering_signal.connect(hud._on_steering_signal)
	player.off_track_signal.connect(_on_off_track)

func _on_off_track():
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
			if player.off_track:
				return
			get_tree().paused = not get_tree().paused
			if get_tree().paused:
				hud.show_message("Paused", "P: resume     R: restart     Esc: quit")
			else:
				hud.hide_message()
