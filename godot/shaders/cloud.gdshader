// Low-poly clouds (Quaternius, CC0): soft white with a sky-tinted underside, faceted shading.
shader_type spatial;
render_mode cull_back, shadows_disabled;

uniform vec3 sky_tint : source_color = vec3(0.7, 0.8, 1.0);
uniform vec3 sun_col : source_color = vec3(1.0);
uniform float night = 0.0;

void fragment() {
	vec3 wn = (INV_VIEW_MATRIX * vec4(NORMAL, 0.0)).xyz;
	float up = wn.y * 0.5 + 0.5;
	vec3 day = mix(sky_tint * 0.85, vec3(1.0), smoothstep(0.1, 0.9, up));
	// night: dark, sky-tinted silhouettes with a faint moonlit top
	vec3 deep = mix(vec3(0.05, 0.06, 0.12), sky_tint * 0.3, 0.4);
	vec3 nite = mix(deep, deep * 2.2 + vec3(0.05, 0.06, 0.1), smoothstep(0.55, 1.0, up));
	vec3 c = mix(day, nite, night);
	ALBEDO = c * mix(1.0, 0.3, night);
	ROUGHNESS = 1.0;
	SPECULAR = 0.0;
	EMISSION = c * mix(0.35, 0.6, night);
}

void light() {
	float wrap = clamp((dot(NORMAL, LIGHT) + 0.7) / 1.7, 0.0, 1.0);
	DIFFUSE_LIGHT += wrap * ATTENUATION * LIGHT_COLOR / PI;
}
