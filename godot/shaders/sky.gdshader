// Alien sky: soft gradient, sun/moon disc with halo, stars at night and
// large shaded planets (optionally ringed) hanging above the horizon.
shader_type sky;

uniform vec3 top_col : source_color = vec3(0.4, 0.6, 1.0);
uniform vec3 horizon_col : source_color = vec3(0.8, 0.9, 1.0);
uniform vec3 ground_col : source_color = vec3(0.3, 0.3, 0.3);
uniform vec3 sun_dir = vec3(0.0, 1.0, 0.0);   // towards the sun / moon
uniform vec3 sun_col : source_color = vec3(1.0);
uniform float sun_size = 0.03;
uniform float stars = 0.0;
uniform int planet_count = 0;
uniform vec4 planet_dir[3];   // xyz direction, w radius (radians)
uniform vec4 planet_col[3];   // rgb, a = has ring

float hash3(vec3 p) { return fract(sin(dot(p, vec3(12.9898, 78.233, 37.719))) * 43758.5453); }
vec3 hash33(vec3 p) {
	p = vec3(dot(p, vec3(127.1, 311.7, 74.7)), dot(p, vec3(269.5, 183.3, 246.1)), dot(p, vec3(113.5, 271.9, 124.6)));
	return fract(sin(p) * 43758.5453);
}
float vnoise3(vec3 p) {
	vec3 i = floor(p);
	vec3 f = fract(p);
	f = f * f * (3.0 - 2.0 * f);
	return mix(mix(mix(hash3(i), hash3(i + vec3(1, 0, 0)), f.x), mix(hash3(i + vec3(0, 1, 0)), hash3(i + vec3(1, 1, 0)), f.x), f.y),
		mix(mix(hash3(i + vec3(0, 0, 1)), hash3(i + vec3(1, 0, 1)), f.x), mix(hash3(i + vec3(0, 1, 1)), hash3(i + vec3(1, 1, 1)), f.x), f.y), f.z);
}
vec3 hue_shift(vec3 c, float h) {
	const vec3 k = vec3(0.57735);
	float ca = cos(h * 6.2831853);
	return c * ca + cross(k, c) * sin(h * 6.2831853) + k * dot(k, c) * (1.0 - ca);
}
// Faceted nebula: the sky is split into Voronoi cells (flat polygons) whose colours follow a
// slow nebula noise, giving a low-poly painted night sky.
vec3 nebula(vec3 d, vec3 base) {
	vec3 p = d * 7.0;
	vec3 ip = floor(p);
	float best = 9.0;
	vec3 centre = vec3(0.0);
	for (int x = -1; x <= 1; x++) for (int y = -1; y <= 1; y++) for (int z = -1; z <= 1; z++) {
		vec3 cell = ip + vec3(float(x), float(y), float(z));
		vec3 fp = cell + hash33(cell);
		float dd = length(fp - p);
		if (dd < best) { best = dd; centre = fp; }
	}
	vec3 q = normalize(centre);
	float n = vnoise3(q * 2.2) * 0.65 + vnoise3(q * 5.0) * 0.35;
	float m = vnoise3(q * 1.6 + 7.3);
	vec3 a = base * 1.8 + vec3(0.02, 0.0, 0.05);
	vec3 b = hue_shift(base, 0.42) * 2.4;
	vec3 col = mix(base * 0.7, mix(a, b, smoothstep(0.35, 0.75, m)), smoothstep(0.3, 0.8, n));
	return col * (0.85 + 0.3 * hash3(centre));
}

void sky() {
	vec3 d = EYEDIR;
	float y = d.y;
	vec3 c = mix(horizon_col, top_col, smoothstep(-0.02, 0.55, y));
	c = mix(c, ground_col, smoothstep(0.0, -0.25, y));

	// faceted nebula at night
	if (stars > 0.0) {
		c = mix(c, nebula(d, top_col), stars * smoothstep(-0.08, 0.15, y));
	}

	// stars
	vec3 sp = d * 180.0;
	vec3 cell = floor(sp);
	float h = hash3(cell);
	float s = step(0.9955, h) * smoothstep(0.45, 0.0, length(fract(sp) - 0.5));
	float twinkle = 0.6 + 0.4 * sin(TIME * 2.0 + h * 50.0);
	c += vec3(s * twinkle) * stars * smoothstep(-0.05, 0.2, y);

	// planets
	vec3 sd = normalize(sun_dir);
	for (int i = 0; i < 3; i++) {
		if (i >= planet_count) break;
		vec3 pd = normalize(planet_dir[i].xyz);
		float r = planet_dir[i].w;
		vec3 t1 = normalize(cross(pd, vec3(0.0, 1.0, 0.0001)));
		vec3 t2 = cross(t1, pd);
		vec2 uv = vec2(dot(d, t1), dot(d, t2)) / sin(r);
		float facing = dot(d, pd);
		if (facing <= 0.0) continue;
		float rr = dot(uv, uv);
		// ring (tilted ellipse), drawn behind the planet's upper half
		bool has_ring = planet_col[i].a > 0.5;
		vec2 ruv = vec2(uv.x * 0.94 + uv.y * 0.34, (uv.y * 0.94 - uv.x * 0.34) * 3.6);
		float rl = length(ruv);
		float ring = has_ring ? smoothstep(1.35, 1.42, rl) * smoothstep(2.25, 2.1, rl) : 0.0;
		ring *= 0.55 + 0.25 * sin(rl * 40.0);
		vec3 ring_col = mix(planet_col[i].rgb, vec3(1.0), 0.35);
		if (ruv.y > 0.0) c = mix(c, ring_col, ring * 0.8);
		if (rr < 1.0) {
			float z = sqrt(1.0 - rr);
			vec3 n = normalize(uv.x * t1 + uv.y * t2 - z * pd);
			float lit = clamp(dot(n, sd) * 0.85 + 0.2, 0.04, 1.0);
			float bands = 0.88 + 0.12 * sin(uv.y * 14.0 + sin(uv.x * 5.0) * 1.5);
			vec3 pc = planet_col[i].rgb * lit * bands;
			float edge = smoothstep(1.0, 0.96, rr);
			c = mix(c, pc, edge);
			c += horizon_col * pow(1.0 - z, 3.0) * 0.25 * edge;  // thin atmosphere rim
		}
		if (ruv.y <= 0.0) c = mix(c, ring_col, ring * 0.8);
	}

	// sun or moon disc with a soft halo
	float sd_dot = dot(d, sd);
	float disc = smoothstep(cos(sun_size), cos(sun_size * 0.85), sd_dot);
	float halo = pow(max(sd_dot, 0.0), 24.0) * 0.35 + pow(max(sd_dot, 0.0), 300.0) * 0.6;
	c += sun_col * (disc * 3.0 + halo) * smoothstep(-0.05, 0.02, y);

	COLOR = c;
}
