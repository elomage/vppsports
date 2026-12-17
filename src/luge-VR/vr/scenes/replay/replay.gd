extends Node3D
## Replay of recorded rides (IMU + GNSS) as transparent "ghost" sleds on the track.
##
## The recordings (recordings/<track>.json for data/track_<track>.json, format in recordings/README.md;
## local, not committed)
## give, every 0.1 s, the time from the start, the track
## position (distance from the start line), the speed and the roll angle of the sled. The roll angle
## places the ghost across the track: on a banked wall the sled lies flat on the ice, so its roll
## equals the inclination of the wall where it rides. The ghost is put at that point of the
## track's cross-section (the floor below FLOOR_ROLL degrees, the circular arc of the wall up to
## 90 degrees, then up the vertical part), turned by the same angle. Pitch and the exact line on
## the floor are not recorded, and the simulated track is itself an estimate, so the ghost shows
## where and how high on the walls the rides went, not the exact path.
##
## Two modes (switched with V in main.gd):
## - simulator: the ghosts start when the player's sled crosses the start line and run alongside
##   it (no text on the screen);
## - playback: the player's sled is switched off; the camera follows one recorded ride from 2 s
##   before its start, and the HUD shows its speed, roll angle and track position.
## In both, G shows or hides the other recorded rides (the watched one always stays visible).

## Below this roll angle the sled is taken to be on the floor of the track [deg].
const FLOOR_ROLL := 8.0
## Sled half width: how far the sled's centre stays from the wall where the arc begins [m].
const SLED_HALF_WIDTH := 0.25
## Height of the sled's origin above the ice [m] (as the player's sled at the start).
const RIDE_HEIGHT := 0.23
const COLORS := [Color(1.0, 0.45, 0.1, 0.45), Color(0.2, 0.75, 1.0, 0.45), Color(0.75, 0.3, 1.0, 0.45)]
const SLED_SCENE := preload("res://scenes/player/sled.glb")

var centerline: Path3D
var track_data: TrackData
var hud: Node
## Recorded rides: {name, t, Sx, v, roll, finish_time} (arrays of floats).
var rides: Array = []
var ghosts: Array[Node3D] = []
var materials: Array[StandardMaterial3D] = []
var labels: Array[Label3D] = []
## Whether the recorded rides other than the watched one are shown (G).
var show_others := true
## Index of the watched ride, -1 = not watching.
var watching := -1
var _watch_time := 0.0
var _camera: Camera3D
var _info: Label
var _race_time := -1.0

func setup(p_centerline: Path3D, p_track_data: TrackData, p_hud: Node) -> void:
	centerline = p_centerline
	track_data = p_track_data
	hud = p_hud
	process_mode = Node.PROCESS_MODE_PAUSABLE
	if track_data.recordings_path == "" or not FileAccess.file_exists(track_data.recordings_path):
		return
	var data = FileUtils.parse_json(track_data.recordings_path)
	if data == null:
		return
	rides = data["rides"]
	for i in rides.size():
		var material := StandardMaterial3D.new()
		material.albedo_color = COLORS[i % COLORS.size()]
		material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
		material.cull_mode = BaseMaterial3D.CULL_DISABLED
		materials.append(material)
		var ghost := _sled_model(material)
		add_child(ghost)
		ghosts.append(ghost)
		var label := Label3D.new()
		label.text = rides[i]["name"]
		label.billboard = BaseMaterial3D.BILLBOARD_ENABLED
		label.no_depth_test = true
		label.font_size = 40
		label.pixel_size = 0.004
		label.modulate = Color(COLORS[i % COLORS.size()], 1.0)
		label.outline_size = 8
		add_child(label)
		labels.append(label)
	_camera = Camera3D.new()
	_camera.fov = 70.0
	add_child(_camera)
	var layer := CanvasLayer.new()
	add_child(layer)
	_info = Label.new()
	_info.position = Vector2(16, 12)
	_info.add_theme_font_size_override("font_size", 22)
	_info.add_theme_color_override("font_outline_color", Color.BLACK)
	_info.add_theme_constant_override("outline_size", 6)
	layer.add_child(_info)
	_place_all(0.0)

func has_rides() -> bool:
	return not rides.is_empty()

## The sled and athlete model of the player's sled, as meshes only: sled.glb also holds the
## player's RigidBody3D and collision shapes, which must not fall or collide in a replay.
func _sled_model(material: Material) -> Node3D:
	var source: Node3D = SLED_SCENE.instantiate()
	var model := Node3D.new()
	for mesh in source.find_children("*", "MeshInstance3D", true, false):
		var copy := MeshInstance3D.new()
		copy.mesh = mesh.mesh
		copy.transform = _transform_in(source, mesh)
		copy.material_override = material
		copy.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		model.add_child(copy)
	source.free()
	return model

## Transform of a node relative to an ancestor (the scene is not in the tree yet).
func _transform_in(ancestor: Node3D, node: Node3D) -> Transform3D:
	var t := Transform3D.IDENTITY
	var n: Node = node
	while n != ancestor and n is Node3D:
		t = n.transform * t
		n = n.get_parent()
	return t

## Time of the player's run (main.gd: -1 before the start, from 0 at the start line).
func set_race_time(t: float) -> void:
	_race_time = t

func reset() -> void:
	_race_time = -1.0
	_watch_time = -2.0

func toggle_others() -> void:
	show_others = not show_others

## Playback: follow ride index from 2 s before its start.
func start_playback(index: int) -> void:
	if rides.is_empty():
		return
	watching = posmod(index, rides.size())
	_watch_time = -2.0
	_camera.global_position = Vector3.ZERO
	_camera.make_current()

func next_ride() -> void:
	start_playback(watching + 1)

## Plays the watched ride again from the start.
func restart_playback() -> void:
	if watching >= 0:
		start_playback(watching)

## Back to the simulator: the given camera (the player's) becomes current.
func stop_watching(player_camera: Camera3D) -> void:
	watching = -1
	if is_instance_valid(player_camera):
		player_camera.make_current()

func _process(delta: float) -> void:
	if rides.is_empty():
		return
	if watching >= 0:
		_watch_time += delta
		_place_all(_watch_time)
		var r = rides[watching]
		var k := _sample_index(r["t"], _watch_time)
		var v: float = _lerp_at(r, "v", k)
		var roll: float = _lerp_at(r, "roll", k)
		var sx: float = _lerp_at(r, "Sx", k)
		hud._on_speed_signal(int(v))
		hud._on_rotation_signal(roll)
		hud._on_distance_signal(int(sx))
		_follow(ghosts[watching], delta)
		_info.text = ("PLAYBACK  %s  (%d/%d)   %.1f s   %s\n" % [
			r["name"], watching + 1, rides.size(), max(_watch_time, 0.0),
			("finish %.2f s" % r["finish_time"]) if r.get("finish_time") != null else ""]
			+ "N: next ride     Space/R: from the start     G: ghosts %s     V: back to the simulator"
			% ("off" if show_others else "on"))
	else:
		var t := _race_time if _race_time >= 0.0 else 0.0
		_place_all(t)
		# Nothing on the screen in the simulator (the keys are on the start screen).
		_info.text = ""
	for i in ghosts.size():
		var shown := show_others or i == watching
		ghosts[i].visible = shown
		labels[i].visible = shown and (watching < 0 or i == watching)
		# In playback the watched ride is nearly opaque and the others faint.
		materials[i].albedo_color.a = 0.45 if watching < 0 else (0.9 if i == watching else 0.2)

## Index i with t[i] <= time < t[i + 1] (clamped), plus the fraction, as i + f.
func _sample_index(t: Array, time: float) -> float:
	if time <= t[0]:
		return 0.0
	var lo := 0
	var hi := t.size() - 1
	if time >= t[hi]:
		return float(hi)
	while hi - lo > 1:
		var mid := (lo + hi) / 2
		if t[mid] <= time:
			lo = mid
		else:
			hi = mid
	return lo + (time - t[lo]) / max(t[hi] - t[lo], 1e-6)

func _lerp_at(r: Dictionary, key: String, k: float) -> float:
	var a: Array = r[key]
	var i := int(k)
	if i >= a.size() - 1:
		return a[a.size() - 1]
	return lerp(float(a[i]), float(a[i + 1]), k - i)

func _place_all(time: float) -> void:
	for i in rides.size():
		var r = rides[i]
		var k := _sample_index(r["t"], time)
		_place(ghosts[i], labels[i], _lerp_at(r, "Sx", k), _lerp_at(r, "roll", k))

## Puts a ghost at track position sx, on the part of the cross-section that is inclined by roll.
func _place(ghost: Node3D, label: Label3D, sx: float, roll: float) -> void:
	var curve := centerline.curve
	var scale: float = track_data.finish_offset / track_data.nominal_length
	var o: float = clamp((sx - track_data.start_at) * scale, 0.0, curve.get_baked_length() - 0.6)
	var p := centerline.to_global(curve.sample_baked(o))
	var p2 := centerline.to_global(curve.sample_baked(o + 0.5))
	var forward := (p2 - p).normalized()
	var right := forward.cross(Vector3.UP).normalized()
	var up := right.cross(forward).normalized()
	# Cross-section of the wall on the side the sled leans away from (roll > 0: right wall).
	var side := 1 if roll > 0.0 else -1
	var phi: float = abs(roll)
	var h: float = track_data.wall_height(sx, side)
	var hw: float = track_data.width * 0.5
	var rc: float = clamp(0.55 * h, 0.2, 1.25)
	var rl: float = min(0.2, 0.15 * h)
	var y_lip: float = max(rc, h - rl)
	var lx: float
	var ly: float
	if phi < FLOOR_ROLL:
		lx = (hw - SLED_HALF_WIDTH) * phi / FLOOR_ROLL
		ly = 0.0
	elif phi <= 90.0:
		var a := deg_to_rad(phi)
		lx = hw - SLED_HALF_WIDTH + rc * sin(a)
		ly = rc * (1.0 - cos(a))
	else:
		lx = hw - SLED_HALF_WIDTH + rc
		ly = lerp(rc, y_lip, clamp((phi - 90.0) / 45.0, 0.0, 1.0))
	var a_roll := deg_to_rad(clamp(roll, -135.0, 135.0))
	# Lean left (roll > 0) turns the sled's up vector towards the left (-right).
	var n := (up * cos(a_roll) - right * sin(a_roll)).normalized()
	var pos := p + right * (side * lx) + up * ly + n * RIDE_HEIGHT
	# The sled model's heading is its -x axis (see sled.gd).
	var x_axis := -forward
	var z_axis := x_axis.cross(n).normalized()
	ghost.global_transform = Transform3D(Basis(x_axis, n, z_axis), pos)
	label.global_position = pos + n * 0.9

## Chase camera behind and above the watched ghost.
func _follow(ghost: Node3D, delta: float) -> void:
	var fwd := -ghost.global_transform.basis.x
	var flat := Vector3(fwd.x, 0.0, fwd.z).normalized()
	var target := ghost.global_position - flat * 3.0 + Vector3.UP * 1.4
	var w: float = clamp(delta * 15.0, 0.0, 1.0)
	_camera.global_position = _camera.global_position.lerp(target, w) if _camera.global_position.length() > 0.01 else target
	_camera.look_at(ghost.global_position + flat * 2.0 + Vector3.UP * 0.3, Vector3.UP)
