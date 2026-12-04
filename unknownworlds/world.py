"""Seeded world generation: terrain, object kinds, placements and hidden laws.

Everything here is produced from a single integer seed by a random rule
grammar -- never by a language model -- so worlds are reproducible, the hidden
laws are an exact answer key, and the laws cannot be recalled from training data.
"""
from __future__ import annotations

import colorsys
import json
import math
import random
from pathlib import Path
from dataclasses import asdict, dataclass, field

BODY_VARS = ("energy", "heat", "integrity", "contamination")
# names shown to agents when sensors are labeled
SENSOR_LABELS = {"energy": "power", "heat": "temperature", "integrity": "hull", "contamination": "contamination"}
# Alien specimen models built in godot/main.gd. Order and count must stay fixed: the law
# generator samples from this tuple, so changing it would change every seed's laws.
SHAPES = ("totem", "vent", "pod", "obelisk", "coral", "arch", "urchin")
# names used before the themed models; old saved worlds are mapped on load
OLD_SHAPES = dict(zip(("cube", "pyramid", "ball", "pillar", "wedge", "ring", "spike"), SHAPES))
# unscaled object heights (must match godot/main.gd)
# what each shape looks like on screen (the renderer draws them as alien flora); used in object names
SHAPE_DISPLAY = {"totem": "flower spike", "vent": "leaf rosette", "pod": "mushroom cluster", "obelisk": "crystal",
                 "coral": "coral tree", "arch": "blossom tree", "urchin": "flowering bush"}
SHAPE_HEIGHT = {"totem": 1.8, "vent": 1.1, "pod": 1.6, "obelisk": 2.1, "coral": 1.8, "arch": 1.6, "urchin": 1.15}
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
        return f"{self.color_name} {SHAPE_DISPLAY.get(self.shape, self.shape)}"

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
    decor: list = field(default_factory=list)  # [x, z, y, size, rot, r, g, b, model] purely visual rocks
    flora: list = field(default_factory=list)  # [x, z, y, height, form, r, g, b, rot, model] purely visual plants
    clouds: list = field(default_factory=list)  # [x, z, altitude, size, rot, model] drifting clouds
    biome: str = ""  # meadow / fungal / barrens / taiga (procedural worlds; purely visual)
    grass: dict | None = None  # ground-cover carpet spec (procedural worlds), scattered by the renderer
    planets: list = field(default_factory=list)  # [azim, elev, radius_deg, r, g, b, ring] sky bodies
    cliff: tuple = (0.4, 0.35, 0.35)
    accent_shift: float = 0.4  # hue offset of mushroom-cap / crystal accents
    base: str | None = None  # hand-made scene used as terrain (see unknownworlds/bases), or None
    base_offset: list = field(default_factory=lambda: [0.0, 0.0, 0.0])  # scene -> world translation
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
            "clouds": self.clouds,
            "grass": self.grass,
            "base": {"name": self.base, "offset": self.base_offset} if self.base else None,
            "start": list(self.start[:2]),
            "accent_shift": self.accent_shift,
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


# Low-poly models (Kenney Nature/Space kits, Quaternius clouds: CC0) live in godot/assets.
# Godot recolours them per world: foliage takes the species colour, caps and crystals a
# hue-shifted accent that glows at night, rock takes the instance tint.
FLORA_MODELS = {
    "tree": ["nature/tree_plateau", "nature/tree_fat", "nature/tree_cone", "nature/tree_pineRoundC",
             "nature/tree_pineRoundE", "nature/tree_palmDetailedTall", "nature/tree_palmBend",
             "nature/tree_blocks", "nature/tree_detailed", "nature/tree_thin", "nature/tree_oak"],
    "mushroom": ["nature/mushroom_redTall", "nature/mushroom_tanTall", "nature/mushroom_redGroup",
                 "nature/mushroom_tanGroup", "nature/mushroom_red"],
    "cactus": ["nature/cactus_tall", "nature/cactus_short"],
    "shrub": ["nature/plant_bushLarge", "nature/plant_bushDetailed", "nature/plant_bushLargeTriangle",
              "nature/plant_flatTall"],
    "crystal": ["space/rock_crystals", "space/rock_crystalsLargeB"],
}
# (category, height range in metres, plants per patch)
FLORA_SIZES = {"tree": (3.2, 5.5, (1, 3)), "mushroom": (0.7, 1.9, (3, 9)), "cactus": (0.9, 2.2, (2, 6)),
               "shrub": (0.45, 1.0, (4, 12)), "crystal": (0.8, 1.9, (2, 6))}
ROCK_MODELS = ["nature/rock_largeA", "nature/rock_largeB", "nature/rock_largeC", "nature/rock_largeD",
               "nature/rock_largeE", "nature/rock_largeF", "nature/rock_smallA", "nature/rock_smallC",
               "nature/rock_smallE", "nature/rock_smallG", "nature/rock_smallI", "nature/rock_smallFlatA",
               "nature/rock_smallFlatB", "nature/stone_largeA", "nature/stone_largeB", "nature/stone_largeC",
               "nature/stone_largeD", "space/rock", "space/rock_largeA", "space/rock_largeB",
               "space/rocks_smallA", "space/rocks_smallB", "space/meteor", "space/meteor_detailed",
               "space/meteor_half"]
TALL_ROCK_MODELS = ["nature/stone_tallA", "nature/stone_tallB", "nature/stone_tallC", "nature/stone_tallE",
                    "nature/stone_tallG", "nature/stone_tallI"]
CRATER_MODELS = ["space/crater", "space/craterLarge"]
CLOUD_MODELS = ["clouds/cloud_0", "clouds/cloud_1", "clouds/cloud_2", "clouds/cloud_3", "clouds/cloud_4"]

# Open "meadow" planets: Quaternius Stylized Nature MegaKit (CC0), recoloured per world into
# vivid alien palettes. (category, models, height range m, plants per patch, spacing m)
# Scenery only: the models used for specimens (see SPECIMEN_MODELS in godot/main.gd) are left out so
# the objects with laws never blend into the plants around them. The one shared model, Mushroom_Common,
# grows only in fungal groves and only giant (scale 2.4), far bigger than any specimen.
MEADOW_FLORA = [
    ("conifer", ["meadow/Pine_1", "meadow/Pine_2", "meadow/Pine_3", "meadow/Pine_4", "meadow/Pine_5"],
     (6.0, 11.0), (2, 5), 3.5),
    ("tree", ["meadow/CommonTree_1", "meadow/CommonTree_2", "meadow/CommonTree_3", "meadow/TwistedTree_1",
              "meadow/TwistedTree_3"], (4.5, 8.0), (1, 3), 3.5),
    ("giant", ["meadow/Fern_1"], (1.1, 2.0), (2, 5), 2.2),
    ("bloom", ["meadow/Flower_3_Group", "meadow/Flower_4_Group"], (0.9, 1.8), (3, 7), 1.4),
    ("shroom", ["meadow/Mushroom_Common"], (0.9, 2.6), (2, 6), 1.5),
    ("bush", ["meadow/Bush_Common"], (0.9, 1.6), (3, 7), 1.5),
    ("titan", ["meadow/Flower_3_Group", "meadow/Flower_4_Group"], (2.6, 4.2), (1, 3), 3.0),
    ("crystal", ["space/rock_crystals", "space/rock_crystalsLargeB"],
     (1.2, 3.2), (2, 6), 1.8),
    ("spire", ["nature/stone_tallA", "nature/stone_tallB", "nature/stone_tallC", "nature/stone_tallG"],
     (2.5, 6.0), (1, 3), 2.5),
]
FLORA_BY_CAT = {c[0]: c for c in MEADOW_FLORA}
# Biomes: which plant categories grow, which are the big "landmark" ones, how many landmark /
# understorey patches, how thick the grass is, and how saturated the ground is.
BIOMES = {
    "meadow": dict(big=["conifer", "tree", "titan"], small=["giant", "bloom", "bush"], patches=(12, 22),
                   density=(3.5, 4.5), grass_h=(0.35, 0.6), rocks=70, ground_sat=1.0, scale={}),
    "fungal": dict(big=["shroom", "titan"], small=["giant", "bloom", "bush"], patches=(14, 20),
                   density=(3.0, 4.0), grass_h=(0.3, 0.45), rocks=50, ground_sat=1.0, scale={"shroom": 2.4}),
    "barrens": dict(big=["spire"], small=["giant", "bloom", "bush"], patches=(12, 10),
                    density=(1.4, 2.0), grass_h=(0.2, 0.35), rocks=150, ground_sat=0.35, scale={"spire": 1.2}),
    "taiga": dict(big=["conifer"], small=["bush", "giant", "bloom"], patches=(22, 14),
                  density=(3.0, 4.0), grass_h=(0.4, 0.65), rocks=80, ground_sat=0.9, scale={"conifer": 1.15}),
}
MEADOW_ROCKS = ["meadow/Rock_Medium_1", "meadow/Rock_Medium_2", "meadow/Rock_Medium_3",
                "meadow/Pebble_Round_1", "meadow/Pebble_Round_3"]
MEADOW_GRASS = ["meadow/Grass_Common_Short", "meadow/Grass_Common_Tall", "meadow/Grass_Wispy_Tall",
                "meadow/Clover_1"]
# vivid ground / sky pairings (hue of the grass carpet, hue of the day sky); jittered per world
MEADOW_SCHEMES = [(0.70, 0.52), (0.83, 0.56), (0.92, 0.70), (0.58, 0.50), (0.47, 0.62), (0.08, 0.60),
                  (0.30, 0.56), (0.76, 0.95), (0.97, 0.55), (0.13, 0.66)]


def generate_cosmetics(world: World) -> None:
    """Purely visual dressing (rocks, plants, clouds, sky planets, cliff colour). It never affects
    the simulation and uses its own random stream, so it can be regenerated for any stored world."""
    rng = random.Random(world.seed * 104729 + 3)
    size = world.size
    low, high = world.terrain_low, world.terrain_high
    h_low = colorsys.rgb_to_hsv(*low)[0]
    world.cliff = _hsv(h_low + rng.uniform(-0.12, 0.12), rng.uniform(0.25, 0.45), rng.uniform(0.35, 0.5))
    world.accent_shift = round(rng.choice([0.33, 0.45, 0.55, 0.67]) + rng.uniform(-0.05, 0.05), 3)

    def clear_of_objects(x, z, d):
        if math.hypot(x - world.start[0], z - world.start[1]) < max(d, 2.5):
            return False
        return all(math.hypot(x - i.x, z - i.z) >= d for i in world.instances)

    def tint(base, lo=0.8, hi=1.15):
        return [round(min(1.0, c * rng.uniform(lo, hi)), 3) for c in base]

    world.decor = []
    world.flora = []
    world.grass = None
    if world.base:  # the hand-made scene brings its own rocks and plants
        _sky_dressing(world, rng)
        return
    _meadow(world, rng, clear_of_objects)
    _sky_dressing(world, rng)


def _meadow(world: World, rng: random.Random, clear_of_objects) -> None:
    """Vivid alien meadow: a grass carpet, giant recoloured plants, pale rocks and a saturated sky."""
    size = world.size
    world.biome = rng.choice(["meadow", "meadow", "fungal", "barrens", "taiga"])
    bio = BIOMES[world.biome]
    g_hue, s_hue = rng.choice(MEADOW_SCHEMES)
    g_hue = (g_hue + rng.uniform(-0.03, 0.03)) % 1.0
    s_hue = (s_hue + rng.uniform(-0.03, 0.03)) % 1.0
    # ground and carpet: dark saturated roots, bright tips, a second hue in patches
    gs = bio["ground_sat"]
    world.terrain_low = _hsv(g_hue, rng.uniform(0.62, 0.72) * gs, rng.uniform(0.6, 0.66))
    world.terrain_high = _hsv(g_hue + rng.uniform(-0.04, 0.04), rng.uniform(0.55, 0.65) * gs, rng.uniform(0.7, 0.78))
    world.cliff = _hsv(g_hue + rng.uniform(-0.1, 0.1), rng.uniform(0.2, 0.35), rng.uniform(0.45, 0.6))
    alt_hue = g_hue + rng.choice([-1, 1]) * rng.uniform(0.09, 0.18)
    world.grass = {
        "models": MEADOW_GRASS,
        "root": list(_hsv(g_hue, rng.uniform(0.7, 0.85) * gs, rng.uniform(0.4, 0.48))),
        "tip": list(_hsv(g_hue + rng.uniform(-0.03, 0.03), rng.uniform(0.6, 0.78), rng.uniform(0.72, 0.85))),
        "alt": list(_hsv(alt_hue, rng.uniform(0.6, 0.78), rng.uniform(0.72, 0.85))),
        "density": round(rng.uniform(*bio["density"]), 2),  # clumps per square metre
        "height": round(rng.uniform(*bio["grass_h"]), 2),
        "seed": rng.randrange(1 << 30),
    }
    world.sky_day = _hsv(s_hue, rng.uniform(0.68, 0.85), rng.uniform(0.85, 0.95))
    world.sky_night = _hsv(s_hue + rng.uniform(0.05, 0.15), rng.uniform(0.6, 0.85), rng.uniform(0.1, 0.16))

    # pale rocks, slightly tinted by the sky
    rock_col = _hsv(s_hue + rng.uniform(-0.05, 0.05), rng.uniform(0.08, 0.2), rng.uniform(0.7, 0.85))
    for _ in range(bio["rocks"]):
        x, z = rng.uniform(1, size - 1), rng.uniform(1, size - 1)
        big = _maybe(rng, 0.25)
        s = rng.uniform(1.6, 4.0) if big else rng.uniform(0.3, 1.0)
        model = rng.choice(MEADOW_ROCKS[:3] if big else MEADOW_ROCKS)
        if not clear_of_objects(x, z, 0.8 + s * 0.6):
            continue
        world.decor.append([round(x, 2), round(z, 2), round(world.height_at(x, z), 3), round(s, 3),
                            round(rng.uniform(0, math.tau), 3),
                            *[round(min(1.0, c * rng.uniform(0.9, 1.08)), 3) for c in rock_col], model])

    # plant species: hues spread around the wheel away from the grass, so they pop
    small = rng.sample(bio["small"], min(3, len(bio["small"])))
    cats = [FLORA_BY_CAT[c] for c in bio["big"] + small]
    nbig = len(bio["big"])
    species = []
    # harmonious plant colours: landmarks take the complement of the ground, the understorey one
    # neighbouring accent, with only small jitter per species (no rainbow)
    hue_big = g_hue + 0.5 + rng.uniform(-0.06, 0.06)
    hue_small = g_hue + rng.choice([-1, 1]) * rng.uniform(0.28, 0.38)
    for i, (cat, models, (lo_h, hi_h), per, gap) in enumerate(cats):
        hue = (hue_big if i < nbig else hue_small) + rng.uniform(-0.05, 0.05)
        col = _hsv(hue, rng.uniform(0.55, 0.75), rng.uniform(0.8, 0.95))
        k = bio["scale"].get(cat, 1.0) if i < nbig else 1.0
        species.append((cat, models, col, rng.uniform(lo_h, hi_h) * k, per, gap * min(k, 1.5)))
    sx, sz = world.start[0], world.start[1]
    n_big, n_small = bio["patches"]
    for patch in range(n_big + n_small):
        cx, cz = rng.uniform(2, size - 2), rng.uniform(2, size - 2)
        form = rng.randrange(nbig) if patch < n_big else rng.randrange(nbig, len(species))
        cat, models, col, hgt, per, gap = species[form]
        main = rng.choice(models)
        spread = 4.0 if form < nbig else 2.2
        for _ in range(rng.randint(*per)):
            x = min(max(cx + rng.gauss(0, spread), 1), size - 1)
            z = min(max(cz + rng.gauss(0, spread), 1), size - 1)
            if not clear_of_objects(x, z, gap) or math.hypot(x - sx, z - sz) < (7.0 if form < nbig else 4.5):
                continue
            m = main if _maybe(rng, 0.6) else rng.choice(models)
            world.flora.append([round(x, 2), round(z, 2), round(world.height_at(x, z), 3),
                                round(hgt * rng.uniform(0.75, 1.25), 3), form,
                                *[round(min(1.0, c * rng.uniform(0.88, 1.12)), 3) for c in col],
                                round(rng.uniform(0, math.tau), 3), m])


def _sky_dressing(world: World, rng: random.Random) -> None:
    size = world.size
    top = max(world.heights)
    # low-poly clouds drifting high above the valley (and above any cliffs)
    world.clouds = []
    for _ in range(rng.randint(12, 20)):
        world.clouds.append([round(rng.uniform(-40, size + 40), 1), round(rng.uniform(-40, size + 40), 1),
                             round(max(top + 3, 0) + rng.uniform(5, 16), 1), round(rng.uniform(14, 32), 1),
                             round(rng.uniform(0, math.tau), 3), rng.choice(CLOUD_MODELS)])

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
    d["kinds"] = [Kind(**{k: (tuple(v) if k == "color" else OLD_SHAPES.get(v, v) if k == "shape" else v)
                          for k, v in kd.items()}) for kd in d["kinds"]]
    d["instances"] = [Instance(**i) for i in d["instances"]]
    d["rules"] = [Rule(**r) for r in d["rules"]]
    for key in ("terrain_low", "terrain_high", "sky_day", "sky_night", "start", "sun_tint", "moon_tint", "cliff"):
        if key in d and d[key] is not None:
            d[key] = tuple(d[key])
    known = World.__dataclass_fields__
    w = World(**{k: v for k, v in d.items() if k in known})
    if not w.clouds or (w.flora and not isinstance(w.flora[0][-1], str)) or (w.base is None and not w.grass):
        generate_cosmetics(w)  # older runs stored the previous cosmetic format
    return w


DEFAULT_BASE = None  # open meadow planets; "alien_cave" is the hand-made basin


def load_base(name: str) -> dict:
    """A baked hand-made scene: heightfield, walkable-floor mask and scene offset."""
    return json.loads((Path(__file__).parent / "bases" / f"{name}.json").read_text())


def _apply_base(world: World, name: str) -> None:
    """Swap the procedural terrain for a baked hand-made scene and re-place the start and
    objects on its walkable floor. Uses its own random stream, so the laws are unchanged."""
    b = load_base(name)
    world.base, world.base_offset = name, b["offset"]
    world.size, world.res, world.heights = b["size"], b["res"], b["heights"]
    res, cell = b["res"], b["size"] / (b["res"] - 1)
    floor = [(i * cell, j * cell) for j in range(res) for i in range(res) if b["floor"][j * res + i]]
    # keep away from the floor's edge so objects never sit against a cliff
    fset = {(round(x / cell), round(z / cell)) for x, z in floor}
    inner = [(x, z) for x, z in floor
             if all((round(x / cell) + di, round(z / cell) + dj) in fset for di in (-2, 0, 2) for dj in (-2, 0, 2))]
    cx = sum(x for x, _ in inner) / len(inner)
    cz = sum(z for _, z in inner) / len(inner)
    sx, sz = min(inner, key=lambda p: math.hypot(p[0] - cx, p[1] - cz))
    world.start = (sx, sz, world.start[2])
    # the basin is smaller than a procedural map: keep at most 4 objects per kind
    kept, per = [], {}
    for inst in world.instances:
        per[inst.kind] = per.get(inst.kind, 0) + 1
        if per[inst.kind] <= 4:
            inst.id = len(kept)
            kept.append(inst)
    world.instances = kept
    rng = random.Random(world.seed * 31337 + 5)
    placed = []
    for inst in world.instances:
        for spacing in (3.4, 3.0, 2.6, 2.2, 1.8):
            cands = [p for p in inner if math.hypot(p[0] - sx, p[1] - sz) >= 3.5
                     and all(math.hypot(p[0] - q[0], p[1] - q[1]) >= spacing for q in placed)]
            if cands:
                break
        x, z = rng.choice(cands)
        x += rng.uniform(-0.3, 0.3)
        z += rng.uniform(-0.3, 0.3)
        placed.append((x, z))
        inst.x, inst.z = round(x, 3), round(z, 3)


def generate_world(seed: int, size: float = 64.0, res: int = 65, base: str | None = DEFAULT_BASE) -> World:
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
    if base:
        _apply_base(world, base)
    for inst in instances:
        inst.y = round(world.height_at(inst.x, inst.z), 3)
    generate_cosmetics(world)
    return world
