// Shared stylized lighting for every custom shader (terrain, plants, rocks, objects), so all
// assets sit in one consistent, bright, painterly light:
//  - a soft two-tone ramp instead of physically based falloff (no harsh terminators),
//  - shadowed sides tinted by the sky colour (uw_shade) rather than going grey,
//  - a faint rim of light on silhouettes so shapes read against the ground.
// The environment's ambient light is also set from the sky colour in main.gd, so imported
// glTF scenes using standard materials get the same shadow tint.
global uniform vec3 uw_shade;   // sky-tinted colour of the shaded side
global uniform float uw_rim;    // rim-light strength
global uniform float uw_night;  // 0 day .. 1 night

vec3 uw_rim_emission(vec3 albedo, vec3 normal, vec3 view) {
	float f = pow(1.0 - clamp(dot(normal, view), 0.0, 1.0), 4.0);
	return albedo * f * uw_rim * mix(1.0, 0.5, uw_night);
}

void uw_light(vec3 normal, vec3 light, float attenuation, vec3 light_color, inout vec3 diffuse, float softness) {
	float ndl = dot(normal, light);
	// ramp: shaded below ~0, fully lit above ~0.3; softness widens it for foliage
	float lit = smoothstep(-0.15 - softness, 0.3 + softness * 0.5, ndl);
	float a = smoothstep(0.0, 0.6, attenuation);  // soften shadow edges slightly
	diffuse += light_color * lit * a * (1.0 / 3.14159);
}
