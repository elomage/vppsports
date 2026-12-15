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

# Title of the steering panel: tells whether left and right are swapped (X key).
func show_steering_swapped(swapped: bool) -> void:
	$Steering/Label.text = "Steering swapped" if swapped else "Steering"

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

# G meter (top right): load felt by the athlete, with a bar from 0 to G_MAX and the peak of the run.
const G_MAX := 6.0
var _g_value: Label = null
var _g_peak: Label = null
var _g_bar: ProgressBar = null
var _g_fill: StyleBoxFlat = null

func _build_g_meter() -> void:
	var panel := PanelContainer.new()
	var bg := StyleBoxFlat.new()
	bg.bg_color = Color(0.008, 0.008, 0.008, 0.59)
	bg.set_corner_radius_all(10)
	bg.content_margin_left = 16; bg.content_margin_right = 16
	bg.content_margin_top = 10; bg.content_margin_bottom = 12
	panel.add_theme_stylebox_override("panel", bg)
	panel.set_anchors_and_offsets_preset(Control.PRESET_TOP_RIGHT)
	panel.grow_horizontal = Control.GROW_DIRECTION_BEGIN
	panel.position += Vector2(-20, 20)
	panel.custom_minimum_size = Vector2(190, 0)
	var box := VBoxContainer.new()
	panel.add_child(box)
	var title := _g_label("LOAD", 16)
	box.add_child(title)
	_g_value = _g_label("1.0 g", 40)
	box.add_child(_g_value)
	_g_bar = ProgressBar.new()
	_g_bar.min_value = 0.0
	_g_bar.max_value = G_MAX
	_g_bar.show_percentage = false
	_g_bar.custom_minimum_size = Vector2(0, 12)
	var back := StyleBoxFlat.new()
	back.bg_color = Color(1, 1, 1, 0.15)
	back.set_corner_radius_all(4)
	_g_fill = StyleBoxFlat.new()
	_g_fill.set_corner_radius_all(4)
	_g_bar.add_theme_stylebox_override("background", back)
	_g_bar.add_theme_stylebox_override("fill", _g_fill)
	box.add_child(_g_bar)
	_g_peak = _g_label("max 1.0 g", 16)
	box.add_child(_g_peak)
	add_child(panel)

func _g_label(text: String, size: int) -> Label:
	var l := Label.new()
	l.text = text
	l.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	l.add_theme_font_size_override("font_size", size)
	l.add_theme_color_override("font_color", Color.WHITE)
	return l

func _on_g_signal(load_g: float, peak_g: float) -> void:
	if _g_value == null:
		_build_g_meter()
	_g_value.text = "%.1f g" % load_g
	_g_peak.text = "max %.1f g" % peak_g
	_g_bar.value = min(load_g, G_MAX)
	# Green up to 3 g, amber up to 4.5 g, red above.
	_g_fill.bg_color = Color(0.30, 0.75, 0.40) if load_g < 3.0 else (Color(0.95, 0.70, 0.20) if load_g < 4.5 else Color(0.90, 0.25, 0.20))
