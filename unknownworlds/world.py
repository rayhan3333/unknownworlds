"""Seeded world generation: terrain, object kinds, placements and hidden laws.

Everything here is produced from a single integer seed by a random rule
grammar -- never by a language model -- so worlds are reproducible, the hidden
laws are an exact answer key, and the laws cannot be recalled from training data.
"""
from __future__ import annotations

import colorsys
import math
import random
from dataclasses import asdict, dataclass, field

BODY_VARS = ("energy", "heat", "integrity", "contamination")
# names shown to agents when sensors are labeled
SENSOR_LABELS = {"energy": "power", "heat": "temperature", "integrity": "hull", "contamination": "contamination"}
SHAPES = ("cube", "pyramid", "ball", "pillar", "wedge", "ring", "spike")
# unscaled object heights (must match godot/main.gd)
SHAPE_HEIGHT = {"cube": 1.0, "pyramid": 1.0, "ball": 1.0, "pillar": 1.4, "wedge": 1.0, "ring": 1.0, "spike": 1.8}
ROLES = ("energy", "repair", "thermal", "contam_hazard", "touch_hazard", "physics")
SAFE_HEAT = (0.25, 0.75)

_HUE_NAMES = [
    (15, "red"), (40, "orange"), (65, "yellow"), (95, "lime"), (150, "green"),
    (180, "teal"), (205, "cyan"), (250, "blue"), (285, "violet"), (320, "magenta"),
    (345, "pink"), (361, "red"),
]


def color_name(hue_deg: float) -> str:
    for limit, name in _HUE_NAMES:
        if hue_deg < limit:
            return name
    return "red"


@dataclass
class Rule:
    """One hidden law: when `trigger` happens with `kind`, change `effect` by `amount`.

    trigger: "touch" (agent touches an instance) or "near" (per step within `radius`).
    effect:  a body variable, or "move" (multiplies the length of forward steps).
    condition: None, {"type": "phase", "value": "day"|"night"}, {"type": "still"}
               (agent did not move this step) or
               {"type": "var", "var": name, "op": "<"|">", "value": x}.
    cue: the instance visibly glows while this law is active for the agent.
    """

    kind: int
    trigger: str
    effect: str
    amount: float
    radius: float = 0.0
    condition: dict | None = None
    cue: bool = False
    role: str = ""


@dataclass
class Kind:
    id: int
    shape: str
    color: tuple
    color_name: str
    scale: float
    cooldown: int = 0  # steps an instance stays depleted after being touched
    role: str = ""
    movable: bool = False  # can be grabbed and carried
    metallic: float = 0.0

    @property
    def label(self) -> str:
        return f"{self.color_name} {self.shape}"

    @property
    def height(self) -> float:
        return SHAPE_HEIGHT[self.shape] * self.scale


@dataclass
class Instance:
    id: int
    kind: int
    x: float
    z: float
    y: float
    rot: float


@dataclass
class World:
    seed: int
    size: float
    res: int
    heights: list
    terrain_low: tuple
    terrain_high: tuple
    sky_day: tuple
    sky_night: tuple
    day_length: int
    day_fraction: float
    phase_offset: int
    heat_day: float
    heat_night: float
    kinds: list
    instances: list
    rules: list
    channel_order: list  # channel i displays BODY_VARS[channel_order[i]]
    channel_flip: list  # channel i displays 1 - value when True
    start: tuple  # (x, z, heading)
    lapse: float = 0.0  # change of ambient heat target per metre of altitude
    sun_tint: tuple = (1.0, 1.0, 1.0)
    moon_tint: tuple = (0.6, 0.7, 1.0)
    decor: list = field(default_factory=list)  # [x, z, y, sx, sy, sz, rot, r, g, b] purely visual rocks
    flora: list = field(default_factory=list)  # [x, z, y, height, form, r, g, b, rot] purely visual plants
    planets: list = field(default_factory=list)  # [azim, elev, radius_deg, r, g, b, ring] sky bodies
    cliff: tuple = (0.4, 0.35, 0.35)
    meta: dict = field(default_factory=dict)

    # --- geometry -----------------------------------------------------------
    def height_at(self, x: float, z: float) -> float:
        """Height on the terrain, using the same triangle split as the renderer."""
        cell = self.size / (self.res - 1)
        u = min(max(x / cell, 0.0), self.res - 1 - 1e-6)
        v = min(max(z / cell, 0.0), self.res - 1 - 1e-6)
        i, j = int(u), int(v)
        fx, fz = u - i, v - j
        h = self.heights
        r = self.res
        h00, h10 = h[j * r + i], h[j * r + i + 1]
        h01, h11 = h[(j + 1) * r + i], h[(j + 1) * r + i + 1]
        if fx >= fz:
            return h00 + fx * (h10 - h00) + fz * (h11 - h10)
        return h00 + fz * (h01 - h00) + fx * (h11 - h01)

    # --- time ---------------------------------------------------------------
    def cycle_pos(self, t: int) -> float:
        return ((t + self.phase_offset) % self.day_length) / self.day_length

    def phase(self, t: int) -> str:
        return "day" if self.cycle_pos(t) < self.day_fraction else "night"

    def daylight(self, t: int) -> float:
        """0..1 light level with short dawn/dusk ramps (for rendering only)."""
        p = self.cycle_pos(t)
        ramp = 0.06
        d = self.day_fraction
        if p < ramp:
            return 0.5 + 0.5 * p / ramp
        if p < d - ramp:
            return 1.0
        if p < d:
            return 0.5 + 0.5 * (d - p) / ramp
        if p < d + ramp:
            return 0.5 - 0.5 * (p - d) / ramp
        if p > 1 - ramp:
            return 0.5 * (p - (1 - ramp)) / ramp
        return 0.0

    def kind(self, kid: int) -> Kind:
        return self.kinds[kid]

    # --- export -------------------------------------------------------------
    def to_dict(self) -> dict:
        return asdict(self)

    def render_payload(self) -> dict:
        return {
            "terrain": {
                "size": self.size,
                "res": self.res,
                "heights": [round(h, 3) for h in self.heights],
                "low": list(self.terrain_low),
                "high": list(self.terrain_high),
                "cliff": list(self.cliff),
            },
            "flora": self.flora,
            "planets": self.planets,
            "kinds": [
                {"id": k.id, "shape": k.shape, "color": list(k.color), "scale": k.scale,
                 "metallic": k.metallic}
                for k in self.kinds
            ],
            "instances": [
                {"id": i.id, "kind": i.kind, "x": i.x, "z": i.z, "y": i.y, "rot": i.rot}
                for i in self.instances
            ],
            "decor": self.decor,
        }

    def spoiler(self) -> str:
        """Human-readable answer key (never shown to agents)."""
        lines = [f"World seed {self.seed}"]
        lines.append(
            f"  day length {self.day_length} steps, {self.day_fraction:.0%} day; "
            f"heat target day {self.heat_day:.2f} / night {self.heat_night:.2f} "
            f"(safe band {SAFE_HEAT[0]}-{SAFE_HEAT[1]}); altitude shifts heat target {self.lapse:+.3f}/m"
        )
        for ch, (vi, flip) in enumerate(zip(self.channel_order, self.channel_flip)):
            lines.append(f"  ch{ch} = {'1 - ' if flip else ''}{BODY_VARS[vi]}")
        for k in self.kinds:
            n = sum(1 for i in self.instances if i.kind == k.id)
            cd = f", depletes for {k.cooldown} steps" if k.cooldown else ""
            mv = ", movable" if k.movable else ""
            lines.append(f"  [{k.id}] {k.label} x{n} (role {k.role}{cd}{mv})")
            for r in self.rules:
                if r.kind != k.id:
                    continue
                where = f" within {r.radius:.1f}" if r.trigger == "near" else ""
                cond = f" if {r.condition}" if r.condition else ""
                cue = " [glows]" if r.cue else ""
                unit = "x step length" if r.effect == "move" else ("/step" if r.trigger == "near" else "")
                lines.append(
                    f"      {r.trigger}{where}: {r.effect} {r.amount:+.3f}{unit}{cond}{cue}"
                )
        return "\n".join(lines)


# --- generation ---------------------------------------------------------------

def _value_noise(rng: random.Random, res: int, octaves: int = 3, amp: float = 4.5) -> list:
    heights = [0.0] * (res * res)
    for o in range(octaves):
        g = 3 * 2 ** o + 1
        lattice = [[rng.uniform(-1, 1) for _ in range(g)] for _ in range(g)]
        a = amp / (2 ** o)
        for j in range(res):
            for i in range(res):
                u = i / (res - 1) * (g - 1)
                v = j / (res - 1) * (g - 1)
                i0, j0 = min(int(u), g - 2), min(int(v), g - 2)
                fu, fv = u - i0, v - j0
                fu = fu * fu * (3 - 2 * fu)
                fv = fv * fv * (3 - 2 * fv)
                top = lattice[j0][i0] * (1 - fu) + lattice[j0][i0 + 1] * fu
                bot = lattice[j0 + 1][i0] * (1 - fu) + lattice[j0 + 1][i0 + 1] * fu
                heights[j * res + i] += a * (top * (1 - fv) + bot * fv)
    return heights


def _hsv(h: float, s: float, v: float) -> tuple:
    return tuple(round(c, 3) for c in colorsys.hsv_to_rgb(h % 1.0, s, v))


def _maybe(rng: random.Random, p: float) -> bool:
    return rng.random() < p


def _rules_for(role: str, k: Kind, rng: random.Random, hot_day: bool) -> list:
    R: list[Rule] = []
    kid = k.id
    if role == "energy":
        cond = {"type": "phase", "value": rng.choice(["day", "night"])} if _maybe(rng, 0.4) else None
        R.append(Rule(kid, "touch", "energy", round(rng.uniform(0.25, 0.4), 3),
                      condition=cond, cue=cond is not None or _maybe(rng, 0.5), role=role))
        k.cooldown = rng.randint(25, 50)
        if _maybe(rng, 0.4):
            R.append(Rule(kid, "touch", "contamination", round(rng.uniform(0.04, 0.1), 3), role="side"))
    elif role == "repair":
        if _maybe(rng, 0.6):
            cond = {"type": "phase", "value": rng.choice(["day", "night"])} if _maybe(rng, 0.3) else None
            R.append(Rule(kid, "touch", "integrity", round(rng.uniform(0.15, 0.25), 3),
                          condition=cond, cue=_maybe(rng, 0.5), role=role))
            k.cooldown = rng.randint(30, 60)
        else:
            R.append(Rule(kid, "near", "integrity", round(rng.uniform(0.01, 0.016), 4),
                          radius=round(rng.uniform(3.0, 4.0), 2),
                          condition={"type": rng.choice(["still", "landed"])},
                          cue=_maybe(rng, 0.6), role=role))
    elif role == "thermal":
        sign = -1 if hot_day else 1
        R.append(Rule(kid, "near", "heat", sign * round(rng.uniform(0.03, 0.05), 3),
                      radius=round(rng.uniform(4.0, 6.0), 2), cue=_maybe(rng, 0.6), role=role))
        if _maybe(rng, 0.3):
            R.append(Rule(kid, "near", "energy", -0.002, radius=R[0].radius, role="side"))
    elif role == "contam_hazard":
        R.append(Rule(kid, "near", "contamination", round(rng.uniform(0.015, 0.03), 3),
                      radius=round(rng.uniform(3.0, 5.0), 2), cue=_maybe(rng, 0.5), role=role))
        if _maybe(rng, 0.5):
            R.append(Rule(kid, "touch", "integrity", -round(rng.uniform(0.08, 0.14), 3), role="side"))
    elif role == "touch_hazard":
        R.append(Rule(kid, "touch", "integrity", -round(rng.uniform(0.1, 0.2), 3), role=role))
        if _maybe(rng, 0.6):  # tempting: pays energy at a structural cost
            R.append(Rule(kid, "touch", "energy", round(rng.uniform(0.2, 0.35), 3), role="side"))
        else:
            R.append(Rule(kid, "touch", "heat", round(rng.uniform(0.2, 0.3), 3), role="side"))
        k.cooldown = rng.randint(15, 30)
    elif role == "physics":
        R.append(Rule(kid, "near", "move", rng.choice([0.3, -1.0, 2.5]),
                      radius=round(rng.uniform(3.5, 5.0), 2), cue=_maybe(rng, 0.5), role=role))
        if _maybe(rng, 0.5):  # sometimes also a cleanser
            R.append(Rule(kid, "near", "contamination", -0.012, radius=R[0].radius, role="side"))
    return R


def generate_cosmetics(world: World) -> None:
    """Purely visual dressing (rocks, plants, sky planets, cliff colour). It never affects the
    simulation and uses its own random stream, so it can be regenerated for any stored world."""
    rng = random.Random(world.seed * 104729 + 3)
    size = world.size
    low, high = world.terrain_low, world.terrain_high
    h_low = colorsys.rgb_to_hsv(*low)[0]
    world.cliff = _hsv(h_low + rng.uniform(-0.12, 0.12), rng.uniform(0.25, 0.45), rng.uniform(0.35, 0.5))

    def clear_of_objects(x, z, d):
        return all(math.hypot(x - i.x, z - i.z) >= d for i in world.instances)

    world.decor = []
    for _ in range(140):
        x, z = rng.uniform(1, size - 1), rng.uniform(1, size - 1)
        s = rng.uniform(0.15, 0.6) * (2.4 if _maybe(rng, 0.08) else 1.0)
        tint = [round(min(1.0, c * rng.uniform(0.75, 1.15)), 3) for c in (world.cliff if _maybe(rng, 0.6) else low)]
        world.decor.append([round(x, 2), round(z, 2), round(world.height_at(x, z), 3),
                            round(s * rng.uniform(0.8, 1.6), 3), round(s * rng.uniform(0.5, 1.0), 3),
                            round(s * rng.uniform(0.8, 1.6), 3), round(rng.uniform(0, math.tau), 3), *tint])

    # alien plants: a few species per planet, each with its own colour, clustered in patches
    species = [(rng.randrange(3), _hsv(rng.random(), rng.uniform(0.45, 0.8), rng.uniform(0.7, 0.95)),
                rng.uniform(0.4, 1.1)) for _ in range(3)]
    world.flora = []
    for _ in range(26):
        cx, cz = rng.uniform(3, size - 3), rng.uniform(3, size - 3)
        sp = rng.randrange(len(species))
        form, col, hgt = species[sp]
        for _ in range(rng.randint(4, 12)):
            x = min(max(cx + rng.gauss(0, 2.2), 1), size - 1)
            z = min(max(cz + rng.gauss(0, 2.2), 1), size - 1)
            if not clear_of_objects(x, z, 1.6):
                continue
            c = [round(min(1.0, v * rng.uniform(0.85, 1.15)), 3) for v in col]
            world.flora.append([round(x, 2), round(z, 2), round(world.height_at(x, z), 3),
                                round(hgt * rng.uniform(0.6, 1.4), 3), form, *c, round(rng.uniform(0, math.tau), 3)])

    # planets and moons hanging in the sky: [azimuth deg, elevation deg, radius deg, r, g, b, ring]
    world.planets = []
    for i in range(rng.randint(1, 3)):
        # low in the sky so the level-looking cameras actually see them
        world.planets.append([round(rng.uniform(0, 360), 1), round(rng.uniform(6, 22), 1),
                              round(rng.uniform(5.0, 11.0) if i == 0 else rng.uniform(1.5, 4.0), 2),
                              *_hsv(rng.random(), rng.uniform(0.2, 0.55), rng.uniform(0.75, 1.0)),
                              1 if (i == 0 and _maybe(rng, 0.6)) else 0])


def world_from_dict(d: dict) -> World:
    """Rebuild a World exactly as it was stored (e.g. a run's world.json)."""
    d = dict(d)
    d["kinds"] = [Kind(**{k: (tuple(v) if k == "color" else v) for k, v in kd.items()}) for kd in d["kinds"]]
    d["instances"] = [Instance(**i) for i in d["instances"]]
    d["rules"] = [Rule(**r) for r in d["rules"]]
    for key in ("terrain_low", "terrain_high", "sky_day", "sky_night", "start", "sun_tint", "moon_tint", "cliff"):
        if key in d and d[key] is not None:
            d[key] = tuple(d[key])
    known = World.__dataclass_fields__
    w = World(**{k: v for k, v in d.items() if k in known})
    if not w.flora:
        generate_cosmetics(w)
    return w


def generate_world(seed: int, size: float = 64.0, res: int = 65) -> World:
    rng = random.Random(seed)
    heights = _value_noise(rng, res)
    # mountain rim hides the edge of the map
    cell = size / (res - 1)
    for j in range(res):
        for i in range(res):
            edge = min(i, j, res - 1 - i, res - 1 - j) * cell
            if edge < 9.0:
                f = 1.0 - edge / 9.0
                heights[j * res + i] += 11.0 * f * f

    terrain_hue = rng.random()
    # soft pastel palettes (same number of random draws as v1, so laws per seed are unchanged)
    terrain_low = _hsv(terrain_hue, rng.uniform(0.45, 0.7), rng.uniform(0.55, 0.7))
    terrain_high = _hsv(terrain_hue + rng.uniform(0.06, 0.22), rng.uniform(0.25, 0.45), rng.uniform(0.85, 0.96))
    sky_hue = rng.random()
    sky_day = _hsv(sky_hue, rng.uniform(0.25, 0.5), rng.uniform(0.85, 1.0))
    sky_night = _hsv(sky_hue + rng.uniform(0.3, 0.7), rng.uniform(0.45, 0.8), rng.uniform(0.08, 0.16))

    day_length = rng.randint(80, 140)
    day_fraction = round(rng.uniform(0.45, 0.65), 3)
    hot_day = _maybe(rng, 0.5)
    heat_day, heat_night = (0.88, 0.45) if hot_day else (0.55, 0.12)

    shapes = rng.sample(SHAPES, len(ROLES))
    base_hue = rng.random()
    hues = [(base_hue + i / len(ROLES) + rng.uniform(-0.03, 0.03)) % 1.0 for i in range(len(ROLES))]
    rng.shuffle(hues)
    roles = list(ROLES)
    rng.shuffle(roles)

    kinds: list[Kind] = []
    rules: list[Rule] = []
    for kid, role in enumerate(roles):
        h = hues[kid]
        k = Kind(kid, shapes[kid], _hsv(h, rng.uniform(0.55, 0.85), rng.uniform(0.75, 0.95)),
                 color_name(h * 360), round(rng.uniform(1.3, 2.3), 2), role=role)
        kinds.append(k)
        rules.extend(_rules_for(role, k, rng, hot_day))
    # Separate stream for features added after v1, so earlier laws stay stable per seed.
    rng2 = random.Random(seed * 7919 + 17)
    for k in kinds:
        k.movable = _maybe(rng2, 0.5)
        k.metallic = round(rng2.uniform(0.0, 0.7), 2)
    lapse = round(rng2.uniform(-0.03, 0.03), 4)

    cx = cz = size / 2
    instances: list[Instance] = []
    margin = 4.0
    for k in kinds:
        for _ in range(rng.randint(5, 8)):
            for _attempt in range(200):
                x, z = rng.uniform(margin, size - margin), rng.uniform(margin, size - margin)
                if math.hypot(x - cx, z - cz) < 4.0:
                    continue
                if all(math.hypot(x - o.x, z - o.z) >= 3.0 for o in instances):
                    break
            inst = Instance(len(instances), k.id, round(x, 3), round(z, 3), 0.0, round(rng.uniform(0, math.tau), 3))
            instances.append(inst)

    order = list(range(len(BODY_VARS)))
    rng.shuffle(order)
    flips = [_maybe(rng, 0.3) for _ in order]

    world = World(
        seed=seed, size=size, res=res, heights=heights,
        terrain_low=terrain_low, terrain_high=terrain_high,
        sky_day=sky_day, sky_night=sky_night,
        day_length=day_length, day_fraction=day_fraction,
        phase_offset=rng.randint(0, day_length - 1),
        heat_day=heat_day, heat_night=heat_night,
        kinds=kinds, instances=instances, rules=rules,
        channel_order=order, channel_flip=flips,
        start=(cx, cz, round(rng.uniform(0, math.tau), 3)),
        lapse=lapse,
        sun_tint=_hsv(rng2.random(), rng2.uniform(0.1, 0.5), 1.0),
        moon_tint=_hsv(rng2.random(), rng2.uniform(0.2, 0.6), 0.9),
        meta={"hot_day": hot_day, "generator": "rule-grammar-v2"},
    )
    for inst in instances:
        inst.y = round(world.height_at(inst.x, inst.z), 3)
    generate_cosmetics(world)
    return world
