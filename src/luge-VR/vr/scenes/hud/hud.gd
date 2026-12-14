extends CanvasLayer

# To rotate the round measure scale arrow.
const START_ANGLE = deg_to_rad(-130)
const END_ANGLE = deg_to_rad(130)

@onready var speed = $Speed
@onready var speed_num = $Speed/Speed
@onready var speed_mark = $Speed/Line
func _on_speed_signal(value):
	speed_num.text = str(value)
	
	var value_range = speed.max_value - speed.min_value
	var t = clampf(
		float(value - speed.min_value) / value_range,
		0.0, 1.0
	)
	speed_mark.rotation = lerp(START_ANGLE, END_ANGLE, t)

@onready var angle = $Rotation
@onready var rotation_num = $Rotation/Angle
@onready var rotation_mark = $Rotation/Line
func _on_rotation_signal(value):
	rotation_num.text = str(roundf(value))
	
	var value_range = angle.max_value - angle.min_value
	var t = clampf(
		float(value - angle.min_value) / value_range,
		0.0, 1.0
	)
	rotation_mark.rotation = lerp(START_ANGLE, END_ANGLE, t)

@onready var distance_num = $Speed/Distance/Distance
func _on_distance_signal(dist):
	distance_num.text = str(dist)

@onready var steer_right = $Steering/RightBar
@onready var steer_left = $Steering/LeftBar
func _on_steering_signal(value):
	steer_left.value = 0.0
	steer_right.value = 0.0
	
	if value < 0.0:
		steer_left.value = abs(value)  
	else:
		steer_right.value = abs(value)

# Centred message (off the track, paused) with a smaller hint line below.
var _message: Label = null
var _hint: Label = null
func show_message(text: String, hint: String = "") -> void:
	if _message == null:
		_message = _make_label(56, -40.0)
		_hint = _make_label(26, 30.0)
	_message.text = text
	_hint.text = hint
	_message.show()
	_hint.show()

func hide_message() -> void:
	if _message != null:
		_message.hide()
		_hint.hide()

func _make_label(font_size: int, offset_y: float) -> Label:
	var label := Label.new()
	label.set_anchors_and_offsets_preset(Control.PRESET_CENTER)
	label.grow_horizontal = Control.GROW_DIRECTION_BOTH
	label.grow_vertical = Control.GROW_DIRECTION_BOTH
	label.position.y += offset_y
	label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	label.add_theme_font_size_override("font_size", font_size)
	label.add_theme_color_override("font_color", Color.WHITE)
	label.add_theme_color_override("font_outline_color", Color(0, 0, 0, 0.8))
	label.add_theme_constant_override("outline_size", 8)
	add_child(label)
	return label
