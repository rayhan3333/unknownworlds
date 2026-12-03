extends Node3D
## UnknownWorlds renderer.
##
## Draws a seeded low-poly world. The agent's first-person camera renders into an
## offscreen SubViewport whose frames are sent to Python; the window itself shows a
## spectator chase-camera with a HUD and a picture-in-picture of the agent's view.
##
## Protocol: 4-byte big-endian length + UTF-8 JSON, both directions.
## It holds no game rules: Python is the single source of truth for world state.

const SHAPE_HEIGHT := {"totem": 1.8, "vent": 1.1, "pod": 1.6, "obelisk": 2.1, "coral": 1.8, "arch": 1.6, "urchin": 1.15}
const DRONE_LAYER := 2

var server := TCPServer.new()
var peer: StreamPeerTCP = null
var buf := PackedByteArray()
var busy := false

var env: Environment
var sky_mat: ShaderMaterial
var flora_mats: Array = []
var terrain_mat: ShaderMaterial = null
const OBJECT_SHADER := preload("res://shaders/object.gdshader")
const TERRAIN_SHADER := preload("res://shaders/terrain.gdshader")
const PROP_SHADER := preload("res://shaders/prop.gdshader")
const CLOUD_SHADER := preload("res://shaders/cloud.gdshader")
const ASSET_DIR := "res://assets/"
var model_cache := {}
var tex_cache := {}
var cloud_root: Node3D = null
var cloud_mat: ShaderMaterial = null
var accent_shift := 0.4
var base_root: Node3D = null  # hand-made scene used as terrain; kept between loads
var base_name := ""
var base_mats := {}  # StandardMaterial3D -> may glow at night
var base_props: Array = []  # [Node3D, Vector2 world xz] scene plants/crystals, hidden near objects
var sun: DirectionalLight3D
var agent_vp: SubViewport
var agent_cam: Camera3D
var chase_cam: Camera3D
var pip_frame: PanelContainer
var pip_label: Label
var cine := {"shot": -1, "yaw": 0.0, "pos": Vector3.ZERO}
var drone: Node3D
var hud: Label
var headlight: SpotLight3D
var world_root: Node3D
var instances := {}
var frame := 0


func _ready() -> void:
	var port := 47800
	var agent_size := Vector2i(384, 288)
	for a in OS.get_cmdline_user_args():
		if a.begins_with("--port="):
			port = int(a.substr(7))
		elif a.begins_with("--agent-size="):
			var p := a.substr(13).split("x")
			agent_size = Vector2i(int(p[0]), int(p[1]))
	if server.listen(port, "127.0.0.1") != OK:
		push_error("UnknownWorlds: could not listen on port %d" % port)
		get_tree().quit(1)
		return
	print("UW_RENDERER_READY port=%d" % port)
	DisplayServer.window_set_title("UnknownWorlds")
	_setup_scene(agent_size)


# --- scene ----------------------------------------------------------------------

func _setup_scene(agent_size: Vector2i) -> void:
	sky_mat = ShaderMaterial.new()
	sky_mat.shader = load("res://shaders/sky.gdshader")
	var sky := Sky.new()
	sky.sky_material = sky_mat
	sky.radiance_size = Sky.RADIANCE_SIZE_128
	env = Environment.new()
	env.background_mode = Environment.BG_SKY
	env.sky = sky
	# one sky-tinted ambient colour for every material (custom shaders and imported scenes alike),
	# so shaded sides everywhere get the same colourful tint instead of mixed greys
	env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.reflected_light_source = Environment.REFLECTION_SOURCE_SKY
	env.tonemap_mode = Environment.TONE_MAPPER_FILMIC
	env.tonemap_exposure = 1.0
	env.tonemap_white = 2.2
	env.glow_enabled = true
	env.glow_intensity = 0.7
	env.glow_strength = 1.1
	env.glow_bloom = 0.06
	env.glow_hdr_threshold = 1.0
	env.glow_blend_mode = Environment.GLOW_BLEND_MODE_SOFTLIGHT
	env.ssao_enabled = true
	env.ssao_radius = 1.0
	env.ssao_intensity = 0.9
	env.ssao_light_affect = 0.0
	env.ssil_enabled = false
	env.fog_enabled = true
	env.fog_density = 0.0045
	env.fog_aerial_perspective = 0.35
	env.fog_sky_affect = 0.0
	env.fog_sun_scatter = 0.3
	env.fog_height = -2.0
	env.fog_height_density = 0.02
	env.adjustment_enabled = true
	env.adjustment_saturation = 1.12
	env.adjustment_contrast = 1.04
	var we := WorldEnvironment.new()
	we.environment = env
	add_child(we)

	sun = DirectionalLight3D.new()
	sun.shadow_enabled = true
	sun.directional_shadow_max_distance = 80.0
	sun.shadow_bias = 0.15
	sun.shadow_normal_bias = 3.0
	sun.directional_shadow_blend_splits = true
	sun.shadow_blur = 1.5
	add_child(sun)

	world_root = Node3D.new()
	add_child(world_root)

	drone = _make_explorer()
	add_child(drone)

	# agent's first-person view: offscreen, never sees its own drone body
	agent_vp = SubViewport.new()
	agent_vp.size = agent_size
	agent_vp.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	agent_vp.msaa_3d = Viewport.MSAA_2X
	agent_vp.positional_shadow_atlas_size = 1024
	add_child(agent_vp)
	agent_cam = Camera3D.new()
	agent_cam.fov = 80.0
	agent_cam.near = 0.05
	agent_cam.far = 300.0
	agent_cam.cull_mask = 0xFFFFF & ~(1 << (DRONE_LAYER - 1))
	agent_vp.add_child(agent_cam)
	agent_cam.make_current()
	headlight = SpotLight3D.new()
	headlight.spot_range = 22.0
	headlight.spot_angle = 38.0
	headlight.light_color = Color(1.0, 0.92, 0.8)
	headlight.shadow_enabled = true
	agent_cam.add_child(headlight)

	# spectator chase camera in the main window
	chase_cam = Camera3D.new()
	chase_cam.fov = 65.0
	chase_cam.far = 300.0
	add_child(chase_cam)
	chase_cam.make_current()

	var ui := CanvasLayer.new()
	add_child(ui)
	pip_frame = PanelContainer.new()
	pip_frame.anchor_left = 1.0
	pip_frame.anchor_right = 1.0
	pip_frame.offset_left = -(agent_size.x * 0.75) - 18
	pip_frame.offset_top = 12
	pip_frame.offset_right = -12
	ui.add_child(pip_frame)
	var pip := TextureRect.new()
	pip.texture = agent_vp.get_texture()
	pip.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	pip.custom_minimum_size = Vector2(agent_size) * 0.75
	pip.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT
	pip_frame.add_child(pip)
	pip_label = Label.new()
	pip_label.text = " agent camera "
	pip_label.add_theme_font_size_override("font_size", 12)
	pip_label.add_theme_color_override("font_color", Color(1, 1, 1, 0.85))
	pip_label.anchor_left = 1.0
	pip_label.anchor_right = 1.0
	pip_label.offset_left = -(agent_size.x * 0.75) - 12
	pip_label.offset_top = 14 + agent_size.y * 0.75
	ui.add_child(pip_label)

	var panel := PanelContainer.new()
	panel.offset_left = 12
	panel.offset_top = 12
	var sb := StyleBoxFlat.new()
	sb.bg_color = Color(0.02, 0.02, 0.05, 0.62)
	sb.set_corner_radius_all(6)
	sb.content_margin_left = 10
	sb.content_margin_right = 10
	sb.content_margin_top = 6
	sb.content_margin_bottom = 6
	panel.add_theme_stylebox_override("panel", sb)
	ui.add_child(panel)
	hud = Label.new()
	hud.add_theme_font_size_override("font_size", 13)
	var mono := SystemFont.new()
	mono.font_names = PackedStringArray(["Consolas", "DejaVu Sans Mono", "Menlo", "monospace"])
	hud.add_theme_font_override("font", mono)
	hud.custom_minimum_size = Vector2(430, 0)
	hud.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	hud.text = "waiting for world..."
	panel.add_child(hud)


# --- explorer avatar -------------------------------------------------------------
# A small original low-poly explorer: rounded suit, big visor helmet, backpack with jet
# nozzles. It walks when near the ground (legs and arms swing with distance travelled),
# hovers on its jetpack when the agent flies, and carries objects by telekinesis.
const EYE := 1.22          # agent camera height above the explorer's feet
var ex := {}               # explorer parts
var walk_phase := 0.0
var last_pos := Vector3.INF
var tk_beam: MeshInstance3D
var tk_mat: StandardMaterial3D


func _limb(parent: Node3D, mesh: Mesh, mat: Material, pos: Vector3, scale_: Vector3 = Vector3.ONE) -> MeshInstance3D:
	var mi := MeshInstance3D.new()
	mi.mesh = mesh
	mi.material_override = mat
	mi.position = pos
	mi.scale = scale_
	parent.add_child(mi)
	return mi


func _pivot(parent: Node3D, pos: Vector3) -> Node3D:
	var n := Node3D.new()
	n.position = pos
	parent.add_child(n)
	return n


func _make_explorer() -> Node3D:
	var root := Node3D.new()
	var suit := StandardMaterial3D.new()
	suit.albedo_color = Color(0.94, 0.94, 0.96)
	suit.roughness = 0.45
	var trim := StandardMaterial3D.new()
	trim.albedo_color = Color(1.0, 0.55, 0.12)
	trim.roughness = 0.5
	var dark := StandardMaterial3D.new()
	dark.albedo_color = Color(0.16, 0.17, 0.22)
	dark.roughness = 0.6
	var visor_mat := StandardMaterial3D.new()
	visor_mat.albedo_color = Color(0.06, 0.12, 0.2)
	visor_mat.metallic = 0.9
	visor_mat.roughness = 0.05
	visor_mat.emission_enabled = true
	visor_mat.emission = Color(0.1, 0.45, 0.6)
	visor_mat.emission_energy_multiplier = 0.35
	var flame_mat := StandardMaterial3D.new()
	flame_mat.albedo_color = Color(1.0, 0.7, 0.3)
	flame_mat.emission_enabled = true
	flame_mat.emission = Color(1.0, 0.55, 0.15)
	flame_mat.emission_energy_multiplier = 4.0
	flame_mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED

	var sph := func(r: float, segs := 12) -> SphereMesh:
		var m := SphereMesh.new()
		m.radius = r
		m.height = r * 2.0
		m.radial_segments = segs
		m.rings = segs / 2
		return m
	var cap := func(r: float, h: float) -> CapsuleMesh:
		var m := CapsuleMesh.new()
		m.radius = r
		m.height = h
		m.radial_segments = 10
		m.rings = 3
		return m
	var box := func(sz: Vector3) -> BoxMesh:
		var m := BoxMesh.new()
		m.size = sz
		return m

	var body := _pivot(root, Vector3.ZERO)   # moves up/down for bob and crouch
	var hips := _pivot(body, Vector3(0, 0.55, 0))
	# torso, belt, chest panel
	_limb(hips, cap.call(0.2, 0.62), suit, Vector3(0, 0.27, 0), Vector3(1.05, 1.0, 0.85))
	_limb(hips, box.call(Vector3(0.36, 0.07, 0.3)), trim, Vector3(0, 0.03, 0))
	_limb(hips, box.call(Vector3(0.2, 0.12, 0.04)), dark, Vector3(0, 0.32, -0.17))
	var light := _limb(hips, sph.call(0.025, 6), flame_mat, Vector3(0.05, 0.32, -0.19))
	# helmet with a wide visor
	var head := _pivot(hips, Vector3(0, 0.66, 0))
	_limb(head, sph.call(0.21, 16), suit, Vector3.ZERO)
	_limb(head, sph.call(0.17, 14), visor_mat, Vector3(0, 0.0, -0.075), Vector3(1.05, 0.78, 0.72))
	_limb(head, box.call(Vector3(0.03, 0.12, 0.03)), dark, Vector3(0.14, 0.2, 0.06))
	_limb(head, sph.call(0.025, 6), trim, Vector3(0.14, 0.27, 0.06))
	# backpack with two jet nozzles
	var pack := _pivot(hips, Vector3(0, 0.3, 0.2))
	_limb(pack, box.call(Vector3(0.34, 0.4, 0.16)), suit, Vector3.ZERO)
	_limb(pack, box.call(Vector3(0.36, 0.06, 0.18)), trim, Vector3(0, 0.12, 0))
	var flames := []
	for sx in [-0.09, 0.09]:
		_limb(pack, cap.call(0.05, 0.16), dark, Vector3(sx, -0.24, 0.02))
		var cone := CylinderMesh.new()
		cone.top_radius = 0.045
		cone.bottom_radius = 0.0
		cone.height = 0.35
		cone.radial_segments = 8
		var f := _limb(pack, cone, flame_mat, Vector3(sx, -0.48, 0.02))
		flames.append(f)
	var jet_light := OmniLight3D.new()
	jet_light.light_color = Color(1.0, 0.6, 0.25)
	jet_light.omni_range = 3.0
	jet_light.position = Vector3(0, -0.5, 0)
	pack.add_child(jet_light)
	# arms: shoulder -> elbow
	var arms := []
	for side in [-1.0, 1.0]:
		var sh := _pivot(hips, Vector3(0.27 * side, 0.5, 0))
		_limb(sh, sph.call(0.09, 8), suit, Vector3.ZERO)
		_limb(sh, cap.call(0.07, 0.3), suit, Vector3(0, -0.15, 0))
		var el := _pivot(sh, Vector3(0, -0.29, 0))
		_limb(el, cap.call(0.065, 0.26), suit, Vector3(0, -0.11, 0))
		_limb(el, box.call(Vector3(0.15, 0.04, 0.15)), trim, Vector3(0, -0.03, 0))
		_limb(el, sph.call(0.075, 8), dark, Vector3(0, -0.26, 0))
		arms.append([sh, el])
	# legs: hip -> knee
	var legs := []
	for side in [-1.0, 1.0]:
		var hp := _pivot(hips, Vector3(0.1 * side, -0.02, 0))
		_limb(hp, cap.call(0.085, 0.3), suit, Vector3(0, -0.13, 0))
		var kn := _pivot(hp, Vector3(0, -0.27, 0))
		_limb(kn, cap.call(0.08, 0.26), suit, Vector3(0, -0.1, 0))
		_limb(kn, box.call(Vector3(0.15, 0.05, 0.15)), trim, Vector3(0, -0.05, 0))
		_limb(kn, box.call(Vector3(0.14, 0.09, 0.22)), dark, Vector3(0, -0.24, -0.03))
		legs.append([hp, kn])
	ex = {"body": body, "hips": hips, "head": head, "arms": arms, "legs": legs, "flames": flames,
		"jet": jet_light, "chest": light}
	# telekinesis beam from the right hand to a carried object
	tk_mat = StandardMaterial3D.new()
	tk_mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	tk_mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	tk_mat.albedo_color = Color(0.6, 0.9, 1.0, 0.45)
	tk_mat.emission_enabled = true
	tk_mat.emission = Color(0.5, 0.9, 1.0)
	tk_mat.emission_energy_multiplier = 3.0
	tk_beam = MeshInstance3D.new()
	var bm := CylinderMesh.new()
	bm.top_radius = 0.06
	bm.bottom_radius = 0.1
	bm.height = 1.0
	bm.radial_segments = 6
	tk_beam.mesh = bm
	tk_beam.material_override = tk_mat
	tk_beam.visible = false
	tk_beam.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	add_child(tk_beam)
	var stack: Array = [root]
	while stack.size():
		var n: Node = stack.pop_back()
		if n is VisualInstance3D:
			(n as VisualInstance3D).layers = 1 << (DRONE_LAYER - 1)
		stack.append_array(n.get_children())
	tk_beam.layers = 1 << (DRONE_LAYER - 1)
	return root


func _ground_at(x: float, z: float) -> float:
	return _height_at(x, z) if terrain_info.size() else 0.0


func _pose_explorer(pos: Vector3, yaw: float, carrying: bool) -> void:
	# feet on the ground below the camera; crouch when the camera is low, hover when high
	var g := _ground_at(pos.x, pos.z)
	var above := pos.y - g
	var lift := maxf(above - EYE, 0.0)
	var crouch := clampf(above / EYE, 0.45, 1.0)
	var flying := lift > 0.12
	var d := 0.0
	if last_pos != Vector3.INF:
		d = Vector2(pos.x - last_pos.x, pos.z - last_pos.z).length()
		if d > 3.0:
			d = 0.0  # a jump (new world): don't spin the legs
	last_pos = pos
	walk_phase += d * 3.2
	var swing := 0.0 if flying else sin(walk_phase) * minf(d * 6.0, 1.0)
	drone.position = Vector3(pos.x, g + lift, pos.z)
	drone.rotation = Vector3(0, yaw, 0)
	var body: Node3D = ex["body"]
	body.scale = Vector3(1.0, crouch, 1.0)
	body.position.y = 0.0 if flying else absf(sin(walk_phase)) * 0.035 * minf(d * 6.0, 1.0)
	var legs: Array = ex["legs"]
	var arms: Array = ex["arms"]
	for i in 2:
		var s := 1.0 if i == 0 else -1.0
		var hp: Node3D = legs[i][0]
		var kn: Node3D = legs[i][1]
		if flying:
			hp.rotation.x = -0.25 + 0.08 * s
			kn.rotation.x = 0.55
		else:
			hp.rotation.x = swing * 0.6 * s
			kn.rotation.x = maxf(0.0, -swing * s) * 0.8 + (1.0 - crouch) * 1.4
			hp.rotation.x -= (1.0 - crouch) * 0.9
		var sh: Node3D = arms[i][0]
		var el: Node3D = arms[i][1]
		sh.rotation.z = (0.12 if not flying else 0.35) * (-s)
		sh.rotation.x = -swing * 0.5 * s
		el.rotation.x = -0.3
	if carrying:  # right arm reaches out for telekinesis
		var sh: Node3D = arms[1][0]
		var el: Node3D = arms[1][1]
		sh.rotation.x = -1.3
		sh.rotation.z = 0.0
		el.rotation.x = -0.15
	for f in ex["flames"]:
		(f as Node3D).visible = flying
		(f as Node3D).scale = Vector3(1, 0.8 + 0.3 * sin(frame * 1.7), 1)
	(ex["jet"] as OmniLight3D).light_energy = 1.2 if flying else 0.0


# --- networking -----------------------------------------------------------------

func _process(_dt: float) -> void:
	frame += 1
	if cloud_root:
		cloud_root.position += Vector3(0.35, 0, 0.12) * _dt
		if cloud_root.position.x > 60.0:
			cloud_root.position = Vector3.ZERO
	if peer == null:
		if server.is_connection_available():
			peer = server.take_connection()
			peer.set_no_delay(true)
		return
	peer.poll()
	if peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		get_tree().quit()  # client went away: don't leave an orphan window
		return
	var n := peer.get_available_bytes()
	if n > 0:
		var res: Array = peer.get_partial_data(n)
		if res[0] == OK:
			buf.append_array(res[1])
	if busy or buf.size() < 4:
		return
	var length := (buf[0] << 24) | (buf[1] << 16) | (buf[2] << 8) | buf[3]
	if buf.size() < 4 + length:
		return
	var text := buf.slice(4, 4 + length).get_string_from_utf8()
	buf = buf.slice(4 + length)
	busy = true
	_handle(JSON.parse_string(text))


func _handle(m) -> void:
	var reply := {"ok": true}
	if typeof(m) != TYPE_DICTIONARY:
		reply = {"ok": false, "error": "bad json"}
	else:
		var cmd: String = m.get("cmd", "")
		if cmd == "load_world":
			_load_world(m)
		elif cmd == "render":
			_apply_view(m)
			await RenderingServer.frame_post_draw
			await RenderingServer.frame_post_draw
			var img := agent_vp.get_texture().get_image()
			reply["png"] = Marshalls.raw_to_base64(img.save_png_to_buffer())
			if m.get("spectator", false):
				var simg := get_viewport().get_texture().get_image()
				reply["spectator_png"] = Marshalls.raw_to_base64(simg.save_png_to_buffer())
		elif cmd == "quit":
			_send(reply)
			get_tree().quit()
			return
		else:
			reply = {"ok": false, "error": "unknown cmd %s" % cmd}
	_send(reply)
	busy = false


func _send(d: Dictionary) -> void:
	var bytes := JSON.stringify(d).to_utf8_buffer()
	var n := bytes.size()
	var hdr := PackedByteArray([(n >> 24) & 255, (n >> 16) & 255, (n >> 8) & 255, n & 255])
	peer.put_data(hdr)
	peer.put_data(bytes)


static func _col(a) -> Color:
	return Color(float(a[0]), float(a[1]), float(a[2]))


# --- world construction --------------------------------------------------------

func _load_world(m: Dictionary) -> void:
	for c in world_root.get_children():
		c.queue_free()
	instances.clear()
	var t: Dictionary = m["terrain"]
	var base = m.get("base")
	terrain_info = {"res": int(t["res"]), "cell": float(t["size"]) / float(int(t["res"]) - 1), "h": t["heights"]}
	last_pos = Vector3.INF
	if base:
		_use_base(str(base["name"]), base["offset"])
	else:
		_use_base("", [])
		world_root.add_child(_build_terrain(t))
		terrain_info = {"res": int(t["res"]), "cell": float(t["size"]) / float(int(t["res"]) - 1), "h": t["heights"]}
	flora_mats.clear()
	accent_shift = float(m.get("accent_shift", 0.4))
	for node in _build_decor(m.get("decor", [])):
		world_root.add_child(node)
	for node in _build_flora(m.get("flora", [])):
		world_root.add_child(node)
	var grass = m.get("grass")
	if terrain_mat:
		terrain_mat.set_shader_parameter("patch_amt", 0.0)
	if grass and not base:
		terrain_mat.set_shader_parameter("patch_col", _col(grass["root"]).lerp(_col(grass["alt"]), 0.55))
		terrain_mat.set_shader_parameter("patch_amt", 1.0)
		terrain_mat.set_shader_parameter("patch_seed", float(int(grass["seed"]) % 1000))
		for node in _build_grass(grass, float(t["size"])):
			(node as GeometryInstance3D).cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
			world_root.add_child(node)
	cloud_root = _build_clouds(m.get("clouds", []))
	world_root.add_child(cloud_root)
	sky_mat.set_shader_parameter("ground_col", _col(t["low"]).darkened(0.35))
	var planets: Array = m.get("planets", [])
	var pdirs := []
	var pcols := []
	for p in planets:
		var az := deg_to_rad(float(p[0]))
		var el := deg_to_rad(float(p[1]))
		pdirs.append(Vector4(cos(el) * sin(az), sin(el), cos(el) * cos(az), deg_to_rad(float(p[2]))))
		pcols.append(Vector4(float(p[3]), float(p[4]), float(p[5]), float(p[6])))
	while pdirs.size() < 3:
		pdirs.append(Vector4(0, 1, 0, 0))
		pcols.append(Vector4(0, 0, 0, 0))
	sky_mat.set_shader_parameter("planet_count", planets.size())
	sky_mat.set_shader_parameter("planet_dir", PackedVector4Array(pdirs))
	sky_mat.set_shader_parameter("planet_col", PackedVector4Array(pcols))
	var kinds := {}
	for k in m["kinds"]:
		kinds[int(k["id"])] = k
	for inst in m["instances"]:
		var k = kinds[int(inst["kind"])]
		var shape: String = k["shape"]
		var col := _col(k["color"])
		var h := float(SHAPE_HEIGHT.get(shape, 1.0))
		var mi := _make_specimen(shape, col, h * float(k["scale"]), float(inst["rot"]))
		world_root.add_child(mi)
		var halo := OmniLight3D.new()
		halo.light_color = col
		halo.omni_range = 3.5 * float(k["scale"])
		halo.light_energy = 0.0
		halo.shadow_enabled = false
		mi.add_child(halo)
		var d := {"node": mi, "mats": mi.get_meta("mats"), "color": col, "scale": float(k["scale"]),
			"h": h, "halo": halo, "glow": 0.0}
		instances[int(inst["id"])] = d
		_place(d, float(inst["x"]), float(inst["y"]), float(inst["z"]), d["scale"])
	if base_root:
		var pts := []
		for inst in m["instances"]:
			pts.append(Vector2(float(inst["x"]), float(inst["z"])))
		var st = m.get("start")
		if st:
			pts.append(Vector2(float(st[0]), float(st[1])))
		_clear_props_near(pts)


func _use_base(name: String, offset: Array) -> void:
	if name == base_name:
		return
	if base_root:
		base_root.queue_free()
		base_root = null
	base_props.clear()
	base_mats.clear()
	base_name = name
	# textured hand-made scenes are brighter than the pastel terrain: calmer exposure and fog
	env.adjustment_enabled = true
	env.adjustment_saturation = 1.15 if name == "" else 1.05
	env.fog_density = 0.0045 if name == "" else 0.0025
	env.fog_aerial_perspective = 0.35 if name == "" else 0.2
	if name == "":
		return
	var doc := GLTFDocument.new()
	var state := GLTFState.new()
	var path := ASSET_DIR + "worlds/" + name + "/scene.gltf"
	if doc.append_from_file(path, state) != OK:
		push_error("UnknownWorlds: could not load base scene " + path)
		return
	base_root = Node3D.new()
	base_root.name = "Base"
	base_root.position = Vector3(float(offset[0]), float(offset[1]), float(offset[2]))
	add_child(base_root)
	var scene: Node = doc.generate_scene(state)
	base_root.add_child(scene)
	var stack: Array = [scene]
	while stack.size():
		var n: Node = stack.pop_back()
		var nm := str(n.name).to_lower()
		if n is Node3D and (nm.begins_with("plant") or nm.begins_with("bush") or nm.begins_with("crystal")
				or nm.begins_with("tree")) and n.get_parent() and not str(n.get_parent().name).to_lower().begins_with(nm.substr(0, 4)):
			base_props.append([n, nm.begins_with("tree")])
			continue
		if n is MeshInstance3D:
			var mi := n as MeshInstance3D
			mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON
			# the scene's materials are self-lit (emissive = base colour), which ignores the sun and
			# night. Light the ground normally; let only glowing materials (crystals) glow, at night.
			for si in mi.mesh.get_surface_count():
				var mat := mi.mesh.surface_get_material(si)
				if mat is StandardMaterial3D and not base_mats.has(mat):
					var sm := mat as StandardMaterial3D
					base_mats[sm] = sm.has_meta("uw_glow") or str(sm.resource_name).ends_with("_1_3")
					sm.roughness = 0.95
					sm.metallic_specular = 0.1
		stack.append_array(n.get_children())


func _clear_props_near(points: Array) -> void:
	# hide scene plants that would overlap an object or the start, so objects stay visible
	for item in base_props:
		var n: Node3D = item[0]
		var p := n.global_position
		var aabb := AABB()
		var first := true
		for c in n.find_children("*", "MeshInstance3D", true, false):
			var mi := c as MeshInstance3D
			var b := mi.global_transform * mi.get_aabb()
			aabb = b if first else aabb.merge(b)
			first = false
		if not first:
			p = aabb.get_center()
		var r := 1.3 if item[1] else 1.1
		var hide := false
		for q in points:
			if Vector2(p.x - q.x, p.z - q.y).length() < r + (0.0 if first else min(aabb.size.x, aabb.size.z) * 0.35):
				hide = true
				break
		n.visible = not hide


func _place(d: Dictionary, x: float, base_y: float, z: float, s: float) -> void:
	var node: Node3D = d["node"]
	node.scale = Vector3(s, s, s)
	node.position = Vector3(x, base_y + s * d["h"] * 0.5 - 0.05, z)


# ---- specimens: the objects that carry the hidden laws ----------------------------
# Each kind is drawn with a Stylized Nature MegaKit model (the same textured, recoloured style as
# the scenery), in its kind colour. The scenery never uses these models, so specimens stay
# recognisable (except mushrooms, which grow only giant in fungal groves). Node origin is the model's vertical centre, height h = SHAPE_HEIGHT[shape].
const SPECIMEN_MODELS := {"totem": "meadow/Flower_4_Single", "vent": "meadow/Plant_1",
	"pod": "meadow/Mushroom_Common", "obelisk": "space/rock_crystalsLargeA", "coral": "meadow/DeadTree_1",
	"arch": "meadow/TwistedTree_4", "urchin": "meadow/Bush_Common_Flowers"}


func _make_specimen(shape: String, col: Color, world_h: float, rot: float) -> Node3D:
	var h := float(SHAPE_HEIGHT.get(shape, 1.0))
	var name: String = SPECIMEN_MODELS.get(shape, "meadow/Bush_Common_Flowers")
	var root := Node3D.new()
	root.rotation = Vector3(0, rot, 0)
	var xf := _fit(name, h, 0.0, Vector3(0, -h * 0.5, 0))
	var before := flora_mats.size()
	for n in _model_mms({name: [[xf, col, world_h, rot * 3.0]]}, 0.7,
			{"accent_shift": 0.0, "stem_sat": 0.85, "stem_val": 0.62}):
		root.add_child(n)
	root.set_meta("mats", flora_mats.slice(before))
	return root


# ---- procedural alien specimen meshes (unused since specimens use models; kept for reference) --
# Built here (faceted, flat-shaded) so every kind shares one style and has a distinct
# silhouette. Each mesh spans y in [-h/2, h/2] with h = SHAPE_HEIGHT[shape].
var _mv := PackedVector3Array()
var _mn := PackedVector3Array()
var mesh_cache := {}


func _tri(a: Vector3, b: Vector3, c: Vector3, out_hint: Vector3) -> void:
	var n := (b - a).cross(c - a)
	if n.length_squared() < 1e-12:
		return
	n = n.normalized()
	if n.dot(out_hint) < 0.0:
		n = -n
	_mv.append_array([a, b, c])
	_mn.append_array([n, n, n])


func _quad(a: Vector3, b: Vector3, c: Vector3, d: Vector3, out_hint: Vector3) -> void:
	_tri(a, b, c, out_hint)
	_tri(a, c, d, out_hint)


func _frustum(n: int, r0: float, r1: float, y0: float, y1: float, ang: float = 0.0,
		c: Vector3 = Vector3.ZERO, inward: bool = false, caps: bool = true) -> void:
	var s := -1.0 if inward else 1.0
	for i in n:
		var a0 := ang + TAU * i / n
		var a1 := ang + TAU * (i + 1) / n
		var d0 := Vector3(cos(a0), 0, sin(a0))
		var d1 := Vector3(cos(a1), 0, sin(a1))
		var mid := (d0 + d1).normalized() * s
		_quad(c + d0 * r0 + Vector3(0, y0, 0), c + d1 * r0 + Vector3(0, y0, 0),
			c + d1 * r1 + Vector3(0, y1, 0), c + d0 * r1 + Vector3(0, y1, 0), mid)
		if caps and r1 > 0.0:
			_tri(c + Vector3(0, y1, 0), c + d0 * r1 + Vector3(0, y1, 0), c + d1 * r1 + Vector3(0, y1, 0), Vector3.UP)
		if caps and r0 > 0.0:
			_tri(c + Vector3(0, y0, 0), c + d0 * r0 + Vector3(0, y0, 0), c + d1 * r0 + Vector3(0, y0, 0), Vector3.DOWN)


func _band(n: int, r_in: float, r_out: float, y0: float, y1: float, ang: float = 0.0) -> void:
	# a hollow ring: outer wall, inner wall, top and bottom
	_frustum(n, r_out, r_out, y0, y1, ang, Vector3.ZERO, false, false)
	_frustum(n, r_in, r_in, y0, y1, ang, Vector3.ZERO, true, false)
	for i in n:
		var a0 := ang + TAU * i / n
		var a1 := ang + TAU * (i + 1) / n
		var d0 := Vector3(cos(a0), 0, sin(a0))
		var d1 := Vector3(cos(a1), 0, sin(a1))
		for y: float in [y0, y1]:
			var up := Vector3.UP if y == y1 else Vector3.DOWN
			_quad(d0 * r_in + Vector3(0, y, 0), d1 * r_in + Vector3(0, y, 0),
				d1 * r_out + Vector3(0, y, 0), d0 * r_out + Vector3(0, y, 0), up)


func _blob(c: Vector3, r: Vector3, n: int, rings: int, jitter: float = 0.0, seed_: int = 0) -> void:
	# faceted ellipsoid, optionally lumpy
	var rng := RandomNumberGenerator.new()
	rng.seed = seed_
	var pts := []
	for j in rings + 1:
		var row := []
		var t := PI * j / rings
		for i in n:
			var p := TAU * (i + 0.5 * (j % 2)) / n
			var d := Vector3(sin(t) * cos(p), cos(t), sin(t) * sin(p))
			var k := 1.0 + (rng.randf_range(-jitter, jitter) if j > 0 and j < rings else 0.0)
			row.append(c + d * r * k)
		pts.append(row)
	for j in rings:
		for i in n:
			var a: Vector3 = pts[j][i]
			var b: Vector3 = pts[j][(i + 1) % n]
			var cc: Vector3 = pts[j + 1][(i + 1) % n]
			var d: Vector3 = pts[j + 1][i]
			_tri(a, b, cc, (a + b + cc) / 3.0 - c)
			_tri(a, cc, d, (a + cc + d) / 3.0 - c)


func _beam(a: Vector3, b: Vector3, w0: float, w1: float) -> void:
	# tapered square beam from a to b
	var ax := (b - a).normalized()
	var side := ax.cross(Vector3.UP if abs(ax.y) < 0.95 else Vector3.RIGHT).normalized()
	var other := ax.cross(side).normalized()
	var ca := []
	var cb := []
	for k in 4:
		var ang := TAU * k / 4 + PI / 4
		var off := side * cos(ang) + other * sin(ang)
		ca.append(a + off * w0)
		cb.append(b + off * w1)
	var mid := (a + b) / 2.0
	for k in 4:
		var k2 := (k + 1) % 4
		var q: Vector3 = (ca[k] + ca[k2] + cb[k] + cb[k2]) / 4.0
		_quad(ca[k], ca[k2], cb[k2], cb[k], q - mid)
	_quad(ca[0], ca[1], ca[2], ca[3], -ax)
	_quad(cb[0], cb[1], cb[2], cb[3], ax)


func _gem(c: Vector3, r: float, h: float) -> void:
	# small octahedron
	var top := c + Vector3(0, h, 0)
	var bot := c - Vector3(0, h, 0)
	for i in 4:
		var a0 := TAU * i / 4
		var a1 := TAU * (i + 1) / 4
		var p0 := c + Vector3(cos(a0), 0, sin(a0)) * r
		var p1 := c + Vector3(cos(a1), 0, sin(a1)) * r
		_tri(top, p0, p1, (top + p0 + p1) / 3.0 - c)
		_tri(bot, p0, p1, (bot + p0 + p1) / 3.0 - c)


func _make_mesh(shape: String) -> Mesh:
	if mesh_cache.has(shape):
		return mesh_cache[shape]
	_mv = PackedVector3Array()
	_mn = PackedVector3Array()
	match shape:
		"totem":
			# three stacked, twisted stone discs with a gem on top
			_frustum(7, 0.5, 0.44, 0.0, 0.36, 0.0)
			_frustum(7, 0.38, 0.32, 0.4, 0.7, 0.45)
			_frustum(7, 0.27, 0.2, 0.74, 0.97, 0.9)
			_gem(Vector3(0, 1.12, 0), 0.13, 0.17)
		"vent":
			# squat geyser cone with a hollow crater and a few lumps around the base
			_frustum(9, 0.62, 0.34, 0.0, 0.72, 0.0, Vector3.ZERO, false, false)
			_band(9, 0.22, 0.34, 0.72, 0.8)
			_frustum(9, 0.22, 0.12, 0.8, 0.35, 0.0, Vector3.ZERO, true, true)
			for i in 4:
				var a := TAU * i / 4 + 0.4
				_blob(Vector3(cos(a) * 0.55, 0.08, sin(a) * 0.55), Vector3(0.14, 0.12, 0.14), 5, 3, 0.15, i)
		"pod":
			# seed pod on a short stalk, cradled by three leaves
			_frustum(5, 0.09, 0.07, 0.0, 0.36, 0.0)
			_blob(Vector3(0, 0.76, 0), Vector3(0.36, 0.44, 0.36), 8, 6, 0.0)
			for i in 3:
				var a := TAU * i / 3
				var d := Vector3(cos(a), 0, sin(a))
				var t := Vector3(-d.z, 0, d.x)
				var base := Vector3(0, 0.3, 0)
				var tip := d * 0.42 + Vector3(0, 0.62, 0)
				_tri(base - t * 0.05, base + t * 0.05, tip, d)
				_tri(base, d * 0.22 + Vector3(0, 0.36, 0) + t * 0.12, tip, d + Vector3.UP)
				_tri(base, d * 0.22 + Vector3(0, 0.36, 0) - t * 0.12, tip, d + Vector3.UP)
		"obelisk":
			# tapered monolith with a hovering square band
			_frustum(4, 0.3, 0.17, 0.0, 1.32, PI / 4, Vector3.ZERO, false, false)
			_frustum(4, 0.17, 0.0, 1.32, 1.6, PI / 4)
			_band(4, 0.3, 0.4, 0.78, 0.88, PI / 4)
		"coral":
			# branching coral with glowing tips
			var tips := []
			_beam(Vector3(0, 0, 0), Vector3(0, 0.42, 0), 0.13, 0.1)
			for i in 3:
				var a := TAU * i / 3 + 0.3
				var d := Vector3(cos(a), 0, sin(a))
				var mid := Vector3(0, 0.42, 0) + d * 0.26 + Vector3(0, 0.36, 0)
				_beam(Vector3(0, 0.4, 0), mid, 0.09, 0.07)
				for s in [-1.0, 1.0]:
					var t: Vector3 = Vector3(-d.z, 0, d.x) * s
					var tip: Vector3 = mid + d * 0.1 + t * 0.18 + Vector3(0, 0.38 - 0.08 * i, 0)
					_beam(mid, tip, 0.06, 0.04)
					tips.append(tip)
			for tip in tips:
				_gem(tip + Vector3(0, 0.03, 0), 0.06, 0.07)
		"arch":
			# standing stone gate: two legs and a faceted semicircle
			var r := 0.4
			var cy := 0.72
			_beam(Vector3(-r, 0, 0), Vector3(-r, cy, 0), 0.13, 0.11)
			_beam(Vector3(r, 0, 0), Vector3(r, cy, 0), 0.13, 0.11)
			var segs := 7
			for i in segs:
				var a0 := PI * i / segs
				var a1 := PI * (i + 1) / segs
				_beam(Vector3(cos(a0) * r, cy + sin(a0) * r, 0), Vector3(cos(a1) * r, cy + sin(a1) * r, 0), 0.11, 0.11)
			_blob(Vector3(-r, 0.02, 0), Vector3(0.2, 0.08, 0.2), 6, 2)
			_blob(Vector3(r, 0.02, 0), Vector3(0.2, 0.08, 0.2), 6, 2)
		"urchin":
			# lumpy core covered in spines
			var c := Vector3(0, 0.46, 0)
			_blob(c, Vector3(0.32, 0.3, 0.32), 7, 5, 0.08, 7)
			var n := 18
			for i in n:
				var y := 1.0 - 2.0 * (i + 0.5) / n
				if y < -0.55:
					continue
				var rr := sqrt(1.0 - y * y)
				var ph := i * 2.39996
				var d := Vector3(cos(ph) * rr, y, sin(ph) * rr)
				_beam(c + d * 0.26, c + d * (0.5 + 0.06 * (i % 3)), 0.05, 0.005)
	var h: float = SHAPE_HEIGHT.get(shape, 1.0)
	for i in _mv.size():
		_mv[i].y -= h * 0.5
	var arr := []
	arr.resize(Mesh.ARRAY_MAX)
	arr[Mesh.ARRAY_VERTEX] = _mv
	arr[Mesh.ARRAY_NORMAL] = _mn
	var m := ArrayMesh.new()
	m.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arr)
	mesh_cache[shape] = m
	return m


func _build_terrain(t: Dictionary) -> MeshInstance3D:
	var res := int(t["res"])
	var size := float(t["size"])
	var h: Array = t["heights"]
	var hmin := INF
	var hmax := -INF
	for v in h:
		hmin = minf(hmin, float(v))
		hmax = maxf(hmax, float(v))
	var cell := size / float(res - 1)
	var verts := PackedVector3Array()
	var norms := PackedVector3Array()
	verts.resize(res * res)
	norms.resize(res * res)
	for j in range(res):
		for i in range(res):
			var idx := j * res + i
			verts[idx] = Vector3(i * cell, float(h[idx]), j * cell)
			var hl := float(h[j * res + maxi(i - 1, 0)])
			var hr := float(h[j * res + mini(i + 1, res - 1)])
			var hd := float(h[maxi(j - 1, 0) * res + i])
			var hu := float(h[mini(j + 1, res - 1) * res + i])
			norms[idx] = Vector3(hl - hr, 2.0 * cell, hd - hu).normalized()
	var idxs := PackedInt32Array()
	for j in range(res - 1):
		for i in range(res - 1):
			var a := j * res + i
			# same diagonal split as the Python height function
			idxs.append_array([a, a + res + 1, a + 1, a, a + res, a + res + 1])
	var arrays := []
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX] = verts
	arrays[Mesh.ARRAY_NORMAL] = norms
	arrays[Mesh.ARRAY_INDEX] = idxs
	var mesh := ArrayMesh.new()
	mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
	var mi := MeshInstance3D.new()
	mi.mesh = mesh
	var mat := ShaderMaterial.new()
	mat.shader = TERRAIN_SHADER
	mat.set_shader_parameter("low_col", _col(t["low"]))
	mat.set_shader_parameter("high_col", _col(t["high"]))
	mat.set_shader_parameter("cliff_col", _col(t.get("cliff", t["low"])))
	mat.set_shader_parameter("h_min", hmin)
	mat.set_shader_parameter("h_max", hmax)
	mi.material_override = mat
	terrain_mat = mat
	return mi


# --- sourced low-poly models ------------------------------------------------------

const FOLIAGE_KEYS := ["leaf", "leaves", "grass", "moss"]
const STEM_KEYS := ["wood", "bark"]
const ACCENT_KEYS := ["crystal", "colorred", "colorpurple", "coloryellow", "colorblue", "flower", "mushroom"]


func _role_of(mat_name: String) -> int:
	var n := mat_name.to_lower()
	for k in ACCENT_KEYS:
		if n.contains(k):
			return 2
	for k in FOLIAGE_KEYS:
		if n.contains(k):
			return 0
	for k in STEM_KEYS:
		if n.contains(k):
			return 1
	return 3


func _load_model(name: String) -> Dictionary:
	# Returns {"parts": [[Mesh, Transform3D, [role per surface], [colour per surface]]], "aabb": AABB}.
	# Models are read at runtime with GLTFDocument, so they need no editor import step.
	if model_cache.has(name):
		return model_cache[name]
	var doc := GLTFDocument.new()
	var state := GLTFState.new()
	var out := {"parts": [], "aabb": AABB()}
	var path := ASSET_DIR + name + ".glb"
	if not FileAccess.file_exists(path):
		path = ASSET_DIR + name + ".gltf"
	if doc.append_from_file(path, state) != OK:
		push_warning("UnknownWorlds: could not load model " + name)
		model_cache[name] = out
		return out
	var root: Node = doc.generate_scene(state)
	var first := true
	var stack := [[root, Transform3D.IDENTITY]]
	while stack.size() > 0:
		var item: Array = stack.pop_back()
		var node: Node = item[0]
		var xf: Transform3D = item[1]
		if node is Node3D:
			xf = xf * (node as Node3D).transform
		if node is MeshInstance3D and (node as MeshInstance3D).mesh:
			var mesh: Mesh = (node as MeshInstance3D).mesh
			var roles := []
			var cols := []
			var texs := []
			for si in mesh.get_surface_count():
				var mat := mesh.surface_get_material(si)
				var nm: String = mat.resource_name if mat else ""
				var col := Color(1, 1, 1)
				var tex: Texture2D = null
				if mat is BaseMaterial3D:
					col = (mat as BaseMaterial3D).albedo_color
					tex = (mat as BaseMaterial3D).albedo_texture
					if tex and not tex_cache.has(tex):  # runtime-loaded textures come without mipmaps
						var img := tex.get_image()
						if img and not img.has_mipmaps():
							img.generate_mipmaps()
							tex_cache[tex] = ImageTexture.create_from_image(img)
						else:
							tex_cache[tex] = tex
					if tex:
						tex = tex_cache[tex]
				roles.append(_role_of(nm))
				cols.append(col)
				texs.append(tex)
			out["parts"].append([mesh, xf, roles, cols, texs])
			var bb := xf * mesh.get_aabb()
			out["aabb"] = bb if first else (out["aabb"] as AABB).merge(bb)
			first = false
		for c in node.get_children():
			stack.append([c, xf])
	root.free()
	model_cache[name] = out
	return out


func _model_mms(groups: Dictionary, sway: float, extra := {}) -> Array:
	# groups: model name -> [[Transform3D (unit model -> world), Color, height, phase]]
	var nodes := []
	for name in groups:
		var model := _load_model(name)
		var items: Array = groups[name]
		for part in model["parts"]:
			var mesh: Mesh = (part[0] as Mesh).duplicate()  # own copy: per-world surface materials
			var local: Transform3D = part[1]
			var mm := MultiMesh.new()
			mm.transform_format = MultiMesh.TRANSFORM_3D
			mm.use_colors = true
			mm.use_custom_data = true
			mm.mesh = mesh
			mm.instance_count = items.size()
			for i in items.size():
				mm.set_instance_transform(i, items[i][0] * local)
				mm.set_instance_color(i, items[i][1])
				mm.set_instance_custom_data(i, Color(items[i][2], items[i][3], 0, 0))
			var mmi := MultiMeshInstance3D.new()
			mmi.multimesh = mm
			mmi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON
			# reference brightness per role, so a model's light/dark materials keep their contrast
			var ref := {}
			for si in mesh.get_surface_count():
				var r: int = part[2][si]
				var l: float = (part[3][si] as Color).get_luminance()
				ref[r] = maxf(float(ref.get(r, 0.0)), l)
			for si in mesh.get_surface_count():
				var mat := ShaderMaterial.new()
				mat.shader = PROP_SHADER
				var r: int = part[2][si]
				mat.set_shader_parameter("role", r)
				mat.set_shader_parameter("base_col", part[3][si])
				mat.set_shader_parameter("base_lum", ref[r])
				mat.set_shader_parameter("sway", sway)
				mat.set_shader_parameter("accent_shift", accent_shift)
				var tex: Texture2D = part[4][si] if part.size() > 4 else null
				mat.set_shader_parameter("has_tex", tex != null)
				if tex:
					mat.set_shader_parameter("tex", tex)
				for key in extra:
					mat.set_shader_parameter(key, extra[key])
				mesh.surface_set_material(si, mat)
				flora_mats.append(mat)
			nodes.append(mmi)
	return nodes


func _fit(name: String, height: float, rot: float, pos: Vector3, by_width := false) -> Transform3D:
	# scale a model so its height (or footprint) matches, and stand it on the ground at pos
	var bb: AABB = _load_model(name)["aabb"]
	var ref: float = maxf(bb.size.x, bb.size.z) if by_width else bb.size.y
	var s: float = height / maxf(ref, 0.001)
	var basis := Basis(Vector3.UP, rot).scaled(Vector3(s, s, s))
	return Transform3D(basis, pos - basis * Vector3(bb.get_center().x, bb.position.y, bb.get_center().z))


func _build_flora(plants: Array) -> Array:
	var groups := {}
	for p in plants:
		if p.size() < 10:
			continue  # old cosmetic format
		var x := float(p[0])
		var z := float(p[1])
		var y := float(p[2]) - 0.04
		var ht := float(p[3])
		var col := Color(float(p[5]), float(p[6]), float(p[7]))
		var name: String = p[9]
		if not groups.has(name):
			groups[name] = []
		groups[name].append([_fit(name, ht, float(p[8]), Vector3(x, y, z)), col, ht, x * 0.7 + z * 0.5])
	return _model_mms(groups, 1.0, {"near_fade": 2.4})


func _build_decor(rocks: Array) -> Array:
	var groups := {}
	for r in rocks:
		if r.size() < 9:
			continue  # old cosmetic format
		var name: String = r[8]
		var size := float(r[3])
		var crater := name.contains("crater")
		var y := float(r[2]) - (0.02 if crater else size * 0.12)
		if not groups.has(name):
			groups[name] = []
		groups[name].append([_fit(name, size, float(r[4]), Vector3(float(r[0]), y, float(r[1])), true),
			Color(float(r[5]), float(r[6]), float(r[7])), size, 0.0])
	return _model_mms(groups, 0.0, {"near_fade": 2.0})


func _build_clouds(clouds: Array) -> Node3D:
	var root := Node3D.new()
	cloud_mat = ShaderMaterial.new()
	cloud_mat.shader = CLOUD_SHADER
	for c in clouds:
		var name: String = c[5]
		var model := _load_model(name)
		var xf := _fit(name, float(c[3]), float(c[4]), Vector3(float(c[0]), float(c[2]), float(c[1])), true)
		for part in model["parts"]:
			var mi := MeshInstance3D.new()
			mi.mesh = part[0]
			mi.transform = xf * part[1]
			mi.material_override = cloud_mat
			mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
			root.add_child(mi)
	return root


var terrain_info := {}


func _height_at(x: float, z: float) -> float:
	# same triangulation as World.height_at in Python
	var res: int = terrain_info["res"]
	var cell: float = terrain_info["cell"]
	var h: Array = terrain_info["h"]
	var fx := clampf(x / cell, 0.0, res - 1.001)
	var fz := clampf(z / cell, 0.0, res - 1.001)
	var i := int(fx)
	var j := int(fz)
	fx -= i
	fz -= j
	var h00 := float(h[j * res + i])
	var h10 := float(h[j * res + i + 1])
	var h01 := float(h[(j + 1) * res + i])
	var h11 := float(h[(j + 1) * res + i + 1])
	if fx >= fz:
		return h00 + (h10 - h00) * fx + (h11 - h10) * fz
	return h00 + (h01 - h00) * fz + (h11 - h01) * fx


func _build_grass(g: Dictionary, size: float) -> Array:
	# dense ground-cover carpet: thousands of grass clumps, tinted in large patches
	var rng := RandomNumberGenerator.new()
	rng.seed = int(g["seed"])
	var noise := FastNoiseLite.new()
	noise.seed = int(g["seed"]) % 100000
	noise.frequency = 0.045
	var tip := _col(g["tip"])
	var alt := _col(g["alt"])
	var models: Array = g["models"]
	var weights := [0.5, 0.25, 0.15, 0.1]
	var n := int(float(g["density"]) * size * size)
	var hgt := float(g["height"])
	var groups := {}
	for k in n:
		var x := rng.randf_range(0.3, size - 0.3)
		var z := rng.randf_range(0.3, size - 0.3)
		var r := rng.randf()
		var mi := 0
		while mi < models.size() - 1 and r > float(weights[mi]):
			r -= float(weights[mi])
			mi += 1
		var name: String = models[mi]
		var ht := hgt * rng.randf_range(0.6, 1.3) * (0.6 if mi == 3 else 1.0)
		var t := clampf(noise.get_noise_2d(x, z) * 1.6 + 0.5, 0.0, 1.0)
		t = smoothstep(0.35, 0.65, t)
		var col := tip.lerp(alt, t) * rng.randf_range(0.85, 1.1)
		if not groups.has(name):
			groups[name] = []
		var xf := _fit(name, ht, rng.randf() * TAU, Vector3(x, _height_at(x, z) - 0.03, z))
		xf.basis = xf.basis * Basis.from_scale(Vector3(2.4, 1.0, 2.4))  # wider clumps knit into a carpet
		groups[name].append([xf, col, ht,
			x * 0.9 + z * 0.4])
	return _model_mms(groups, 1.6, {"root_col": _col(g["root"]), "grad": 1.0})


# --- per-frame view --------------------------------------------------------------

# Cinematic replay shots, cycled by video time: (kind, seconds). Orbit-style shots swing
# around the explorer at varied heights so the ground, horizon and sky all get screen time.
const SHOTS := [["chase", 7.0], ["orbit_low", 6.0], ["first", 6.0], ["crane", 6.0],
	["front_low", 5.0], ["first", 5.0], ["orbit_high", 6.0]]


func _clear_view(cp: Vector3, pos: Vector3) -> Vector3:
	# stay above the ground and rise over any specimen standing between camera and explorer
	var lift := 0.0
	for d in instances.values():
		var n: Node3D = d["node"]
		var r: float = float(d["scale"]) * 0.6 + 0.25
		for k in 6:
			var q := pos.lerp(cp, (k + 1) / 6.0)
			if Vector2(q.x - n.position.x, q.z - n.position.z).length() < r:
				lift = maxf(lift, n.position.y + float(d["scale"]) * float(d["h"]) * 0.5 - cp.y + 0.8)
	cp.y += clampf(lift, 0.0, 3.0)
	cp.y = maxf(cp.y, _ground_at(cp.x, cp.z) + 0.75)
	return cp


func _place_spectator(m: Dictionary, pos: Vector3, yaw: float) -> void:
	var fwd := -Vector3(sin(yaw), 0, cos(yaw))
	var first := false
	if not m.has("cam"):
		# plain chase camera: behind and above, looking out towards the horizon
		var cp := _clear_view(pos - fwd * 4.2 + Vector3(0, 1.2, 0), pos)
		chase_cam.position = cp
		chase_cam.look_at(pos + fwd * 9.0 + Vector3(0, 0.2, 0), Vector3.UP)
	else:
		var t := float(m["cam"])
		var total := 0.0
		for sh in SHOTS:
			total += float(sh[1])
		var tt := fmod(t, total)
		var idx := 0
		while tt >= float(SHOTS[idx][1]):
			tt -= float(SHOTS[idx][1])
			idx += 1
		var u := tt / float(SHOTS[idx][1])  # progress through the shot, 0..1
		var kind: String = SHOTS[idx][0]
		var shot_id := int(t / total) * SHOTS.size() + idx
		# the camera follows a smoothed heading so sharp turns don't whip the frame around
		if shot_id != int(cine["shot"]):
			cine["shot"] = shot_id
			cine["yaw"] = yaw
		else:
			cine["yaw"] = lerp_angle(float(cine["yaw"]), yaw, 0.06)
		var cy := float(cine["yaw"])
		var side := 1.0 if shot_id % 2 == 0 else -1.0
		var cp: Vector3
		var look: Vector3
		match kind:
			"chase":
				cp = pos + Vector3(sin(cy), 0, cos(cy)) * 4.4 + Vector3(0, 1.0 + 0.5 * sin(u * PI), 0)
				look = pos - Vector3(sin(cy), 0, cos(cy)) * 9.0 + Vector3(0, 0.6, 0)
			"orbit_low":
				var a := cy + side * lerpf(0.5, 2.0, u)
				cp = pos + Vector3(sin(a), 0, cos(a)) * 4.6 + Vector3(0, -0.45, 0)
				look = pos + Vector3(0, 1.1, 0)  # looking up past the explorer at the sky
			"orbit_high":
				var a := cy + side * lerpf(-0.6, 0.9, u)
				cp = pos + Vector3(sin(a), 0, cos(a)) * lerpf(6.0, 8.0, u) + Vector3(0, lerpf(3.5, 2.2, u), 0)
				look = pos + Vector3(0, -0.4, 0)
			"crane":
				var a := cy + side * (2.4 + 0.5 * u)
				cp = pos + Vector3(sin(a), 0, cos(a)) * lerpf(5.0, 13.0, u) + Vector3(0, lerpf(1.0, 6.5, u), 0)
				look = pos + Vector3(0, lerpf(0.0, 1.5, u), 0)
			"front_low":
				var a := cy + PI + side * 0.35
				cp = pos + Vector3(sin(a), 0, cos(a)) * lerpf(3.6, 4.4, u) + Vector3(0, -0.5, 0)
				look = pos + Vector3(0, 1.4, 0)
			_:
				first = true
		if first:
			# the explorer's own eyes, levelled a little so the horizon stays in frame
			chase_cam.position = pos
			chase_cam.rotation = Vector3(deg_to_rad(lerpf(float(m["agent"].get("pitch", -10.0)), 4.0, 0.6)), yaw, 0.0)
		else:
			cp = _clear_view(cp, pos)
			chase_cam.position = cp
			chase_cam.look_at(look, Vector3.UP)
	# first person: hide the explorer's own body and the (now redundant) agent-camera inset
	chase_cam.cull_mask = (0xFFFFF & ~(1 << (DRONE_LAYER - 1))) if first else 0xFFFFF
	pip_frame.visible = not first
	pip_label.visible = not first

func _apply_view(m: Dictionary) -> void:
	var a: Dictionary = m["agent"]
	var pos := Vector3(float(a["x"]), float(a["y"]), float(a["z"]))
	var yaw := float(a["heading"])
	agent_cam.position = pos + Vector3(0, -0.05, 0)
	agent_cam.rotation = Vector3(deg_to_rad(float(a.get("pitch", -10.0))), yaw, 0.0)
	var carrying := false
	for s in m["instances"]:
		if s.size() > 6 and bool(s[6]):
			carrying = true
	_pose_explorer(pos, yaw, carrying)
	_place_spectator(m, pos, yaw)

	var e: Dictionary = m["env"]
	var top := _col(e["sky_top"])
	var horizon := _col(e["sky_horizon"])
	env.fog_light_color = horizon
	# bright, sky-tinted fill light; a little dimmer (but still readable) at night
	var dayness := clampf((float(e["light_energy"]) - 0.4) / 1.15, 0.0, 1.0)
	var amb := horizon.lerp(top, 0.55).lerp(Color.WHITE, 0.35)
	env.ambient_light_color = amb
	env.ambient_light_energy = lerpf(0.55, 0.85, dayness)
	RenderingServer.global_shader_parameter_set("uw_shade", amb)
	RenderingServer.global_shader_parameter_set("uw_night", 1.0 - dayness)
	for bm in base_mats:
		var sm := bm as StandardMaterial3D
		sm.emission_enabled = base_mats[bm]
		sm.emission_energy_multiplier = lerpf(0.05, 0.9, 1.0 - dayness)
	sun.light_color = _col(e["light_color"])
	sun.light_energy = float(e["light_energy"])
	sun.rotation = Vector3(-deg_to_rad(float(e["light_elev"])), deg_to_rad(float(e["light_azim"])), 0)
	var night := float(e["light_energy"]) < 0.45
	headlight.light_energy = 2.5 if night else 0.0
	if terrain_mat:
		terrain_mat.set_shader_parameter("fill_col", top.lerp(Color.WHITE, 0.4))
		terrain_mat.set_shader_parameter("fill", 0.18 if night else 0.12)
	sky_mat.set_shader_parameter("top_col", top)
	sky_mat.set_shader_parameter("horizon_col", horizon)
	sky_mat.set_shader_parameter("sun_dir", sun.global_transform.basis.z)
	sky_mat.set_shader_parameter("sun_col", _col(e["light_color"]))
	sky_mat.set_shader_parameter("sun_size", 0.035 if not night else 0.025)
	sky_mat.set_shader_parameter("stars", 1.0 if night else 0.0)
	for fm in flora_mats:
		fm.set_shader_parameter("night", 1.0 if night else 0.0)
	if cloud_mat:
		cloud_mat.set_shader_parameter("sky_tint", horizon.lerp(top, 0.4))
		cloud_mat.set_shader_parameter("night", 1.0 if night else 0.0)

	tk_beam.visible = false
	for s in m["instances"]:
		var d = instances.get(int(s[0]))
		if d == null:
			continue
		var dep: bool = s[1]
		var glow: bool = s[2]
		for mat: ShaderMaterial in d["mats"]:
			mat.set_shader_parameter("dim", 1.0 if dep else 0.0)
			mat.set_shader_parameter("cue_glow", (1.0 if night else 0.6) if glow else 0.0)
		var halo: OmniLight3D = d["halo"]
		halo.light_energy = (1.4 if night else 0.5) if glow else 0.0
		var held: bool = s.size() > 6 and bool(s[6])
		if held:
			# telekinesis: float it ahead and to the right, bobbing, with a beam from the hand
			var fwd := Vector3(-sin(yaw), 0, -cos(yaw))
			var right := Vector3(cos(yaw), 0, -sin(yaw))
			var hs: float = d["scale"] * 0.4
			var hold := pos + fwd * 1.7 + right * 0.85 + Vector3(0, -0.7 + 0.06 * sin(frame * 0.15), 0)
			_place(d, hold.x, hold.y - hs * d["h"] * 0.5, hold.z, hs)
			var hand := (drone as Node3D).global_position + Vector3(0, 0.95 * (ex["body"] as Node3D).scale.y, 0) + right * 0.3 + fwd * 0.35
			var mid := (hand + hold) * 0.5
			tk_beam.visible = true
			tk_beam.global_position = mid
			var dir := (hold - hand)
			tk_beam.scale = Vector3(1, dir.length(), 1)
			tk_beam.look_at(hold, Vector3.UP if absf(dir.normalized().y) < 0.95 else Vector3.RIGHT)
			tk_beam.rotate_object_local(Vector3.RIGHT, PI / 2)
			tk_mat.albedo_color = Color(d["color"].r, d["color"].g, d["color"].b, 0.6)
			tk_mat.emission = d["color"]
			for mat: ShaderMaterial in d["mats"]:
				mat.set_shader_parameter("cue_glow", 0.7)
		else:
			_place(d, float(s[3]), float(s[4]), float(s[5]), d["scale"] * (0.6 if dep else 1.0))

	if m.has("hud"):
		hud.text = str(m["hud"])
