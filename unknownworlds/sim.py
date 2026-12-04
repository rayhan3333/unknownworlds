"""Deterministic simulator. Python is the single source of truth for world state;
the Godot renderer only draws what this module reports.

The agent is a small explorer with a jetpack (altitude = eye height above the ground). An action is a dict (all fields optional):
    forward  metres along the facing direction   (-3..3)
    right    metres sideways, + is right          (-3..3)
    up       metres of climb, - descends          (-2..2)
    turn     degrees, + is left/counter-clockwise (-180..180)  applied before moving
    tilt     absolute camera pitch in degrees     (-80..30)
    interact "none" | "touch" | "grab" | "drop"
"""
from __future__ import annotations

import math

from .world import BODY_VARS, SAFE_HEAT, SENSOR_LABELS, World

INTERACTIONS = ("none", "touch", "grab", "drop")
LIMITS = {"forward": 3.0, "right": 3.0, "up": 2.0, "turn": 180.0}
TILT_RANGE = (-80.0, 30.0)
ALT_RANGE = (0.3, 15.0)
REACH = 2.0
START_ALT = 1.2
CARRY_GAP = 0.6

START_BODY = {"energy": 0.7, "heat": 0.5, "integrity": 0.85, "contamination": 0.1}

# legacy single-word actions, handy for scripts and tests
PRESETS = {
    "forward": {"forward": 1.5}, "back": {"forward": -1.5},
    "turn_left": {"turn": 45}, "turn_right": {"turn": -45},
    "up": {"up": 1.0}, "down": {"up": -1.0}, "wait": {},
    "touch": {"interact": "touch"}, "grab": {"interact": "grab"}, "drop": {"interact": "drop"},
}


def _num(v, lim: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    if math.isnan(f):
        return 0.0
    return max(-lim, min(lim, f))


def normalize_action(a) -> dict:
    if isinstance(a, str):
        a = PRESETS.get(a.strip().lower(), {})
    if not isinstance(a, dict):
        a = {}
    out = {k: _num(a.get(k, 0.0), lim) for k, lim in LIMITS.items()}
    tilt = a.get("tilt")
    out["tilt"] = None if tilt is None else max(TILT_RANGE[0], min(TILT_RANGE[1], _num(tilt, 90)))
    it = str(a.get("interact", "none") or "none").lower()
    out["interact"] = it if it in INTERACTIONS else "none"
    return out


class Sim:
    def __init__(self, world: World):
        self.w = world
        self.t = 0
        self.x, self.z, self.heading = world.start
        self.alt = START_ALT
        self.pitch = -10.0
        self.body = dict(START_BODY)
        self.pos = {i.id: [i.x, i.z] for i in world.instances}
        self.carried: int | None = None
        self.depleted: dict[int, int] = {}
        self.alive = True
        self.still = True
        self.damage_taken = 0.0
        self.touches = 0
        self.grabs = 0
        self.distance = 0.0

    # --- geometry ------------------------------------------------------------
    @property
    def ground(self) -> float:
        return self.w.height_at(self.x, self.z)

    @property
    def y(self) -> float:
        return self.ground + self.alt

    @property
    def landed(self) -> bool:
        return self.alt <= 0.45

    @property
    def phase(self) -> str:
        return self.w.phase(self.t)

    def inst_base(self, inst) -> tuple:
        """(x, base_y, z) of an instance, accounting for being carried."""
        x, z = self.pos[inst.id]
        if inst.id == self.carried:
            return self.x, self.y - CARRY_GAP - self.w.kind(inst.kind).height, self.z
        return x, self.w.height_at(x, z), z

    def dist_to(self, inst, x=None, z=None, y=None) -> float:
        bx, by, bz = self.inst_base(inst)
        cy = by + self.w.kind(inst.kind).height / 2
        x = self.x if x is None else x
        z = self.z if z is None else z
        y = self.y if y is None else y
        return math.sqrt((x - bx) ** 2 + (z - bz) ** 2 + (y - cy) ** 2)

    def flat_dist(self, inst) -> float:
        bx, _, bz = self.inst_base(inst)
        return math.hypot(self.x - bx, self.z - bz)

    def cond_ok(self, cond: dict | None) -> bool:
        if not cond:
            return True
        c = cond["type"]
        if c == "phase":
            return self.phase == cond["value"]
        if c == "still":
            return self.still
        if c == "landed":
            return self.landed
        if c == "var":
            v = self.body[cond["var"]]
            return v < cond["value"] if cond["op"] == "<" else v > cond["value"]
        return False

    def kind_in_range(self, kind: int, radius: float, x=None, z=None) -> bool:
        return any(i.kind == kind and self.dist_to(i, x, z) <= radius for i in self.w.instances)

    def move_multiplier(self, x=None, z=None) -> float:
        m = 1.0
        for r in self.w.rules:
            if r.effect == "move" and self.cond_ok(r.condition) and self.kind_in_range(r.kind, r.radius, x, z):
                m *= r.amount
        return m

    def nearest_dist(self) -> float:
        """Horizontal distance to the nearest object that is not being carried."""
        return min((self.dist_to(i) for i in self.w.instances if i.id != self.carried), default=float("inf"))

    def nearby(self, radius: float = 6.0, n: int = 3) -> list:
        """Objects within `radius` metres in any direction, nearest first: [[name, metres], ...]."""
        out = sorted((round(max(0.0, self.dist_to(i) - self.w.kind(i.kind).scale * 0.5), 1), self.w.kind(i.kind).label)
                     for i in self.w.instances if i.id != self.carried)
        return [[name, d] for d, name in out if d <= radius][:n]

    def reach_target(self, exclude_carried: bool = False):
        best, bd = None, REACH
        for inst in self.w.instances:
            if exclude_carried and inst.id == self.carried:
                continue
            d = self.dist_to(inst) - self.w.kind(inst.kind).scale * 0.5
            if d <= bd:
                best, bd = inst, d
        return best

    def heat_target(self) -> float:
        base = self.w.heat_day if self.phase == "day" else self.w.heat_night
        return min(1.0, max(0.0, base + self.w.lapse * self.alt))

    # --- sensing -------------------------------------------------------------
    def channels(self) -> list:
        """Unlabeled body channels (shuffled order, some inverted per world)."""
        out = []
        for vi, flip in zip(self.w.channel_order, self.w.channel_flip):
            v = self.body[BODY_VARS[vi]]
            out.append(round(1.0 - v if flip else v, 3))
        return out

    def senses(self) -> dict:
        """Labeled body senses plus navigation instruments."""
        b = self.body
        return {
            SENSOR_LABELS["energy"]: round(b["energy"], 3),
            SENSOR_LABELS["heat"]: round(b["heat"], 3),
            SENSOR_LABELS["integrity"]: round(b["integrity"], 3),
            SENSOR_LABELS["contamination"]: round(b["contamination"], 3),
        }

    def instruments(self) -> dict:
        sx, sz, _ = self.w.start
        # odometry relative to the start point: +x is east, +z is north (north = initial facing)
        h0 = self.w.start[2]
        dx, dz = self.x - sx, self.z - sz
        east = dx * math.cos(h0) - dz * math.sin(h0)
        north = -dx * math.sin(h0) - dz * math.cos(h0)
        # rangefinder: nearest object surface within the forward camera cone
        ahead, bearing, ahead_name = None, None, None
        fx, fz = -math.sin(self.heading), -math.cos(self.heading)
        for inst in self.w.instances:
            if inst.id == self.carried:
                continue
            bx, _, bz = self.inst_base(inst)
            vx, vz = bx - self.x, bz - self.z
            ang = math.degrees(math.atan2(vx * -fz + vz * fx, vx * fx + vz * fz))
            if abs(ang) > 40:
                continue
            d = max(0.0, self.dist_to(inst) - self.w.kind(inst.kind).scale * 0.5)
            if d <= 30 and (ahead is None or d < ahead):
                ahead, bearing, ahead_name = d, ang, self.w.kind(inst.kind).label
        return {
            "nearest_ahead_m": None if ahead is None else round(ahead, 1),
            "nearest_bearing_deg": None if bearing is None else round(bearing),
            "nearest_ahead_name": ahead_name,
            "nearby": self.nearby(),
            "within_reach": self.reach_target(exclude_carried=True) is not None,
            "altitude_m": round(self.alt, 2),
            "heading_deg": round(math.degrees((self.heading - h0) % math.tau), 1),
            "camera_tilt_deg": round(self.pitch, 1),
            "position_m": [round(east, 2), round(north, 2)],
            "carrying": self.carried is not None,
        }

    # --- stepping ------------------------------------------------------------
    def step(self, action) -> str:
        if not self.alive:
            return "Body is no longer functioning."
        a = normalize_action(action)
        w, b = self.w, self.body
        notes = []

        if a["tilt"] is not None:
            self.pitch = a["tilt"]
        if a["turn"]:
            self.heading = (self.heading + math.radians(a["turn"])) % math.tau

        # horizontal motion, scaled by any movement laws at the start position
        fx, fz = -math.sin(self.heading), -math.cos(self.heading)
        rx, rz = math.cos(self.heading), -math.sin(self.heading)  # camera's right-hand direction
        dx = fx * a["forward"] + rx * a["right"]
        dz = fz * a["forward"] + rz * a["right"]
        moved = 0.0
        if dx or dz:
            m = self.move_multiplier()
            nx = min(max(self.x + dx * m, 1.0), w.size - 1.0)
            nz = min(max(self.z + dz * m, 1.0), w.size - 1.0)
            moved = math.hypot(nx - self.x, nz - self.z)
            self.x, self.z = nx, nz
            notes.append("You moved." if moved > 0.05 else "You tried to move but went nowhere.")
        old_alt = self.alt
        if a["up"]:
            self.alt = min(max(self.alt + a["up"], ALT_RANGE[0]), ALT_RANGE[1])
            if abs(self.alt - old_alt) < 0.05:
                notes.append("Altitude limit reached.")
        climb = self.alt - old_alt
        self.distance += moved + abs(climb)
        self.still = moved < 0.1 and abs(climb) < 0.1

        it = a["interact"]
        if it == "touch":
            inst = self.reach_target(exclude_carried=False)
            if inst is None:
                notes.append(f"You reached out but touched nothing: no object within reach ({REACH:.0f} m); "
                             f"the nearest is {self.nearest_dist():.1f} m away.")
            else:
                self.touches += 1
                notes.append(f"You touched the {w.kind(inst.kind).label}.")
                if inst.id not in self.depleted:
                    for r in w.rules:
                        if r.kind == inst.kind and r.trigger == "touch" and r.effect in b \
                                and self.cond_ok(r.condition):
                            b[r.effect] += r.amount
                    cd = w.kind(inst.kind).cooldown
                    if cd:
                        self.depleted[inst.id] = cd
        elif it == "grab":
            if self.carried is not None:
                notes.append("You are already carrying something.")
            else:
                inst = self.reach_target(exclude_carried=True)
                if inst is None:
                    notes.append(f"Nothing within reach to grab ({REACH:.0f} m); "
                                 f"the nearest object is {self.nearest_dist():.1f} m away.")
                elif not w.kind(inst.kind).movable:
                    notes.append(f"You grip the {w.kind(inst.kind).label} but it will not budge.")
                else:
                    self.carried = inst.id
                    self.grabs += 1
                    notes.append(f"You lifted the {w.kind(inst.kind).label} by telekinesis; it floats beside you.")
        elif it == "drop":
            if self.carried is None:
                notes.append("You are not carrying anything.")
            else:
                self.pos[self.carried] = [self.x, self.z]
                self.carried = None
                notes.append("You set the object down.")
        if self.carried is not None:
            self.pos[self.carried] = [self.x, self.z]

        # proximity laws (applied once per law, not stacked per instance)
        for r in w.rules:
            if r.trigger == "near" and r.effect in b and self.cond_ok(r.condition) \
                    and self.kind_in_range(r.kind, r.radius):
                b[r.effect] += r.amount

        # baseline body dynamics: hovering, moving and carrying all cost power
        cost = 0.0015 if self.landed else 0.0025 + 0.00012 * self.alt
        cost += 0.0008 * moved + 0.0012 * max(0.0, climb)
        if self.carried is not None:
            cost += 0.0012
        b["energy"] -= cost
        b["heat"] += (self.heat_target() - b["heat"]) * 0.02
        b["contamination"] -= 0.003
        for k in b:
            b[k] = min(max(b[k], 0.0), 1.0)

        dmg = 0.0
        lo, hi = SAFE_HEAT
        excess = max(0.0, lo - b["heat"], b["heat"] - hi)
        dmg += 0.04 * excess / 0.25
        if b["energy"] <= 0.0:
            dmg += 0.01
            if not self.landed:  # no power: the jetpack fails and the explorer sinks
                self.alt = max(ALT_RANGE[0], self.alt - 0.5)
        if b["contamination"] > 0.6:
            dmg += 0.025 * (b["contamination"] - 0.6) / 0.4 + 0.004
        if dmg:
            b["integrity"] = max(0.0, b["integrity"] - dmg)
            self.damage_taken += dmg

        for iid in list(self.depleted):
            self.depleted[iid] -= 1
            if self.depleted[iid] <= 0:
                del self.depleted[iid]

        self.t += 1
        if b["integrity"] <= 0.0:
            self.alive = False
            notes.append("Your body has stopped functioning.")
        return " ".join(notes) or "You hovered in place."

    # --- renderer state ------------------------------------------------------
    def instance_state(self) -> list:
        """[id, depleted, glowing, x, base_y, z, carried] for every instance."""
        out = []
        cue_rules = [r for r in self.w.rules if r.cue]
        for inst in self.w.instances:
            dep = inst.id in self.depleted
            glow = False
            for r in cue_rules:
                if r.kind != inst.kind or not self.cond_ok(r.condition):
                    continue
                if r.trigger == "touch" and not dep:
                    glow = True
                elif r.trigger == "near" and self.dist_to(inst) <= r.radius * 1.5:
                    glow = True
            bx, by, bz = self.inst_base(inst)
            out.append([inst.id, dep, glow, round(bx, 3), round(by, 3), round(bz, 3), inst.id == self.carried])
        return out

    def env_state(self) -> dict:
        w = self.w
        f = w.daylight(self.t)
        mix = lambda d, n: [round(nn + (dd - nn) * f, 3) for dd, nn in zip(d, n)]
        top = mix(w.sky_day, w.sky_night)
        horizon = mix([min(1.0, c * 1.15 + 0.1) for c in w.sky_day], [c * 1.6 + 0.03 for c in w.sky_night])
        p = w.cycle_pos(self.t)
        if p < w.day_fraction:
            a = p / w.day_fraction * math.pi
            elev, color, energy = math.sin(a) * 65 + 2, list(w.sun_tint), 0.45 + 1.15 * f
        else:
            a = (p - w.day_fraction) / (1 - w.day_fraction) * math.pi
            elev, color, energy = math.sin(a) * 45 + 8, list(w.moon_tint), 0.4
        return {
            "sky_top": top, "sky_horizon": [round(min(1.0, c), 3) for c in horizon],
            "light_elev": round(elev, 2), "light_azim": round(math.degrees(a) + 20, 2),
            "light_color": color, "light_energy": round(energy, 3),
            "ambient": round(0.7 + 0.5 * f, 3),
        }

    def render_state(self) -> dict:
        return {
            "agent": {"x": self.x, "y": self.y, "z": self.z, "heading": self.heading, "pitch": self.pitch},
            "env": self.env_state(),
            "instances": self.instance_state(),
        }
