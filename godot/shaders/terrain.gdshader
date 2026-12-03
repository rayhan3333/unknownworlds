// Stylized terrain: smooth surfaces, soft height bands, cliff tint on slopes,
// broad colour variation and wrapped (soft) diffuse lighting.
shader_type spatial;
render_mode cull_disabled;

uniform vec3 low_col : source_color;
uniform vec3 high_col : source_color;
uniform vec3 cliff_col : source_color;
uniform float h_min = 0.0;
uniform float h_max = 10.0;
uniform vec3 fill_col : source_color = vec3(0.5);  // sky-tinted fill so shadows stay colourful
uniform float fill = 0.12;
uniform vec3 patch_col : source_color = vec3(0.5);  // second carpet hue, in broad patches
uniform float patch_amt = 0.0;
uniform float patch_seed = 0.0;

varying vec3 wpos;
varying vec3 wnorm;

float hash2(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float vnoise(vec2 p) {
	vec2 i = floor(p);
	vec2 f = fract(p);
	f = f * f * (3.0 - 2.0 * f);
	return mix(mix(hash2(i), hash2(i + vec2(1, 0)), f.x),
		mix(hash2(i + vec2(0, 1)), hash2(i + vec2(1, 1)), f.x), f.y);
}

void vertex() {
	wpos = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
	wnorm = normalize((MODEL_MATRIX * vec4(NORMAL, 0.0)).xyz);
}

void fragment() {
	float n = vnoise(wpos.xz * 0.08) * 0.6 + vnoise(wpos.xz * 0.35) * 0.4;
	float h = clamp((wpos.y - h_min) / max(h_max - h_min, 0.01) + (n - 0.5) * 0.18, 0.0, 1.0);
	float bands = 7.0;
	float hb = mix(h, floor(h * bands + 0.5) / bands, 0.45);  // soft terracing of colour
	vec3 c = mix(low_col, high_col, smoothstep(0.0, 1.0, hb));
	float slope = 1.0 - clamp(wnorm.y, 0.0, 1.0);
	float pn = vnoise(wpos.xz * 0.06 + patch_seed) * 0.7 + vnoise(wpos.xz * 0.17 - patch_seed) * 0.3;
	c = mix(c, patch_col, patch_amt * smoothstep(0.45, 0.6, pn));
	c = mix(c, cliff_col, smoothstep(0.18, 0.42, slope) * (1.0 - patch_amt * 0.6));
	vec2 rp = mat2(vec2(0.8, 0.6), vec2(-0.6, 0.8)) * wpos.xz;
	c *= 0.96 + 0.08 * (vnoise(rp * 0.9) * 0.6 + vnoise(rp * 2.3) * 0.4);  // soft grain
	ALBEDO = c;
	EMISSION = c * fill_col * fill;
	ROUGHNESS = 0.95;
	SPECULAR = 0.15;
}

void light() {
	float ndl = dot(NORMAL, LIGHT);
	float wrap = clamp((ndl + 0.6) / 1.6, 0.0, 1.0);
	DIFFUSE_LIGHT += wrap * ATTENUATION * LIGHT_COLOR / PI;
}
