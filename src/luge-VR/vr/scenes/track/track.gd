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
	var data = FileUtils.parse_json(cfg.get_value("track", "segments_path"))
	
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
		material.set_shader_parameter("track_length", track_data.length)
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
