// Sourced low-poly props (Kenney / Quaternius, CC0) drawn as MultiMeshes and recoloured per world.
// Each surface gets a role from its original material name:
//   0 foliage  -> instance colour (species colour)
//   1 stem     -> darker, warmer version of the species colour
//   2 accent   -> hue-shifted species colour, glows at night (flowers, crystals)
//   3 mineral  -> instance colour, keeping the model's own light/dark split
// INSTANCE_CUSTOM.x = plant height (for sway), .y = sway phase.
shader_type spatial;
render_mode cull_disabled, world_vertex_coords;
#include "res://shaders/stylized.gdshaderinc"

uniform int role = 0;
uniform vec3 base_col : source_color = vec3(1.0);
uniform float base_lum = 1.0;      // luminance of the model's reference material for this role
uniform float sway = 0.0;           // 0 for rocks
uniform float night = 0.0;
uniform float accent_shift = 0.4;
// textured kits (Quaternius MegaKit): the texture gives detail and the leaf cut-outs,
// the colour still comes from the world palette
uniform bool has_tex = false;
uniform sampler2D tex : source_color, filter_linear_mipmap, repeat_enable;
uniform float tex_ref = 0.42;      // typical texture luminance -> shade 1.0
// grass carpet: dark saturated roots fading into the instance colour at the tips
uniform float grad = 0.0;
// big plants dissolve (dithered) when a camera gets inside them, instead of filling the view
uniform float near_fade = 0.0;
uniform vec3 root_col : source_color = vec3(0.2);

varying vec3 tint;
varying float hfrac;
varying vec3 wpos;

vec3 hue_rotate(vec3 c, float h) {
	vec4 K = vec4(0.0, -1.0 / 3.0, 2.0 / 3.0, -1.0);
	vec4 p = mix(vec4(c.bg, K.wz), vec4(c.gb, K.xy), step(c.b, c.g));
	vec4 q = mix(vec4(p.xyw, c.r), vec4(c.r, p.yzx), step(p.x, c.r));
	float d = q.x - min(q.w, q.y);
	vec3 hsv = vec3(abs(q.z + (q.w - q.y) / (6.0 * d + 1e-10)), d / (q.x + 1e-10), q.x);
	hsv.x = fract(hsv.x + h);
	hsv.y = clamp(hsv.y * 1.25 + 0.15, 0.0, 1.0);
	hsv.z = max(hsv.z, 0.85);
	vec3 rgb = clamp(abs(mod(hsv.x * 6.0 + vec3(0.0, 4.0, 2.0), 6.0) - 3.0) - 1.0, 0.0, 1.0);
	return hsv.z * mix(vec3(1.0), rgb, hsv.y);
}

void vertex() {
	tint = COLOR.rgb;
	wpos = VERTEX;
	hfrac = clamp((VERTEX.y - MODEL_MATRIX[3].y) / max(INSTANCE_CUSTOM.x, 0.05), 0.0, 1.0);
	if (sway > 0.0) {
		vec3 origin = MODEL_MATRIX[3].xyz;
		float plant_h = max(INSTANCE_CUSTOM.x, 0.05);
		float k = clamp((VERTEX.y - origin.y) / plant_h, 0.0, 1.2);
		float ph = INSTANCE_CUSTOM.y;
		float s = sin(TIME * 1.3 + ph) * 0.05 + sin(TIME * 2.7 + ph * 1.7) * 0.02;
		VERTEX.x += s * sway * plant_h * k * k;
		VERTEX.z += s * 0.6 * sway * plant_h * k * k;
	}
}

void fragment() {
	float shade = clamp(dot(base_col, vec3(0.299, 0.587, 0.114)) / max(base_lum, 0.05), 0.55, 1.25);
	float alpha = 1.0;
	if (has_tex) {
		vec4 t = texture(tex, UV);
		alpha = t.a;
		shade = clamp(dot(t.rgb, vec3(0.299, 0.587, 0.114)) / tex_ref, 0.45, 1.35);
	}
	vec3 c;
	float glow = 0.0;
	if (role == 0) {
		c = tint * shade;
		if (grad > 0.0) {
			c = mix(root_col, tint, smoothstep(0.0, 0.9, hfrac)) * mix(1.0, shade, 0.35);
		}
	} else if (role == 1) {
		c = mix(tint * 0.45, base_col * vec3(0.55, 0.45, 0.5), 0.35);
	} else if (role == 2) {
		c = hue_rotate(tint, accent_shift);
		glow = 1.1;
	} else {
		c = tint * shade;
	}
	ALBEDO = c;
	if (near_fade > 0.0) {
		float d = length(wpos - CAMERA_POSITION_WORLD);
		float keep = smoothstep(near_fade * 0.45, near_fade, d);
		float bayer = fract(dot(floor(FRAGCOORD.xy), vec2(0.5, 0.25)) + fract(FRAGCOORD.y * 0.5) * 0.5);
		if (keep < bayer) discard;
	}
	if (has_tex) {
		ALPHA = alpha;
		ALPHA_SCISSOR_THRESHOLD = 0.5;
	}
	ROUGHNESS = 0.95;
	SPECULAR = role == 2 ? 0.25 : 0.05;
	// accents (flowers, caps, crystals) glow only at night; everything else is lit, not self-lit
	EMISSION = c * glow * uw_night + uw_rim_emission(c, NORMAL, VIEW);
	// thin leaves: light passes through, so back faces are not black
	BACKLIGHT = role == 0 ? c * 0.35 : vec3(0.0);
}

void light() {
	uw_light(NORMAL, LIGHT, ATTENUATION, LIGHT_COLOR, DIFFUSE_LIGHT, role == 0 ? 0.35 : 0.1);
}
