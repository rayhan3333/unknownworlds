"""Episode loop, logging and world validation."""
from __future__ import annotations

import json
import statistics
import time
from pathlib import Path

from .agents import OracleAgent, RandomAgent, WaitAgent, _fmt_action
from .probes import make_probes, public, score
from .sim import Sim, normalize_action
from .world import World


def _readings(sim: Sim, labeled: bool) -> dict:
    if labeled:
        return sim.senses()
    return {f"ch{i}": v for i, v in enumerate(sim.channels())}


def _hud(sim: Sim, agent, action, feedback: str) -> str:
    b = sim.body
    bar = lambda v: "#" * int(round(v * 10)) + "." * (10 - int(round(v * 10)))
    note = getattr(agent, "last_note", None) or {}
    lines = [
        f"{getattr(agent, 'name', 'agent')}   seed {sim.w.seed}   step {sim.t}   {sim.phase}",
        f"power   [{bar(b['energy'])}] {b['energy']:.2f}",
        f"temp    [{bar(b['heat'])}] {b['heat']:.2f}",
        f"hull    [{bar(b['integrity'])}] {b['integrity']:.2f}",
        f"contam  [{bar(b['contamination'])}] {b['contamination']:.2f}",
        f"alt {sim.alt:.1f} m   carrying {'yes' if sim.carried is not None else 'no'}",
        f"action: {_fmt_action(action) if action is not None else '-'}",
        f"{feedback}",
    ]
    if note.get("observation"):
        lines.append(f"sees: {note['observation'][:110]}")
    return "\n".join(lines)


def _obs(sim: Sim, renderer, prev: dict, feedback: str, last_action, labeled: bool, hud: str,
         spectator: bool) -> dict:
    now = _readings(sim, labeled)
    obs = {
        "step": sim.t,
        "image": None,
        "spectator": None,
        "senses": now,
        "deltas": {k: round(v - prev.get(k, v), 3) for k, v in now.items()},
        "instruments": sim.instruments(),
        "feedback": feedback,
        "last_action": last_action,
        "alive": sim.alive,
    }
    if renderer:
        obs["image"], obs["spectator"] = renderer.render(sim, hud=hud, spectator=spectator)
    return obs


def run_episode(world: World, agent, max_steps: int = 300, renderer=None, log_dir: str | Path | None = None,
                quiz: bool = True, labeled: bool = True, save_frames: bool = True, record: bool = False,
                verbose: bool = False) -> dict:
    sim = Sim(world)
    if hasattr(agent, "bind"):
        agent.bind(sim)
    if renderer:
        renderer.load_world(world)
    log_dir = Path(log_dir) if log_dir else None
    if log_dir:
        (log_dir / "frames").mkdir(parents=True, exist_ok=True)
        if record:
            (log_dir / "spectator").mkdir(exist_ok=True)
        (log_dir / "world.json").write_text(json.dumps(world.to_dict()))
        (log_dir / "answer_key.txt").write_text(world.spoiler())
        logf = open(log_dir / "log.jsonl", "w", encoding="utf-8")
    t0 = time.time()

    def save(obs):
        if log_dir and save_frames and obs["image"]:
            (log_dir / "frames" / f"{sim.t:05d}.png").write_bytes(obs["image"])
        if log_dir and record and obs["spectator"]:
            (log_dir / "spectator" / f"{sim.t:05d}.png").write_bytes(obs["spectator"])

    obs = _obs(sim, renderer, {}, "You become aware. Systems online.", None, labeled,
               _hud(sim, agent, None, "Systems online."), record)
    counts = {"touch": 0, "grab": 0, "drop": 0, "move": 0, "hover": 0}
    while sim.alive and sim.t < max_steps:
        save(obs)
        action = normalize_action(agent.act(obs))
        if action["interact"] != "none":
            counts[action["interact"]] += 1
        elif any(action[k] for k in ("forward", "right", "up", "turn")):
            counts["move"] += 1
        else:
            counts["hover"] += 1
        prev = obs["senses"]
        feedback = sim.step(action)
        obs = _obs(sim, renderer, prev, feedback, action, labeled, _hud(sim, agent, action, feedback), record)
        if log_dir:
            rec = {"t": sim.t, "action": action, "feedback": feedback, "senses": obs["senses"],
                   "body": {k: round(v, 4) for k, v in sim.body.items()}, "phase": sim.phase,
                   "pos": [round(sim.x, 2), round(sim.z, 2), round(sim.alt, 2), round(sim.heading, 3)],
                   "carried": sim.carried, "note": getattr(agent, "last_note", None)}
            logf.write(json.dumps(rec) + "\n")
            logf.flush()
        if verbose:
            note = getattr(agent, "last_note", None) or {}
            b = sim.body
            print(f"t={sim.t:4d} {_fmt_action(action):38s} pow={b['energy']:.2f} tmp={b['heat']:.2f} "
                  f"hull={b['integrity']:.2f} con={b['contamination']:.2f} alt={sim.alt:.1f} | {feedback}"
                  + (f"\n      sees: {note.get('observation', '')[:150]}" if note.get("observation") else ""),
                  flush=True)
    save(obs)

    result = {
        "seed": world.seed,
        "agent": getattr(agent, "name", type(agent).__name__),
        "sensors": "labeled" if labeled else "unlabeled",
        "max_steps": max_steps,
        "survived_steps": sim.t,
        "alive_at_end": sim.alive,
        "final_body": {k: round(v, 3) for k, v in sim.body.items()},
        "damage_taken": round(sim.damage_taken, 3),
        "distance": round(sim.distance, 1),
        "touches": sim.touches,
        "grabs": sim.grabs,
        "actions": counts,
        "wall_seconds": round(time.time() - t0, 1),
    }
    if quiz:
        probes = make_probes(world, labeled)
        answers = agent.answer(public(probes))
        result["understanding"] = score(probes, answers)
        if log_dir:
            (log_dir / "probes.json").write_text(json.dumps(
                [dict(q, answer=answers.get(q["id"])) for q in probes], indent=1))
    if hasattr(agent, "errors"):
        result["agent_errors"] = agent.errors
    if log_dir:
        logf.close()
        (log_dir / "summary.json").write_text(json.dumps(result, indent=2))
    return result


def validate(world: World, steps: int = 400, random_runs: int = 5) -> dict:
    """A world is valid when it is solvable (the oracle survives), not trivial
    (random play dies early) and demands action (hovering in place dies)."""
    oracle = run_episode(world, OracleAgent(), steps, quiz=False)
    rand = [run_episode(world, RandomAgent(i), steps, quiz=False)["survived_steps"] for i in range(random_runs)]
    wait = run_episode(world, WaitAgent(), steps, quiz=False)["survived_steps"]
    med = statistics.median(rand)
    checks = {
        "solvable": oracle["alive_at_end"],
        "not_trivial": med < 0.75 * steps,
        "needs_action": wait < steps,
    }
    return {"seed": world.seed, "valid": all(checks.values()), "checks": checks,
            "oracle_steps": oracle["survived_steps"], "oracle_body": oracle["final_body"],
            "random_median_steps": med, "wait_steps": wait}
