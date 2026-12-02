extends Node3D
## UnknownWorlds renderer.
##
## Draws a seeded low-poly world. The agent's first-person camera renders into an
## offscreen SubViewport whose frames are sent to Python; the window itself shows a
## spectator chase-camera with a HUD and a picture-in-picture of the agent's view.
##
## Protocol: 4-byte big-endian length + UTF-8 JSON, both directions.
## It holds no game rules: Python is the single source of truth for world state.

const SHAPE_HEIGHT := {"cube": 1.0, "pyramid": 1.0, "ball": 1.0, "pillar": 1.4,
	"wedge": 1.0, "ring": 1.0, "spike": 1.8}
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
const FLORA_SHADER := preload("res://shaders/flora.gdshader")
var sun: DirectionalLight3D
var agent_vp: SubViewport
var agent_cam: Camera3D
var chase_cam: Camera3D
var drone: Node3D
var rotors: Array = []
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
	env.ambient_light_source = Environment.AMBIENT_SOURCE_SKY
	env.ambient_light_sky_contribution = 0.8
	env.reflected_light_source = Environment.REFLECTION_SOURCE_SKY
	env.tonemap_mode = Environment.TONE_MAPPER_FILMIC
	env.tonemap_exposure = 1.3
	env.tonemap_white = 1.6
	env.glow_enabled = true
	env.glow_intensity = 0.7
	env.glow_strength = 1.1
	env.glow_bloom = 0.06
	env.glow_hdr_threshold = 1.0
	env.glow_blend_mode = Environment.GLOW_BLEND_MODE_SOFTLIGHT
	env.ssao_enabled = true
	env.ssao_radius = 1.4
	env.ssao_intensity = 1.2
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

	drone = _make_drone()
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
	var pip_frame := PanelContainer.new()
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
	var pip_label := Label.new()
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


func _make_drone() -> Node3D:
	var root := Node3D.new()
	var body_mat := StandardMaterial3D.new()
	body_mat.albedo_color = Color(0.95, 0.95, 0.97)
	body_mat.metallic = 0.1
	body_mat.roughness = 0.3
	var accent := StandardMaterial3D.new()
	accent.albedo_color = Color(1.0, 0.55, 0.1)
	accent.emission_enabled = true
	accent.emission = Color(1.0, 0.5, 0.1)
	accent.emission_energy_multiplier = 2.0
	var dark := StandardMaterial3D.new()
	dark.albedo_color = Color(0.1, 0.1, 0.12)

	# rounded pod body with a dark glass visor and a glowing accent ring
	var body := MeshInstance3D.new()
	var bm := SphereMesh.new()
	bm.radius = 0.5
	bm.height = 1.0
	bm.radial_segments = 24
	bm.rings = 12
	body.mesh = bm
	body.scale = Vector3(0.62, 0.34, 0.7)
	body.material_override = body_mat
	root.add_child(body)
	var glass := StandardMaterial3D.new()
	glass.albedo_color = Color(0.05, 0.07, 0.12)
	glass.metallic = 0.8
	glass.roughness = 0.08
	var visor := MeshInstance3D.new()
	var vm := SphereMesh.new()
	vm.radius = 0.5
	vm.height = 1.0
	vm.radial_segments = 20
	vm.rings = 10
	visor.mesh = vm
	visor.scale = Vector3(0.36, 0.2, 0.3)
	visor.position = Vector3(0, 0.03, -0.24)
	visor.material_override = glass
	root.add_child(visor)
	var band := MeshInstance3D.new()
	var bandm := TorusMesh.new()
	bandm.inner_radius = 0.3
	bandm.outer_radius = 0.33
	bandm.rings = 32
	bandm.ring_segments = 6
	band.mesh = bandm
	band.scale = Vector3(1.0, 1.0, 1.12)
	band.material_override = accent
	root.add_child(band)
	for corner in [Vector3(0.45, 0.03, 0.45), Vector3(-0.45, 0.03, 0.45),
			Vector3(0.45, 0.03, -0.45), Vector3(-0.45, 0.03, -0.45)]:
		var arm := MeshInstance3D.new()
		var am := BoxMesh.new()
		am.size = Vector3(0.06, 0.05, 0.62)
		arm.mesh = am
		arm.material_override = dark
		arm.position = corner * 0.5
		arm.rotation.y = atan2(corner.x, corner.z)
		root.add_child(arm)
		var rotor := MeshInstance3D.new()
		var rm := CylinderMesh.new()
		rm.top_radius = 0.2
		rm.bottom_radius = 0.2
		rm.height = 0.02
		rm.radial_segments = 6
		rotor.mesh = rm
		var rmat := StandardMaterial3D.new()
		rmat.albedo_color = Color(0.9, 0.9, 1.0, 0.35)
		rmat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
		rotor.material_override = rmat
		rotor.position = corner + Vector3(0, 0.05, 0)
		root.add_child(rotor)
		rotors.append(rotor)
		var guard := MeshInstance3D.new()
		var gm := TorusMesh.new()
		gm.inner_radius = 0.2
		gm.outer_radius = 0.24
		gm.rings = 24
		gm.ring_segments = 6
		guard.mesh = gm
		guard.material_override = body_mat
		guard.position = corner + Vector3(0, 0.05, 0)
		root.add_child(guard)
	var lamp := OmniLight3D.new()
	lamp.light_color = Color(1.0, 0.7, 0.4)
	lamp.light_energy = 0.6
	lamp.omni_range = 4.0
	lamp.position = Vector3(0, -0.2, -0.2)
	root.add_child(lamp)
	for c in root.get_children():
		if c is VisualInstance3D:
			c.layers = 1 << (DRONE_LAYER - 1)
	return root


# --- networking -----------------------------------------------------------------

func _process(_dt: float) -> void:
	frame += 1
	for i in rotors.size():
		rotors[i].rotation.y += 0.9 if i % 2 == 0 else -0.9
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
	world_root.add_child(_build_terrain(t))
	world_root.add_child(_build_decor(m.get("decor", [])))
	flora_mats.clear()
	for node in _build_flora(m.get("flora", [])):
		world_root.add_child(node)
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
		var mi := MeshInstance3D.new()
		mi.mesh = _make_mesh(shape)
		var col := _col(k["color"])
		var mat := ShaderMaterial.new()
		mat.shader = OBJECT_SHADER
		mat.set_shader_parameter("base", col)
		mat.set_shader_parameter("metal", float(k.get("metallic", 0.0)))
		mi.material_override = mat
		var rx := PI / 2 if shape == "ring" else 0.0
		mi.rotation = Vector3(rx, float(inst["rot"]), 0)
		world_root.add_child(mi)
		var halo := OmniLight3D.new()
		halo.light_color = col
		halo.omni_range = 3.5 * float(k["scale"])
		halo.light_energy = 0.0
		halo.shadow_enabled = false
		mi.add_child(halo)
		var d := {"node": mi, "mat": mat, "color": col, "scale": float(k["scale"]),
			"h": float(SHAPE_HEIGHT.get(shape, 1.0)), "halo": halo, "glow": 0.0}
		instances[int(inst["id"])] = d
		_place(d, float(inst["x"]), float(inst["y"]), float(inst["z"]), d["scale"])


func _place(d: Dictionary, x: float, base_y: float, z: float, s: float) -> void:
	var node: MeshInstance3D = d["node"]
	node.scale = Vector3(s, s, s)
	node.position = Vector3(x, base_y + s * d["h"] * 0.5 - 0.05, z)


func _make_mesh(shape: String) -> Mesh:
	match shape:
		"cube":
			var m := BoxMesh.new()
			m.subdivide_width = 1
			m.subdivide_height = 1
			m.subdivide_depth = 1
			return m
		"pyramid":
			var m := CylinderMesh.new()
			m.top_radius = 0.0
			m.bottom_radius = 0.65
			m.height = 1.0
			m.radial_segments = 4
			m.rings = 1
			return m
		"ball":
			var m := SphereMesh.new()
			m.radius = 0.5
			m.height = 1.0
			m.radial_segments = 24
			m.rings = 12
			return m
		"pillar":
			var m := CapsuleMesh.new()
			m.radius = 0.36
			m.height = 1.4
			m.radial_segments = 16
			m.rings = 4
			return m
		"wedge":
			return PrismMesh.new()
		"ring":
			var m := TorusMesh.new()
			m.inner_radius = 0.26
			m.outer_radius = 0.5
			m.rings = 32
			m.ring_segments = 12
			return m
		"spike":
			var m := CylinderMesh.new()
			m.top_radius = 0.0
			m.bottom_radius = 0.28
			m.height = 1.8
			m.radial_segments = 6
			m.rings = 1
			return m
	return BoxMesh.new()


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


func _flora_mm(mesh: Mesh, items: Array, is_tip: bool, glow: float) -> MultiMeshInstance3D:
	# items: [Transform3D, Color, height, phase]
	var mm := MultiMesh.new()
	mm.transform_format = MultiMesh.TRANSFORM_3D
	mm.use_colors = true
	mm.use_custom_data = true
	mm.mesh = mesh
	mm.instance_count = items.size()
	for i in items.size():
		mm.set_instance_transform(i, items[i][0])
		mm.set_instance_color(i, items[i][1])
		mm.set_instance_custom_data(i, Color(items[i][2], items[i][3], 0, 0))
	var mmi := MultiMeshInstance3D.new()
	mmi.multimesh = mm
	var mat := ShaderMaterial.new()
	mat.shader = FLORA_SHADER
	mat.set_shader_parameter("is_tip", 1.0 if is_tip else 0.0)
	mat.set_shader_parameter("glow_tips", glow)
	mmi.material_override = mat
	mmi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON
	flora_mats.append(mat)
	return mmi


func _build_flora(plants: Array) -> Array:
	var stems := []
	var tips := []
	var spires := []
	for p in plants:
		var x := float(p[0])
		var z := float(p[1])
		var y := float(p[2]) - 0.05
		var ht := float(p[3])
		var form := int(p[4])
		var col := Color(float(p[5]), float(p[6]), float(p[7]))
		var rot := float(p[8])
		var phase := x * 0.7 + z * 0.5
		var stem_col := col.darkened(0.45)
		if form == 1:
			for k in range(3):
				var off := Vector3(cos(rot + k * 2.1), 0, sin(rot + k * 2.1)) * 0.12
				var hh := ht * (0.6 + 0.2 * k)
				var b := Basis(Vector3.UP, rot + k).scaled(Vector3(0.16, hh, 0.16))
				spires.append([Transform3D(b, Vector3(x, y + hh * 0.5, z) + off), col.lerp(stem_col, 0.3 * k), hh, phase])
		else:
			var sb := Basis(Vector3.UP, rot).scaled(Vector3(1.0, ht, 1.0))
			stems.append([Transform3D(sb, Vector3(x, y + ht * 0.5, z)), stem_col, ht, phase])
			var tip_scale := Vector3.ONE * (0.18 + 0.12 * ht) if form == 0 else Vector3(0.45 + 0.35 * ht, 0.16 + 0.08 * ht, 0.45 + 0.35 * ht)
			tips.append([Transform3D(Basis(Vector3.UP, rot).scaled(tip_scale), Vector3(x, y + ht, z)), col, ht, phase])
	var stem_mesh := CylinderMesh.new()
	stem_mesh.top_radius = 0.025
	stem_mesh.bottom_radius = 0.05
	stem_mesh.height = 1.0
	stem_mesh.radial_segments = 6
	stem_mesh.rings = 3
	var tip_mesh := SphereMesh.new()
	tip_mesh.radius = 0.5
	tip_mesh.height = 1.0
	tip_mesh.radial_segments = 12
	tip_mesh.rings = 6
	var spire_mesh := CylinderMesh.new()
	spire_mesh.top_radius = 0.0
	spire_mesh.bottom_radius = 0.5
	spire_mesh.height = 1.0
	spire_mesh.radial_segments = 6
	spire_mesh.rings = 3
	return [_flora_mm(stem_mesh, stems, false, 0.0), _flora_mm(tip_mesh, tips, true, 1.0),
		_flora_mm(spire_mesh, spires, false, 0.25)]


func _build_decor(rocks: Array) -> MultiMeshInstance3D:
	var mesh := SphereMesh.new()
	mesh.radius = 0.5
	mesh.height = 1.0
	mesh.radial_segments = 5
	mesh.rings = 3
	var mm := MultiMesh.new()
	mm.transform_format = MultiMesh.TRANSFORM_3D
	mm.use_colors = true
	mm.mesh = mesh
	mm.instance_count = rocks.size()
	for i in rocks.size():
		var r: Array = rocks[i]
		var basis := Basis(Vector3.UP, float(r[6])).scaled(Vector3(float(r[3]), float(r[4]), float(r[5])))
		mm.set_instance_transform(i, Transform3D(basis, Vector3(float(r[0]), float(r[2]) + float(r[4]) * 0.2, float(r[1]))))
		mm.set_instance_color(i, Color(float(r[7]), float(r[8]), float(r[9])))
	var mmi := MultiMeshInstance3D.new()
	mmi.multimesh = mm
	var mat := StandardMaterial3D.new()
	mat.vertex_color_use_as_albedo = true
	mat.vertex_color_is_srgb = true
	mat.roughness = 1.0
	mmi.material_override = mat
	return mmi


# --- per-frame view --------------------------------------------------------------

func _apply_view(m: Dictionary) -> void:
	var a: Dictionary = m["agent"]
	var pos := Vector3(float(a["x"]), float(a["y"]), float(a["z"]))
	var yaw := float(a["heading"])
	agent_cam.position = pos + Vector3(0, -0.05, 0)
	agent_cam.rotation = Vector3(deg_to_rad(float(a.get("pitch", -10.0))), yaw, 0.0)
	drone.position = pos
	drone.rotation = Vector3(0, yaw, 0)
	var back := Vector3(sin(yaw), 0, cos(yaw))
	chase_cam.position = pos + back * 6.5 + Vector3(0, 3.0, 0)
	chase_cam.look_at(pos + Vector3(0, 0.3, 0) - back * 2.0, Vector3.UP)

	var e: Dictionary = m["env"]
	var top := _col(e["sky_top"])
	var horizon := _col(e["sky_horizon"])
	env.fog_light_color = horizon
	env.ambient_light_energy = float(e["ambient"])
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

	for s in m["instances"]:
		var d = instances.get(int(s[0]))
		if d == null:
			continue
		var dep: bool = s[1]
		var glow: bool = s[2]
		var mat: ShaderMaterial = d["mat"]
		mat.set_shader_parameter("dim", 1.0 if dep else 0.0)
		mat.set_shader_parameter("glow", (1.3 if night else 0.8) if glow else 0.0)
		var halo: OmniLight3D = d["halo"]
		halo.light_energy = (1.4 if night else 0.5) if glow else 0.0
		_place(d, float(s[3]), float(s[4]), float(s[5]), d["scale"] * (0.6 if dep else 1.0))

	if m.has("hud"):
		hud.text = str(m["hud"])
