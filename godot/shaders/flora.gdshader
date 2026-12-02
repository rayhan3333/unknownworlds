// Alien plants (MultiMesh): instance colour, gentle wind sway, glowing tips at night.
// INSTANCE_CUSTOM.x = plant height, .y = sway phase (shared by a stem and its tip).
shader_type spatial;
render_mode cull_disabled, world_vertex_coords;

uniform float night = 0.0;
uniform float glow_tips = 0.0;
uniform float is_tip = 0.0;  // tips move rigidly with the top of their stem

varying vec3 tint;

void vertex() {
	tint = COLOR.rgb;
	vec3 origin = MODEL_MATRIX[3].xyz;
	float plant_h = max(INSTANCE_CUSTOM.x, 0.05);
	float own_h = length(MODEL_MATRIX[1].xyz);
	float k = is_tip > 0.5 ? 1.0 : clamp((VERTEX.y - (origin.y - own_h * 0.5)) / max(own_h, 0.01), 0.0, 1.0);
	float ph = INSTANCE_CUSTOM.y;
	float sway = sin(TIME * 1.3 + ph) * 0.09 + sin(TIME * 2.7 + ph * 1.7) * 0.03;
	VERTEX.x += sway * plant_h * k * k;
	VERTEX.z += sway * 0.6 * plant_h * k * k;
}

void fragment() {
	ALBEDO = tint;
	ROUGHNESS = 0.55;
	float fres = pow(1.0 - clamp(dot(NORMAL, VIEW), 0.0, 1.0), 2.0);
	EMISSION = tint * (glow_tips * (0.25 + night * 1.6) + fres * 0.2);
}

void light() {
	float wrap = clamp((dot(NORMAL, LIGHT) + 0.6) / 1.6, 0.0, 1.0);
	DIFFUSE_LIGHT += wrap * ATTENUATION * LIGHT_COLOR / PI;
}
