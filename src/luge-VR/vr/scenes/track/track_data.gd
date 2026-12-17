class_name TrackData extends Node
## A data structure for storing track generation parameters.
##
## A data structure that stores and processes track generation parameters. 
## Expects parameters to be passed as a [Dictionary] containing following key-value pairs:
## [br][br]
##  • [b]length[/b] — track length starting from the start line.[br]
##  • [b]width[/b] — track width.[br]
##  • [b]default_height[/b] — base height of side walls.[br]
##  • [b]segments[/b]:[br]
##  ----• [b]slopes[/b]:[br]
##  --------• [b]Sx_entrance[/b] — distance from the start line.[br]
##  --------• [b]length[/b] — slope segment length.[br]
##  --------• [b]slope[/b] — slope percentage.[br]
##  ----• [b]curves[/b]:[br]
##  --------• [b]Sx_entrance[/b] — distance from the start line.[br]
##  --------• [b]length[/b] — curve segment length.[br]
##  --------• [b]radius[/b] — minimum curvature radius.[br]
##  --------• [b]turn[/b] — 1 for left, -1 for right.[br]
##  --------• [b]angle[/b] — angle of the curve (degrees).[br]
##  ---• [b]heights[/b]:[br]
##  --------• [b]Sx_entrance[/b] — position of the height point (distance from the start line).[br]
##  --------• [b]height[/b] — height value.[br]
##

## All types of track segments.
enum SegmentTypes {STRAIGHT, CURVE}
## All turn directions of track segments.
enum Directions {FORWARD, LEFT, RIGHT=-1}

## A data structure for storing track segments.
##
## A data structure that represents a segment of a track. 
class Segment:
	## Type of the segment.
	var type: SegmentTypes = SegmentTypes.STRAIGHT
	## Start of the segment (distance from the start line of the track).
	var Sx_start: float = 0.0
	## End of the segment (distance from the start line of the track).
	var Sx_end: float = 0.0
	## Length of the segment.
	var length: float = 0.0
	## Minimum radius of a curvature, if the segment is a curve.
	var R_min: float = 0.0
	## Turn direction of the segment. Matters, if the segment is a curve.
	var turn: Directions = Directions.FORWARD
	## Deflection angle (radians).
	var angle: float = 0.0
	## Highest wall height in the data within the segment (computed on first use; -1 = not yet).
	var h_max: float = -1.0

## Point count for the cross section of the track. 
## The more points, the smoother are the side walls of the track.
@export var cross_section_points: int = 32

## Total length of the construction. Includes length before the start line.
var length: float = 0.0
## Length from the data file (start of the model to the finish line), before the
## centreline is built; [member length] is later replaced by the built centreline length.
var nominal_length: float = 0.0
## Length of the built centreline from its first point to the finish line [m] (set by the centreline).
var finish_offset: float = 0.0
## Length of the whole built centreline, including the run-out [m] (set by the mesh).
var built_length: float = 0.0
## Run-out after the finish line: length [m] and rise per metre (uphill).
var outrun_length: float = 150.0
var outrun_rise: float = 0.12
## Data file of the recorded rides on this track (set by track.gd; it need not exist).
var recordings_path: String = ""
## Track position of the start line, where the run time starts [m] (the sled starts at about 0).
var start_line: float = 2.0
## Width of the track.
var width: float  = 0.0
## Base height of side walls in meters.
var default_height: float = 0.0
## Position of the starting point of the construction (distance from the start line).[br]
## The construction may start before the start line.
var start_at: float = 0.0
## Radius of track fillets in meters.
var R_fillet: float = 0.15
## Length of safety barrier for curved walls in meters.
var length_barrier: float = 0.5
## Radius of safety barrier's for curved walls circular arc in meters.
var R_barrier: float = 1
## Slope along the track.
var slope: Curve = Curve.new()
## Side wall height along the track.[br]
## [b]Note:[/b] Height only changes for the outer wall of the curved track segment.
var height: Curve = Curve.new()
## Curvature along the track (without direction).
var curvature: Curve = Curve.new()
## Segments of the track.
var segments: Array[Segment] = []

## Normalizes position to value in range from 0 to 1.
## Necessary to get correct [member curvature], [member height] and [member slope] values.
func normalize(at: float) -> float:
	return (at - start_at) / length

# Fills segment array with provided and processed data of track segments.
func _create_segments(data: Dictionary):
	var curves = data["curves"]
	var Sx = start_at
	
	for c in curves:
		var Sx_curr = c.Sx_entrance
		if Sx != Sx_curr:
			var seg_straight = Segment.new()
			seg_straight.type = SegmentTypes.STRAIGHT
			seg_straight.Sx_start = Sx
			seg_straight.Sx_end = Sx_curr
			seg_straight.length = abs(Sx - Sx_curr)
			segments.append(seg_straight)
		
		Sx = c.Sx_entrance
		var seg = Segment.new()
		seg.type = SegmentTypes.CURVE
		seg.Sx_start = Sx
		seg.Sx_end = Sx + c.length
		seg.length = c.length
		seg.R_min = c.radius
		seg.turn = c.turn
		seg.angle = deg_to_rad(c.angle)
		
		segments.push_back(seg)
		Sx = seg.Sx_end

# Fills height curve with provided height points.
func _create_height(heights: Array):
	var h_values = heights.map(func(x): return x["height"])
	
	height.bake_resolution = 1000
	height.max_value = h_values.max()
	height.min_value = h_values.min()
	
	height.add_point(Vector2(0.0, 0.0))
	for h in heights:
		height.add_point(Vector2(
			normalize(h.Sx_entrance), h.height
		))
	height.add_point(Vector2(1.0, 0.0))
	
	height.bake()

# Fills slope curve with points created from provided slope segments.
func _create_slope(slopes: Array):
	slope.bake_resolution = 1000
	slope.min_value = -1.0
	slope.max_value = 1.0
	
	slope.add_point(Vector2(0.0, 0.0))
	
	for s in slopes:
		slope.add_point(Vector2(
			normalize(s.Sx_entrance), 
			s.slope/100
		))
		slope.add_point(Vector2(
			normalize(s.Sx_entrance + s.length), 
			s.slope/100
		))
	
	slope.add_point(Vector2(1.0, 0.0))
	slope.bake()
	
## Fills data structure with track parameters.
func fill(data: Dictionary):
	start_at = min(
		data["segments"]["slopes"][0].Sx_entrance, 
		data["segments"]["curves"][0].Sx_entrance,
		0
	)
	length = data["length"] - start_at
	nominal_length = length
	width = data["width"]
	default_height = data["default_height"]
	R_fillet = data["fillet_radius"]
	length_barrier = data["length_curve_barrier"]
	R_barrier = data["radius_curve_barrier"]
	# Optional: the track's own run-out after the finish (else the values from config.cfg).
	outrun_length = data.get("outrun_length", outrun_length)
	outrun_rise = data.get("outrun_rise", outrun_rise)

	_create_segments(data["segments"])
	_create_slope(data["segments"]["slopes"])
	_create_height(data["segments"]["heights"])
	
	curvature.bake_resolution = 1000
	curvature.min_value = 0.0
	curvature.max_value = 1.0
	curvature.add_point(Vector2(0.0, 0.0))
	curvature.add_point(Vector2(1.0, 0.0))

## Get [member height] value at specific position on the track.
func get_height(at: float) -> float:
	return height.sample(at)

## Get [member slope] value at specific position on the track.
func get_slope(at: float) -> float:
	return slope.sample(at)
	
## Get [member curvature] value at specific position on the track.
func get_curvature(at: float) -> float:
	return curvature.sample(at)

## Get a track segment that the specific position on the track belongs to.
func get_segment(at: float) -> Segment: 
	for s in segments:
		if at >= s.Sx_start and at <= s.Sx_end:
			return s
	return Segment.new()

## Distance before and after a curve over which its outer wall rises and falls [m] (see wall_height).
var wall_lead: float = 25.0

## Height of the wall on one side (turn = 1: the side that is the outer wall of curves with
## turn = 1) at a position. It is default_height on straights. Near a curve that turns away from
## this side it rises from wall_lead metres before the curve through the entry clothoid, stays at
## the curve's highest data height through the arc, and falls over the exit clothoid and
## wall_lead metres after the curve, so that the cross-section changes smoothly and a sled still
## high on the wall at the curve exit is not dropped. Never below the interpolated data height.
func wall_height(at: float, turn: int) -> float:
	var h := default_height
	for s in segments:
		if s.type != SegmentTypes.CURVE or int(s.turn) != turn:
			continue
		if at < s.Sx_start - wall_lead or at > s.Sx_end + wall_lead:
			continue
		if s.h_max < 0.0:
			s.h_max = 0.0
			for k in range(41):
				s.h_max = max(s.h_max, get_height(normalize(lerp(s.Sx_start, s.Sx_end, k / 40.0))))
		var l_clothoid: float = clamp(s.length - s.angle * s.R_min, 1.0, s.length * 0.5)
		var rise: float = clamp((at - (s.Sx_start - wall_lead)) / (l_clothoid + wall_lead), 0.0, 1.0)
		var fall: float = clamp(((s.Sx_end + wall_lead) - at) / (l_clothoid + wall_lead), 0.0, 1.0)
		var e: float = min(rise, fall)
		e = e * e * (3.0 - 2.0 * e)
		h = max(h, lerp(default_height, s.h_max, e))
	if get_segment(at).type == SegmentTypes.CURVE:
		h = max(h, get_height(normalize(at)))
	return h

## Wall profile of one side, after the designer's cross-sections of the curves: a circular arc
## tangent to the floor (radius min(0.55 h, 1.25 m)) up to vertical, a vertical part, and a small
## lip curling inwards at the top (height h). Returns n points from the floor to the top.
func _wall_side(h: float, n: int) -> Array:
	var half_width = width * 0.5
	var rc: float = clamp(0.55 * h, 0.2, 1.25)
	var rl: float = min(0.2, 0.15 * h)
	var y_lip: float = max(rc, h - rl)
	var n_arc := int(n * 0.6)
	var n_vert := int(n * 0.15)
	var n_lip := n - n_arc - n_vert
	var pts = []
	for i in range(n_arc):
		var phi = (PI / 2) * i / float(n_arc - 1)
		pts.append(Vector3(half_width + rc * sin(phi), rc * (1.0 - cos(phi)), 0.0))
	for i in range(1, n_vert + 1):
		pts.append(Vector3(half_width + rc, lerp(rc, y_lip, i / float(n_vert)), 0.0))
	for i in range(1, n_lip + 1):
		var th = (PI * 0.75) * i / float(n_lip)
		pts.append(Vector3(half_width + rc - rl + rl * cos(th), y_lip + rl * sin(th), 0.0))
	return pts

## Get cross section points at specific position on the track (left wall top to right wall top).
func get_cross_section_points(at: float) -> PackedVector3Array:
	var points = PackedVector3Array()
	points.resize(cross_section_points)
	var mid = floori(cross_section_points * 0.5)
	# Curves with turn = 1 have their outer wall on the right (+x) side of the cross-section.
	var right = _wall_side(wall_height(at, 1), mid)
	var left = _wall_side(wall_height(at, -1), mid)
	for i in range(mid):
		var l = left[mid - 1 - i]
		points[i] = Vector3(-l.x, l.y, 0.0)
		points[cross_section_points - 1 - i] = right[mid - 1 - i]
	if cross_section_points % 2 == 1:
		points[mid] = Vector3.ZERO
	return points
