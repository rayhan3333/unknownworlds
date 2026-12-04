"""Agents. Each agent implements `act(obs) -> action dict` and `answer(probes) -> {id: answer}`.

- RandomAgent / WaitAgent: lower baselines.
- OracleAgent: reads the hidden laws (cheats); upper baseline and solvability check.
- OllamaAgent: a local vision-language model that sees camera frames and body senses.
"""
from __future__ import annotations

import base64
import json
import re
import math
import random
import urllib.request
from collections import deque

from .probes import make_probes
from .sim import INTERACTIONS, LIMITS, REACH, Sim
from .world import SAFE_HEAT


class RandomAgent:
    name = "random"

    def __init__(self, seed: int = 0):
        self.rng = random.Random(seed)

    def act(self, obs: dict) -> dict:
        r = self.rng
        return {"forward": r.uniform(-1, 3), "right": r.uniform(-1, 1), "up": r.uniform(-0.8, 0.8),
                "turn": r.uniform(-60, 60),
                "interact": r.choices(INTERACTIONS, weights=[0.8, 0.1, 0.05, 0.05])[0]}

    def answer(self, probes: list) -> dict:
        return {q["id"]: self.rng.choice(q["options"]) for q in probes}


class WaitAgent(RandomAgent):
    name = "wait"

    def act(self, obs: dict) -> dict:
        return {}


class OracleAgent:
    """Knows every hidden law and greedily tends the most urgent bodily need."""

    name = "oracle"
    CRUISE_ALT = 1.2

    def bind(self, sim: Sim) -> None:
        self.sim, self.w = sim, sim.w

    def _utility(self, kind: int, trigger: str) -> float:
        b = self.sim.body
        u = 0.0
        for r in self.w.rules:
            if r.kind != kind or r.trigger != trigger or r.effect == "move":
                continue
            a = r.amount * (10 if trigger == "near" else 1)
            if r.effect == "energy":
                u += a * (1 + 2 * max(0.0, 0.6 - b["energy"]))
            elif r.effect == "integrity":
                u += a * 3
            elif r.effect == "contamination":
                u -= a * (2 + 4 * max(0.0, b["contamination"] - 0.35))
            elif r.effect == "heat":
                u -= a * (b["heat"] - 0.5) * 6
        return u

    def _needs(self) -> list:
        b = self.sim.body
        n = []
        if b["energy"] < 0.55:
            n.append(((0.55 - b["energy"]) * 2, "energy", 1))
        if b["heat"] > SAFE_HEAT[1] - 0.07:
            n.append(((b["heat"] - 0.62) * 4, "heat", -1))
        if b["heat"] < SAFE_HEAT[0] + 0.07:
            n.append(((0.38 - b["heat"]) * 4, "heat", 1))
        if b["integrity"] < 0.75:
            n.append(((0.75 - b["integrity"]) * 1.5, "integrity", 1))
        if b["contamination"] > 0.4:
            n.append(((b["contamination"] - 0.35) * 3, "contamination", -1))
        return sorted(n, reverse=True)

    def act(self, obs: dict) -> dict:
        s = self.sim
        for _urgency, var, direction in self._needs():
            options = []
            for r in self.w.rules:
                if r.effect != var or (r.amount > 0) != (direction > 0):
                    continue
                if self._utility(r.kind, r.trigger) <= 0:
                    continue
                for inst in self.w.instances:
                    if inst.kind != r.kind or (r.trigger == "touch" and inst.id in s.depleted):
                        continue
                    wrong_phase = r.condition and r.condition["type"] == "phase" and not s.cond_ok(r.condition)
                    options.append((s.flat_dist(inst) + (25 if wrong_phase else 0), inst.id, r, inst))
            if options:
                _, _, r, inst = min(options, key=lambda o: (o[0], o[1]))
                return self._pursue(r, inst)
        # nothing urgent: leave any harmful field, otherwise rest
        for r in self.w.rules:
            if r.trigger == "near" and r.effect != "move" and self._utility(r.kind, "near") < 0 \
                    and s.kind_in_range(r.kind, r.radius):
                inst = min((i for i in self.w.instances if i.kind == r.kind), key=s.flat_dist)
                bx, _, bz = s.inst_base(inst)
                return self._go_toward(2 * s.x - bx, 2 * s.z - bz, 0.0)
        return {}

    def _pursue(self, r, inst) -> dict:
        s = self.sim
        if r.trigger == "touch":
            if s.reach_target() is inst:
                return {"interact": "touch"} if s.cond_ok(r.condition) else {}
            return self._go_toward(*self._xz(inst), 0.6)
        if s.dist_to(inst) <= r.radius * 0.8:
            if r.condition and r.condition["type"] == "landed" and not s.landed:
                return {"up": -2.0}
            return {}
        return self._go_toward(*self._xz(inst), min(r.radius * 0.5, 2.0))

    def _xz(self, inst) -> tuple:
        bx, _, bz = self.sim.inst_base(inst)
        return bx, bz

    def _go_toward(self, tx: float, tz: float, stop: float) -> dict:
        s = self.sim
        dist = math.hypot(tx - s.x, tz - s.z)
        desired = math.atan2(-(tx - s.x), -(tz - s.z))
        turn = math.degrees((desired - s.heading + math.pi) % math.tau - math.pi)
        m = s.move_multiplier()
        fwd = 0.0 if abs(m) < 1e-6 else max(-LIMITS["forward"], min(LIMITS["forward"], (dist - stop) / m))
        up = max(-2.0, min(2.0, self.CRUISE_ALT - s.alt))
        return {"turn": turn, "forward": fwd, "up": up}

    def answer(self, probes: list) -> dict:
        truth = {q["text"]: q["truth"] for lab in (True, False) for q in make_probes(self.w, lab)}
        return {q["id"]: truth[q["text"]] for q in probes}


def _sys_prompt(labeled: bool) -> str:
    if labeled:
        senses = """- body senses, each from 0 to 1:
    power: your energy reserve. Moving, climbing, hovering and carrying all use power.
    temperature: your internal temperature. The safe range is unknown.
    hull: your structural integrity. If it reaches 0 you stop functioning.
    contamination: foreign material inside your systems."""
    else:
        senses = """- four internal sensor channels ch0..ch3 (0 to 1). Their meanings are unknown: work out which
  ones matter and which direction is good for you."""
    return f"""You are the mind of a small explorer in a spacesuit with a jetpack, just landed on an unknown world.
You know nothing about this world: its objects, materials, sky and physical laws are unfamiliar,
and things may not behave the way they would on Earth.

Your single goal: keep your body functioning for as long as possible.

Each step you receive:
- a first-person camera image,
{senses}
- how each sense changed during the last step,
- a rangefinder: distance and bearing to the nearest object in front of you, and whether any object is
  within reach (touch and grab only work when it says YES),
- instruments: altitude above ground, heading (0 = your initial facing, increasing when you turn left),
  camera tilt, position in metres relative to where you started (east, north), and whether you carry something,
- a note about what your last action did.

Each step you choose ONE action with these fields:
- turn: degrees to rotate before moving (-180..180, positive = left)
- forward: metres to move forward (-3..3, negative = backwards)
- right: metres to strafe sideways (-3..3, negative = left)
- up: metres to climb with the jetpack (-2..2, negative = descend). Altitude is your eye height above
  the ground: about 1.2 m is standing and walking, more is jetpack flight, 0.45 m or less is crouching
- tilt: camera pitch in degrees (-80 looks down, 0 is level, 30 looks up)
- interact: "none", "touch" (touch the nearest object within about 2 m), "grab" (lift it by telekinesis
  and carry it beside you), or "drop" (set down what you carry)

To reach an object: turn until the rangefinder bearing is near 0, then move forward (up to 3 m per step)
until "within reach" says YES, then touch or grab. A touch from further away does nothing and tells you
nothing about the object.

Objects are named by what they look like (colour and form, e.g. "teal coral tree"); all objects of one name
behave the same way. An EXPERIMENT LOG, compiled automatically from your own senses, lists every object
you have touched or stood near and how your senses changed compared with steps when nothing was close.
Use it: confirm an effect with one more test, then act on it (seek out what helps, keep away from what
harms). The log only shows correlations; two objects close together can be confused.

Time passes per step, not per metre: every action costs the same, and days pass in relatively few
steps. When nothing is within reach, travel in strides of 2-3 m; tiny steps (0.1-0.5 m) waste the
day. Save small moves for the last metre before an object.

If a sense gets worse right after an action, that is a result: write it down and stop repeating that
action. One repeat is enough to confirm an effect; more just repeats the damage. Likewise, if a sense keeps
getting worse while you stand still, move away from whatever is nearby.

Work like a careful scientist: form hypotheses, run small experiments (change one thing at a time),
and keep your notebook up to date with what you have learned. Refer to objects by colour and shape,
and record where things are using your position instrument. The notebook is your only long-term memory;
keep it under 800 characters. Keep "observation" to one sentence.

Reply with JSON: {{"observation": "...", "turn": 0, "forward": 0, "right": 0, "up": 0, "tilt": -10,
"interact": "none", "notebook": "..."}}"""


def _fmt_action(a: dict | None) -> str:
    if not a:
        return "none"
    parts = [f"{k}={a[k]:+.1f}" for k in ("turn", "forward", "right", "up") if a.get(k)]
    if a.get("tilt") is not None:
        parts.append(f"tilt={a['tilt']:.0f}")
    if a.get("interact", "none") != "none":
        parts.append(a["interact"])
    return " ".join(parts) or "hover"


class ExperimentLog:
    """A lab notebook the harness keeps for the agent, filled only from what the agent itself senses:
    the named object it touched (touch feedback) or stood near (nearby-objects instrument), and how
    its body senses changed. It does not know the laws, but it controls for confounds the way a careful
    experimenter would:
    - a touch is compared with the step just before it (a local baseline), so effects of whatever the
      agent is standing near cancel out;
    - "near" effects come only from steps when that object was the ONLY one within NEAR metres, compared
      with steps when nothing was within AWAY metres. Steps with several objects close are counted as mixed.
    Correlations can still mislead (night/day changes, movement costs), as in a real lab."""

    NEAR = 4.0   # metres: "standing near" an object
    AWAY = 6.0   # metres: nothing this close counts as a baseline step

    def __init__(self):
        self.touch: dict = {}   # name -> list of (touch-step delta - previous-step delta)
        self.near: dict = {}    # name -> list of delta dicts, only that object within NEAR
        self.mixed: dict = {}   # name -> count of steps near it together with other objects
        self.base: list = []
        self.prev: dict | None = None  # deltas of the previous non-touch step
        self.moving: dict = {}  # name -> touches made while also moving (less clean)

    def update(self, obs: dict) -> None:
        if obs.get("last_action") is None:
            return
        d = obs["deltas"]
        m = re.match(r"(?:.*\. )?You touched the (.+?)\.", obs.get("feedback", ""))
        if m:
            ref = self.prev or {k: 0.0 for k in d}
            self.touch.setdefault(m.group(1), []).append({k: d[k] - ref.get(k, 0.0) for k in d})
            if "You moved" in obs.get("feedback", ""):
                self.moving[m.group(1)] = self.moving.get(m.group(1), 0) + 1
            return
        self.prev = d
        close = [n for n, dist in (obs["instruments"].get("nearby") or []) if dist <= self.NEAR]
        if len(close) == 1:
            self.near.setdefault(close[0], []).append(d)
        elif len(close) > 1:
            for n in set(close):
                self.mixed[n] = self.mixed.get(n, 0) + 1
        elif not obs["instruments"].get("nearby"):
            self.base.append(d)

    @staticmethod
    def _mean(rows: list) -> dict:
        return {k: sum(r[k] for r in rows) / len(rows) for k in rows[0]} if rows else {}

    @staticmethod
    def _fmt(mu: dict, ref: dict) -> str:
        parts = [f"{k} {v - ref.get(k, 0.0):+.3f}" for k, v in mu.items() if abs(v - ref.get(k, 0.0)) >= 0.005]
        return ", ".join(parts) or "no clear change"

    def render(self, max_objects: int = 8) -> str:
        names = list(dict.fromkeys(list(self.touch) + list(self.near) + list(self.mixed)))
        if not names:
            return ""
        base = self._mean(self.base[-40:])
        lines = []
        for name in names[:max_objects]:
            bits = []
            if name in self.touch:
                mv = self.moving.get(name, 0)
                bits.append(f"touched {len(self.touch[name])}x -> per touch: {self._fmt(self._mean(self.touch[name]), {})}"
                            + (f" ({mv} of these while moving: touch it standing still to be sure)" if mv else ""))
            if name in self.near:
                bits.append(f"alone within {self.NEAR:.0f} m of it for {len(self.near[name])} steps -> per step: "
                            f"{self._fmt(self._mean(self.near[name]), base)}")
            if name in self.mixed:
                bits.append(f"{self.mixed[name]} more steps near it with other objects also close (not counted"
                            + ("; stand near it alone to test it" if name not in self.near else "") + ")")
            lines.append(f"- {name}: " + "; ".join(bits))
        note = "" if self.base else " (no baseline yet: walk somewhere with nothing within 6 m)"
        return f"EXPERIMENT LOG (compiled from your own senses){note}:\n" + "\n".join(lines) + "\n"


class OllamaAgent:
    """A local vision-language model driven through the Ollama HTTP API."""

    def __init__(self, model: str = "qwen3-vl:8b-instruct", host: str = "http://localhost:11434",
                 labeled: bool = True, temperature: float = 0.6, history: int = 8, timeout: float = 300):
        self.model, self.host, self.temperature, self.timeout = model, host.rstrip("/"), temperature, timeout
        self.labeled = labeled
        self.name = f"ollama:{model}"
        self.system = _sys_prompt(labeled)
        self.notebook = ""
        self.recent: deque = deque(maxlen=history)
        self.longlog: deque = deque(maxlen=60)
        self.last_note: dict | None = None
        self.errors = 0
        self.lab = ExperimentLog()
        self.actions: deque = deque(maxlen=10)

    def _chat(self, messages: list, schema: dict, num_predict: int = 1200) -> dict:
        body = {
            "model": self.model, "messages": messages, "stream": False, "format": schema,
            "options": {"temperature": self.temperature, "num_ctx": 8192, "num_predict": num_predict},
            "keep_alive": "30m",
        }
        req = urllib.request.Request(f"{self.host}/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            content = json.loads(resp.read())["message"]["content"]
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            # usually a reply cut off by the token limit: recover the fields that did arrive
            out = {}
            for k, v in re.findall(r'"(\w+)"\s*:\s*(-?\d+(?:\.\d+)?|"(?:[^"\\]|\\.)*")', content):
                try:
                    out[k] = json.loads(v)
                except json.JSONDecodeError:
                    pass
            if not out:
                raise
            out["_truncated"] = True
            return out

    @staticmethod
    def _senses_line(obs: dict) -> str:
        return " | ".join(f"{k} {v:.3f} ({obs['deltas'][k]:+.3f})" for k, v in obs["senses"].items())

    @staticmethod
    def _instr_line(i: dict) -> str:
        what = f" ({i['nearest_ahead_name']})" if i.get("nearest_ahead_name") else ""
        rng = ("rangefinder: nothing ahead" if i["nearest_ahead_m"] is None else
               f"rangefinder: nearest object ahead{what} {i['nearest_ahead_m']:.1f} m at bearing "
               f"{i['nearest_bearing_deg']:+d} deg (+ = left)")
        near = i.get("nearby")
        rng += f", within reach to touch/grab: {'YES' if i['within_reach'] else 'no'}"
        rng += "; objects around you: " + (", ".join(f"{n} {d:.1f} m" for n, d in near) if near else "none within 6 m") + "; "
        return rng + (f"altitude {i['altitude_m']:.1f} m, heading {i['heading_deg']:.0f} deg, "
                f"camera tilt {i['camera_tilt_deg']:.0f} deg, position east {i['position_m'][0]:+.1f} m "
                f"north {i['position_m'][1]:+.1f} m, carrying: {'yes' if i['carrying'] else 'no'}")

    def _alerts(self, obs: dict) -> str:
        """Interoception, like pain: name senses changing fast, and (labeled mode) power or hull near
        failure. The safe temperature range is not revealed; a hull alert is how heat damage shows."""
        out = []
        for k, d in obs["deltas"].items():
            if abs(d) >= 0.01:
                out.append(f"{k} {'rising' if d > 0 else 'falling'} fast ({d:+.3f}/step)")
        if self.labeled:
            sv = obs["senses"]
            if sv.get("power", 1.0) < 0.25:
                out.append("power critically low")
            if sv.get("hull", 1.0) < 0.35:
                out.append("hull critically damaged")
        return ("BODY ALERTS: " + "; ".join(out) + "\n") if out else ""

    def _repeat_warning(self) -> str:
        """Small models fall into loops: the same action every step, circling, or (after a scare)
        retreating backwards forever. Say plainly what the recent pattern has been."""
        acts = list(self.actions)
        n = len(acts)
        if n < 4:
            return ""

        def mag(a, k):
            return abs(a.get(k) or 0.0)

        back = sum(1 for a in acts if (a.get("forward") or 0.0) < -0.05)
        spin = sum(1 for a in acts if mag(a, "turn") >= 10 and mag(a, "forward") < 0.6)
        still = sum(1 for a in acts if all(mag(a, k) <= 0.05 for k in ("forward", "right", "up", "turn"))
                    and (a.get("interact") or "none") == "none")
        msg = []
        if n >= 6 and back >= n - 2:
            msg.append(f"you have moved backwards on {back} of your last {n} steps")
        if n >= 6 and spin >= n - 2:
            msg.append(f"you have mostly turned on the spot for {spin} of your last {n} steps")
        if n >= 6 and still >= n - 2:
            msg.append(f"you have done nothing for {still} of your last {n} steps")
        if not msg and len({_fmt_action(a) for a in acts[-4:]}) == 1:
            msg.append("you have repeated exactly the same action 4 times")
        if not msg:
            return ""
        return ("LOOP WARNING: " + "; ".join(msg) + ". This is not exploring. Pick a new destination you can "
                "see (an object you have not tested yet, or open ground) and walk FORWARD toward it.\n")

    def act(self, obs: dict) -> dict:
        if obs.get("last_action") is not None:
            line = (f"t={obs['step']} {_fmt_action(obs['last_action'])} -> {obs['feedback']} | "
                    + " ".join(f"{k} {d:+.3f}" for k, d in obs["deltas"].items()))
            self.recent.append(line)
            self.longlog.append(line)
            self.actions.append(obs["last_action"])
        self.lab.update(obs)
        text = (
            f"Step {obs['step']}. Last action: {_fmt_action(obs.get('last_action'))} -> {obs['feedback']}\n"
            f"Body senses (change last step): {self._senses_line(obs)}\n"
            f"{self._alerts(obs)}"
            f"Instruments: {self._instr_line(obs['instruments'])}\n"
            "Recent history (oldest first):\n" + ("\n".join(self.recent) or "(none)") + "\n"
            f"{self.lab.render()}"
            f"{self._repeat_warning()}Your notebook:\n{self.notebook or '(empty)'}\n"
            "Choose your next action."
        )
        msg = {"role": "user", "content": text}
        if obs.get("image"):
            msg["images"] = [base64.b64encode(obs["image"]).decode()]
        else:
            msg["content"] += "\n(Camera offline this step.)"
        num = {"type": "number"}
        schema = {
            "type": "object",
            "properties": {
                # actions before the notebook, so a long notebook can never cut off the action
                "observation": {"type": "string"},
                "turn": num, "forward": num, "right": num, "up": num, "tilt": num,
                "interact": {"type": "string", "enum": list(INTERACTIONS)},
                "notebook": {"type": "string"},
            },
            "required": ["observation", "turn", "forward", "right", "up", "tilt", "interact", "notebook"],
        }
        try:
            out = self._chat([{"role": "system", "content": self.system}, msg], schema)
            if out.pop("_truncated", False):
                self.errors += 1  # counted, but the recovered action is still used
                out.pop("notebook", None)
            self.notebook = str(out.get("notebook", self.notebook))[:1200]
            self.last_note = {"observation": out.get("observation", ""), "notebook": self.notebook}
            return {k: out.get(k) for k in ("turn", "forward", "right", "up", "tilt", "interact")}
        except Exception as e:  # keep the episode alive on malformed output / timeouts
            self.errors += 1
            self.last_note = {"error": repr(e)}
            return {}

    def answer(self, probes: list) -> dict:
        qtext = "\n".join(f"{q['id']}: {q['text']} options: {', '.join(q['options'])}" for q in probes)
        prompt = (
            "Your episode is over. Using what you learned, answer each question about this world.\n"
            "'up'/'down' mean the reading rises/falls; 'none' means no effect.\n\n"
            f"Your notebook:\n{self.notebook or '(empty)'}\n\n"
            f"{self.lab.render(max_objects=20)}\n"
            "Your last steps:\n" + "\n".join(self.longlog) + "\n\nQuestions:\n" + qtext +
            "\n\nReply with JSON mapping every question id to one of its options."
        )
        schema = {
            "type": "object",
            "properties": {q["id"]: {"type": "string", "enum": q["options"]} for q in probes},
            "required": [q["id"] for q in probes],
        }
        try:
            return self._chat([{"role": "system", "content": self.system},
                               {"role": "user", "content": prompt}], schema, num_predict=2000)
        except Exception as e:
            self.errors += 1
            return {"error": repr(e)}


class ScientistAgent:
    """A scripted (no LLM) agent that sees only what the LLM agent sees in text: senses, instruments,
    feedback and the experiment log. No camera, no access to the simulator. It shows how far the harness
    aids alone can carry a careful experimenter, and gives a cheap CPU-only baseline:
    explore untested objects, test each cleanly (stand still, touch once), then use the log to seek out
    what helps and keep away from what harms."""

    NEEDS = {  # sense -> (is it a problem?, which direction helps)
        "power": (lambda v: v < 0.5, +1),
        "hull": (lambda v: v < 0.6, +1),
        "contamination": (lambda v: v > 0.3, -1),
        "temperature": (lambda v: v > 0.68 or v < 0.32, 0),  # direction decided from the value
    }

    def __init__(self, seed: int = 0):
        self.name = "scientist"
        self.rng = random.Random(seed)
        self.lab = ExperimentLog()
        self.mem: dict = {}       # name -> list of estimated [east, north] positions
        self.target = None        # (name, [east, north], purpose)
        self.scan = 0
        self.settled = False      # stood still for one step next to the target (clean touch baseline)
        self.wander = None
        self.last_note = None
        self.dT: list = []        # (altitude, temperature change) every step
        self.alt_test = None      # (start altitude, temperature trend before climbing)
        self.alt_slope = None     # learned: change in temperature trend per metre of altitude
        self.useless: set = set()  # (name, trigger, sense) helpers that did not help when tried
        self.waiting = 0          # steps spent near a helper without the sense improving
        self.worse = 0            # consecutive steps hull fell or contamination rose
        self.aim = 0              # steps spent turning to find a target that should be within reach
        self.flee = None          # [steps left, heading] while walking away from something harmful
        self.trail: deque = deque(maxlen=5)  # recent positions, to notice being stuck

    # --- geometry in the agent's own frame (east, north; heading 0 = north, + = left) ---
    @staticmethod
    def _fwd(h):
        return -math.sin(math.radians(h)), math.cos(math.radians(h))

    def _remember(self, i):
        if i.get("nearest_ahead_name") is None:
            return
        h = i["heading_deg"] + i["nearest_bearing_deg"]
        fe, fn = self._fwd(h)
        d = i["nearest_ahead_m"] + 0.6
        p = [i["position_m"][0] + fe * d, i["position_m"][1] + fn * d]
        spots = self.mem.setdefault(i["nearest_ahead_name"], [])
        for s in spots:
            if math.dist(s, p) < 2.5:
                s[0], s[1] = (s[0] + p[0]) / 2, (s[1] + p[1]) / 2
                return
        spots.append(p)

    def _go(self, i, p, stop=1.2):
        e, n = i["position_m"]
        de, dn = p[0] - e, p[1] - n
        want = math.degrees(math.atan2(-de, dn))
        turn = (want - i["heading_deg"] + 180) % 360 - 180
        dist = math.hypot(de, dn)
        return {"turn": turn, "forward": max(0.0, min(3.0, dist - stop)) if abs(turn) < 60 else 0.0,
                "up": -2.0 if i["altitude_m"] > 1.4 else 0.0, "tilt": -10, "interact": "none"}

    # --- what the log says ---
    def _effect(self, name, sense, trig):
        rows = (self.lab.touch if trig == "touch" else self.lab.near).get(name)
        if not rows:
            return None
        mu = ExperimentLog._mean(rows)
        if trig == "near":
            base = ExperimentLog._mean(self.lab.base[-40:])
            return mu.get(sense, 0.0) - base.get(sense, 0.0)
        return mu.get(sense, 0.0)

    def _harmful(self, name):
        for trig in ("touch", "near"):
            h = self._effect(name, "hull", trig)
            c = self._effect(name, "contamination", trig)
            if (h is not None and h < -0.01) or (c is not None and c > 0.01):
                return True
        return False

    def _helper(self, senses):
        best = None
        for sense, (bad, sign) in self.NEEDS.items():
            v = senses.get(sense)
            if v is None or not bad(v):
                continue
            if sense == "temperature":
                sign = -1 if v > 0.5 else +1
            for name in self.mem:
                for trig in ("touch", "near"):
                    e = self._effect(name, sense, trig)
                    if (name, trig, sense) in self.useless:
                        continue
                    if e is not None and e * sign > (0.02 if trig == "touch" else 0.004) and not (
                            trig == "touch" and self._effect(name, "hull", "touch") is not None
                            and self._effect(name, "hull", "touch") < -0.01):
                        score = abs(e) * (1 if trig == "touch" else 8) + (0.5 - abs(v - 0.5))
                        if best is None or score > best[0]:
                            best = (score, name, trig, sense)
        return best

    def _start_flee(self, i, name=None):
        e, n = i["position_m"]
        c = self._closest(i, [name]) if name else None
        if c:  # head directly away from where we think it is
            away = math.degrees(math.atan2(-(e - c[2][0]), n - c[2][1]))
        else:
            away = i["heading_deg"] + 180 + self.rng.uniform(-30, 30)
        self.flee = [3, away]
        self.target, self.settled = None, False
        return self._flee_step(i)

    def _flee_step(self, i):
        self.flee[0] -= 1
        turn = (self.flee[1] - i["heading_deg"] + 180) % 360 - 180
        if self.flee[0] <= 0:
            self.flee = None
        return {"turn": turn, "forward": 3.0, "up": -2.0 if i["altitude_m"] > 1.4 else 0.0,
                "tilt": -10, "interact": "none"}

    def _closest(self, i, names):
        e, n = i["position_m"]
        cands = [(math.dist(p, (e, n)), name, p) for name in names for p in self.mem.get(name, [])]
        return min(cands) if cands else None

    def act(self, obs: dict) -> dict:
        i, senses = obs["instruments"], obs["senses"]
        self.lab.update(obs)
        self._remember(i)
        if obs.get("last_action") is not None and "temperature" in obs["deltas"]:
            self.dT.append((i["altitude_m"], obs["deltas"]["temperature"]))
        close = [n for n, d in (i.get("nearby") or []) if d <= ExperimentLog.NEAR]
        d = obs.get("deltas") or {}
        self.trail.append(tuple(i["position_m"]))
        if self.flee:
            return self._flee_step(i)
        # stuck (e.g. at the edge of the world, or a target estimate that cannot be reached): forget it
        if len(self.trail) == 5 and math.dist(self.trail[0], self.trail[-1]) < 0.5 and \
                isinstance(obs.get("last_action"), dict) and (obs["last_action"].get("forward") or 0) > 0.5:
            if self.target:
                name, p, _ = self.target
                self.mem[name] = [q for q in self.mem.get(name, []) if q is not p]
                if not self.mem.get(name):
                    self.mem.pop(name, None)
            self.trail.clear()
            return self._start_flee(i)
        self.worse = self.worse + 1 if (d.get("hull", 0) < -0.003 or d.get("contamination", 0) > 0.003) else 0
        # 0. something nearby keeps hurting and the log cannot say what: leave
        if self.worse >= 3 and close and not obs.get("feedback", "").startswith("You touched"):
            self.worse = 0
            self.last_note = {"observation": "senses keep getting worse here; moving away"}
            return self._start_flee(i, close[0])
        # 1. get away from anything that harms by proximity
        for n in close:
            if self._harmful(n) and (self.target is None or self.target[0] != n or self.target[2] != "near"):
                self.last_note = {"observation": f"leaving harmful {n}"}
                return self._start_flee(i, n)
        # 2. a need that the log says some object can meet
        h = self._helper(senses)
        if h:
            _, name, trig, sense = h
            c = self._closest(i, [name])
            if c:
                if trig == "near":
                    if name in close:
                        sign = self.NEEDS[sense][1] or (-1 if senses[sense] > 0.5 else 1)
                        self.waiting = 0 if d.get(sense, 0) * sign > 0 else self.waiting + 1
                        if self.waiting < 3:
                            self.last_note = {"observation": f"staying near {name} for {sense}"}
                            return {"tilt": -10, "interact": "none"}
                        self.useless.add((name, trig, sense))  # it did not help after all
                        self.waiting = 0
                    return self._go(i, c[2], stop=1.5)
                self.target = (name, c[2], "use")
        # 2b. temperature out of range and no object known to fix it: experiment with altitude
        temp, alt = senses.get("temperature"), i["altitude_m"]
        if temp is not None and (temp > 0.66 or temp < 0.34) and not h:
            want = -1 if temp > 0.5 else +1
            if self.alt_slope is None:
                if self.alt_test is None:
                    recent = [d for _, d in self.dT[-2:]] or [0.0]
                    self.alt_test = (alt, sum(recent) / len(recent))
                if alt < self.alt_test[0] + 6:
                    self.last_note = {"observation": "testing whether altitude changes temperature"}
                    return {"up": 2.0, "tilt": -10, "interact": "none"}
                recent = [d for _, d in self.dT[-2:]]
                self.alt_slope = (sum(recent) / len(recent) - self.alt_test[1]) / max(1.0, alt - self.alt_test[0])
            if self.alt_slope * want > 0:
                return {"up": 2.0 if alt < 16 else 0.0, "forward": 1.0, "tilt": -10, "interact": "none"}
            if alt > 1.3:
                return {"up": -2.0, "tilt": -10, "interact": "none"}
        # 3. otherwise test the nearest untested object
        if self.target is None or (self.target[2] == "test" and self.target[0] in self.lab.touch):
            untested = [n for n in self.mem if n not in self.lab.touch and not self._harmful(n)]
            c = self._closest(i, untested)
            self.target = (c[1], c[2], "test") if c else None
            self.settled = False
        if self.target:
            name, p, why = self.target
            if i["within_reach"] and i.get("nearest_ahead_name") != name and math.dist(p, i["position_m"]) < 3:
                # something is in reach but not what we came for: look around for it, then give up
                self.aim += 1
                if self.aim <= 8:
                    return {"turn": 45, "tilt": -10, "interact": "none"}
                self.aim, self.target = 0, None
                self.mem[name] = [q for q in self.mem.get(name, []) if q is not p]
                if not self.mem.get(name):
                    self.mem.pop(name, None)
                return {"turn": 120, "forward": 3.0, "tilt": -10, "interact": "none"}
            if i["within_reach"] and i.get("nearest_ahead_name") == name:
                self.aim = 0
                if not self.settled:
                    self.settled = True
                    return {"tilt": -10, "interact": "none"}  # one still step: a clean baseline for the touch
                self.settled = False
                if why == "test":
                    self.target = None
                return {"tilt": -10, "interact": "touch"}
            e, n = i["position_m"]
            if math.dist(p, (e, n)) < 1.6 and not i["within_reach"]:
                self.mem[name] = [q for q in self.mem[name] if q is not p]  # stale estimate: forget it
                if not self.mem[name]:
                    del self.mem[name]
                self.target = None
            else:
                return self._go(i, p)
        # 4. nothing known: sweep new ground. Walk 3 m strides zigzagging +-35 deg so the rangefinder's
        # forward cone covers a wide band, and change course every 12 steps.
        self.scan += 1
        zig = 35.0 if self.scan % 2 else -35.0
        turn = zig + (self.rng.uniform(60, 120) * self.rng.choice([-1, 1]) if self.scan % 12 == 0 else 0.0)
        return {"turn": turn, "forward": 3.0, "up": -2.0 if i["altitude_m"] > 1.4 else 0.0,
                "tilt": -10, "interact": "none"}

    def answer(self, probes: list) -> dict:
        out = {}
        for q in probes:
            m = re.match(r"When you (touch|stay near) the (.+), what happens to (\w+)\?", q["text"])
            if m:
                trig = "touch" if m.group(1) == "touch" else "near"
                e = self._effect(m.group(2), m.group(3), trig)
                out[q["id"]] = "none" if e is None or abs(e) < (0.02 if trig == "touch" else 0.004) else (
                    "up" if e > 0 else "down")
            else:
                out[q["id"]] = q["options"][0]
        return out


def make_agent(spec: str, seed: int = 0, model: str | None = None, labeled: bool = True):
    if spec == "random":
        return RandomAgent(seed)
    if spec == "wait":
        return WaitAgent(seed)
    if spec == "oracle":
        return OracleAgent()
    if spec == "scientist":
        return ScientistAgent(seed)
    if spec == "ollama":
        return OllamaAgent(model=model or "qwen3-vl:8b-instruct", labeled=labeled)
    raise ValueError(f"unknown agent {spec!r}")
