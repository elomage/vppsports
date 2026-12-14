class_name Scenery extends Node3D
## Cosmetic surroundings for the track: snowy terrain, a low-poly conifer forest and a ring of
## distant mountains (loosely modelled on the setting of the Cortina d'Ampezzo sliding centre:
## a slope covered with spruce and larch below the jagged peaks of the Dolomites).
##
## Everything is generated procedurally at start-up from the track centreline, so it works for
## any track file. Nothing here takes part in the physics. Trees and mountains are drawn with
## [MultiMeshInstance3D] / a single mesh, so the cost is a few draw calls.
## Settings are read from the [code][scenery][/code] section of config.cfg (all optional).

## Master switch.
@export var enabled := true
## Random seed, so that the same track always gets the same forest.
@export var seed_value := 2026
## Forest band: trees are placed between these distances from the track centreline [m].
@export var tree_min_distance := 7.0
@export var tree_max_distance := 140.0
## Mean spacing between trees [m]. Smaller values give a denser (and heavier) forest.
@export var tree_spacing := 7.0
## Terrain margin around the track [m] and grid cell size [m].
@export var terrain_margin := 220.0
@export var terrain_cell := 6.0
## Distance of the mountain ring from the track centre [m].
@export var mountain_distance := 2800.0

const SNOW := Color(0.93, 0.95, 0.98)
const SPRUCE_DARK := Color(0.10, 0.20, 0.14)
const SPRUCE_LIGHT := Color(0.16, 0.28, 0.18)
const LARCH := Color(0.50, 0.38, 0.24)   # larches are bare and brownish in winter
const TRUNK := Color(0.28, 0.20, 0.14)
const ROCK := Color(0.55, 0.53, 0.52)

var _samples := PackedVector3Array()   # centreline points, every few metres
var _grid := {}                        # spatial hash of _samples (XZ)
const GRID := 20.0
var _plane := Vector3.ZERO             # least-squares plane y = a*x + b*z + c of the track
var _rng := RandomNumberGenerator.new()


func set_config(config: ConfigFile) -> void:
	enabled = config.get_value("scenery", "enabled", enabled)
	seed_value = config.get_value("scenery", "seed", seed_value)
	tree_spacing = config.get_value("scenery", "tree_spacing", tree_spacing)
	tree_max_distance = config.get_value("scenery", "forest_width", tree_max_distance)


## Builds terrain, forest and mountains around the given centreline (in this node's space).
func build(centerline: Curve3D) -> void:
	if not enabled or centerline.point_count < 2:
		return
	_rng.seed = seed_value
	_sample_centerline(centerline)
	_fit_plane()
	_build_terrain()
	_build_forest()
	_build_mountains()


# ---------------------------------------------------------------------------------- centreline
func _sample_centerline(curve: Curve3D) -> void:
	var length := curve.get_baked_length()
	var d := 0.0
	while d <= length:
		var p := curve.sample_baked(d)
		_samples.append(p)
		var key := _key(p.x, p.z)
		if not _grid.has(key):
			_grid[key] = PackedInt32Array()
		_grid[key].append(_samples.size() - 1)
		d += 3.0


func _key(x: float, z: float) -> Vector2i:
	return Vector2i(floori(x / GRID), floori(z / GRID))


## Returns [distance to nearest centreline sample, lowest track height within 8 m, nearest height].
func _nearest(x: float, z: float, max_rings := 8) -> Vector3:
	var c := _key(x, z)
	var best := INF
	var best_y := 0.0
	var low_y := INF
	for r in range(max_rings + 1):
		for i in range(c.x - r, c.x + r + 1):
			for j in range(c.y - r, c.y + r + 1):
				if r > 0 and abs(i - c.x) != r and abs(j - c.y) != r:
					continue   # only the ring at distance r
				var cell = _grid.get(Vector2i(i, j))
				if cell == null:
					continue
				for idx in cell:
					var p := _samples[idx]
					var dd := Vector2(p.x - x, p.z - z).length()
					if dd < best:
						best = dd
						best_y = p.y
					if dd < 8.0:
						low_y = min(low_y, p.y)
		if best < r * GRID:
			break
	return Vector3(best, low_y, best_y)


func _fit_plane() -> void:
	# Least squares y = a*x + b*z + c over the centreline samples.
	var sxx := 0.0; var sxz := 0.0; var szz := 0.0; var sx := 0.0; var sz := 0.0
	var sxy := 0.0; var szy := 0.0; var sy := 0.0
	var n := float(_samples.size())
	for p in _samples:
		sxx += p.x * p.x; sxz += p.x * p.z; szz += p.z * p.z
		sx += p.x; sz += p.z; sy += p.y; sxy += p.x * p.y; szy += p.z * p.y
	var m := Basis(Vector3(sxx, sxz, sx), Vector3(sxz, szz, sz), Vector3(sx, sz, n))
	_plane = m.inverse() * Vector3(sxy, szy, sy)


## Ground height at (x, z): the trend plane of the track, pulled towards the track height
## near the track and kept below the track floor so that it never covers the ice.
func height_at(x: float, z: float) -> float:
	var base := _plane.x * x + _plane.y * z + _plane.z
	var near := _nearest(x, z)
	if near.x == INF:
		return base
	var w := exp(-near.x / 45.0)
	var h := lerpf(base, near.z - 1.0, w)
	if near.y != INF:
		h = min(h, near.y - 0.8)
	return h


# ------------------------------------------------------------------------------------- terrain
func _build_terrain() -> void:
	var lo := Vector2(INF, INF)
	var hi := Vector2(-INF, -INF)
	for p in _samples:
		lo = Vector2(min(lo.x, p.x), min(lo.y, p.z))
		hi = Vector2(max(hi.x, p.x), max(hi.y, p.z))
	lo -= Vector2.ONE * terrain_margin
	hi += Vector2.ONE * terrain_margin
	var nx := int((hi.x - lo.x) / terrain_cell) + 1
	var nz := int((hi.y - lo.y) / terrain_cell) + 1

	var heights := PackedFloat32Array()
	heights.resize(nx * nz)
	for j in nz:
		for i in nx:
			heights[j * nx + i] = height_at(lo.x + i * terrain_cell, lo.y + j * terrain_cell)

	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_TRIANGLES)
	for j in nz:
		for i in nx:
			st.set_uv(Vector2(i, j) * 0.25)
			st.add_vertex(Vector3(lo.x + i * terrain_cell, heights[j * nx + i], lo.y + j * terrain_cell))
	for j in nz - 1:
		for i in nx - 1:
			var a := j * nx + i
			st.add_index(a); st.add_index(a + 1); st.add_index(a + nx)
			st.add_index(a + 1); st.add_index(a + nx + 1); st.add_index(a + nx)
	st.generate_normals()

	var mat := StandardMaterial3D.new()
	mat.albedo_color = SNOW
	mat.roughness = 0.95
	var mi := MeshInstance3D.new()
	mi.name = "Terrain"
	mi.mesh = st.commit()
	mi.material_override = mat
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	add_child(mi)


# -------------------------------------------------------------------------------------- forest
## Low-poly conifer: a short trunk and stacked cones with snowy tips (vertex colours).
func _conifer_mesh(foliage: Color, tiers: int) -> ArrayMesh:
	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_TRIANGLES)
	_cone(st, 0.0, 2.0, 0.35, 0.25, 6, TRUNK, TRUNK)
	var y := 1.2
	var r := 2.6
	for t in tiers:
		var h := 4.2 - t * 0.6
		var tip := foliage.lerp(SNOW, 0.35 + 0.15 * t)
		_cone(st, y, y + h, r, 0.0, 8, foliage, tip)
		y += h * 0.55
		r *= 0.72
	st.generate_normals()
	return st.commit()


func _cone(st: SurfaceTool, y0: float, y1: float, r0: float, r1: float, sides: int,
		c0: Color, c1: Color) -> void:
	for k in sides:
		var a0 := TAU * k / sides
		var a1 := TAU * (k + 1) / sides
		var p0 := Vector3(cos(a0) * r0, y0, sin(a0) * r0)
		var p1 := Vector3(cos(a1) * r0, y0, sin(a1) * r0)
		var q0 := Vector3(cos(a0) * r1, y1, sin(a0) * r1)
		var q1 := Vector3(cos(a1) * r1, y1, sin(a1) * r1)
		st.set_color(c0); st.add_vertex(p0)
		st.set_color(c1); st.add_vertex(q0)
		st.set_color(c0); st.add_vertex(p1)
		if r1 > 0.0:
			st.set_color(c0); st.add_vertex(p1)
			st.set_color(c1); st.add_vertex(q0)
			st.set_color(c1); st.add_vertex(q1)


func _build_forest() -> void:
	var noise := FastNoiseLite.new()
	noise.seed = seed_value
	noise.frequency = 0.012   # clusters and clearings of some tens of metres

	var kinds := [
		_conifer_mesh(SPRUCE_DARK, 4),
		_conifer_mesh(SPRUCE_LIGHT, 4),
		_conifer_mesh(LARCH, 3),
	]
	var weights := [0.5, 0.3, 0.2]
	var transforms := [[], [], []]

	var lo := Vector2(INF, INF)
	var hi := Vector2(-INF, -INF)
	for p in _samples:
		lo = Vector2(min(lo.x, p.x), min(lo.y, p.z))
		hi = Vector2(max(hi.x, p.x), max(hi.y, p.z))
	lo -= Vector2.ONE * tree_max_distance
	hi += Vector2.ONE * tree_max_distance

	# Jittered grid: one candidate per cell, kept depending on distance and a noise mask.
	var x := lo.x
	while x < hi.x:
		var z := lo.y
		while z < hi.y:
			var px := x + _rng.randf() * tree_spacing
			var pz := z + _rng.randf() * tree_spacing
			z += tree_spacing
			var near := _nearest(px, pz, 8)
			if near.x < tree_min_distance or near.x > tree_max_distance:
				continue
			var density := clampf(0.55 + noise.get_noise_2d(px, pz), 0.0, 1.0)
			density *= 1.0 - smoothstep(0.7 * tree_max_distance, tree_max_distance, near.x)
			if _rng.randf() > density:
				continue
			var r := _rng.randf()
			var kind := 0 if r < weights[0] else (1 if r < weights[0] + weights[1] else 2)
			var s := _rng.randf_range(0.7, 1.5)
			var basis := Basis(Vector3.UP, _rng.randf() * TAU).scaled(Vector3(s, s * _rng.randf_range(0.9, 1.2), s))
			transforms[kind].append(Transform3D(basis, Vector3(px, height_at(px, pz) - 0.3, pz)))
		x += tree_spacing

	var mat := StandardMaterial3D.new()
	mat.vertex_color_use_as_albedo = true
	mat.roughness = 1.0
	for k in kinds.size():
		var mm := MultiMesh.new()
		mm.transform_format = MultiMesh.TRANSFORM_3D
		mm.mesh = kinds[k]
		mm.instance_count = transforms[k].size()
		for i in transforms[k].size():
			mm.set_instance_transform(i, transforms[k][i])
		var mmi := MultiMeshInstance3D.new()
		mmi.name = "Trees%d" % k
		mmi.multimesh = mm
		mmi.material_override = mat
		add_child(mmi)


# ----------------------------------------------------------------------------------- mountains
## A ring of jagged, partly snow-covered peaks far away (Dolomite-like skyline).
func _build_mountains() -> void:
	var centre := Vector3.ZERO
	for p in _samples:
		centre += p
	centre /= _samples.size()
	var base_y := centre.y - 150.0

	var noise := FastNoiseLite.new()
	noise.seed = seed_value + 1
	noise.noise_type = FastNoiseLite.TYPE_CELLULAR   # sharp, tower-like crests
	noise.frequency = 6.0
	var swell := FastNoiseLite.new()
	swell.seed = seed_value + 2
	swell.frequency = 1.2

	var segments := 720
	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_TRIANGLES)
	var prev_top := Vector3.ZERO
	var prev_bot := Vector3.ZERO
	var prev_h := 0.0
	for k in segments + 1:
		var a := TAU * k / segments
		var dir := Vector3(cos(a), 0.0, sin(a))
		var u := float(k) / segments
		var peaks := absf(noise.get_noise_1d(u * 8.0))
		var h := 500.0 + 900.0 * clampf(0.5 + swell.get_noise_1d(u * 8.0), 0.0, 1.0) + 500.0 * peaks
		var r := mountain_distance * (1.0 + 0.25 * swell.get_noise_1d(u * 8.0 + 40.0))
		var top := centre + dir * r
		top.y = base_y + h
		var bot := centre + dir * (r - 600.0)
		bot.y = base_y
		if k > 0:
			var snow_top := SNOW if prev_h > 1100.0 else ROCK.lerp(SNOW, 0.4)
			var snow_now := SNOW if h > 1100.0 else ROCK.lerp(SNOW, 0.4)
			st.set_color(ROCK.darkened(0.2)); st.add_vertex(prev_bot)
			st.set_color(snow_top); st.add_vertex(prev_top)
			st.set_color(snow_now); st.add_vertex(top)
			st.set_color(ROCK.darkened(0.2)); st.add_vertex(prev_bot)
			st.set_color(snow_now); st.add_vertex(top)
			st.set_color(ROCK.darkened(0.2)); st.add_vertex(bot)
		prev_top = top; prev_bot = bot; prev_h = h
	st.generate_normals()

	var mat := StandardMaterial3D.new()
	mat.vertex_color_use_as_albedo = true
	mat.roughness = 1.0
	mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	var mi := MeshInstance3D.new()
	mi.name = "Mountains"
	mi.mesh = st.commit()
	mi.material_override = mat
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	add_child(mi)
