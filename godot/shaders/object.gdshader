// Toy-like glossy objects with a soft rim light and an optional pulsing glow.
shader_type spatial;
render_mode cull_disabled;
#include "res://shaders/stylized.gdshaderinc"

uniform vec3 base : source_color = vec3(1.0);
uniform float glow = 0.0;      // 0..1 law-cue glow
uniform float dim = 0.0;       // 1 when depleted
uniform float metal = 0.0;

void fragment() {
	vec3 c = base * (1.0 - dim * 0.7);
	ALBEDO = c;
	ROUGHNESS = mix(0.45, 0.85, dim);
	METALLIC = metal * 0.35;
	SPECULAR = 0.3;
	float pulse = 0.75 + 0.25 * sin(TIME * 3.0);
	EMISSION = base * glow * 2.0 * pulse + uw_rim_emission(c, NORMAL, VIEW) * 1.5;
}

void light() {
	uw_light(NORMAL, LIGHT, ATTENUATION, LIGHT_COLOR, DIFFUSE_LIGHT, 0.05);
	vec3 h = normalize(LIGHT + VIEW);
	SPECULAR_LIGHT += pow(clamp(dot(NORMAL, h), 0.0, 1.0), 40.0) * ATTENUATION * LIGHT_COLOR * 0.25;
}
