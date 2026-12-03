// Toy-like glossy objects with a soft rim light and an optional pulsing glow.
shader_type spatial;
render_mode cull_disabled;

uniform vec3 base : source_color = vec3(1.0);
uniform float glow = 0.0;      // 0..1 law-cue glow
uniform float dim = 0.0;       // 1 when depleted
uniform float metal = 0.0;

void fragment() {
	vec3 c = base * (1.0 - dim * 0.7);
	ALBEDO = c;
	ROUGHNESS = mix(0.35, 0.8, dim);
	METALLIC = metal * 0.5;
	float fres = pow(1.0 - clamp(dot(NORMAL, VIEW), 0.0, 1.0), 3.0);
	float pulse = 0.75 + 0.25 * sin(TIME * 3.0);
	EMISSION = base * glow * 2.2 * pulse + c * fres * 0.35;
}

void light() {
	float ndl = dot(NORMAL, LIGHT);
	float wrap = clamp((ndl + 0.35) / 1.35, 0.0, 1.0);
	DIFFUSE_LIGHT += wrap * ATTENUATION * LIGHT_COLOR / PI;
	vec3 h = normalize(LIGHT + VIEW);
	SPECULAR_LIGHT += pow(clamp(dot(NORMAL, h), 0.0, 1.0), 48.0) * ATTENUATION * LIGHT_COLOR * 0.4;
}
