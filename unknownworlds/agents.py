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
    its body senses changed on those steps compared with steps when nothing was close. It does not
    know the laws; correlations can be wrong (passive drift, two objects near at once), as in a real lab."""

    NEAR = 4.0   # metres: "standing near" an object
    AWAY = 6.0   # metres: nothing this close counts as a baseline step

    def __init__(self):
        self.touch: dict = {}   # name -> list of delta dicts
        self.near: dict = {}    # name -> list of delta dicts
        self.base: list = []

    def update(self, obs: dict) -> None:
        if obs.get("last_action") is None:
            return
        d = obs["deltas"]
        m = re.match(r"(?:.*\. )?You touched the (.+?)\.", obs.get("feedback", ""))
        if m:
            self.touch.setdefault(m.group(1), []).append(d)
            return
        nearby = obs["instruments"].get("nearby") or []
        if nearby and nearby[0][1] <= self.NEAR:
            self.near.setdefault(nearby[0][0], []).append(d)
        elif not nearby:
            self.base.append(d)

    def _mean(self, rows: list) -> dict:
        return {k: sum(r[k] for r in rows) / len(rows) for k in rows[0]} if rows else {}

    def render(self, max_objects: int = 8) -> str:
        if not (self.touch or self.near):
            return ""
        base = self._mean(self.base[-40:])

        def eff(rows):
            mu = self._mean(rows)
            parts = [f"{k} {v - base.get(k, 0.0):+.3f}" for k, v in mu.items() if abs(v - base.get(k, 0.0)) >= 0.005]
            return ", ".join(parts) or "no clear change"

        lines = []
        for name in list(dict.fromkeys(list(self.touch) + list(self.near)))[:max_objects]:
            bits = []
            if name in self.touch:
                bits.append(f"touched {len(self.touch[name])}x -> per touch: {eff(self.touch[name])}")
            if name in self.near:
                bits.append(f"stood within {self.NEAR:.0f} m for {len(self.near[name])} steps -> per step: "
                            f"{eff(self.near[name])}")
            lines.append(f"- {name}: " + "; ".join(bits))
        return ("EXPERIMENT LOG (compiled from your own senses, relative to steps with nothing nearby):\n"
                + "\n".join(lines) + "\n")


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


def make_agent(spec: str, seed: int = 0, model: str | None = None, labeled: bool = True):
    if spec == "random":
        return RandomAgent(seed)
    if spec == "wait":
        return WaitAgent(seed)
    if spec == "oracle":
        return OracleAgent()
    if spec == "ollama":
        return OllamaAgent(model=model or "qwen3-vl:8b-instruct", labeled=labeled)
    raise ValueError(f"unknown agent {spec!r}")
