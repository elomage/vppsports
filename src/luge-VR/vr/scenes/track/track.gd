extends Node3D

@onready var track_data = $TrackData
@onready var centerline = $Centerline
@onready var track = $StaticBody3D
@onready var mesh_instance = $StaticBody3D/MeshInstance3D
@onready var collision_shape = $StaticBody3D/CollisionShape3D
@onready var surroundings = $Surroundings
@onready var path = $Centerline/PathFollow3D

# Updates child node parameters.
func _set_config(config: ConfigFile):
	track.physics_material_override.friction = config.get_value("track", "friction", track.physics_material_override.friction)
	centerline.curve.bake_interval = config.get_value("track", "bake_interval", centerline.curve.bake_interval)
	track_data.cross_section_points = config.get_value("track", "cross_section_points", track_data.cross_section_points)
	track_data.wall_lead = config.get_value("track", "wall_lead", track_data.wall_lead)
	track_data.outrun_length = config.get_value("track", "outrun_length", track_data.outrun_length)
	track_data.outrun_rise = config.get_value("track", "outrun_rise", track_data.outrun_rise)
	track_data.start_line = config.get_value("track", "start_line", track_data.start_line)

## Index of the track chosen in the game ([track] tracks in config.cfg); -1 = segments_path.
## Static, so that it survives the scene reload that switches the track (T key, see main.gd).
static var track_index := -1

## Data files of the tracks that can be chosen ([track] tracks, else only segments_path).
static func track_paths(cfg: ConfigFile) -> Array:
	var default_path: String = cfg.get_value("track", "segments_path")
	var paths: Array = cfg.get_value("track", "tracks", [default_path])
	if not paths.has(default_path):
		paths.push_front(default_path)
	return paths

## Data file of the current track.
static func segments_path(cfg: ConfigFile) -> String:
	var paths := track_paths(cfg)
	if track_index < 0:
		track_index = paths.find(cfg.get_value("track", "segments_path"))
	return paths[track_index % paths.size()]

## Display name of the current track, from its file name (track_sigulda.json -> Sigulda).
static func track_name(cfg: ConfigFile) -> String:
	return segments_path(cfg).get_file().get_basename().trim_prefix("track_").capitalize()

func _ready() -> void:
	# The curve and multimesh are sub-resources of track.tscn, which Godot caches and shares
	# between scene instances. Work on fresh copies, otherwise a restart (scene reload) appends
	# a second track to the curve of the previous run.
	centerline.curve = centerline.curve.duplicate()
	centerline.curve.clear_points()
	surroundings.multimesh = surroundings.multimesh.duplicate()
	
	var cfg = FileUtils.load_config("res://config.cfg")
	_set_config(cfg)
	
	# NOTE: Expects already sorted data.
	var data_path := segments_path(cfg)
	var data = FileUtils.parse_json(data_path)
	# Recorded rides on this track, if there are any locally: data/track_X.json -> recordings/X.json
	# (format: recordings/README.md).
	track_data.recordings_path = "res://recordings/" + data_path.get_file().trim_prefix("track_")
	
	track_data.fill(data)
	centerline.create_centerline(track_data)
	
	if centerline.curve.point_count > 0:
		mesh_instance.create_mesh(centerline.curve, track_data)
		collision_shape.shape = mesh_instance.mesh.create_trimesh_shape()
		
		var shader = Shader.new()
		shader.code = """
		shader_type spatial;
		uniform vec4 ice_color : source_color = vec4(0.815, 0.906, 0.973, 1.0);
		uniform vec4 line_color : source_color = vec4(0.25, 0.48, 0.78, 1.0);
		uniform float track_length = 1000.0;
		uniform float spacing_m = 2.0;
		uniform float line_width_m = 0.10;

		void fragment() {
			float dist_m = UV.y * track_length;
			float stripe = step(mod(dist_m, spacing_m), line_width_m);
			// Draw vertical lines only on the left/right side walls (UV.x near 0 or 1)
			float on_wall = step(UV.x, 0.36) + step(0.64, UV.x);
			float mask = clamp(on_wall, 0.0, 1.0) * stripe;
			ALBEDO = mix(ice_color.rgb, line_color.rgb, mask);
			ROUGHNESS = 0.4;
		}
		"""
		
		var material = ShaderMaterial.new()
		material.shader = shader
		material.set_shader_parameter("track_length", track_data.built_length)
		
		# Start line (where the run time starts): red. Finish line: black and white chequered.
		var scale: float = track_data.finish_offset / track_data.nominal_length
		_add_line((track_data.start_line - track_data.start_at) * scale, 0.3, 1, Color(0.85, 0.05, 0.05), Color(0.85, 0.05, 0.05))
		# The finish band ends at the finish line, so it lies wholly on the straight before the run-out.
		_add_line(track_data.finish_offset - 0.35, 0.6, 2, Color(0.05, 0.05, 0.05), Color(0.95, 0.95, 0.95))
		mesh_instance.set_surface_override_material(0, material)
		
		# Cosmetic scenery: snowy terrain, forest and distant mountains.
		var scenery := Scenery.new()
		scenery.name = "Scenery"
		add_child(scenery)
		scenery.set_config(cfg)
		scenery.build(centerline.curve)
		
		# Add surrounding objects along the track.
		surroundings.multimesh.instance_count = centerline.curve.point_count
		for i in range(surroundings.multimesh.instance_count):
			path.progress_ratio = float(i) / surroundings.multimesh.instance_count
			surroundings.multimesh.set_instance_transform(i, path.global_transform)

## Draws a line across the track at a centreline offset [m]: a band of the given width following
## the track's cross-section, 2 cm above the ice, in rows of squares of two alternating colours.
func _add_line(offset: float, band: float, rows: int, col_a: Color, col_b: Color) -> void:
	var c: Curve3D = centerline.curve
	var n: int = track_data.cross_section_points
	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_TRIANGLES)
	var sections := []
	for r in range(rows + 1):
		var o: float = offset - band * 0.5 + band * r / float(rows)
		var p: Vector3 = c.sample_baked(o)
		var fwd: Vector3 = (c.sample_baked(o) - c.sample_baked(o - 1.0)).normalized()
		var up: Vector3 = (Vector3.UP - fwd * Vector3.UP.dot(fwd)).normalized()
		var right: Vector3 = fwd.cross(Vector3.UP).normalized()
		var T := Transform3D(Basis(right, up, fwd), p)
		var axis: Vector3 = T * Vector3(0.0, 0.6, 0.0)
		var pts = track_data.get_cross_section_points(track_data.start_at + o)
		var sec := []
		for j in range(n):
			var q: Vector3 = T * pts[j]
			sec.append(q + (axis - q).normalized() * 0.02)
		sections.append(sec)
	for r in range(rows):
		for j in range(n - 1):
			var col: Color = col_a if (r + j / 2) % 2 == 0 else col_b
			st.set_color(col)
			for q in [sections[r][j], sections[r + 1][j], sections[r][j + 1], sections[r][j + 1], sections[r + 1][j], sections[r + 1][j + 1]]:
				st.add_vertex(q)
	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.vertex_color_use_as_albedo = true
	mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	var mi := MeshInstance3D.new()
	mi.mesh = st.commit()
	mi.material_override = mat
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	centerline.add_child(mi)
